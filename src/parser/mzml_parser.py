import glob
from multiprocessing import Pool
from parser.mass_info import ELEMENTS

import pymzml


def _worker(args):
    mzml_file, psms_onefile, interest_rt, rt_base = args
    print("run job")
    result = find_peaks(mzml_file, psms_onefile, interest_rt, rt_base)
    return mzml_file, result


def mzml_handler(mzml_dir: str, psms: dict, interest_rts: dict, n_jobs: int = 4, rt_base=True):
    tasks = list()
    for mzml_filename, psm_onefile in psms.items():
        print(mzml_dir)
        mzml_files = glob.glob(f"{mzml_dir}/*.mzML")
        print(mzml_files)
        for mzml_path in mzml_files:
            if mzml_filename in mzml_path:
                tasks.append((mzml_path, psm_onefile, interest_rts[mzml_filename], rt_base))
                break
        break

    with Pool(n_jobs) as pool:
        results = pool.map(_worker, tasks)

    return {mzml_file: result for mzml_file, result in results}


def find_peaks(mzml_file, psms_onefile, interest_rt, rt_base=True):
    res = dict()

    mzml_generator = pymzml.run.Reader(mzml_file)

    print(mzml_file)

    for spectrum in mzml_generator:
        if spectrum.ms_level != 2:
            continue

        scan_rt = spectrum.scan_time_in_minutes()

        candidate_precursors = interest_rt[scan_rt]

        scan_target_mz = spectrum.get("isolation window target m/z")
        scan_window_lower_offset = spectrum.get("isolation window lower offset")
        scan_window_upper_offset = spectrum.get("isolation window upper offset")

        if candidate_precursors:
            print(candidate_precursors)
            print(spectrum.ID, scan_rt)
            print(scan_rt)

            window_lower = scan_target_mz - scan_window_lower_offset
            window_upper = scan_target_mz + scan_window_upper_offset

            print(window_lower)
            print(window_upper)

            for i in psms_onefile:
                if i["id"] == list(candidate_precursors)[0][2]:
                    print(i)
                    break
            break
