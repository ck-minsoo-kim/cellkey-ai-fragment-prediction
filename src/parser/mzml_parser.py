import glob
from multiprocessing import Pool

import pymzml
import tqdm

from mass_info import ELEMENTS


def _worker(args):
    mzml_file, interest_rt = args
    print("run job")
    result = find_peaks(mzml_file, interest_rt)
    return mzml_file, result


def mzml_handler(mzml_dir: str, psms: dict, interest_rts: dict, n_jobs: int = 4):
    tasks = list()
    for mzml_filename in psms.keys():
        print(mzml_dir)
        mzml_files = glob.glob(f"{mzml_dir}/*.mzML")
        print(mzml_files)
        for mzml_path in mzml_files:
            if mzml_filename in mzml_path:
                tasks.append((mzml_path, interest_rts[mzml_filename]))
                break
        break

    with Pool(n_jobs) as pool:
        results = pool.map(_worker, tasks)

    return {mzml_file: result for mzml_file, result in results}


def find_peaks(mzml_file, interest_rt, rt_tol=0.25):
    res = dict()
    reader = pymzml.run.Reader(mzml_file)

    for spectrum in tqdm.tqdm(reader):
        if spectrum.ms_level != 2:
            continue

        scan_rt = spectrum.scan_time_in_minutes()
        candidate_intervals = interest_rt[scan_rt]
        if not candidate_intervals:
            continue

        # 1) 스캔의 isolation window 경계 계산
        target_mz = spectrum.get("isolation window target m/z")
        lo_off = spectrum.get("isolation window lower offset")
        up_off = spectrum.get("isolation window upper offset")
        window_lower = target_mz - lo_off
        window_upper = target_mz + up_off

        # 2) RT tol + m/z window 둘 다 만족하는 후보만 필터링
        window_candidates = []
        for interval in candidate_intervals:
            psm = interval[2]
            psm_rt = float(psm["rt"])
            mz = float(psm["precursor_mz"])
            if psm_rt - rt_tol <= scan_rt <= psm_rt + rt_tol and window_lower <= mz <= window_upper:
                window_candidates.append(psm)

        if not window_candidates:
            continue

        # 3) window_candidates 기준으로 intensity & ratio 계산
        intensities = [float(psm["precursor_intensity"]) for psm in window_candidates]
        total_int = sum(intensities)
        ## zero-division 방지
        # if total_int == 0:
        #     # 모두 동일 비중 처리(혹은 continue)
        #     precursor_ratio = {psm["id"]: 1 / len(window_candidates) for psm in window_candidates}
        # else:
        precursor_ratio = {psm["id"]: float(psm["precursor_intensity"]) / total_int for psm in window_candidates}

        window_psmids = list(precursor_ratio.keys())

        # 4) 결과 수집
        scan_intensities = spectrum.i
        scan_mz = spectrum.mz
        scan_energy = spectrum.get("collision energy")
        scan_num = spectrum.index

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
            ]
            res.setdefault(pid, []).append(frag_pattern)

    return res
