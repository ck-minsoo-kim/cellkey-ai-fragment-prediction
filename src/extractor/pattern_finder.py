import pickle
from collections import defaultdict
from itertools import cycle
from pathlib import Path

import matplotlib.pyplot as plt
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


def get_fragment_patterns(mzmls, cache_fname="./frag_deconv_info.pk"):
    cache_path = Path(cache_fname)
    if cache_path.exists():
        print(f"Loading cached fragment scans from {cache_fname}...")
        with cache_path.open("rb") as f:
            fragment_deconvolution_info = pickle.load(f)
    else:
        print("Deconvolution scans")
        fragment_deconvolution_info = fragment_deconvolution(mzmls)

        print(f"Saving deconv scans to {cache_fname}...")
        with cache_path.open("wb") as f:
            pickle.dump(fragment_deconvolution_info, f, protocol=pickle.HIGHEST_PROTOCOL)

    print("summation scans")
    fragment_patterns = fragment_summation(fragment_deconvolution_info)

    # print("draw png")
    # # 1) run your summation
    # # 2) pick the file & precursor you want to debug
    # mzml_name = list(fragment_patterns.keys())[0]  # or explicitly “sample1.mzML”
    # precursor_id = "HDIATGATGR2"

    # # 3) extract that precursor’s per-scan deconv ratios
    # info = fragment_patterns[mzml_name][precursor_id]
    # scan_deconv_list = info["scan_deconv_list"]

    # # 4) get its theoretical label→m/z mapping
    # theo_cache = find_shared_fragments_for_file(mzmls[mzml_name])
    # theo_fragments_info = theo_cache[precursor_id]

    # # 5) call your one-off debug plot
    # plot_cumulative_by_label(scan_deconv_list, theo_fragments_info)

    return fragment_patterns


def fragment_summation(fragment_deconvolution_info: dict, summary_method: str = "sum", top_n: int = 100):
    res = dict()
    for mzml_name, precursor_fragment_scans in fragment_deconvolution_info.items():
        print(mzml_name)
        file_res = dict()
        for precursor_id, fragment_scans_info in precursor_fragment_scans.items():
            # ─── 각 scan에 대해 intensity 합산 기준 스코어 계산 ─────
            scored_scans = []
            for fragment_scan in fragment_scans_info:
                intensity_sum = float(np.sum(fragment_scan["matched_intensity"]))
                scored_scans.append((intensity_sum, fragment_scan))

            # ─── intensity 합 기준으로 Top N 선택 ─────
            top_scans = sorted(scored_scans, key=lambda x: x[0], reverse=True)[:top_n]
            top_fragment_scans = [scan for _, scan in top_scans]

            # ─── Top N scan을 기반으로 합산 ─────
            precursor_res = dict()
            for fragment_scan in top_fragment_scans:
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

                    precursor_res.setdefault(ion_index, [0, 0, "", ion_index])
                    precursor_res[ion_index][0] += ion_intensity
                    precursor_res[ion_index][1] = ion_mofz
                    precursor_res[ion_index][2] = matched_label

            sorted_values = [precursor_res[k] for k in sorted(precursor_res.keys())]
            file_res[precursor_id] = sorted_values

        res[mzml_name] = file_res

    return res


def fragment_deconvolution(
    mzmls: dict,
    tol_ppm: float = 20.0,
    frag_ratio_thresh: float = 0.01,
    min_fragments: int = 5,
    min_coverage: float = 0.15,
):
    """
    Process DIA scans for each precursor to identify and filter high-quality
    deconvoluted fragment peaks.

    Args:
        mzmls (dict): Nested dict mapping mzML file names to precursor scan info.
            Structure: { mzml_name: { precursor_id: [scan_entries, ...], ... }, ... }
        tol_ppm (float): PPM tolerance for matching theoretical m/z to scan peaks.
        frag_ratio_thresh (float): Minimum deconvolution ratio threshold for individual fragments.
        min_fragments (int): Minimum number of fragments required in a scan to pass filtering.
        min_coverage (float): Minimum coverage (matched fragments / total theoretical) for scan-level filter.

    Returns:
        dict: Nested dict with matched scan details per precursor:
            { mzml_name: { precursor_id: [
                  {
                      'scan_num': int,
                      'matched_ion_idx': List[int],
                      'matched_scan_idx': List[int],
                      'matched_intensity': numpy.ndarray,
                      'matched_labels': Set[str],
                      'deconv_ratio': Dict[str, float]
                  }, ...
              ], ...
            }, ... }
    """
    results = {}

    # Iterate over each mzML file
    for mzml_name, precursor_scans_info in mzmls.items():
        print(mzml_name)
        # Precompute theoretical fragment labels and m/z for each precursor
        theo_prec_ions = find_shared_fragments_for_file(precursor_scans_info)
        file_dict = {}

        # Iterate over each precursor in the file
        for precursor_id, parsed_scans in tqdm.tqdm(precursor_scans_info.items()):
            theo_fragments_info = theo_prec_ions[precursor_id]
            n_theo = len(theo_fragments_info["labels"])
            total_scan_info = list()

            # Process each MS2 scan assigned to this precursor
            for scan in parsed_scans:
                shared_precursors: list = scan[-1]  # IDs of all precursors sharing this scan
                scan_num = scan[0]  # Scan number
                scan_intensity = scan[1]  # Intensity array for this scan
                scan_mofz = scan[2]  # m/z array for this scan

                # 1) Match theoretical m/z to observed scan peaks within tol_ppm
                matched_ion_idx, matched_scan_idx = find_ion_matches(theo_fragments_info["mzs"], scan_mofz, tol_ppm)
                # Retrieve intensities for matched peaks
                matched_mofz = scan_mofz[matched_scan_idx]
                matched_intensity = scan_intensity[matched_scan_idx]
                # Map indices to fragment labels
                matched_labels = set(theo_fragments_info["labels"][i] for i in matched_ion_idx)

                # 2) Compute deconvolution ratios for each matched fragment
                deconv_ratio = {}
                for shared_prec in shared_precursors:
                    shared_prec_ions = set(theo_prec_ions[shared_prec]["labels"])
                    shared_frags = matched_labels & shared_prec_ions
                    for shared_frag in shared_frags:
                        # Sum MS1-based ratios from all shared precursors
                        deconv_ratio.setdefault(shared_frag, 0.0)
                        deconv_ratio[shared_frag] += float(precursor_scans_info[shared_prec][0][6])
                # Normalize by this precursor's own ratio (scan[6])
                deconv_ratio = {k: scan[6] / v for k, v in deconv_ratio.items() if v > 0}

                # ─── fragment-level filter ───────────────────────
                # Discard fragments with low deconvolution ratio
                deconv_ratio = {lbl: (r if r >= frag_ratio_thresh else 0.0) for lbl, r in deconv_ratio.items()}
                if not deconv_ratio:
                    # Skip scan if no fragments pass the ratio threshold
                    # print(f"  scan {scan_num} not passed: fragment-level")
                    continue

                # ─── scan-level filter ───────────────────────────
                matched_count = len(deconv_ratio)
                coverage = matched_count / n_theo
                # Require minimum fragment count and coverage to pass
                if matched_count < min_fragments or coverage < min_coverage:
                    # print(f"  scan {scan_num} not passed: scan-level")
                    continue

                # ─── scan passed all filters ─────────────────────
                # print(f"  scan {scan_num} passed: fragments={matched_count}, " f"coverage={coverage:.2f}")
                # print("  deconv_ratio:", deconv_ratio)

                # Collect details for downstream aggregation or visualization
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

            # Store scan-level info for this precursor
            file_dict[precursor_id] = total_scan_info
        # Store file-level results
        results[mzml_name] = file_dict

    return results
