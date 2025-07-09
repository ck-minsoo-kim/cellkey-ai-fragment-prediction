import concurrent.futures
import pickle
from pathlib import Path

import numpy as np
import tqdm

from .ion_calculator import calculate_ions, find_ion_matches


def find_shared_fragments_for_file(precursors: dict):
    """
    For one mzML file:
      1) Build theoretical (label, m/z) cache per precursor

    Returns:
      theo_prec_ions: { precursor_id: List[(label, mz)] }
    """
    # 1) Build theory cache: list of (label, mz)
    theo_prec_ions = {}
    for pid, scans in precursors.items():
        info = scans[0][5]
        aa_tokens = [tok[0] for tok in info["mod_seq_elements"]]
        aa_masses = info["mod_seq_elements_mass"]
        charge_state = int(info["charge"]) - 1

        b_labels, b_mzs = calculate_ions(aa_tokens, aa_masses, ion_type="b", max_charge=charge_state)
        y_labels, y_mzs = calculate_ions(aa_tokens, aa_masses, ion_type="y", max_charge=charge_state)
        labels = b_labels + y_labels
        mzs = b_mzs + y_mzs
        theo_prec_ions[pid] = {"labels": np.array(labels), "mzs": np.array(mzs)}

    return theo_prec_ions


def get_fragment_patterns(mzmls, psm_path, n_jobs, mode="dia"):
    if mode == "dia":
        cache_fname = f"{psm_path}_fragment_deconv.pkl"
        cache_path = Path(cache_fname)
        if cache_path.exists():
            print(f"Loading cached fragment scans from {cache_fname}...")
            with cache_path.open("rb") as f:
                fragment_deconvolution_info = pickle.load(f)
        else:
            print("Deconvolution scans")
            fragment_deconvolution_info = fragment_deconvolution(mzmls, n_jobs=n_jobs)
            print(f"Saving deconv scans to {cache_fname}...")
            with cache_path.open("wb") as f:
                pickle.dump(fragment_deconvolution_info, f, protocol=pickle.HIGHEST_PROTOCOL)
        print("summation scans")
        fragment_patterns = fragment_summation(fragment_deconvolution_info, top_n=100, n_jobs=n_jobs)
        return fragment_patterns
    elif mode == "dda":
        print("DDA mode: summing MS2 peaks per precursor")
        return fragment_summation_dda(mzmls)
    else:
        raise ValueError("mode must be 'dia' or 'dda'")


def fragment_summation_worker(args):
    mzml_name, precursor_fragment_scans, summary_method, top_n = args
    file_res = dict()
    for precursor_id, fragment_scans_info in precursor_fragment_scans.items():
        scored_scans = []
        for fragment_scan in fragment_scans_info:
            intensity_sum = float(np.sum(fragment_scan["matched_intensity"]))
            scored_scans.append((intensity_sum, fragment_scan))

        top_scans = sorted(scored_scans, key=lambda x: x[0], reverse=True)[:top_n]
        top_fragment_scans = [scan for _, scan in top_scans]

        precursor_scan_intensity = {}
        ion_scan_numbers = dict()
        ion_scan_intensities = dict()
        precursor_res = dict()
        for fragment_scan in top_fragment_scans:
            scan_num = fragment_scan["scan_num"]
            intensity_sum = float(np.sum(fragment_scan["matched_intensity"]))
            precursor_scan_intensity[scan_num] = intensity_sum

            matched_labels = fragment_scan["matched_labels"]
            matched_intensities = fragment_scan["matched_intensity"]
            matched_ion_index = fragment_scan["matched_ion_idx"]
            matched_scan_mofz = fragment_scan["matched_scan_mofz"]
            deconv_ratio = fragment_scan["deconv_ratio"]

            for idx, matched_label in enumerate(matched_labels):
                ion_index = int(matched_ion_index[idx])
                ion_mofz = matched_scan_mofz[idx]
                ion_intensity = matched_intensities[idx]
                int_ratio = deconv_ratio[matched_label]
                ion_intensity = ion_intensity * int_ratio

                if ion_index not in precursor_res:
                    precursor_res[ion_index] = [0, 0, "", ion_index]
                    ion_scan_numbers[ion_index] = []
                    ion_scan_intensities[ion_index] = []

                precursor_res[ion_index][0] += ion_intensity
                precursor_res[ion_index][1] = ion_mofz
                precursor_res[ion_index][2] = matched_label
                ion_scan_numbers[ion_index].append(scan_num)
                ion_scan_intensities[ion_index].append(ion_intensity)

        sorted_values = [precursor_res[k] for k in sorted(precursor_res.keys())]
        if sorted_values:
            file_res[precursor_id] = {
                "ions": sorted_values,
                "scan_numbers": list(precursor_scan_intensity.keys()),
                "scan_total_intensities": list(precursor_scan_intensity.values()),
                "ion_scan_numbers": {k: ion_scan_numbers[k] for k in sorted(ion_scan_numbers.keys())},
                "ion_scan_intensities": {k: ion_scan_intensities[k] for k in sorted(ion_scan_intensities.keys())},
            }
    return mzml_name, file_res


def fragment_summation(
    fragment_deconvolution_info: dict, summary_method: str = "sum", top_n: int = 100, n_jobs: int = 4
):
    res = dict()
    args_list = [
        (mzml_name, precursor_fragment_scans, summary_method, top_n)
        for mzml_name, precursor_fragment_scans in fragment_deconvolution_info.items()
    ]
    with concurrent.futures.ProcessPoolExecutor(max_workers=n_jobs) as executor:
        for mzml_name, file_res in executor.map(fragment_summation_worker, args_list):
            res[mzml_name] = file_res
    return res


def fragment_summation_dda_worker(args):
    mzml_name, precursor_scans, tol_ppm, min_fragments, min_coverage = args
    file_res = dict()
    print(mzml_name)
    print(len(precursor_scans), "precursors")
    for precursor_id, scans in precursor_scans.items():
        if not scans:
            print(scans)
            continue
        info = scans[0][5]
        aa_tokens = [tok[0] for tok in info["mod_seq_elements"]]
        aa_masses = info["mod_seq_elements_mass"]
        charge_state = int(info["charge"]) - 1
        b_labels, b_mzs = calculate_ions(aa_tokens, aa_masses, ion_type="b", max_charge=charge_state)
        y_labels, y_mzs = calculate_ions(aa_tokens, aa_masses, ion_type="y", max_charge=charge_state)
        labels = b_labels + y_labels
        mzs = np.array(b_mzs + y_mzs)

        frag_intensity_sum = np.zeros_like(mzs)
        frag_mz_sum = np.zeros_like(mzs)
        frag_count = np.zeros_like(mzs)
        for scan in scans:
            scan_intensity = np.array(scan[1])
            scan_mz = np.array(scan[2])
            matched_ion_idx, matched_scan_idx = find_ion_matches(mzs, scan_mz, tol_ppm)
            if len(matched_ion_idx) < min_fragments:
                continue
            for ion_idx, scan_idx in zip(matched_ion_idx, matched_scan_idx):
                frag_intensity_sum[ion_idx] += scan_intensity[scan_idx]
                frag_mz_sum[ion_idx] += scan_mz[scan_idx]
                frag_count[ion_idx] += 1

        frag_pattern = []
        for i, label in enumerate(labels):
            if frag_count[i] > 0 and frag_intensity_sum[i] > 0:
                avg_mz = frag_mz_sum[i] / frag_count[i]
                frag_pattern.append([frag_intensity_sum[i], avg_mz, label, i])
        if len(frag_pattern) < 2:
            continue
        coverage = len([f for f in frag_pattern if f[0] > 0]) / len(labels)
        if coverage < min_coverage:
            continue
        file_res[precursor_id] = frag_pattern
    return mzml_name, file_res


def fragment_summation_dda(
    mzmls: dict, tol_ppm: float = 40.0, min_fragments: int = 1, min_coverage: float = 0.00, n_jobs: int = 4
):
    res = dict()
    args_list = [
        (mzml_name, precursor_scans, tol_ppm, min_fragments, min_coverage)
        for mzml_name, precursor_scans in mzmls.items()
    ]
    with concurrent.futures.ProcessPoolExecutor(max_workers=n_jobs) as executor:
        for mzml_name, file_res in executor.map(fragment_summation_dda_worker, args_list):
            res[mzml_name] = file_res
    return res


def fragment_deconvolution_worker(args):
    mzml_name, precursor_scans_info, tol_ppm, frag_ratio_thresh, min_fragments, min_coverage = args
    theo_prec_ions = find_shared_fragments_for_file(precursor_scans_info)
    file_dict = {}

    for precursor_id, parsed_scans in tqdm.tqdm(precursor_scans_info.items(), desc=f"{mzml_name}"):
        theo_fragments_info = theo_prec_ions[precursor_id]
        n_theo = len(theo_fragments_info["labels"])
        total_scan_info = list()

        for scan in parsed_scans:
            shared_precursors: list = scan[-1]
            scan_num = scan[0]
            scan_intensity = scan[1]
            scan_mofz = scan[2]

            matched_ion_idx, matched_scan_idx = find_ion_matches(theo_fragments_info["mzs"], scan_mofz, tol_ppm)
            matched_mofz = scan_mofz[matched_scan_idx]
            matched_intensity = scan_intensity[matched_scan_idx]
            matched_labels = set(theo_fragments_info["labels"][i] for i in matched_ion_idx)

            deconv_ratio = {}
            for shared_prec in shared_precursors:
                shared_prec_ions = set(theo_prec_ions[shared_prec]["labels"])
                shared_frags = matched_labels & shared_prec_ions
                for shared_frag in shared_frags:
                    deconv_ratio.setdefault(shared_frag, 0.0)
                    deconv_ratio[shared_frag] += float(precursor_scans_info[shared_prec][0][6])
            deconv_ratio = {k: scan[6] / v for k, v in deconv_ratio.items() if v > 0}

            deconv_ratio = {lbl: (r if r >= frag_ratio_thresh else 0.0) for lbl, r in deconv_ratio.items()}
            if not deconv_ratio:
                continue

            matched_count = len(deconv_ratio)
            coverage = matched_count / n_theo
            if matched_count < min_fragments or coverage < min_coverage:
                continue

            total_scan_info.append(
                {
                    "scan_num": scan_num,
                    "matched_ion_idx": matched_ion_idx,
                    "matched_scan_mofz": matched_mofz,
                    "matched_intensity": matched_intensity,
                    "matched_labels": [str(theo_fragments_info["labels"][i]) for i in matched_ion_idx],
                    "deconv_ratio": {str(k): v for k, v in deconv_ratio.items()},
                }
            )
        file_dict[precursor_id] = total_scan_info
    return mzml_name, file_dict


def fragment_deconvolution(
    mzmls: dict,
    tol_ppm: float = 20.0,
    frag_ratio_thresh: float = 0.01,
    min_fragments: int = 5,
    min_coverage: float = 0.15,
    n_jobs: int = 4,
):
    """
    Process DIA scans for each precursor to identify and filter high-quality
    deconvoluted fragment peaks. (병렬 처리)
    """
    results = {}

    args_list = [
        (mzml_name, precursor_scans_info, tol_ppm, frag_ratio_thresh, min_fragments, min_coverage)
        for mzml_name, precursor_scans_info in mzmls.items()
    ]
    with concurrent.futures.ProcessPoolExecutor(max_workers=n_jobs) as executor:
        for mzml_name, file_dict in executor.map(fragment_deconvolution_worker, args_list):
            results[mzml_name] = file_dict
    return results
