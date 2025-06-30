import glob
import re
from multiprocessing import Pool

import pymzml
import tqdm


def _worker(args):
    mzml_file, interest_rt, mode = args
    print("run job")
    result = find_peaks(mzml_file, interest_rt, mode)
    return mzml_file, result


def mzml_handler(mzml_dir: str, psms: dict, interests: dict, n_jobs: int = 4, mode: str = "dia"):
    tasks = []
    for mzml_filename in psms.keys():
        print(mzml_filename)
        mzml_files = glob.glob(f"{mzml_dir}/*.mzML")
        for mzml_path in mzml_files:
            print("Checking mzML file:", mzml_path)
            if mzml_filename in mzml_path:
                print("Found matching mzML file:", mzml_path, mzml_filename)
                tasks.append((mzml_path, interests[mzml_filename], mode))
                break
    with Pool(n_jobs) as pool:
        results = pool.map(_worker, tasks)
    return {mzml_file: result for mzml_file, result in results}


def find_peaks(mzml_file, interest, mode="dia", rt_tol=0.25):
    res = dict()
    print("Processing file:", mzml_file)
    index_re = re.compile(b'.*idRef="[^"]*scan=(?P<ID>\\d+)"[^>]*>(?P<offset>\\d+)</offset>')

    reader = pymzml.run.Reader(mzml_file, index_re=index_re)

    for spectrum in tqdm.tqdm(reader):
        if spectrum.ms_level != 2:
            continue

        if mode == "dia":
            scan_rt = spectrum.scan_time_in_minutes()
            candidate_intervals = interest[scan_rt]
            if not candidate_intervals:
                continue

            # 1) 스캔의 isolation window 경계 계산
            target_mz = spectrum.get("isolation window target m/z")
            lo_off = spectrum.get("isolation window lower offset")
            up_off = spectrum.get("isolation window upper offset")
            # print(mzml_file, spectrum.index, spectrum, target_mz, lo_off, up_off, scan_rt)
            try:
                window_lower = target_mz - lo_off
                window_upper = target_mz + up_off
            except TypeError:
                print(mzml_file, spectrum.index, spectrum, target_mz, lo_off, up_off, scan_rt)
                break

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
        elif mode == "dda":
            scan_num = spectrum.ID
            scan_rt = -1  # DDA에서는 RT 정보가 없으므로 -1로 설정
            # interest는 set of scan numbers
            if scan_num not in interest:
                continue
            # DDA에서는 scan number만으로 필터링, psm 정보는 interest에 저장된 scan number와 매칭되는 psm에서 가져와야 함
            window_candidates = [psm for psm in interest[scan_num]]
        else:
            raise ValueError("mode must be 'dia' or 'dda'")

        # 3) window_candidates 기준으로 intensity & ratio 계산
        intensities = [float(psm["precursor_intensity"]) for psm in window_candidates]
        total_int = sum(intensities)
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
