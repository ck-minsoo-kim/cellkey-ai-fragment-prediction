import glob
import os
import pickle
import re
import time
from multiprocessing import Pool

import psutil
import pymzml
import tqdm

from ..config import config


def _worker(args):
    """
    각 mzML 파일을 파싱하여 fragment pattern을 추출하고, 개별 pkl로 저장.
    이미 pkl이 있으면 brute_force=False일 때는 건너뜀.
    """
    mzml_file, interest_rt, mode, rt_tol, cache_dir, brute_force = args
    base = os.path.splitext(os.path.basename(mzml_file))[0]
    cache_path = os.path.join(cache_dir, f"{base}.pkl")
    if os.path.exists(cache_path) and not brute_force:
        print(f"[SKIP] {cache_path} already exists.")
        return mzml_file, cache_path
    print(f"[RUN] Processing {mzml_file}")
    result = find_peaks(mzml_file, interest_rt, mode, rt_tol)

    # 결과에 PSM 개수 정보 추가
    if result:
        psm_count = len(result)
        print(f"[INFO] Found {psm_count} PSMs in {os.path.basename(mzml_file)}")
    else:
        print(f"[WARN] No PSMs found in {os.path.basename(mzml_file)}")

    with open(cache_path, "wb") as f:
        pickle.dump(result, f, protocol=pickle.HIGHEST_PROTOCOL)
    print(f"[DONE] Saved {cache_path}")

    # ms1_scannum_info를 활용해서 mzml에서 precursor intensity의 XIC 패턴 추출

    return mzml_file, cache_path


def dynamic_pool_worker(tasks, est_mem_per_job_gb=None, max_mem_gb=None):
    """
    tasks: [(mzml_path, ...), ...]
    est_mem_per_job_gb: mzML 1개 처리에 필요한 예상 메모리(GB), None이면 자동 계산
    max_mem_gb: 시스템 전체 사용 가능한 메모리(GB), None이면 전체 메모리의 80% 사용
    """
    # Config에서 메모리 설정 사용
    if est_mem_per_job_gb is None:
        est_mem_per_job_gb = config.get_optimal_memory_per_job()
    if max_mem_gb is None:
        max_mem_gb = config.get_max_memory_limit()

    print(f"[MZML] Starting parallel processing with {len(tasks)} mzML files")
    print(f"[MZML] Estimated memory per job: {est_mem_per_job_gb}GB")
    print(f"[MZML] Max memory limit: {max_mem_gb:.1f}GB")
    print(f"[MZML] Max concurrent jobs: {int(max_mem_gb / est_mem_per_job_gb)}")

    results = []
    running = []
    # 최대 워커 수를 명시적으로 설정
    max_workers = min(int(max_mem_gb / est_mem_per_job_gb), len(tasks))
    print(f"[MZML] Using Pool with max_workers={max_workers}")
    pool = Pool(processes=max_workers)  # 명시적으로 워커 수 설정

    for i, task in enumerate(tasks):
        # 메모리 여유가 있을 때만 워커 추가
        while True:
            avail_gb = psutil.virtual_memory().available / 1024**3
            running = [r for r in running if not r.ready()]

            # 더 관대한 메모리 조건
            max_concurrent = int(max_mem_gb / est_mem_per_job_gb)
            can_add_worker = (
                len(running) < max_concurrent
                and avail_gb > est_mem_per_job_gb * 0.2  # 20% 버퍼만 있으면 추가 (더 관대)
            )

            if can_add_worker:
                r = pool.apply_async(_worker, (task,))
                running.append(r)
                mzml_name = os.path.basename(task[0]) if task and len(task) > 0 else f"task_{i+1}"
                print(
                    f"[MZML] Started job {i+1}/{len(tasks)}: {mzml_name} (running: {len(running)}, avail: {avail_gb:.1f}GB)"
                )
                break
            else:
                # 디버깅 정보 출력 (10초마다)
                if hasattr(dynamic_pool_worker, "last_debug_time"):
                    if time.time() - dynamic_pool_worker.last_debug_time > 10:
                        print(
                            f"[MZML] DEBUG - task: {i+1}/{len(tasks)}, running: {len(running)}, max_concurrent: {max_concurrent}, avail: {avail_gb:.1f}GB"
                        )
                        print(
                            f"[MZML] DEBUG - can_add_worker: {can_add_worker}, condition: avail_gb > {est_mem_per_job_gb * 0.2:.1f}GB ({avail_gb > est_mem_per_job_gb * 0.2})"
                        )
                        dynamic_pool_worker.last_debug_time = time.time()
                else:
                    dynamic_pool_worker.last_debug_time = time.time()

                # 완료된 작업 결과 수집
                done_workers = [r for r in running if r.ready()]
                for r in done_workers:
                    try:
                        result = r.get()
                        results.append(result)
                        running.remove(r)
                        print(f"[MZML] Completed job (running: {len(running)}, avail: {avail_gb:.1f}GB)")
                    except Exception as e:
                        print(f"[MZML] Job failed: {str(e)}")
                        running.remove(r)

                if not done_workers:
                    time.sleep(1)  # 대기 시간 단축

    # 남은 작업 완료 대기
    print(f"[MZML] Waiting for remaining {len(running)} jobs to complete...")
    for r in running:
        try:
            result = r.get()
            results.append(result)
            print(f"[MZML] Completed final job")
        except Exception as e:
            print(f"[MZML] Final job failed: {str(e)}")

    pool.close()
    pool.join()
    print(f"[MZML] All {len(tasks)} mzML files processed")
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

    for mzml_filename in psms.keys():
        psm_count = len(psms[mzml_filename]) if mzml_filename in psms else 0
        print(f"[INFO] Looking for mzML: {mzml_filename} (PSMs: {psm_count})")
        mzml_files = glob.glob(f"{mzml_dir}/*.mzML")
        for mzml_path in mzml_files:
            print(f"[INFO] Checking mzML file: {mzml_path}")
            if mzml_filename in mzml_path:
                print(f"[INFO] Matched mzML file: {mzml_path} <-> {mzml_filename} (PSMs: {psm_count})")
                tasks.append((mzml_path, interests[mzml_filename], mode, rt_tol, cache_dir, brute_force))

    results = dynamic_pool_worker(tasks)
    return {mzml_file: cache_path for mzml_file, cache_path in results}


def find_peaks(mzml_file, interest, mode, rt_tol):
    """
    mzML 파일에서 MS2 스펙트럼을 순회하며 DIA/DDA 모드에 따라 fragment pattern을 추출.
    """
    res = dict()
    print(f"[PROCESS] {mzml_file}")
    index_re = re.compile(b'.*idRef="[^"]*scan=(?P<ID>\\d+)"[^>]*>(?P<offset>\\d+)</offset>')

    reader = pymzml.run.Reader(mzml_file, index_re=index_re)
    instrument_name = reader.info.get("instrument_name", "")

    for spectrum in tqdm.tqdm(reader, desc=os.path.basename(mzml_file)):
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
        precursor_ratio = {psm["id"]: float(psm["precursor_intensity"]) / total_int for psm in window_candidates}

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

    # 처리된 PSM 개수 출력
    processed_psm_count = len(res)
    print(f"[INFO] {os.path.basename(mzml_file)}: Processed {processed_psm_count} PSMs")

    return res
