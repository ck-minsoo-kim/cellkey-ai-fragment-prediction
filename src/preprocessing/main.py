import csv
import glob
import os
import pickle
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import psutil

# Add the current directory to Python path for imports
current_dir = Path(__file__).parent
sys.path.insert(0, str(current_dir))

from parser.psm_diann import DIANNParser
from parser.psm_msfragger import MSFraggerParser
from parser.psm_sagepro import SageProParser

import pandas as pd
from config import create_parser, load_config_from_args
from pipeline.dda_pipeline import run_pipeline as run_dda
from pipeline.dia_pipeline import run_pipeline as run_dia


def export_fragment_patterns_worker(args):
    """
    단일 mzML 파일의 fragment pattern을 CSV로 저장하는 워커 함수
    """
    mzml_name, pkl_file_path, output_dir, mode = args

    try:
        # Worker에서 직접 pkl 파일 로드
        with open(pkl_file_path, "rb") as f:
            precursor_dict = pickle.load(f)

        # 빈 딕셔너리면 스킵
        if not precursor_dict:
            filename = os.path.splitext(os.path.basename(mzml_name))[0]
            return f"[CSV] Skipped empty: {filename}"

        filename = os.path.splitext(os.path.basename(mzml_name))[0]
        csv_path = os.path.join(output_dir, f"topAll_{filename}_fragment_pattern.csv")

        with open(csv_path, mode="w", newline="") as f:
            writer = csv.writer(f)

            if mode == "dia":
                # DIA 전용 컬럼 (scaninfo 포함)
                writer.writerow(
                    [
                        "precursor_id",
                        "ion_index",
                        "ion_mofz",
                        "ion_intensity",
                        "ion_label",
                        "scan_numbers",
                        "scan_total_intensities",
                        "ion_scan_numbers",
                        "ion_scan_intensities",
                    ]
                )

                for precursor_id, info in precursor_dict.items():
                    scan_numbers = info.get("scan_numbers", [])
                    scan_total_intensities = info.get("scan_total_intensities", [])
                    ion_scan_numbers = info.get("ion_scan_numbers", {})
                    ion_scan_intensities = info.get("ion_scan_intensities", {})
                    ion_entries = info.get("ions", [])

                    ion_indices, ion_mofz, ion_intensities, ion_labels = [], [], [], []
                    ion_scan_numbers_strs, ion_scan_intensities_strs = [], []

                    for intensity, mofz, label, ion_index in ion_entries:
                        ion_indices.append(str(ion_index))
                        ion_mofz.append(f"{mofz:.4f}")
                        ion_intensities.append(f"{intensity:.2f}")
                        ion_labels.append(label)

                        # ion별 scan 정보
                        scans = ion_scan_numbers.get(int(ion_index), [])
                        scan_ints = ion_scan_intensities.get(int(ion_index), [])
                        ion_scan_numbers_strs.append(";".join(map(str, scans)))
                        ion_scan_intensities_strs.append(";".join(map(str, scan_ints)))

                    writer.writerow(
                        [
                            precursor_id,
                            ",".join(ion_indices),
                            ",".join(ion_mofz),
                            ",".join(ion_intensities),
                            ",".join(ion_labels),
                            ",".join(map(str, scan_numbers)),
                            ",".join(map(str, scan_total_intensities)),
                            ",".join(ion_scan_numbers_strs),
                            ",".join(ion_scan_intensities_strs),
                        ]
                    )
            else:
                # DDA 공통 컬럼만
                writer.writerow(["precursor_id", "ion_index", "ion_mofz", "ion_intensity", "ion_label"])

                for precursor_id, ion_entries in precursor_dict.items():
                    ion_indices, ion_mofz, ion_intensities, ion_labels = [], [], [], []
                    for intensity, mofz, label, ion_index in ion_entries:
                        ion_indices.append(str(ion_index))
                        ion_mofz.append(f"{mofz:.4f}")
                        ion_intensities.append(f"{intensity:.2f}")
                        ion_labels.append(label)

                    writer.writerow(
                        [
                            precursor_id,
                            ",".join(ion_indices),
                            ",".join(ion_mofz),
                            ",".join(ion_intensities),
                            ",".join(ion_labels),
                        ]
                    )

        result_msg = f"[CSV] Saved: {csv_path} ({len(precursor_dict)} precursors)"

        # 메모리 릴리즈
        del precursor_dict
        import gc

        gc.collect()

        return result_msg

    except Exception as e:
        # 에러 시에도 메모리 릴리즈 시도
        try:
            if "precursor_dict" in locals():
                del precursor_dict
                import gc

                gc.collect()
        except:
            pass

        return f"[CSV] Error processing {os.path.basename(pkl_file_path)} -> {mzml_name}: {str(e)}"


def export_fragment_patterns_parallel(
    cache_dir: str, output_dir: str, mode: str = "dia", n_workers: int = 4, target_base_names: set = None
):
    """
    summation pkl 파일들을 읽어서 병렬로 CSV 출력
    target_base_names가 지정되면 해당 파일들만 처리
    """
    os.makedirs(output_dir, exist_ok=True)

    # summation pkl 파일들 찾기
    if target_base_names:
        # 특정 base_names만 처리
        summation_pkl_files = []
        for base_name in target_base_names:
            pkl_file = os.path.join(cache_dir, f"{base_name}_summation.pkl")
            if os.path.exists(pkl_file):
                summation_pkl_files.append(pkl_file)
        print(f"[CSV] Processing {len(summation_pkl_files)}/{len(target_base_names)} target summation files")
    else:
        # 기존 동작: 모든 summation pkl 파일 찾기
        summation_pkl_files = glob.glob(os.path.join(cache_dir, "*_summation.pkl"))

    if not summation_pkl_files:
        print("[CSV] No summation pkl files found")
        return

    print(f"[CSV] Found {len(summation_pkl_files)} summation pkl files")

    # 각 pkl 파일에 대한 작업 목록 생성 (파일 경로만 전달)
    tasks = []
    for pkl_file in summation_pkl_files:
        # mzML 이름 추출 (pkl 파일명에서)
        base_name = os.path.basename(pkl_file).replace("_summation.pkl", "")
        mzml_name = f"{base_name}.mzML"  # 가상의 mzML 경로

        # 파일 경로만 전달 (worker에서 로드하고 빈 파일 체크)
        tasks.append((mzml_name, pkl_file, output_dir, mode))
        print(f"[CSV] Queued: {base_name} (will check if empty in worker)")

    if not tasks:
        print("[CSV] No summation files to process")
        return

    # 메모리 요구사항 계산
    print(f"[CSV] Calculating memory requirements for {len(tasks)} tasks...")
    file_memory_reqs, total_estimated_memory = calculate_csv_memory_requirements(tasks)

    # 최대 메모리 한계 설정
    from config import config

    max_mem_gb = config.get_max_memory_limit()

    print(f"[CSV] Total estimated memory needed: {total_estimated_memory:.1f}GB")
    print(f"[CSV] Max memory limit: {max_mem_gb:.1f}GB")

    # 메모리 관리형 병렬 처리
    print(f"[CSV] Starting memory-managed CSV export...")
    results = []
    csv_export_executor_map(export_fragment_patterns_worker, tasks, file_memory_reqs, max_mem_gb, results)

    print(f"[CSV] Parallel CSV export completed: {len(results)} files processed")


def get_actual_available_memory_gb():
    """
    Linux의 buffer/cache를 고려한 실제 사용 가능한 메모리를 계산합니다.
    """
    try:
        with open("/proc/meminfo", "r") as f:
            meminfo = {}
            for line in f:
                parts = line.split()
                if len(parts) >= 2:
                    key = parts[0].rstrip(":")
                    value = int(parts[1]) * 1024  # kB to bytes
                    meminfo[key] = value

        # MemAvailable이 있으면 사용 (Linux 3.14+)
        if "MemAvailable" in meminfo:
            available_bytes = meminfo["MemAvailable"]
        else:
            # 없으면 MemFree + Buffers + Cached로 계산
            available_bytes = meminfo.get("MemFree", 0) + meminfo.get("Buffers", 0) + meminfo.get("Cached", 0)

        return available_bytes / 1024**3  # bytes to GB
    except:
        # fallback to psutil
        return psutil.virtual_memory().available / 1024**3


def calculate_csv_memory_requirements(tasks):
    """
    CSV export 작업의 메모리 요구사항을 계산
    각 pkl 파일 크기 * 2로 추정
    """
    file_memory_reqs = {}
    total_estimated_memory = 0.0
    multiplier = 2.0  # pkl 파일 크기의 2배
    min_memory_gb = 0.5  # 최소 메모리

    for mzml_name, pkl_file_path, output_dir, mode in tasks:
        try:
            file_size_mb = os.path.getsize(pkl_file_path) / (1024 * 1024)
            estimated_memory_gb = max(min_memory_gb, (file_size_mb / 1024) * multiplier)
            file_memory_reqs[mzml_name] = estimated_memory_gb
            total_estimated_memory += estimated_memory_gb
            print(
                f"[CSV_MEMORY] {os.path.basename(mzml_name)}: {file_size_mb:.1f}MB pkl → {estimated_memory_gb:.1f}GB estimated"
            )
        except Exception as e:
            print(f"[CSV_MEMORY] Failed to get size for {pkl_file_path}: {str(e)}")
            file_memory_reqs[mzml_name] = min_memory_gb
            total_estimated_memory += min_memory_gb

    return file_memory_reqs, total_estimated_memory


def csv_export_executor_map(worker_fn, tasks, file_memory_reqs, max_mem_gb, results):
    """
    CSV export 전용 메모리 관리형 실행자
    """
    import concurrent.futures
    import time

    max_workers = min(8, len(tasks)) if tasks else 1

    print(f"[CSV_EXECUTOR] Starting CSV export executor with {len(tasks)} tasks")
    print(f"[CSV_EXECUTOR] Max workers: {max_workers}, Max memory: {max_mem_gb:.1f}GB")

    with concurrent.futures.ProcessPoolExecutor(max_workers=max_workers) as executor:
        futures = []
        pending_tasks = list(enumerate(tasks))

        while pending_tasks or futures:
            # 메모리 상태 확인
            avail_gb = get_actual_available_memory_gb()
            futures = [(f, task_info) for f, task_info in futures if not f.done()]

            # 새로운 작업 시작 가능한지 확인
            if pending_tasks and len(futures) < max_workers:
                task_idx, task_args = pending_tasks[0]
                mzml_name = task_args[0]  # (mzml_name, pkl_file_path, output_dir, mode)

                required_memory = file_memory_reqs.get(mzml_name, 0.5)
                required_with_buffer = required_memory * 1.2  # 20% 버퍼
                min_available = max_mem_gb * 0.2  # 20% 여유분

                can_add_worker = avail_gb > required_with_buffer and avail_gb > min_available

                if can_add_worker:
                    future = executor.submit(worker_fn, task_args)
                    futures.append((future, (task_idx, mzml_name, required_memory)))
                    pending_tasks.pop(0)

                    print(f"[CSV_EXECUTOR] Started task {task_idx+1}/{len(tasks)}: {os.path.basename(mzml_name)}")
                else:
                    if len(pending_tasks) > 0:
                        print(
                            f"[CSV_EXECUTOR] Memory limited: need {required_memory:.1f}GB, available {avail_gb:.1f}GB"
                        )

            # 완료된 작업 수집
            completed = [(f, task_info) for f, task_info in futures if f.done()]
            for future, (task_idx, mzml_name, used_memory) in completed:
                try:
                    result = future.result()
                    results.append(result)
                    print(f"[CSV_EXECUTOR] ✅ Completed: {os.path.basename(mzml_name)}")
                    print(f"[CSV_EXECUTOR] Result: {result}")

                except Exception as e:
                    error_result = f"[CSV] ❌ Task {task_idx+1} failed: {str(e)}"
                    results.append(error_result)
                    print(f"[CSV_EXECUTOR] ❌ Task {task_idx+1} failed: {str(e)}")

            if not completed and (pending_tasks or futures):
                time.sleep(0.5)

    print(f"[CSV_EXECUTOR] ✅ All {len(tasks)} CSV export tasks completed")
    print(f"[CSV_EXECUTOR] Results: {len(results)} processed")
    return results


def export_fragment_patterns_common(res: dict, output_dir: str = "."):
    """
    Save fragment pattern summaries per mzML file into a CSV.
    DDA/DIA 공통 컬럼만 저장. (하위 호환성용 - 직접 결과 딕셔너리가 전달될 때)
    """
    os.makedirs(output_dir, exist_ok=True)
    for mzml_name, precursor_dict in res.items():
        filename = os.path.splitext(os.path.basename(mzml_name))[0]
        csv_path = os.path.join(output_dir, f"topAll_{filename}_fragment_pattern.csv")
        with open(csv_path, mode="w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["precursor_id", "ion_index", "ion_mofz", "ion_intensity", "ion_label"])
            for precursor_id, ion_entries in precursor_dict.items():
                ion_indices, ion_mofz, ion_intensities, ion_labels = [], [], [], []
                for intensity, mofz, label, ion_index in (
                    ion_entries if isinstance(ion_entries, list) else ion_entries.get("ions", [])
                ):
                    ion_indices.append(str(ion_index))
                    ion_mofz.append(f"{mofz:.4f}")
                    ion_intensities.append(f"{intensity:.2f}")
                    ion_labels.append(label)
                writer.writerow(
                    [
                        precursor_id,
                        ",".join(ion_indices),
                        ",".join(ion_mofz),
                        ",".join(ion_intensities),
                        ",".join(ion_labels),
                    ]
                )
        print(f"[MAIN] Saved: {csv_path}")


def add_scaninfo_to_csv(res: dict, output_dir: str = "."):
    """
    DIA용: 공통 CSV에 scaninfo 컬럼을 pandas로 추가.
    """
    for mzml_name, precursor_dict in res.items():
        filename = os.path.splitext(os.path.basename(mzml_name))[0]
        csv_path = os.path.join(output_dir, f"topAll_{filename}_fragment_pattern.csv")
        df = pd.read_csv(csv_path)
        df["scan_numbers"] = ""
        df["scan_total_intensities"] = ""
        df["ion_scan_numbers"] = ""
        df["ion_scan_intensities"] = ""
        for idx, (precursor_id, info) in enumerate(precursor_dict.items()):
            scan_numbers = info.get("scan_numbers", [])
            scan_total_intensities = info.get("scan_total_intensities", [])
            ion_scan_numbers = info.get("ion_scan_numbers", {})
            ion_scan_intensities = info.get("ion_scan_intensities", {})
            precursor_intensity = info.get("precursor_intensities", {})
            ion_entries = info.get("ions", [])
            ion_indices = [str(ion_index) for _, _, _, ion_index in ion_entries]
            ion_scan_numbers_strs = []
            ion_scan_intensities_strs = []
            for ion_index in ion_indices:
                scans = ion_scan_numbers.get(int(ion_index), [])
                scan_ints = ion_scan_intensities.get(int(ion_index), [])
                ion_scan_numbers_strs.append(",".join(map(str, scans)))
                ion_scan_intensities_strs.append(",".join(f"{x:.2f}" for x in scan_ints))
            df.loc[idx, "scan_numbers"] = "|".join(map(str, scan_numbers))
            df.loc[idx, "scan_total_intensities"] = "|".join(str(x) for x in scan_total_intensities)
            df.loc[idx, "ion_scan_numbers"] = ";".join(ion_scan_numbers_strs)
            df.loc[idx, "ion_scan_intensities"] = ";".join(ion_scan_intensities_strs)
            df.loc[idx, "precursor_intensity"] = ";".join(
                f"{precursor_intensity}" for precursor_intensity in precursor_intensity
            )
        df.to_csv(f"{csv_path}.scaninfo.csv", index=False)
        print(f"[MAIN] Updated with scaninfo: {csv_path}")


def get_parser_cls(search_engine: str):
    match search_engine.lower():
        case "diann":
            return DIANNParser
        case "msfragger":
            return MSFraggerParser
        case "sagepro":
            return SageProParser
        case _:  # TODO: msgf+, sagepro, ...
            raise ValueError(f"Unsupported search engine: {search_engine}")


def main():
    try:
        parser = create_parser()
        args = parser.parse_args()

        # Config 객체 생성 및 시스템 정보 출력
        config = load_config_from_args(args)
        config.print_system_info()

        psm_parser_cls = get_parser_cls(config.engine)

        outdir = config.output_dir
        if not os.path.exists(outdir):
            os.makedirs(outdir)

        if config.mode == "dda":
            result = run_dda(psm_parser_cls, config.psm_path, config.mzml_dir, config.n_cpu)
            print("[MAIN] DDA Processing complete. export to csv:")
            export_fragment_patterns_common(result, output_dir=config.output_dir)
        else:
            # DIA 모드
            cache_dir = f"{config.mzml_dir}/mzml_cache"
            cache_info = run_dia(
                psm_parser_cls, config.psm_path, config.mzml_dir, config.rt_tol, config.n_cpu, config.brute_force
            )
            print("[MAIN] DIA Processing complete. export to csv:")

            # PSM 파일에서 원본 mzML 개수 확인
            print("[MAIN] Validating summation files against original mzML count...")
            try:
                psm_data = psm_parser_cls(config.psm_path).parse()
                expected_mzml_count = len(psm_data.keys())
                expected_mzml_names = set(psm_data.keys())
                print(f"[MAIN] Expected mzML files from PSM: {expected_mzml_count}")
                for mzml_name in sorted(expected_mzml_names):
                    print(f"[MAIN]   - {mzml_name}")
            except Exception as e:
                print(f"[MAIN] ERROR: Failed to parse PSM file for validation: {str(e)}")
                raise RuntimeError(f"Cannot validate summation files: PSM parsing failed: {str(e)}")

            # summation pkl 파일들이 있으면 병렬 CSV 출력 사용
            import glob

            summation_pkl_files = glob.glob(os.path.join(cache_dir, "*_summation.pkl"))

            if summation_pkl_files:
                # 확장자를 제거한 base name으로 비교 (확장자 불일치 문제 해결)
                expected_base_names = set()
                for mzml_name in expected_mzml_names:
                    # 확장자 제거 (.mzML, .mzml 모두 처리)
                    base_name = os.path.splitext(os.path.basename(mzml_name))[0]
                    expected_base_names.add(base_name)

                found_base_names = set()
                for pkl_file in summation_pkl_files:
                    base_name = os.path.basename(pkl_file).replace("_summation.pkl", "")
                    found_base_names.add(base_name)

                print(f"[MAIN] Found {len(summation_pkl_files)} summation pkl files:")
                for pkl_file in sorted(summation_pkl_files):
                    base_name = os.path.basename(pkl_file).replace("_summation.pkl", "")
                    print(f"[MAIN]   - {base_name}_summation.pkl")

                # 필요한 파일들이 모두 있는지 검증 (base name으로 비교)
                missing_files = expected_base_names - found_base_names

                if missing_files:
                    error_msg = f"Missing summation files: {len(missing_files)} required files not found"
                    print(f"[MAIN] ❌ CRITICAL ERROR: {error_msg}")

                    print(f"[MAIN] Missing summation files for:")
                    for missing in sorted(missing_files):
                        print(f"[MAIN]   - {missing}")

                    print(f"[MAIN] Expected vs Found:")
                    for expected_base in sorted(expected_base_names):
                        status = "✓" if expected_base in found_base_names else "✗"
                        print(f"[MAIN]   {status} {expected_base}")

                    raise RuntimeError(
                        f"Cannot proceed with CSV export: {len(missing_files)} required summation files are missing. "
                        f"These files should have been created by DIA processing."
                    )

                else:
                    print(
                        f"[MAIN] ✅ Validation passed: All {expected_mzml_count} required summation files are present"
                    )
                    print(
                        f"[MAIN] Found {len(summation_pkl_files)} total summation files (includes any previous batch files)"
                    )
                    # 현재 batch에 해당하는 파일들만 CSV로 변환
                    export_fragment_patterns_parallel(
                        cache_dir,
                        config.output_dir,
                        mode="dia",
                        n_workers=config.n_cpu,
                        target_base_names=expected_base_names,
                    )

            else:
                print("[MAIN] ❌ CRITICAL ERROR: No summation pkl files found")
                print(f"[MAIN] Expected {expected_mzml_count} summation files based on PSM data")
                print(f"[MAIN] Cache directory: {cache_dir}")

                # 캐시 디렉토리 상태 확인
                if os.path.exists(cache_dir):
                    cache_files = os.listdir(cache_dir)
                    print(f"[MAIN] Cache directory contains {len(cache_files)} files:")
                    for i, cache_file in enumerate(sorted(cache_files)):
                        if i < 10:  # 처음 10개만 표시
                            print(f"[MAIN]   - {cache_file}")
                        elif i == 10:
                            print(f"[MAIN]   ... and {len(cache_files) - 10} more files")
                            break
                else:
                    print(f"[MAIN] Cache directory does not exist: {cache_dir}")

                raise RuntimeError(
                    f"No summation pkl files found. Expected {expected_mzml_count} files for CSV export. Pipeline may have failed during processing."
                )

        print("[MAIN] All processing completed successfully.")

    except KeyboardInterrupt:
        print("\n[MAIN] Processing interrupted by user")
        sys.exit(130)  # 표준 SIGINT 종료 코드

    except ValueError as e:
        print(f"[MAIN] Configuration error: {str(e)}")
        sys.exit(1)

    except FileNotFoundError as e:
        print(f"[MAIN] File not found: {str(e)}")
        sys.exit(1)

    except MemoryError as e:
        print(f"[MAIN] Memory error: {str(e)}")
        print("[MAIN] Try reducing the number of concurrent jobs or file sizes")
        sys.exit(1)

    except Exception as e:
        import traceback

        print(f"[MAIN] Critical error occurred: {str(e)}")
        print(f"[MAIN] Traceback: {traceback.format_exc()}")
        print("[MAIN] Processing failed - temporary files may be preserved for debugging")
        sys.exit(1)  # 명시적으로 오류 상태로 종료


if __name__ == "__main__":
    main()
