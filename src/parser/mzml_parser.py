import glob
from multiprocessing import Pool
from parser.mass_info import ELEMENTS

import pymzml


def _worker(args):
    mzml_file, psms_onefile, rt_base = args
    result = find_peaks(mzml_file, psms_onefile, rt_base)
    return mzml_file, result


def mzml_handler(mzml_dir: str, psms: dict, n_jobs: int = 4, rt_base=True):
    tasks = list()
    for mzml_filename, psm_onefile in psms.items():
        for mzml_path in glob.glob(f"{mzml_dir}/*.mzML"):
            if mzml_filename in mzml_path:
                tasks.append((mzml_path, psm_onefile, rt_base))
                break

    with Pool(n_jobs) as pool:
        results = pool.map(_worker, tasks)

    return {mzml_file: result for mzml_file, result in results}


def find_peaks(mzml_file, psms_onefile, rt_base=False, rt_tol=0.5):
    res = dict()

    mzml_generator = pymzml.run.Reader(mzml_file)

    interests = get_interests(psms_onefile, rt_base, rt_base)

    for spectrum in mzml_generator:
        if spectrum.ms_level != 2:
            continue

        scan_rt = spectrum.scan_time_in_minutes()
        lower_window = float(spectrum.get("lower limit", 0))
        upper_window = float(spectrum.get("upper limit", 1e6))
        if rt_base:
            for apex_rt, precursor_mz in interests:
                if abs(scan_rt - apex_rt) <= rt_tol and lower_window <= precursor_mz <= upper_window:


        scannum = int(spectrum.ID)
        intensity = spectrum.i
        mofz = spectrum.mz

    return res


def get_interests(psm_onefile: list[dict], rt_base=False):
    interests = set()

    if rt_base:
        for row in psm_onefile:
            precursor_mass = sum(row["mod_seq_elements_mass"])
            charge = row["charge"]
            precursor_mz = (precursor_mass + charge * ELEMENTS["H_ion"]) / charge
            interests.add((row["rt"], precursor_mz))
    else:
        for row in psm_onefile:
            interests.add(row["scannum"])

    return interests
