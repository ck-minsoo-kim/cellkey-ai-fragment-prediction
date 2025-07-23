import gc
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from glob import glob
from pathlib import Path

import paramiko

# Add the current directory to Python path for imports
current_dir = Path(__file__).parent
if str(current_dir) not in sys.path:
    sys.path.insert(0, str(current_dir))

from config import create_parser, load_config_from_args


def get_memory_usage():
    """현재 메모리 사용량을 MB 단위로 반환"""
    try:
        with open("/proc/meminfo", "r") as f:
            lines = f.readlines()
            total = int(lines[0].split()[1]) // 1024  # KB to MB
            available = int(lines[2].split()[1]) // 1024
            used = total - available
            return used, total, used / total * 100
    except:
        return 0, 0, 0


def calculate_file_hash(file_path, chunk_size=8192):
    """파일의 MD5 해시를 계산합니다 (대용량 파일용)"""
    hash_md5 = hashlib.md5()
    try:
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(chunk_size), b""):
                hash_md5.update(chunk)
        return hash_md5.hexdigest()
    except Exception as e:
        print(f"[WARN] Failed to calculate hash for {file_path}: {str(e)}")
        return None


def files_are_identical(remote_file, local_file, sftp):
    """
    원격 파일과 로컬 파일이 동일한지 확인합니다.
    크기, 수정시간, 그리고 필요시 해시를 비교합니다.
    """
    try:
        # 원격 파일 정보
        remote_stat = sftp.stat(remote_file)
        remote_size = remote_stat.st_size
        remote_mtime = remote_stat.st_mtime

        # 로컬 파일 정보
        if not os.path.exists(local_file):
            return False

        local_stat = os.stat(local_file)
        local_size = local_stat.st_size
        local_mtime = local_stat.st_mtime

        # 1. 크기 비교
        if local_size == remote_size:
            return True

        # 2. 수정시간 비교 (1초 이내 차이 허용)
        if abs(local_mtime - remote_mtime) > 1:
            return False

        # 3. 작은 파일의 경우 해시 비교 (선택적)
        if remote_size < 100 * 1024 * 1024:  # 100MB 이하
            remote_hash = None
            local_hash = calculate_file_hash(local_file)

            # 원격 파일의 해시 계산 (임시 다운로드)
            try:
                temp_file = local_file + ".temp_hash"
                sftp.get(remote_file, temp_file)
                remote_hash = calculate_file_hash(temp_file)
                os.remove(temp_file)

                if remote_hash and local_hash and remote_hash != local_hash:
                    return False
            except Exception as e:
                print(f"[WARN] Hash comparison failed for {remote_file}: {str(e)}")
                # 해시 비교 실패시 크기와 시간만으로 판단
                pass

        return True

    except Exception as e:
        print(f"[WARN] File comparison failed for {remote_file}: {str(e)}")
        return False


def download_file_simple(sftp, remote_file, local_file):
    """
    단순한 파일 다운로드 (청킹 없이)
    중복 다운로드 방지 기능 포함
    """
    try:
        # 원격 파일 정보 확인
        remote_stat = sftp.stat(remote_file)
        remote_size = remote_stat.st_size
        remote_mtime = remote_stat.st_mtime
        file_size_mb = remote_size / 1024 / 1024

        # 로컬 파일이 존재하는지 확인하고 중복 검사
        if os.path.exists(local_file):
            if files_are_identical(remote_file, local_file, sftp):
                print(f"    ⏭️  Skipped: {os.path.basename(remote_file)} ({file_size_mb:.2f} MB) - already exists")
                return True
            else:
                print(f"    🔄 Re-downloading: {os.path.basename(remote_file)} ({file_size_mb:.2f} MB) - file changed")
        else:
            print(f"    Downloading: {os.path.basename(remote_file)} ({file_size_mb:.2f} MB)")

        # 로컬 디렉토리 생성
        local_dir = os.path.dirname(local_file)
        if local_dir and not os.path.exists(local_dir):
            os.makedirs(local_dir, exist_ok=True)

        # 단순 다운로드
        sftp.get(remote_file, local_file)

        # 다운로드 후 파일 무결성 검사
        if os.path.exists(local_file):
            local_size = os.path.getsize(local_file)
            if local_size != remote_size:
                print(
                    f"    ⚠️  Warning: {os.path.basename(remote_file)} size mismatch (remote: {remote_size}, local: {local_size})"
                )
                # 파일 삭제하고 재시도
                os.remove(local_file)
                return False

        print(f"    ✓ Completed: {os.path.basename(remote_file)}")
        return True

    except Exception as e:
        print(f"    ✗ Failed: {os.path.basename(remote_file)} - {str(e)}")
        return False


def download_batch(nas_host, nas_username, nas_password, file_batch, local_temp_dir):
    """
    5개 파일씩 배치로 다운로드
    """
    ssh = None
    sftp = None

    try:
        # 새로운 SSH/SFTP 연결 생성
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(nas_host, username=nas_username, password=nas_password, timeout=30)
        sftp = ssh.open_sftp()

        success_count = 0
        for remote_file, local_file, file_size in file_batch:
            if download_file_simple(sftp, remote_file, local_file):
                success_count += 1

        return success_count

    except Exception as e:
        print(f"[ERROR] Batch download failed: {str(e)}")
        return 0

    finally:
        # 연결 정리
        if sftp:
            try:
                sftp.close()
            except:
                pass
        if ssh:
            try:
                ssh.close()
            except:
                pass


def get_project_size(nas_host, nas_username, nas_password, nas_path, project):
    """
    프로젝트의 총 크기를 계산합니다.
    """
    ssh = None
    sftp = None

    try:
        # SSH 연결
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(nas_host, username=nas_username, password=nas_password, timeout=30)
        sftp = ssh.open_sftp()

        remote_project_path = os.path.join(nas_path, project)

        # 프로젝트 디렉토리 확인
        try:
            sftp.stat(remote_project_path)
        except FileNotFoundError:
            print(f"[ERROR] Project {project} not found on NAS")
            return 0

        total_size = 0
        file_count = 0

        def calculate_size(remote_dir):
            nonlocal total_size, file_count
            try:
                for item in sftp.listdir_attr(remote_dir):
                    remote_item_path = os.path.join(remote_dir, item.filename)

                    if item.st_mode & 0o40000:  # 디렉토리인 경우
                        calculate_size(remote_item_path)
                    else:  # 파일인 경우
                        total_size += item.st_size
                        file_count += 1
            except Exception as e:
                print(f"[ERROR] Error calculating size for {remote_dir}: {str(e)}")

        calculate_size(remote_project_path)

        return total_size, file_count

    except Exception as e:
        print(f"[ERROR] Failed to calculate project size: {str(e)}")
        return 0, 0

    finally:
        if sftp:
            try:
                sftp.close()
            except:
                pass
        if ssh:
            try:
                ssh.close()
            except:
                pass


def split_project_files(nas_host, nas_username, nas_password, nas_path, project, max_size_gb=400):
    """
    프로젝트를 크기에 따라 n개로 동적 분할합니다.
    """
    ssh = None
    sftp = None

    try:
        # SSH 연결
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(nas_host, username=nas_username, password=nas_password, timeout=30)
        sftp = ssh.open_sftp()

        remote_project_path = os.path.join(nas_path, project)

        # 모든 파일 목록 수집
        all_files = []

        def collect_all_files(remote_dir, local_base_dir):
            try:
                for item in sftp.listdir_attr(remote_dir):
                    remote_item_path = os.path.join(remote_dir, item.filename)

                    # 로컬 경로는 실제 다운로드할 경로로 설정
                    # remote_dir에서 remote_project_path를 제거하여 상대 경로 생성
                    relative_path = os.path.relpath(remote_item_path, remote_project_path)
                    local_item_path = os.path.join(local_base_dir, relative_path)

                    if item.st_mode & 0o40000:  # 디렉토리인 경우
                        all_files.append((remote_item_path, local_item_path, item.st_size, True))  # True = 디렉토리
                    else:  # 파일인 경우
                        all_files.append((remote_item_path, local_item_path, item.st_size, False))  # False = 파일
            except Exception as e:
                print(f"[ERROR] Error collecting files from {remote_dir}: {str(e)}")

        # 파일 목록 수집 (임시 디렉토리 생성하지 않음)
        collect_all_files(remote_project_path, "/dummy")  # 더미 경로 사용, 실제로는 사용되지 않음

        # 파일을 크기 순으로 정렬 (큰 파일부터, 디렉토리 제외)
        file_list = [f for f in all_files if not f[3]]  # 파일만 필터링
        file_list.sort(key=lambda x: x[2], reverse=True)

        # n개 그룹으로 동적 분할
        max_size_bytes = max_size_gb * 1024 * 1024 * 1024  # GB to bytes
        groups = []
        group_sizes = []

        for file_info in file_list:
            remote_file, local_file, file_size, is_dir = file_info

            # 가장 작은 그룹 찾기
            min_group_idx = 0
            min_group_size = float("inf")

            for i, group_size in enumerate(group_sizes):
                if group_size < min_group_size:
                    min_group_size = group_size
                    min_group_idx = i

            # 해당 그룹에 추가 가능한지 확인
            if min_group_size + file_size <= max_size_bytes:
                # 기존 그룹에 추가
                groups[min_group_idx].append((remote_file, local_file, file_size))
                group_sizes[min_group_idx] += file_size
            else:
                # 새 그룹 생성
                groups.append([(remote_file, local_file, file_size)])
                group_sizes.append(file_size)

        # 결과 출력
        print(f"[INFO] Project split into {len(groups)} groups:")
        for i, (group, size) in enumerate(zip(groups, group_sizes), 1):
            print(f"  Group {i}: {len(group)} files, {size/1024/1024/1024:.2f}GB")

        return groups

    except Exception as e:
        print(f"[ERROR] Failed to split project: {str(e)}")
        return []

    finally:
        if sftp:
            try:
                sftp.close()
            except:
                pass
        if ssh:
            try:
                ssh.close()
            except:
                pass


def download_from_nas(nas_host, nas_username, nas_password, nas_path, local_temp_dir, project):
    """
    NAS에서 SFTP를 통해 프로젝트 폴더를 다운로드합니다.
    500GB 초과 시 자동으로 2개로 분할하여 처리합니다.
    """
    try:
        # 초기 메모리 상태 확인
        used_mb, total_mb, percent = get_memory_usage()
        print(f"[INFO] Initial memory usage: {used_mb:.1f}MB ({percent:.1f}%)")

        # 프로젝트 크기 확인
        print(f"[INFO] Checking project size for {project}...")
        total_size, file_count = get_project_size(nas_host, nas_username, nas_password, nas_path, project)
        total_size_gb = total_size / 1024 / 1024 / 1024

        print(f"[INFO] Project {project}: {file_count} files, {total_size_gb:.2f}GB")

        # 500GB 초과 시 분할 처리
        if total_size_gb > 500:
            print(f"[INFO] Project size ({total_size_gb:.2f}GB) exceeds 500GB, splitting into 2 groups...")

            # 프로젝트 분할
            file_groups = split_project_files(nas_host, nas_username, nas_password, nas_path, project)

            if not file_groups or len(file_groups) != 2:
                print(f"[ERROR] Failed to split project {project}")
                return None

            # 각 그룹별로 다운로드 및 처리
            local_project_path = os.path.join(local_temp_dir, project)
            os.makedirs(local_project_path, exist_ok=True)

            total_success = 0
            total_failed = 0

            for group_idx, file_group in enumerate(file_groups, 1):
                if not file_group:
                    continue

                print(f"\n[INFO] Processing Group {group_idx} of project {project}...")

                # 그룹별 다운로드
                group_success = download_file_group(
                    nas_host, nas_username, nas_password, file_group, local_project_path, group_idx
                )

                total_success += group_success
                total_failed += len(file_group) - group_success

                print(f"[INFO] Group {group_idx} completed: {group_success}/{len(file_group)} files")

            print(f"[INFO] All groups completed: {total_success} successful, {total_failed} failed")

            if total_success > 0:
                print(f"[INFO] Successfully downloaded {project} (split into 2 groups)")
                return local_project_path
            else:
                print(f"[ERROR] No files were downloaded successfully for {project}")
                return None

        else:
            # 기존 방식으로 처리 (500GB 이하)
            print(f"[INFO] Project size ({total_size_gb:.2f}GB) is within limit, using standard download...")
            return download_from_nas_standard(nas_host, nas_username, nas_password, nas_path, local_temp_dir, project)

    except Exception as e:
        import traceback

        print(f"[ERROR] Failed to download {project} from NAS: {str(e)}")
        print(f"[ERROR] Traceback: {traceback.format_exc()}")
        return None


def download_file_group(nas_host, nas_username, nas_password, file_group, local_project_path, group_idx):
    """
    파일 그룹을 다운로드합니다.
    """
    # 로컬 디렉토리 생성
    os.makedirs(local_project_path, exist_ok=True)

    # 파일 그룹의 로컬 경로를 올바르게 설정
    corrected_file_group = []
    for remote_file, local_file, file_size in file_group:
        # local_file에서 파일명만 추출하고 local_project_path와 결합
        filename = os.path.basename(local_file)
        corrected_local_file = os.path.join(local_project_path, filename)
        corrected_file_group.append((remote_file, corrected_local_file, file_size))

    # 5개씩 배치로 나누기
    batch_size = 5
    total_batches = (len(corrected_file_group) + batch_size - 1) // batch_size

    print(f"  Processing {len(corrected_file_group)} files in {total_batches} batches...")

    total_success = 0

    for batch_num in range(total_batches):
        start_idx = batch_num * batch_size
        end_idx = min(start_idx + batch_size, len(corrected_file_group))
        current_batch = corrected_file_group[start_idx:end_idx]

        print(f"  [Group {group_idx}, Batch {batch_num + 1}/{total_batches}] Processing {len(current_batch)} files...")

        # 배치 다운로드 실행
        batch_success = download_batch(nas_host, nas_username, nas_password, current_batch, local_project_path)

        total_success += batch_success

        print(
            f"  [Group {group_idx}, Batch {batch_num + 1}] Completed: {batch_success} successful, {len(current_batch) - batch_success} failed"
        )

        # 배치 완료 후 메모리 정리
        gc.collect()

        # 메모리 사용량 확인
        used_mb, total_mb, percent = get_memory_usage()
        print(f"  [Group {group_idx}, Batch {batch_num + 1}] Memory usage: {used_mb:.1f}MB ({percent:.1f}%)")

        if percent > 85:
            print(f"    [WARN] High memory usage detected, waiting...")
            time.sleep(2)

    return total_success


def download_from_nas_standard(nas_host, nas_username, nas_password, nas_path, local_temp_dir, project):
    """
    표준 다운로드 방식 (500GB 이하 프로젝트용)
    """
    try:
        # 임시 SSH 연결로 파일 목록 수집
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(nas_host, username=nas_username, password=nas_password, timeout=30)
        sftp = ssh.open_sftp()

        # 원격 프로젝트 경로
        remote_project_path = os.path.join(nas_path, project)
        # 로컬 임시 프로젝트 경로
        local_project_path = os.path.join(local_temp_dir, project)

        print(f"[INFO] Downloading {project} from NAS...")
        print(f"  Remote: {remote_project_path}")
        print(f"  Local: {local_project_path}")

        # 원격 디렉토리가 존재하는지 확인
        try:
            sftp.stat(remote_project_path)
        except FileNotFoundError:
            print(f"[ERROR] Project {project} not found on NAS at {remote_project_path}")
            sftp.close()
            ssh.close()
            return None

        # 로컬 디렉토리 생성
        os.makedirs(local_project_path, exist_ok=True)

        # 파일 목록 수집
        file_list = []

        def collect_files(remote_dir, local_dir):
            """파일 목록을 수집합니다 (재귀적)"""
            try:
                for item in sftp.listdir_attr(remote_dir):
                    remote_item_path = os.path.join(remote_dir, item.filename)
                    local_item_path = os.path.join(local_dir, item.filename)

                    if item.st_mode & 0o40000:  # 디렉토리인 경우
                        os.makedirs(local_item_path, exist_ok=True)
                        collect_files(remote_item_path, local_item_path)
                    else:  # 파일인 경우
                        file_list.append((remote_item_path, local_item_path, item.st_size))
            except Exception as e:
                print(f"[ERROR] Error collecting files from {remote_dir}: {str(e)}")

        # 파일 목록 수집
        collect_files(remote_project_path, local_project_path)

        # 임시 연결 정리
        sftp.close()
        ssh.close()

        print(f"  Total files to download: {len(file_list)}")
        total_size_mb = sum(size for _, _, size in file_list) / 1024 / 1024
        print(f"  Total size: {total_size_mb:.2f} MB")

        # 5개씩 배치로 나누기
        batch_size = 50
        total_batches = (len(file_list) + batch_size - 1) // batch_size

        print(f"  Processing in {total_batches} batches of {batch_size} files each")

        # 배치별로 다운로드
        total_success = 0
        total_failed = 0

        for batch_num in range(total_batches):
            start_idx = batch_num * batch_size
            end_idx = min(start_idx + batch_size, len(file_list))
            current_batch = file_list[start_idx:end_idx]

            print(f"\n  [Batch {batch_num + 1}/{total_batches}] Processing {len(current_batch)} files...")

            # 배치 다운로드 실행
            batch_success = download_batch(nas_host, nas_username, nas_password, current_batch, local_temp_dir)
            batch_failed = len(current_batch) - batch_success

            total_success += batch_success
            total_failed += batch_failed

            print(f"  [Batch {batch_num + 1}] Completed: {batch_success} successful, {batch_failed} failed")

            # 배치 완료 후 메모리 정리
            gc.collect()

            # 메모리 사용량 확인
            used_mb, total_mb, percent = get_memory_usage()
            print(f"  [Batch {batch_num + 1}] Memory usage: {used_mb:.1f}MB ({percent:.1f}%)")

            if percent > 85:
                print(f"    [WARN] High memory usage detected, waiting...")
                time.sleep(2)  # 메모리 안정화를 위해 대기

        # 최종 메모리 상태
        used_mb, total_mb, percent = get_memory_usage()
        print(f"[INFO] Final memory usage: {used_mb:.1f}MB ({percent:.1f}%)")
        print(f"[INFO] Download completed: {total_success} successful, {total_failed} failed")

        if total_success > 0:
            print(f"[INFO] Successfully downloaded {project}")
            return local_project_path
        else:
            print(f"[ERROR] No files were downloaded successfully for {project}")
            return None

    except Exception as e:
        import traceback

        print(f"[ERROR] Failed to download {project} from NAS: {str(e)}")
        print(f"[ERROR] Traceback: {traceback.format_exc()}")
        return None


def cleanup_temp_project(local_project_path):
    """
    임시로 다운로드한 프로젝트 폴더를 삭제합니다.
    """
    try:
        if os.path.exists(local_project_path):
            shutil.rmtree(local_project_path)
            print(f"[INFO] Cleaned up temporary project: {local_project_path}")
    except Exception as e:
        print(f"[WARN] Failed to cleanup {local_project_path}: {str(e)}")


def find_report_file(project_dir):
    """
    프로젝트 디렉터리에서 report.tsv 파일을 찾습니다.
    """
    # 프로젝트 디렉터리 내에서 report.tsv 파일 검색
    report_files = glob(os.path.join(project_dir, "**", "*report.tsv"), recursive=True)

    if report_files:
        return report_files[0]  # 첫 번째 report.tsv 파일 반환
    else:
        return None


def filter_psm_for_group(psm_file, mzml_dir, group_files, output_dir):
    """
    PSM 파일을 그룹에 맞게 필터링합니다.
    해당 그룹에 있는 mzML 파일들만 참조하는 새로운 PSM 파일을 생성합니다.
    """
    try:
        import pandas as pd

        # 그룹에 있는 mzML 파일명들 추출 (확장자 제거)
        group_mzml_names = set()
        for remote_file, local_file, _ in group_files:
            mzml_name = os.path.basename(remote_file)
            # 확장자 제거 (예: file1.mzML -> file1)
            mzml_name_no_ext = os.path.splitext(mzml_name)[0]
            group_mzml_names.add(mzml_name_no_ext)

        print(
            f"  [INFO] Group contains {len(group_mzml_names)} mzML files (without extension): {list(group_mzml_names)[:5]}..."
        )

        # PSM 파일 읽기
        psm_df = pd.read_csv(psm_file, sep="\t")

        # 원본 행 수
        original_rows = len(psm_df)

        # mzML 파일명 컬럼 찾기 (일반적으로 'Raw file' 또는 'Spectrum File' 등)
        mzml_column = None
        possible_columns = ["Raw file", "Spectrum File", "File", "mzML", "raw_file", "spectrum_file", "Run"]

        for col in possible_columns:
            if col in psm_df.columns:
                mzml_column = col
                break

        if mzml_column is None:
            print(f"  [WARN] Could not find mzML file column in PSM file, using all rows")
            filtered_df = psm_df
        else:
            print(f"  [INFO] Using column '{mzml_column}' for mzML file matching")

            # PSM 파일의 Run 컬럼 값들도 확장자 제거하여 비교
            # 해당 그룹의 mzML 파일들만 필터링
            filtered_df = psm_df[psm_df[mzml_column].isin(group_mzml_names)]

            # 필터링된 행 수
            filtered_rows = len(filtered_df)

            print(
                f"  [INFO] PSM filtering: {original_rows} -> {filtered_rows} rows ({filtered_rows/original_rows*100:.1f}%)"
            )

            if filtered_rows == 0:
                print(f"  [ERROR] No matching mzML files found in PSM for this group!")
                print(
                    f"  [DEBUG] PSM file contains these unique values in '{mzml_column}': {psm_df[mzml_column].unique()[:10]}"
                )
                print(f"  [DEBUG] Group contains these mzML files: {list(group_mzml_names)[:10]}")
                return None

        # 필터링된 PSM 파일 저장
        filtered_psm_file = os.path.join(output_dir, f"filtered_psm_group.tsv")
        filtered_df.to_csv(filtered_psm_file, sep="\t", index=False)

        print(f"  [INFO] Created filtered PSM file: {filtered_psm_file}")
        return filtered_psm_file

    except Exception as e:
        print(f"  [ERROR] Failed to filter PSM file: {str(e)}")
        return None


def create_completion_flag(output_dir, project):
    """프로젝트 완료 플래그 파일을 생성합니다."""
    flag_file = os.path.join(output_dir, f"{project}.completed")
    try:
        with open(flag_file, "w") as f:
            f.write(f"Project {project} completed successfully at {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        print(f"[INFO] Created completion flag: {flag_file}")
        return True
    except Exception as e:
        print(f"[WARN] Failed to create completion flag: {str(e)}")
        return False


def is_project_completed(output_dir, project):
    """프로젝트가 이미 완료되었는지 확인합니다."""
    flag_file = os.path.join(output_dir, f"{project}.completed")
    return os.path.exists(flag_file)


def bulk_run(
    psm_root, nas_host, nas_username, nas_password, nas_path, output_root, engine="diann", mode="dia", temp_dir=None
):
    """
    PSM_ROOT의 디렉터리를 순회하여 각 프로젝트를 처리합니다.

    Args:
        psm_root: PSM 파일들이 있는 루트 디렉토리
        nas_host: NAS 호스트 주소
        nas_username: NAS 사용자명
        nas_password: NAS 비밀번호
        nas_path: NAS에서 프로젝트들이 있는 경로
        output_root: 결과 출력 디렉토리
        engine: 사용할 엔진 (기본값: "diann")
        mode: 처리 모드 (기본값: "dia")
        temp_dir: 임시 다운로드 디렉토리 (None이면 자동 생성)
    """
    # 초기 메모리 상태 확인
    used_mb, total_mb, percent = get_memory_usage()
    print(f"[INFO] System memory: {total_mb:.1f}MB total, {used_mb:.1f}MB used ({percent:.1f}%)")

    # 임시 디렉토리 설정
    if temp_dir is None:
        temp_dir = tempfile.mkdtemp(prefix="mzml_download_")
        print(f"[INFO] Created temporary directory: {temp_dir}")
    else:
        os.makedirs(temp_dir, exist_ok=True)

    project_success = True  # 프로젝트 처리 성공 여부 추적

    try:
        # PSM_ROOT의 디렉터리들을 순회
        project_dirs = []
        for item in os.listdir(psm_root):
            item_path = os.path.join(psm_root, item)
            if os.path.isdir(item_path):
                project_dirs.append(item)

        print(f"[INFO] Found {len(project_dirs)} project directories: {project_dirs}")

        for project in sorted(project_dirs):
            try:
                project_dir = os.path.join(psm_root, project)
                output_dir = os.path.join(output_root, project)

                print(f"\n[INFO] Processing project: {project}")
                print(f"  Project dir: {project_dir}")
                print(f"  Output dir: {output_dir}")

                # 프로젝트 완료 플래그 확인
                if is_project_completed(output_root, project):
                    print(f"[INFO] Project {project} already completed, skipping...")
                    continue

                # 프로젝트 디렉터리에서 report.tsv 파일 찾기
                report_file = find_report_file(project_dir)

                if not report_file:
                    print(f"[WARN] Skip {project} (no report.tsv file found)")
                    continue

                print(f"  Report file: {report_file}")

                # 프로젝트 크기 확인
                total_size, file_count = get_project_size(nas_host, nas_username, nas_password, nas_path, project)
                total_size_gb = total_size / 1024 / 1024 / 1024

                # 500GB 초과 시 분할 처리
                if total_size_gb > 500:
                    print(f"[INFO] Large project detected ({total_size_gb:.2f}GB), processing in groups...")

                    # 프로젝트 분할 (n개 그룹)
                    file_groups = split_project_files(nas_host, nas_username, nas_password, nas_path, project)

                    if not file_groups:
                        print(f"[ERROR] Failed to split project {project}")
                        continue

                    # 각 그룹별로 다운로드 및 처리
                    local_project_path = os.path.join(temp_dir, project)
                    os.makedirs(local_project_path, exist_ok=True)

                    for group_idx, file_group in enumerate(file_groups, 1):
                        if not file_group:
                            continue

                        print(f"\n[INFO] Processing Group {group_idx} of {len(file_groups)} for project {project}...")

                        # 기존 파일들 정리 (이전 그룹의 파일들)
                        if group_idx > 1:
                            print(f"[INFO] Cleaning up previous group files...")
                            for root, dirs, files in os.walk(local_project_path):
                                for file in files:
                                    if file.endswith(".mzML"):
                                        file_path = os.path.join(root, file)
                                        try:
                                            os.remove(file_path)
                                            print(f"  Removed: {file}")
                                        except:
                                            pass

                        # 그룹별 다운로드
                        group_success = download_file_group(
                            nas_host, nas_username, nas_password, file_group, local_project_path, group_idx
                        )

                        if group_success > 0:
                            # 그룹별 출력 디렉토리 생성
                            group_output_dir = os.path.join(output_dir, f"group_{group_idx}")
                            os.makedirs(group_output_dir, exist_ok=True)

                            # PSM 파일을 그룹에 맞게 필터링
                            print(f"[INFO] Filtering PSM file for Group {group_idx}...")
                            filtered_psm_file = filter_psm_for_group(
                                report_file, local_project_path, file_group, group_output_dir
                            )

                            if filtered_psm_file is None:
                                print(f"[ERROR] Failed to filter PSM for Group {group_idx}, skipping...")
                                continue

                            print(f"[INFO] Running main.py for Group {group_idx}...")

                            try:
                                subprocess.run(
                                    [
                                        "python",
                                        "main.py",
                                        "--mode",
                                        mode,
                                        "--psm",
                                        filtered_psm_file,  # 필터링된 PSM 파일 사용
                                        "--mzml",
                                        local_project_path,
                                        "--engine",
                                        engine,
                                        "--output_dir",
                                        group_output_dir,
                                    ],
                                    check=True,
                                )
                                print(f"[INFO] Successfully processed Group {group_idx} of {project}")

                                # 성공적으로 완료되면 플래그 파일 생성
                                create_completion_flag(output_root, project)

                            except subprocess.CalledProcessError as e:
                                print(f"[ERROR] Failed to process Group {group_idx} of {project}: {str(e)}")
                                print(f"[INFO] Temporary files preserved for debugging at: {local_project_path}")
                                # 에러 발생 시 다음 그룹으로 계속 진행하지 않고 중단
                                print(f"[ERROR] Stopping group processing for {project} due to error")
                                break
                        else:
                            print(f"[WARN] No files downloaded for Group {group_idx}, skipping processing")

                    # 모든 그룹 처리 완료 후 임시 파일 정리 (성공한 경우에만)
                    try:
                        cleanup_temp_project(local_project_path)
                        print(f"[INFO] Cleaned up temporary files for {project}")

                        # 성공적으로 완료되면 플래그 파일 생성
                        create_completion_flag(output_root, project)

                    except Exception as e:
                        print(f"[WARN] Failed to cleanup temporary files for {project}: {str(e)}")
                        print(f"[INFO] Temporary files preserved at: {local_project_path}")

                else:
                    # 표준 처리 (500GB 이하)
                    local_mzml_dir = download_from_nas(
                        nas_host, nas_username, nas_password, nas_path, temp_dir, project
                    )

                    if local_mzml_dir and os.path.isdir(local_mzml_dir):
                        os.makedirs(output_dir, exist_ok=True)
                        print(f"[INFO] Running {project}")

                        try:
                            subprocess.run(
                                [
                                    "python",
                                    "main.py",
                                    "--mode",
                                    mode,
                                    "--psm",
                                    report_file,
                                    "--mzml",
                                    local_mzml_dir,
                                    "--engine",
                                    engine,
                                    "--output_dir",
                                    output_dir,
                                ],
                                check=True,
                            )
                            print(f"[INFO] Successfully processed {project}")

                            # 성공적으로 완료되면 플래그 파일 생성
                            create_completion_flag(output_root, project)

                        except subprocess.CalledProcessError as e:
                            print(f"[ERROR] Failed to process {project}: {str(e)}")
                            print(f"[INFO] Temporary files preserved for debugging at: {local_mzml_dir}")
                        else:
                            # 성공한 경우에만 임시 파일 정리
                            try:
                                cleanup_temp_project(local_mzml_dir)
                                print(f"[INFO] Cleaned up temporary files for {project}")
                            except Exception as cleanup_error:
                                print(f"[WARN] Failed to cleanup temporary files for {project}: {str(cleanup_error)}")
                                print(f"[INFO] Temporary files preserved at: {local_mzml_dir}")
                    else:
                        print(f"[WARN] Skip {project} (failed to download from NAS)")

                # 테스트용으로 첫 번째 프로젝트만 처리
                break

            except Exception as e:
                project_success = False
                print(f"[ERROR] Failed to process project {project}: {str(e)}")
                print(f"[INFO] Temporary files preserved for debugging")
                continue

    finally:
        # 모든 작업 완료 후 임시 디렉토리 정리 (선택사항)
        # 주의: 다른 프로젝트가 동시에 실행될 수 있으므로 개별 프로젝트만 정리
        if not project_success:
            print(f"[INFO] Some projects failed. Temporary directory preserved at: {temp_dir}")
        else:
            print(f"[INFO] All projects completed successfully")


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 7:
        print(
            "Usage: python run_bulk.py <PSM_ROOT> <NAS_HOST> <NAS_USERNAME> <NAS_PASSWORD> <NAS_PATH> <OUTPUT_ROOT> [TEMP_DIR]"
        )
        print("Example: python run_bulk.py /path/to/psm 192.168.1.100 user password /nas/projects /path/to/output")
        exit(1)

    psm_root = sys.argv[1]
    nas_host = sys.argv[2]
    nas_username = sys.argv[3]
    nas_password = sys.argv[4]
    nas_path = sys.argv[5]
    output_root = sys.argv[6]
    temp_dir = sys.argv[7] if len(sys.argv) > 7 else None

    bulk_run(psm_root, nas_host, nas_username, nas_password, nas_path, output_root, temp_dir=temp_dir)
