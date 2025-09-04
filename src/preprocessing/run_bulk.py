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


def download_files(nas_host, nas_username, nas_password, file_batch, local_temp_dir):
    """
    파일 배치를 다운로드합니다.
    """
    try:
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(nas_host, username=nas_username, password=nas_password, timeout=30)
        sftp = ssh.open_sftp()

        success_count = 0
        for remote_file, local_file, file_size in file_batch:
            try:
                if download_file_simple(sftp, remote_file, local_file):
                    success_count += 1
            except Exception as e:
                print(f"[ERROR] Failed to download {os.path.basename(remote_file)}: {str(e)}")

        sftp.close()
        ssh.close()
        return success_count

    except Exception as e:
        print(f"[ERROR] Files download failed: {str(e)}")
        return 0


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


def split_project_files(
    nas_host, nas_username, nas_password, nas_path, project, max_size_gb=150, max_files_per_batch=50
):
    """
    프로젝트를 크기와 파일 개수에 따라 스마트하게 배치로 분할합니다.

    Args:
        max_size_gb: 배치당 최대 크기 (기본 150GB)
        max_files_per_batch: 배치당 최대 mzML 파일 개수 (기본 50개)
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

        # mzML 파일만 수집 (다른 파일들은 무시)
        mzml_files = []

        def collect_mzml_files(remote_dir, local_base_dir):
            try:
                for item in sftp.listdir_attr(remote_dir):
                    remote_item_path = os.path.join(remote_dir, item.filename)
                    relative_path = os.path.relpath(remote_item_path, remote_project_path)
                    local_item_path = os.path.join(local_base_dir, relative_path)

                    if item.st_mode & 0o40000:  # 디렉토리인 경우
                        collect_mzml_files(remote_item_path, local_item_path)  # 재귀적으로 탐색
                    elif item.filename.lower().endswith(".mzml"):  # mzML 파일만
                        file_size_gb = item.st_size / 1024 / 1024 / 1024
                        mzml_files.append((remote_item_path, local_item_path, item.st_size, file_size_gb))
            except Exception as e:
                print(f"[ERROR] Error collecting mzML files from {remote_dir}: {str(e)}")

        # mzML 파일 목록 수집
        collect_mzml_files(remote_project_path, "/dummy")

        if not mzml_files:
            print(f"[WARN] No mzML files found in project {project}")
            return []

        # mzML 파일을 크기 순으로 정렬 (큰 파일부터)
        mzml_files.sort(key=lambda x: x[2], reverse=True)

        total_files = len(mzml_files)
        total_size_gb = sum(f[3] for f in mzml_files)
        avg_file_size_gb = total_size_gb / total_files if total_files > 0 else 0

        print(f"[INFO] Project {project}: {total_files} mzML files, {total_size_gb:.1f}GB total")
        print(f"[INFO] Average mzML file size: {avg_file_size_gb:.1f}GB")

        max_size_bytes = max_size_gb * 1024 * 1024 * 1024  # GB to bytes

        # 스마트 배치 분할 알고리즘
        batches = []
        current_batch = []
        current_batch_size = 0
        current_batch_files = 0

        # 예상 배치 수 계산
        estimated_batches_by_size = max(
            1, int(total_size_gb / max_size_gb) + (1 if total_size_gb % max_size_gb > 0 else 0)
        )
        estimated_batches_by_files = max(
            1, int(total_files / max_files_per_batch) + (1 if total_files % max_files_per_batch > 0 else 0)
        )
        estimated_batches = max(estimated_batches_by_size, estimated_batches_by_files)

        print(
            f"[INFO] Estimated batches needed: {estimated_batches} (by size: {estimated_batches_by_size}, by files: {estimated_batches_by_files})"
        )

        # 큰 파일 우선 배치 (First Fit Decreasing 알고리즘)
        for remote_file, local_file, file_size_bytes, file_size_gb in mzml_files:
            # 현재 배치에 추가 가능한지 확인
            can_add_to_current = (
                current_batch_size + file_size_bytes <= max_size_bytes and current_batch_files < max_files_per_batch
            )

            if can_add_to_current and current_batch:
                # 현재 배치에 추가
                current_batch.append((remote_file, local_file, file_size_bytes))
                current_batch_size += file_size_bytes
                current_batch_files += 1
            else:
                # 새 배치 시작 (기존 배치가 있으면 저장)
                if current_batch:
                    batches.append(current_batch)

                current_batch = [(remote_file, local_file, file_size_bytes)]
                current_batch_size = file_size_bytes
                current_batch_files = 1

        # 마지막 배치 추가
        if current_batch:
            batches.append(current_batch)

        # 배치 최적화: 너무 작은 배치가 있으면 재분배
        if len(batches) > 1:
            # 마지막 배치가 너무 작으면 이전 배치들과 재분배
            last_batch = batches[-1]
            last_batch_size = sum(f[2] for f in last_batch)
            last_batch_size_gb = last_batch_size / 1024 / 1024 / 1024

            # 마지막 배치가 평균의 50% 미만이면 재분배 고려
            avg_batch_size_gb = total_size_gb / len(batches)
            if last_batch_size_gb < avg_batch_size_gb * 0.5 and len(last_batch) < max_files_per_batch * 0.5:
                print(f"[INFO] Redistributing small last batch ({last_batch_size_gb:.1f}GB, {len(last_batch)} files)")

                # 마지막 배치 제거하고 파일들을 이전 배치들에 재분배
                files_to_redistribute = batches.pop()

                for file_info in files_to_redistribute:
                    # 가장 여유가 있는 배치 찾기
                    best_batch_idx = 0
                    min_utilization = float("inf")

                    for i, batch in enumerate(batches):
                        batch_size = sum(f[2] for f in batch)
                        utilization = batch_size / max_size_bytes

                        # 파일을 추가해도 제한을 넘지 않고, 활용도가 가장 낮은 배치 선택
                        if (
                            batch_size + file_info[2] <= max_size_bytes
                            and len(batch) < max_files_per_batch
                            and utilization < min_utilization
                        ):
                            min_utilization = utilization
                            best_batch_idx = i

                    # 선택된 배치에 추가
                    if min_utilization < float("inf"):
                        batches[best_batch_idx].append(file_info)
                    else:
                        # 추가할 수 없으면 새 배치로 다시 생성
                        batches.append([file_info])

        # 결과 출력
        print(f"[INFO] Project split into {len(batches)} batches:")
        total_processed_size = 0
        total_processed_files = 0

        for i, batch in enumerate(batches, 1):
            batch_size_bytes = sum(f[2] for f in batch)
            batch_size_gb = batch_size_bytes / 1024 / 1024 / 1024
            batch_files = len(batch)
            utilization = (batch_size_bytes / max_size_bytes) * 100

            total_processed_size += batch_size_gb
            total_processed_files += batch_files

            print(
                f"  Batch {i}: {batch_files} files, {batch_size_gb:.1f}GB ({utilization:.1f}% of {max_size_gb}GB limit)"
            )

            # 큰 파일들 표시 (5GB 이상)
            large_files = [f for f in batch if f[2] > 5 * 1024 * 1024 * 1024]
            if large_files:
                print(f"    Large files (>5GB): {len(large_files)} files")
                for remote_file, _, file_size_bytes in large_files[:3]:  # 상위 3개만 표시
                    file_size_gb = file_size_bytes / 1024 / 1024 / 1024
                    filename = os.path.basename(remote_file)
                    print(f"      {filename}: {file_size_gb:.1f}GB")
                if len(large_files) > 3:
                    print(f"      ... and {len(large_files) - 3} more")

        print(f"[INFO] Total: {total_processed_files} files, {total_processed_size:.1f}GB")

        return batches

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


def download_file_group(nas_host, nas_username, nas_password, file_batch, local_project_path, batch_idx):
    """
    배치 내에서 파일들을 다운로드 그룹별로 나누어 다운로드합니다.

    Args:
        nas_host: NAS 서버 주소
        nas_username: NAS 사용자명
        nas_password: NAS 비밀번호
        file_batch: 해당 배치에 속한 파일들 [(remote_file, local_file, size), ...]
        local_project_path: 로컬 프로젝트 디렉토리 경로
        batch_idx: 배치 번호

    Returns:
        int: 성공적으로 다운로드된 파일 수
    """
    print(f"[INFO] Starting download for Batch {batch_idx} ({len(file_batch)} files)")

    # 메인 프로젝트 디렉토리 생성
    os.makedirs(local_project_path, exist_ok=True)

    # 파일 경로 수정 (메인 디렉토리에 직접 저장)
    corrected_file_group = []
    for remote_file, local_file, file_size in file_batch:
        main_local_file = os.path.join(local_project_path, os.path.basename(local_file))
        corrected_file_group.append((remote_file, main_local_file, file_size))

    # 다운로드 실행 (5개씩 그룹으로 처리)
    download_group_size = 5
    total_groups = (len(corrected_file_group) + download_group_size - 1) // download_group_size

    print(f"  Processing {len(corrected_file_group)} files in {total_groups} download groups...")

    total_success = 0

    for group_num in range(total_groups):
        start_idx = group_num * download_group_size
        end_idx = min(start_idx + download_group_size, len(corrected_file_group))
        current_group = corrected_file_group[start_idx:end_idx]

        print(
            f"  [Batch {batch_idx}, Download Group {group_num + 1}/{total_groups}] Processing {len(current_group)} files..."
        )

        # 파일 다운로드 실행
        download_success = download_files(nas_host, nas_username, nas_password, current_group, local_project_path)

        total_success += download_success

        print(
            f"  [Batch {batch_idx}, Download Group {group_num + 1}] Completed: {download_success} successful, {len(current_group) - download_success} failed"
        )

        # 다운로드 완료 후 메모리 정리
        gc.collect()

        # 메모리 사용량 확인
        used_mb, total_mb, percent = get_memory_usage()
        print(f"  [Batch {batch_idx}, Download Group {group_num + 1}] Memory usage: {used_mb:.1f}MB ({percent:.1f}%)")

        if percent > 85:
            print(f"    [WARN] High memory usage detected, waiting...")
            time.sleep(2)

    print(f"  [Batch {batch_idx}] Download completed: {total_success}/{len(file_batch)} files successful")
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

        # 다운로드 그룹별로 처리 (50개씩)
        download_group_size = 50
        total_download_groups = (len(file_list) + download_group_size - 1) // download_group_size

        print(f"  Processing in {total_download_groups} download groups of {download_group_size} files each")

        # 다운로드 그룹별로 다운로드
        total_success = 0
        total_failed = 0

        for group_num in range(total_download_groups):
            start_idx = group_num * download_group_size
            end_idx = min(start_idx + download_group_size, len(file_list))
            current_group = file_list[start_idx:end_idx]

            print(
                f"  [Download Group {group_num + 1}/{total_download_groups}] Processing {len(current_group)} files..."
            )

            # 파일 다운로드 실행
            download_success = download_files(nas_host, nas_username, nas_password, current_group, local_project_path)

            total_success += download_success
            total_failed += len(current_group) - download_success

            print(
                f"  [Download Group {group_num + 1}] Completed: {download_success} successful, {len(current_group) - download_success} failed"
            )

            # 다운로드 완료 후 메모리 정리
            gc.collect()

            # 메모리 사용량 확인
            used_mb, total_mb, percent = get_memory_usage()
            print(f"  [Download Group {group_num + 1}] Memory usage: {used_mb:.1f}MB ({percent:.1f}%)")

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


def cleanup_batch_intermediate_files(local_project_path, batch_files):
    """
    배치 처리 완료 후 중간 파일들을 삭제합니다.
    - 프로젝트 디렉토리의 모든 mzML 파일 삭제
    - 캐시 디렉토리의 summation.pkl을 제외한 모든 pkl 파일 삭제

    Args:
        local_project_path: 로컬 프로젝트 디렉토리 경로
        batch_files: 사용하지 않음 (하위 호환성을 위해 유지)
    """
    if not os.path.exists(local_project_path):
        print(f"[CLEANUP] Directory {local_project_path} does not exist, skipping cleanup")
        return

    print(f"[CLEANUP] Starting cleanup for project: {local_project_path}")

    deleted_count = 0
    deleted_size_mb = 0
    preserved_count = 0

    # mzml_cache 디렉토리 경로
    mzml_cache_dir = os.path.join(local_project_path, "mzml_cache")

    try:
        # 1. 프로젝트 디렉토리의 모든 mzML 파일 삭제
        import glob

        mzml_patterns = [os.path.join(local_project_path, "*.mzML"), os.path.join(local_project_path, "*.mzml")]

        print(f"[CLEANUP] 1. Deleting mzML files from project directory...")
        for pattern in mzml_patterns:
            mzml_files = glob.glob(pattern)
            for mzml_file in mzml_files:
                try:
                    file_size_mb = os.path.getsize(mzml_file) / 1024 / 1024
                    os.remove(mzml_file)
                    deleted_count += 1
                    deleted_size_mb += file_size_mb
                    print(f"[CLEANUP]   ✓ Deleted: {os.path.basename(mzml_file)} ({file_size_mb:.1f}MB)")
                except Exception as e:
                    print(f"[CLEANUP]   ✗ Failed to delete {os.path.basename(mzml_file)}: {str(e)}")

        # 2. 캐시 디렉토리의 pkl 파일들 처리
        if os.path.exists(mzml_cache_dir):
            print(f"[CLEANUP] 2. Processing pkl files in cache directory...")

            # 모든 pkl 파일 찾기
            pkl_files = glob.glob(os.path.join(mzml_cache_dir, "*.pkl"))

            for pkl_file in pkl_files:
                filename = os.path.basename(pkl_file)

                if filename.endswith("_summation.pkl"):
                    # summation.pkl 파일은 보존
                    file_size_mb = os.path.getsize(pkl_file) / 1024 / 1024
                    print(f"[CLEANUP]   ✓ Preserving: {filename} ({file_size_mb:.1f}MB)")
                    preserved_count += 1
                else:
                    # 나머지 pkl 파일들은 삭제
                    try:
                        file_size_mb = os.path.getsize(pkl_file) / 1024 / 1024
                        os.remove(pkl_file)
                        deleted_count += 1
                        deleted_size_mb += file_size_mb
                        print(f"[CLEANUP]   ✓ Deleted: {filename} ({file_size_mb:.1f}MB)")
                    except Exception as e:
                        print(f"[CLEANUP]   ✗ Failed to delete {filename}: {str(e)}")
        else:
            print(f"[CLEANUP] 2. Cache directory does not exist: {mzml_cache_dir}")

        # 3. 빈 디렉토리 정리
        if os.path.exists(mzml_cache_dir):
            try:
                remaining_files = os.listdir(mzml_cache_dir)
                if not remaining_files:
                    os.rmdir(mzml_cache_dir)
                    print(f"[CLEANUP] 3. Removed empty cache directory")
                else:
                    summation_files = [f for f in remaining_files if f.endswith("_summation.pkl")]
                    print(
                        f"[CLEANUP] 3. Cache directory contains {len(remaining_files)} files ({len(summation_files)} summation files)"
                    )
            except Exception as e:
                print(f"[CLEANUP] 3. Failed to check cache directory: {str(e)}")

        # 결과 요약
        if deleted_count > 0:
            deleted_size_gb = deleted_size_mb / 1024
            print(f"\n[CLEANUP] ✅ Cleanup completed:")
            print(f"[CLEANUP]   - Deleted: {deleted_count} files ({deleted_size_gb:.2f}GB freed)")
            print(f"[CLEANUP]   - Preserved: {preserved_count} summation.pkl files")
        else:
            print(f"\n[CLEANUP] No files were deleted")

    except Exception as e:
        print(f"[ERROR] Failed to cleanup intermediate files: {str(e)}")
        import traceback

        print(f"[ERROR] Traceback: {traceback.format_exc()}")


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


def create_batch_completion_flag(output_root, project, batch_idx):
    """배치 완료 플래그 파일을 생성합니다."""
    project_output_dir = os.path.join(output_root, project)
    os.makedirs(project_output_dir, exist_ok=True)
    flag_file = os.path.join(project_output_dir, f".batch_{batch_idx}_completed")
    try:
        with open(flag_file, "w") as f:
            f.write(f"Batch {batch_idx} completed at {time.ctime()}\n")
        print(f"[INFO] Created batch completion flag: {flag_file}")
    except Exception as e:
        print(f"[WARN] Failed to create batch completion flag: {str(e)}")


def is_batch_completed(output_root, project, batch_idx):
    """배치가 완료되었는지 확인합니다."""
    project_output_dir = os.path.join(output_root, project)
    flag_file = os.path.join(project_output_dir, f".batch_{batch_idx}_completed")
    return os.path.exists(flag_file)


def get_completed_batches(output_root, project):
    """완료된 배치 번호들을 반환합니다."""
    project_output_dir = os.path.join(output_root, project)
    if not os.path.exists(project_output_dir):
        return []

    completed_batches = []
    for file in os.listdir(project_output_dir):
        if file.startswith(".batch_") and file.endswith("_completed"):
            try:
                batch_idx = int(file.split("_")[1])
                completed_batches.append(batch_idx)
            except ValueError:
                continue

    return sorted(completed_batches)


def are_all_batches_completed(output_root, project, total_batches):
    """모든 배치가 완료되었는지 확인합니다."""
    completed_batches = get_completed_batches(output_root, project)
    expected_batches = list(range(1, total_batches + 1))
    return set(completed_batches) == set(expected_batches)


def create_completion_flag(output_root, project):
    """프로젝트 완료 플래그 파일을 생성합니다."""
    flag_file = os.path.join(output_root, f"{project}.completed")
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


def list_project_files(nas_host, nas_username, nas_password, nas_path, project):
    """
    프로젝트의 모든 파일 목록을 가져옵니다.

    Args:
        nas_host: NAS 호스트
        nas_username: NAS 사용자명
        nas_password: NAS 비밀번호
        nas_path: NAS에서 프로젝트들이 있는 경로
        project: 프로젝트 이름

    Returns:
        list: [(remote_file, local_file, size), ...] 형태의 파일 목록
    """
    try:
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(nas_host, username=nas_username, password=nas_password)
        sftp = ssh.open_sftp()

        remote_project_path = f"{nas_path}/{project}"
        project_files = []

        def collect_files(remote_dir, local_base=""):
            try:
                for item in sftp.listdir_attr(remote_dir):
                    remote_item_path = f"{remote_dir}/{item.filename}"
                    local_item_path = os.path.join(local_base, item.filename) if local_base else item.filename

                    if item.st_mode & 0o040000:  # 디렉토리인 경우
                        collect_files(remote_item_path, local_item_path)
                    else:  # 파일인 경우
                        project_files.append((remote_item_path, local_item_path, item.st_size))
            except Exception as e:
                print(f"[WARN] Failed to list directory {remote_dir}: {str(e)}")

        collect_files(remote_project_path)

        sftp.close()
        ssh.close()

        return project_files

    except Exception as e:
        print(f"[ERROR] Failed to list files for project {project}: {str(e)}")
        return []


def check_existing_pkl_files_in_mzml_dir(file_batch, mzml_dir, project):
    """
    mzML 디렉토리에서 기존 mzML 파일과 pkl 파일 존재 여부를 확인

    Args:
        file_batch: 다운로드할 파일 배치 [(remote_file, local_file, size), ...]
        mzml_dir: mzML 파일이 있는 디렉토리 (또는 예상 디렉토리)
        project: 프로젝트 이름

    Returns:
        tuple: (필요한 파일들, 스킵된 파일 수)
    """
    needed_files = []
    skipped_files = []

    # pkl 파일이 저장될 디렉토리 (DIA 파이프라인 기준: mzml_dir/mzml_cache)
    cache_dir = os.path.join(mzml_dir, "mzml_cache")

    print(f"[FILE_CHECK] Checking existing files in: {mzml_dir}")
    print(f"[FILE_CHECK] Checking existing pkl files in: {cache_dir}")

    for remote_file, local_file, file_size in file_batch:
        # mzML 파일명에서 pkl 파일명 생성
        mzml_filename = os.path.basename(remote_file)
        if mzml_filename.lower().endswith(".mzml"):
            base_name = os.path.splitext(mzml_filename)[0]

            # 기존 mzML 파일 체크
            existing_mzml_path = os.path.join(mzml_dir, mzml_filename)
            pkl_path = os.path.join(cache_dir, f"{base_name}.pkl")

            # pkl 파일이 있으면 완전히 스킵
            if os.path.exists(pkl_path):
                pkl_size_mb = os.path.getsize(pkl_path) / 1024 / 1024
                file_size_gb = file_size / 1024 / 1024 / 1024
                print(
                    f"[FILE_CHECK] ✓ Found existing pkl: {base_name}.pkl ({pkl_size_mb:.1f}MB) - skipping {file_size_gb:.1f}GB download"
                )
                skipped_files.append((remote_file, local_file, file_size))
            # pkl은 없지만 mzML이 있으면 크기 비교
            elif os.path.exists(existing_mzml_path):
                existing_size = os.path.getsize(existing_mzml_path)
                size_diff = abs(existing_size - file_size)
                size_tolerance = file_size * 0.01  # 1% 허용 오차

                if size_diff <= size_tolerance:
                    # 크기가 거의 같으면 스킵
                    existing_size_gb = existing_size / 1024 / 1024 / 1024
                    file_size_gb = file_size / 1024 / 1024 / 1024
                    print(
                        f"[FILE_CHECK] ✓ Found existing mzML: {mzml_filename} ({existing_size_gb:.1f}GB ≈ {file_size_gb:.1f}GB) - skipping download"
                    )
                    skipped_files.append((remote_file, local_file, file_size))
                else:
                    # 크기가 다르면 다시 다운로드
                    existing_size_gb = existing_size / 1024 / 1024 / 1024
                    file_size_gb = file_size / 1024 / 1024 / 1024
                    print(
                        f"[FILE_CHECK] ⚠ Size mismatch for {mzml_filename}: existing {existing_size_gb:.1f}GB vs expected {file_size_gb:.1f}GB - will re-download"
                    )
                    needed_files.append((remote_file, local_file, file_size))
            else:
                # mzML과 pkl 모두 없음, 다운로드 필요
                file_size_gb = file_size / 1024 / 1024 / 1024
                print(f"[FILE_CHECK] ✗ Missing files: {mzml_filename} - need to download {file_size_gb:.1f}GB")
                needed_files.append((remote_file, local_file, file_size))
        else:
            # mzML이 아닌 파일은 그대로 다운로드
            needed_files.append((remote_file, local_file, file_size))

    total_skipped_size = sum(f[2] for f in skipped_files) / 1024 / 1024 / 1024
    total_needed_size = sum(f[2] for f in needed_files) / 1024 / 1024 / 1024

    print(f"[FILE_CHECK] Check summary:")
    print(f"  - {len(skipped_files)} files skipped ({total_skipped_size:.1f}GB)")
    print(f"  - {len(needed_files)} files need download ({total_needed_size:.1f}GB)")

    return needed_files, len(skipped_files)


def check_existing_pkl_files(file_batch, output_dir, project, local_project_path=None):
    """
    배치의 파일들에 대해 이미 pkl 파일이 있는지 확인하여 다운로드가 필요한 파일만 필터링

    Args:
        file_batch: 다운로드할 파일 배치 [(remote_file, local_file, size), ...]
        output_dir: 출력 디렉토리
        project: 프로젝트 이름
        local_project_path: 로컬 프로젝트 경로 (temp_dir/project)

    Returns:
        tuple: (필요한 파일들, 스킵된 파일 수)
    """
    needed_files = []
    skipped_files = []

    # pkl 파일이 저장될 디렉토리 확인 (mzml_cache)
    if local_project_path:
        # 배치 처리: temp_dir/project/mzml_cache
        cache_dir = os.path.join(local_project_path, "mzml_cache")
    else:
        # 일반 처리: output_dir 직접 사용 또는 mzml_cache 하위
        cache_dir = os.path.join(output_dir, "mzml_cache")

    print(f"[PKL_CHECK] Checking for existing pkl files in: {cache_dir}")

    for remote_file, local_file, file_size in file_batch:
        # mzML 파일명에서 pkl 파일명 생성
        mzml_filename = os.path.basename(remote_file)
        if mzml_filename.lower().endswith(".mzml"):
            base_name = os.path.splitext(mzml_filename)[0]
            pkl_path = os.path.join(cache_dir, f"{base_name}.pkl")

            if os.path.exists(pkl_path):
                # pkl 파일이 이미 존재
                pkl_size_mb = os.path.getsize(pkl_path) / 1024 / 1024
                file_size_gb = file_size / 1024 / 1024 / 1024
                print(
                    f"[PKL_CHECK] ✓ Found existing pkl: {base_name}.pkl ({pkl_size_mb:.1f}MB) - skipping {file_size_gb:.1f}GB download"
                )
                skipped_files.append((remote_file, local_file, file_size))
            else:
                # pkl 파일이 없음, 다운로드 필요
                file_size_gb = file_size / 1024 / 1024 / 1024
                print(f"[PKL_CHECK] ✗ Missing pkl: {base_name}.pkl - need to download {file_size_gb:.1f}GB")
                needed_files.append((remote_file, local_file, file_size))
        else:
            # mzML이 아닌 파일은 그대로 다운로드
            needed_files.append((remote_file, local_file, file_size))

    total_skipped_size = sum(f[2] for f in skipped_files) / 1024 / 1024 / 1024
    total_needed_size = sum(f[2] for f in needed_files) / 1024 / 1024 / 1024

    print(f"[PKL_CHECK] Batch summary:")
    print(f"  - {len(skipped_files)} files skipped ({total_skipped_size:.1f}GB)")
    print(f"  - {len(needed_files)} files need download ({total_needed_size:.1f}GB)")

    return needed_files, len(skipped_files)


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

                # 150GB 또는 50개 파일 초과 시 배치 처리
                if total_size_gb > 150 or file_count > 50:
                    print(
                        f"[INFO] Large project detected ({total_size_gb:.2f}GB, {file_count} files), processing in batches..."
                    )
                    print(f"[INFO] Batch limits: 150GB or 50 files per batch")

                    # 프로젝트 분할 (스마트 배치)
                    file_batches = split_project_files(
                        nas_host, nas_username, nas_password, nas_path, project, max_size_gb=150, max_files_per_batch=50
                    )

                    if not file_batches:
                        print(f"[ERROR] Failed to split project {project}")
                        continue

                    # 각 배치별로 다운로드 및 처리
                    local_project_path = os.path.join(temp_dir, project)
                    os.makedirs(local_project_path, exist_ok=True)

                    # 완료된 배치 확인
                    completed_batches = get_completed_batches(output_root, project)
                    print(f"[INFO] Found {len(completed_batches)} completed batches: {completed_batches}")

                    # 모든 배치가 이미 완료되었는지 확인
                    if are_all_batches_completed(output_root, project, len(file_batches)):
                        print(f"[INFO] All {len(file_batches)} batches already completed for {project}")
                        create_completion_flag(output_root, project)
                        continue

                    all_batches_successful = True  # 모든 배치가 성공적으로 처리되었는지 추적

                    for batch_idx, file_batch in enumerate(file_batches, 1):
                        if not file_batch:
                            continue

                        # 이미 완료된 배치인지 확인
                        if is_batch_completed(output_root, project, batch_idx):
                            print(f"[INFO] Batch {batch_idx} already completed, skipping...")
                            continue

                        batch_size_gb = sum(f[2] for f in file_batch) / 1024 / 1024 / 1024
                        print(f"\n[INFO] Processing Batch {batch_idx} of {len(file_batches)} for project {project}...")
                        print(f"[INFO] Batch {batch_idx}: {len(file_batch)} files, {batch_size_gb:.1f}GB")

                        # 배치별 출력 디렉토리 생성 (pkl 확인용)
                        batch_output_dir = os.path.join(output_dir, f"batch_{batch_idx}")
                        os.makedirs(batch_output_dir, exist_ok=True)

                        # pkl 파일 존재 여부 확인하여 다운로드 필요한 파일만 필터링
                        needed_files, skipped_count = check_existing_pkl_files_in_mzml_dir(
                            file_batch, local_project_path, project
                        )

                        if not needed_files:
                            print(
                                f"[INFO] Batch {batch_idx}: All pkl files already exist, skipping download completely"
                            )
                            # pkl 파일이 모두 있으면 바로 main.py 실행
                            print(f"[INFO] Running main.py for Batch {batch_idx} (no download needed)...")

                            # PSM 파일을 배치에 맞게 필터링 (원본 file_batch 사용)
                            filtered_psm_file = filter_psm_for_group(
                                report_file, local_project_path, file_batch, batch_output_dir
                            )

                            if filtered_psm_file is None:
                                print(f"[ERROR] Failed to filter PSM for Batch {batch_idx}, skipping...")
                                all_batches_successful = False
                                continue

                            # main.py 실행 (mzML 디렉토리는 더미로 설정, pkl만 사용됨)
                            try:
                                # Get the absolute path to main.py (assuming it's in the same directory as this script)
                                script_dir = os.path.dirname(os.path.abspath(__file__))
                                main_py_path = os.path.join(script_dir, "main.py")
                                
                                print(f"[DEBUG] Current working directory: {os.getcwd()}")
                                print(f"[DEBUG] Script directory: {script_dir}")
                                print(f"[DEBUG] main.py path: {main_py_path}")
                                print(f"[DEBUG] main.py exists: {os.path.exists(main_py_path)}")
                                
                                result = subprocess.run(
                                    [
                                        "python",
                                        main_py_path,
                                        "--mode",
                                        mode,
                                        "--psm",
                                        filtered_psm_file,
                                        "--mzml",
                                        local_project_path,  # 더미 경로
                                        "--engine",
                                        engine,
                                        "--output_dir",
                                        batch_output_dir,
                                    ],
                                    check=False,
                                )

                                if result.returncode == 0:
                                    print(f"[INFO] Successfully processed Batch {batch_idx} of {project}")
                                    # 배치 완료 플래그 생성
                                    create_batch_completion_flag(output_root, project, batch_idx)

                                    # 배치 처리 완료 후 해당 배치의 mzML 파일들 정리 (실제 다운로드된 파일들만)
                                    print(f"[INFO] Cleaning up mzML files for completed Batch {batch_idx}")
                                    cleanup_batch_intermediate_files(local_project_path, needed_files)
                                else:
                                    print(
                                        f"[ERROR] main.py failed for Batch {batch_idx} of {project} with exit code {result.returncode}"
                                    )
                                    all_batches_successful = False
                                    break
                            except Exception as e:
                                print(
                                    f"[ERROR] Exception while running main.py for Batch {batch_idx} of {project}: {str(e)}"
                                )
                                all_batches_successful = False
                                break

                            continue  # 다음 배치로

                        # 다운로드가 필요한 파일들이 있는 경우
                        needed_size_gb = sum(f[2] for f in needed_files) / 1024 / 1024 / 1024
                        print(
                            f"[INFO] Batch {batch_idx}: Need to download {len(needed_files)} files ({needed_size_gb:.1f}GB)"
                        )

                        # 필요한 파일들만 다운로드
                        batch_download_success = download_file_group(
                            nas_host, nas_username, nas_password, needed_files, local_project_path, batch_idx
                        )

                        if batch_download_success > 0:
                            # PSM 파일을 배치에 맞게 필터링 (원본 file_batch 사용 - pkl이 있는 파일도 포함)
                            print(f"[INFO] Filtering PSM file for Batch {batch_idx}...")
                            filtered_psm_file = filter_psm_for_group(
                                report_file, local_project_path, file_batch, batch_output_dir
                            )

                            if filtered_psm_file is None:
                                print(f"[ERROR] Failed to filter PSM for Batch {batch_idx}, skipping...")
                                all_batches_successful = False  # 배치 필터링 실패 시 플래그 업데이트
                                continue

                            print(f"[INFO] Running main.py for Batch {batch_idx}...")

                            try:
                                # Get the absolute path to main.py
                                script_dir = os.path.dirname(os.path.abspath(__file__))
                                main_py_path = os.path.join(script_dir, "main.py")
                                
                                result = subprocess.run(
                                    [
                                        "python",
                                        main_py_path,
                                        "--mode",
                                        mode,
                                        "--psm",
                                        filtered_psm_file,  # 필터링된 PSM 파일 사용
                                        "--mzml",
                                        local_project_path,
                                        "--engine",
                                        engine,
                                        "--output_dir",
                                        batch_output_dir,
                                    ],
                                    check=False,  # check=False로 변경하여 return code를 직접 확인
                                )

                                if result.returncode == 0:
                                    print(f"[INFO] Successfully processed Batch {batch_idx} of {project}")
                                    # 배치 완료 플래그 생성
                                    create_batch_completion_flag(output_root, project, batch_idx)

                                    # 배치 처리 완료 후 해당 배치의 mzML 파일들 정리 (실제 다운로드된 파일들만)
                                    print(f"[INFO] Cleaning up mzML files for completed Batch {batch_idx}")
                                    cleanup_batch_intermediate_files(local_project_path, needed_files)
                                else:
                                    print(
                                        f"[ERROR] main.py failed for Batch {batch_idx} of {project} with exit code {result.returncode}"
                                    )
                                    print(f"[INFO] Temporary files preserved for debugging at: {local_project_path}")
                                    # 에러 발생 시 다음 배치로 계속 진행하지 않고 중단
                                    print(f"[ERROR] Stopping batch processing for {project} due to error")
                                    all_batches_successful = False  # 배치 처리 실패 시 플래그 업데이트
                                    break

                            except Exception as e:
                                print(
                                    f"[ERROR] Exception while running main.py for Batch {batch_idx} of {project}: {str(e)}"
                                )
                                print(f"[INFO] Temporary files preserved for debugging at: {local_project_path}")
                                # 에러 발생 시 다음 배치로 계속 진행하지 않고 중단
                                print(f"[ERROR] Stopping batch processing for {project} due to error")
                                all_batches_successful = False  # 배치 처리 실패 시 플래그 업데이트
                                break
                        else:
                            print(f"[WARN] No files downloaded for Batch {batch_idx}, skipping processing")
                            all_batches_successful = False  # 배치 다운로드 실패 시 플래그 업데이트

                    # 모든 배치 처리 완료 후 확인
                    # 모든 배치가 완료되었는지 다시 확인 (새로 완료된 배치 포함)
                    if are_all_batches_completed(output_root, project, len(file_batches)):
                        print(f"[INFO] All {len(file_batches)} batches completed for {project}")
                        try:
                            cleanup_temp_project(local_project_path)
                            print(f"[INFO] Cleaned up temporary files for {project}")
                        except Exception as e:
                            print(f"[WARN] Failed to cleanup temporary files for {project}: {str(e)}")
                            print(f"[INFO] Temporary files preserved at: {local_project_path}")

                        # 모든 배치 완료 시 전체 프로젝트 완료 플래그 생성
                        create_completion_flag(output_root, project)
                    else:
                        completed_batches = get_completed_batches(output_root, project)
                        print(f"[INFO] {len(completed_batches)}/{len(file_batches)} batches completed for {project}")
                        print(f"[INFO] Completed batches: {completed_batches}")
                        print(f"[INFO] Temporary files preserved at: {local_project_path}")

                else:
                    # 표준 처리 (150GB 이하)
                    print(f"[INFO] Standard processing for {project} ({total_size_gb:.2f}GB, {file_count} files)")

                    # 먼저 pkl 파일 존재 여부 확인
                    os.makedirs(output_dir, exist_ok=True)

                    # 이전에 다운로드된 mzML 디렉토리가 있는지 확인
                    potential_mzml_dir = os.path.join(temp_dir, project)

                    # 프로젝트의 모든 mzML 파일 목록 가져오기
                    project_files = list_project_files(nas_host, nas_username, nas_password, nas_path, project)
                    if not project_files:
                        print(f"[WARN] No files found for project {project}")
                        continue

                    # pkl 파일 확인 (이전 다운로드 디렉토리 기준)
                    needed_files, skipped_count = check_existing_pkl_files_in_mzml_dir(
                        project_files, potential_mzml_dir, project
                    )

                    if not needed_files:
                        print(f"[INFO] All pkl files already exist for {project}, skipping download completely")
                        print(f"[INFO] Running main.py for {project} (no download needed)...")

                        try:
                            # Get the absolute path to main.py
                            script_dir = os.path.dirname(os.path.abspath(__file__))
                            main_py_path = os.path.join(script_dir, "main.py")
                            
                            result = subprocess.run(
                                [
                                    "python",
                                    main_py_path,
                                    "--mode",
                                    mode,
                                    "--psm",
                                    report_file,
                                    "--mzml",
                                    temp_dir,  # 더미 경로 (pkl만 사용됨)
                                    "--engine",
                                    engine,
                                    "--output_dir",
                                    output_dir,
                                ],
                                check=False,
                            )

                            if result.returncode == 0:
                                print(f"[INFO] Successfully processed {project} (pkl only)")
                                # 배치 완료 플래그 생성
                                create_batch_completion_flag(output_root, project, 1)  # 표준 처리는 1번 배치로 간주
                                create_completion_flag(output_root, project)
                            else:
                                print(f"[ERROR] main.py failed for {project} with exit code {result.returncode}")
                        except Exception as e:
                            print(f"[ERROR] Exception while running main.py for {project}: {str(e)}")

                        continue  # 다음 프로젝트로

                    # 다운로드가 필요한 경우
                    needed_size_gb = sum(f[2] for f in needed_files) / 1024 / 1024 / 1024
                    print(f"[INFO] Need to download {len(needed_files)} files ({needed_size_gb:.1f}GB) for {project}")
                    print(f"[INFO] Skipped {skipped_count} files (pkl already exists)")

                    local_mzml_dir = download_from_nas(
                        nas_host, nas_username, nas_password, nas_path, temp_dir, project
                    )

                    if local_mzml_dir and os.path.isdir(local_mzml_dir):
                        print(f"[INFO] Running {project}")

                        try:
                            # Get the absolute path to main.py
                            script_dir = os.path.dirname(os.path.abspath(__file__))
                            main_py_path = os.path.join(script_dir, "main.py")
                            
                            result = subprocess.run(
                                [
                                    "python",
                                    main_py_path,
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
                                check=False,  # check=False로 변경하여 return code를 직접 확인
                            )

                            if result.returncode == 0:
                                print(f"[INFO] Successfully processed {project}")
                                # 배치 완료 플래그 생성 (표준 처리는 1번 배치로 간주)
                                create_batch_completion_flag(output_root, project, 1)
                                # 성공적으로 완료되면 전체 프로젝트 플래그 생성
                                create_completion_flag(output_root, project)

                                # 성공한 경우에만 임시 파일 정리
                                try:
                                    cleanup_temp_project(local_mzml_dir)
                                    print(f"[INFO] Cleaned up temporary files for {project}")
                                except Exception as cleanup_error:
                                    print(
                                        f"[WARN] Failed to cleanup temporary files for {project}: {str(cleanup_error)}"
                                    )
                                    print(f"[INFO] Temporary files preserved at: {local_mzml_dir}")
                            else:
                                print(f"[ERROR] main.py failed for {project} with exit code {result.returncode}")
                                print(f"[INFO] Temporary files preserved for debugging at: {local_mzml_dir}")

                        except Exception as e:
                            print(f"[ERROR] Exception while running main.py for {project}: {str(e)}")
                            print(f"[INFO] Temporary files preserved for debugging at: {local_mzml_dir}")
                    else:
                        print(f"[WARN] Skip {project} (failed to download from NAS)")

                # # 테스트용으로 첫 번째 프로젝트만 처리
                # break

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
