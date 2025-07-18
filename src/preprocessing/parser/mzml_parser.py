import glob
import os
import pickle
import re
import time
from multiprocessing import Pool

import psutil
import pymzml
import tqdm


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
    with open(cache_path, "wb") as f:
        pickle.dump(result, f, protocol=pickle.HIGHEST_PROTOCOL)
    print(f"[DONE] Saved {cache_path}")

    # ms1_scannum_info를 활용해서 mzml에서 precursor intensity의 XIC 패턴 추출

    return mzml_file, cache_path


def dynamic_pool_worker(tasks, est_mem_per_job_gb=4, max_mem_gb=None):
    """
    tasks: [(mzml_path, ...), ...]
    est_mem_per_job_gb: mzML 1개 처리에 필요한 예상 메모리(GB)
    max_mem_gb: 시스템 전체 사용 가능한 메모리(GB), None이면 전체 메모리 사용
    """
    results = []
    running = []
    pool = Pool()  # 워커 수 제한 없이 생성

    if max_mem_gb is None:
        max_mem_gb = psutil.virtual_memory().total / 1024**3 * 0.8  # 전체 메모리의 80% 사용

    for task in tasks:
        # 메모리 여유가 있을 때만 워커 추가
        while True:
            avail_gb = psutil.virtual_memory().available / 1024**3
            running = [r for r in running if not r.ready()]
            # 현재 실행 중인 워커 수에 따라 메모리 사용량 계산
            if avail_gb > est_mem_per_job_gb * (len(running) + 1) and len(running) * est_mem_per_job_gb < max_mem_gb:
                r = pool.apply_async(_worker, (task,))
                running.append(r)
                break
            else:
                time.sleep(3)  # 3초 대기 후 다시 체크

    # 결과 수집
    for r in running:
        results.append(r.get())
    pool.close()
    pool.join()
    return results


def mzml_handler(
    mzml_dir: str,
    psms: dict,
    interests: dict,
    n_jobs: int = 4,
    rt_tol: float = 0.25,
    mode: str = "dia",
    cache_dir: str = None,
    brute_force: bool = True,
):
    """
    각 mzML 파일별로 병렬로 fragment pattern을 추출하여 개별 pkl로 저장.
    이미 pkl이 있으면 brute_force=False일 때는 건너뜀.
    """
    tasks = []
    os.makedirs(cache_dir, exist_ok=True)

    for mzml_filename in psms.keys():
        print(f"[INFO] Looking for mzML: {mzml_filename}")
        mzml_files = glob.glob(f"{mzml_dir}/*.mzML")
        for mzml_path in mzml_files:
            print(f"[INFO] Checking mzML file: {mzml_path}")
            if mzml_filename in mzml_path:
                print(f"[INFO] Matched mzML file: {mzml_path} <-> {mzml_filename}")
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
        ms1_scan_num = int(spectrum.precursors[0])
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
        precursor_ratio = {psm["id"]: float(psm["precursor_intensity"]) / total_int for psm in window_candidates}

        window_psmids = list(precursor_ratio.keys())

        # 결과 수집
        scan_intensities = spectrum.i
        scan_mz = spectrum.mz
        scan_energy = spectrum.get("collision energy")

        ms1_scan_num = int(spectrum.precursors[0])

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

    return res
