import glob
import os
import pickle
import re
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import psutil
import pymzml
import tqdm

# Add the parent directory to Python path for imports
parent_dir = Path(__file__).parent.parent
if str(parent_dir) not in sys.path:
    sys.path.insert(0, str(parent_dir))

from config import config


def _worker(args):
    """
    각 mzML 파일을 파싱하여 fragment pattern을 추출하고, 개별 pkl로 저장.
    이미 pkl이 있으면 brute_force=False일 때는 건너뜀.
    프로세스 hanging 방지를 위한 안전한 예외 처리 포함.
    """
    import gc
    import traceback

    try:
        mzml_file, interest_rt, mode, rt_tol, cache_dir, brute_force = args
        base = os.path.splitext(os.path.basename(mzml_file))[0]
        cache_path = os.path.join(cache_dir, f"{base}.pkl")
        if os.path.exists(cache_path) and not brute_force:
            print(f"[SKIP] {cache_path} already exists.")
            return mzml_file, cache_path

        # 파일이 존재하는지 확인
        if not os.path.exists(mzml_file):
            print(f"[ERROR] mzML file not found: {mzml_file}")
            return mzml_file, None

        print(f"[RUN] Processing {mzml_file}")
        result = find_peaks(mzml_file, interest_rt, mode, rt_tol)

        # 결과에 PSM 개수 정보 추가
        if result:
            psm_count = len(result)
            print(f"[INFO] Found {psm_count} PSMs in {os.path.basename(mzml_file)}")
        else:
            print(f"[WARN] No PSMs found in {os.path.basename(mzml_file)}")

        # pkl 파일로 저장
        with open(cache_path, "wb") as f:
            pickle.dump(result, f, protocol=pickle.HIGHEST_PROTOCOL)
        print(f"[DONE] Saved {cache_path}")

        print(f"[MEMORY] Worker completed for {os.path.basename(mzml_file)} - process will terminate automatically")

        return mzml_file, cache_path

    except Exception as e:
        # 워커 프로세스에서 예외 발생 시 안전한 처리
        error_msg = f"[WORKER_ERROR] Failed to process {args[0] if args else 'unknown'}: {str(e)}"
        print(error_msg)
        print(f"[WORKER_ERROR] Traceback: {traceback.format_exc()}")

        # 프로세스 종료 시 자동으로 메모리 해제됨

        # 실패한 경우에도 파일명과 None 반환하여 프로세스가 hanging되지 않도록 함
        return args[0] if args else "unknown", None


def get_actual_available_memory_gb():
    """
    Linux의 buffer/cache를 고려한 실제 사용 가능한 메모리를 계산합니다.
    MemAvailable이 없으면 MemFree + Buffers + Cached로 계산합니다.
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


def calculate_file_based_memory_requirements(tasks):
    """
    각 mzML 파일의 크기를 기반으로 메모리 요구사항을 계산합니다.
    경험적 데이터: 10GB mzML → mzML 핸들러 ~10GB (1.0배)
    """
    file_memory_reqs = []
    total_estimated_memory = 0

    for task in tasks:
        mzml_file = task[0]
        if os.path.exists(mzml_file):
            file_size_gb = os.path.getsize(mzml_file) / 1024**3
            # 경험적 데이터: mzML 파일과 거의 동일한 메모리 사용
            estimated_memory_gb = max(file_size_gb * 1.2, 0.5)
            file_memory_reqs.append((mzml_file, file_size_gb, estimated_memory_gb))
            total_estimated_memory += estimated_memory_gb
            print(
                f"[MZML] {os.path.basename(mzml_file)}: {file_size_gb:.1f}GB file → {estimated_memory_gb:.1f}GB memory needed"
            )
        else:
            # 파일이 없으면 기본값
            estimated_memory_gb = 1.0
            file_memory_reqs.append((mzml_file, 0, estimated_memory_gb))
            total_estimated_memory += estimated_memory_gb
            print(f"[MZML] {os.path.basename(mzml_file)}: File not found, using default {estimated_memory_gb:.1f}GB")

    return file_memory_reqs, total_estimated_memory


def dynamic_pool_worker(tasks, est_mem_per_job_gb=None, max_mem_gb=None):
    """
    tasks: [(mzml_path, ...), ...]
    est_mem_per_job_gb: mzML 1개 처리에 필요한 예상 메모리(GB), None이면 자동 계산
    max_mem_gb: 시스템 전체 사용 가능한 메모리(GB), None이면 전체 메모리의 80% 사용
    """
    # Config에서 메모리 설정 사용
    if max_mem_gb is None:
        max_mem_gb = config.get_max_memory_limit()

    print(f"[MZML] Starting parallel processing with {len(tasks)} mzML files")

    # 파일 크기 기반 메모리 요구사항 계산
    file_memory_reqs, total_estimated_memory = calculate_file_based_memory_requirements(tasks)

    print(f"[MZML] Total estimated memory needed: {total_estimated_memory:.1f}GB")
    print(f"[MZML] Max memory limit: {max_mem_gb:.1f}GB")

    # 동적 메모리 관리: 메모리 30% 이상일 때만 새 작업 추가
    print(f"[MZML] Using dynamic memory-based processing with 30% minimum memory threshold")

    results = []
    running = []
    pending_tasks = list(enumerate(tasks))  # (index, task) 형태로 저장

    # Pool 생성 - context manager 사용으로 더 안전한 관리
    max_workers = min(len(tasks), 10)  # 최대 10개까지만
    print(f"[MZML] Using Pool with max_workers={max_workers}")
    print(f"[MZML] Each worker will process 1 task and then terminate (maxtasksperchild=1)")

    with Pool(processes=max_workers, maxtasksperchild=1) as pool:
        while pending_tasks or running:
            # 메모리 체크 후 2초 대기 (로그 출력 제어)
            time.sleep(2)

            # 메모리 상태 확인
            system_avail_gb = get_actual_available_memory_gb()
            running = [(r, idx, mem) for r, idx, mem in running if not r.ready()]

            # 실행 중인 작업들의 메모리 요구량 합산
            running_memory_gb = sum(mem for r, idx, mem in running)

            # 실제 여유 메모리 = 시스템 여유 메모리 - 실행 중인 작업들의 예상 메모리
            actual_avail_gb = system_avail_gb - running_memory_gb

            # 메모리 사용률 계산 (실제 여유 메모리 기준)
            memory_available_percent = (actual_avail_gb / max_mem_gb) * 100

            if pending_tasks:
                print(f"[MZML] Memory status: {memory_available_percent:.1f}% available ({actual_avail_gb:.1f}GB)")
                print(
                    f"[MZML]   System available: {system_avail_gb:.1f}GB, Running tasks using: {running_memory_gb:.1f}GB"
                )

            # 새로운 작업 시작 가능한지 확인
            if pending_tasks and memory_available_percent >= 30:
                next_idx, next_task = pending_tasks[0]
                _, _, required_memory = file_memory_reqs[next_idx]

                # 새 작업을 추가한 후의 여유 메모리 계산
                projected_avail_gb = actual_avail_gb - required_memory
                projected_available_percent = (projected_avail_gb / max_mem_gb) * 100

                # 새 작업 추가 후에도 최소 15% 이상의 메모리 여유가 있는지 확인
                if projected_available_percent >= 15:
                    # 작업 시작
                    r = pool.apply_async(_worker, (next_task,))
                    running.append((r, next_idx, required_memory))
                    pending_tasks.pop(0)

                    mzml_name = os.path.basename(next_task[0])
                    print(
                        f"[MZML] ✅ Started job {next_idx+1}/{len(tasks)}: {mzml_name} (need: {required_memory:.1f}GB)"
                    )
                    print(
                        f"[MZML]   Projected available after start: {projected_avail_gb:.1f}GB ({projected_available_percent:.1f}%)"
                    )
                else:
                    print(
                        f"[MZML] ⚠️  Next task needs {required_memory:.1f}GB, but would leave only {projected_available_percent:.1f}% memory (< 15%)"
                    )
                    print(f"[MZML] ⚠️  Waiting for running tasks to complete before starting new task")

            elif pending_tasks:
                # 메모리 부족으로 대기 중
                print(
                    f"[MZML] ⚠️  Memory insufficient ({memory_available_percent:.1f}% < 30%), waiting for tasks to complete..."
                )

            # 완료된 작업 결과 수집
            done_workers = [(r, idx, mem) for r, idx, mem in running if r.ready()]

            for r, task_idx, used_memory in done_workers:
                try:
                    result = r.get()
                    if result is not None and len(result) >= 2:
                        mzml_file, cache_path = result[0], result[1]
                        if cache_path is not None:
                            results.append(result)
                            mzml_name = os.path.basename(mzml_file)
                            print(f"[MZML] ✅ Completed: {mzml_name} (freed: {used_memory:.1f}GB)")
                        else:
                            print(f"[MZML] ❌ Failed: cache_path is None for {result[0]}")
                    else:
                        print(f"[MZML] ❌ Failed: invalid result format {result}")
                    running = [(r2, idx2, mem2) for r2, idx2, mem2 in running if r2 != r]
                except Exception as e:
                    print(f"[MZML] ❌ Job failed: {str(e)}")
                    running = [(r2, idx2, mem2) for r2, idx2, mem2 in running if r2 != r]

    # with 블록 종료 시 Pool이 자동으로 정리됨
    print(f"[MZML] All {len(tasks)} mzML files processed - Pool closed automatically")

    return results


def mzml_handler(
    mzml_dir: str,
    psms: dict,
    interests: dict,
    n_jobs: int = None,
    rt_tol: float = None,
    mode: str = "dia",
    cache_dir: str = None,
    brute_force: bool = None,
):
    # Config에서 기본값 사용
    if n_jobs is None:
        n_jobs = config.n_cpu
    if rt_tol is None:
        rt_tol = config.rt_tol
    if brute_force is None:
        brute_force = config.brute_force
    """
    각 mzML 파일별로 병렬로 fragment pattern을 추출하여 개별 pkl로 저장.
    이미 pkl이 있으면 brute_force=False일 때는 건너뜀.
    """
    tasks = []
    os.makedirs(cache_dir, exist_ok=True)

    print(f"[MZML_HANDLER] Looking for mzML files in directory: {mzml_dir}")
    print(f"[MZML_HANDLER] PSM data contains {len(psms)} files: {list(psms.keys())}")

    for mzml_filename in psms.keys():
        psm_count = len(psms[mzml_filename]) if mzml_filename in psms else 0
        print(f"[INFO] Looking for mzML: {mzml_filename} (PSMs: {psm_count})")
        mzml_files = glob.glob(f"{mzml_dir}/*.mzML")
        print(f"[INFO] Found {len(mzml_files)} mzML files in directory")

        # 정확한 매칭을 우선하고, 부분 매칭은 더 엄격하게 처리
        matched = False
        exact_match = None
        partial_matches = []

        for mzml_path in mzml_files:
            mzml_basename = os.path.basename(mzml_path)
            mzml_name_no_ext = os.path.splitext(mzml_basename)[0]

            print(f"[INFO] Checking mzML file: {mzml_path}")
            print(f"[DEBUG] Comparing: '{mzml_filename}' vs '{mzml_basename}' vs '{mzml_name_no_ext}'")

            # 1. 정확한 매칭 우선 확인
            if mzml_filename == mzml_basename or mzml_filename == mzml_name_no_ext:
                print(f"[INFO] Exact match found: {mzml_path} <-> {mzml_filename} (PSMs: {psm_count})")
                exact_match = mzml_path
                break

            # 2. 부분 매칭 수집 (더 엄격한 조건)
            elif (mzml_filename in mzml_basename and len(mzml_filename) >= 3) or (
                mzml_name_no_ext in mzml_filename and len(mzml_name_no_ext) >= 3
            ):
                partial_matches.append(mzml_path)
                print(f"[DEBUG] Partial match candidate: {mzml_path} <-> {mzml_filename}")

        # 매칭 결과 처리
        if exact_match:
            print(f"[INFO] Using exact match: {exact_match} <-> {mzml_filename} (PSMs: {psm_count})")
            tasks.append((exact_match, interests[mzml_filename], mode, rt_tol, cache_dir, brute_force))
            matched = True
        elif len(partial_matches) == 1:
            # 부분 매칭이 유일한 경우에만 사용
            print(f"[INFO] Using unique partial match: {partial_matches[0]} <-> {mzml_filename} (PSMs: {psm_count})")
            tasks.append((partial_matches[0], interests[mzml_filename], mode, rt_tol, cache_dir, brute_force))
            matched = True
        elif len(partial_matches) > 1:
            print(
                f"[WARNING] Multiple partial matches found for '{mzml_filename}': {[os.path.basename(p) for p in partial_matches]}"
            )
            print(f"[WARNING] Skipping ambiguous match to avoid errors")

        if not matched:
            print(f"[WARNING] No matching mzML file found for PSM file: {mzml_filename}")
            print(f"[DEBUG] Available mzML files: {[os.path.basename(f) for f in mzml_files]}")

    print(f"[MZML_HANDLER] Created {len(tasks)} tasks for processing")

    if not tasks:
        print(f"[WARNING] No tasks created! No matching mzML files found.")
        return {}

    try:
        print("[MZML_HANDLER] Using Pool with maxtasksperchild=1 (workers terminate after 1 task)")
        dynamic_pool_worker(tasks)
        print(f"[MZML_HANDLER] dynamic_pool_worker completed processing {len(tasks)} tasks")
        print(f"[MZML_HANDLER] Note: pkl files should be verified by checking actual file existence, not return values")

        # 성공적으로 완료되면 None 반환 (호출자가 glob으로 실제 파일 확인해야 함)
        return None

    except Exception as e:
        print(f"[MZML_HANDLER] ❌ CRITICAL ERROR during mzML processing: {str(e)}")
        raise RuntimeError(f"mzML processing failed: {str(e)}. All processing must stop.")


def find_peaks(mzml_file, interest, mode, rt_tol):
    """
    mzML 파일에서 MS2 스펙트럼을 순회하며 DIA/DDA 모드에 따라 fragment pattern을 추출.
    """
    res = dict()
    print(f"[PROCESS] {mzml_file}")

    # 파일 존재 및 크기 확인
    if not os.path.exists(mzml_file):
        print(f"[ERROR] File does not exist: {mzml_file}")
        return res

    file_size = os.path.getsize(mzml_file)
    if file_size == 0:
        print(f"[ERROR] File is empty: {mzml_file}")
        return res

    print(f"[INFO] File size: {file_size / (1024*1024):.2f} MB")

    index_re = re.compile(b'.*idRef="[^"]*scan=(?P<ID>\\d+)"[^>]*>(?P<offset>\\d+)</offset>')

    reader = None
    try:
        reader = pymzml.run.Reader(mzml_file, index_re=index_re)
        instrument_name = reader.info.get("instrument_name", "")

        # Reader 생성 후 기본 정보 확인
        if not hasattr(reader, "info") or not reader.info:
            print(f"[ERROR] Invalid mzML file structure: {mzml_file}")
            return res

    except Exception as e:
        import traceback

        print(f"[ERROR] Could not read {mzml_file}: {str(e)}")
        print(f"[ERROR] Traceback: {traceback.format_exc()}")
        return res

    try:
        for spectrum in tqdm.tqdm(reader, desc=os.path.basename(mzml_file)):
            try:
                if spectrum.ms_level != 2:
                    continue

                scan_num = spectrum.ID  # index와 다름
                if mode == "dia":
                    # DIA: RT 기반으로 후보 PSM 필터링
                    scan_rt = spectrum.scan_time_in_minutes()
                    candidate_intervals = interest[scan_rt]
                    if not candidate_intervals:
                        continue

                    # isolation window 계산
                    target_mz = spectrum.get("isolation window target m/z")
                    lo_off = spectrum.get("isolation window lower offset")
                    up_off = spectrum.get("isolation window upper offset")
                    try:
                        window_lower = target_mz - lo_off
                        window_upper = target_mz + up_off
                    except TypeError:
                        print(f"[WARN] {mzml_file} spectrum {spectrum.index} missing isolation window info")
                        continue

                    # RT tol + m/z window 모두 만족하는 후보만 필터링
                    window_candidates = []
                    for interval in candidate_intervals:
                        psm = interval[2]
                        psm_rt = float(psm["rt"])
                        mz = float(psm["precursor_mz"])
                        if psm_rt - rt_tol <= scan_rt <= psm_rt + rt_tol and window_lower <= mz <= window_upper:
                            window_candidates.append(psm)

                    if not window_candidates:
                        continue
                elif mode == "dda":
                    # DDA: scan number만으로 필터링
                    scan_rt = -1  # DDA에서는 RT 정보가 없으므로 -1로 설정
                    if scan_num not in interest:
                        continue
                    window_candidates = [psm for psm in interest[scan_num]]
                else:
                    raise ValueError("mode must be 'dia' or 'dda'")

                # intensity & ratio 계산
                intensities = [float(psm["precursor_intensity"]) for psm in window_candidates]
                total_int = sum(intensities)
                if not total_int:
                    continue
                precursor_ratio = {
                    psm["id"]: float(psm["precursor_intensity"]) / total_int for psm in window_candidates
                }

                window_psmids = list(precursor_ratio.keys())

                # 결과 수집
                scan_intensities = spectrum.i
                scan_mz = spectrum.mz
                scan_energy = spectrum.get("collision energy")

                ms1_scan_num = int(spectrum.precursors[0] if spectrum.get("precursors") else -1)

                for psm in window_candidates:
                    pid = psm["id"]
                    frag_pattern = [
                        scan_num,
                        scan_intensities,
                        scan_mz,
                        scan_energy,
                        scan_rt,
                        psm,
                        float(psm["precursor_intensity"]),
                        precursor_ratio[pid],
                        len(window_candidates),
                        window_psmids,
                        instrument_name,
                        ms1_scan_num,
                    ]
                    res.setdefault(pid, []).append(frag_pattern)
            except Exception as e:
                import traceback

                print(f"[WARN] Error processing spectrum in {mzml_file}: {str(e)}")
                print(f"[WARN] Traceback: {traceback.format_exc()}")
                continue
    except Exception as e:
        import traceback

        print(f"[ERROR] Error reading spectra from {mzml_file}: {str(e)}")
        print(f"[ERROR] Traceback: {traceback.format_exc()}")

    # 처리된 PSM 개수 출력
    processed_psm_count = len(res)
    print(f"[INFO] {os.path.basename(mzml_file)}: Processed {processed_psm_count} PSMs")

    return res
