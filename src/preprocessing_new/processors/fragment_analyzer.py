"""
Fragment analysis and processing module
"""

import gc
from bisect import bisect_left, bisect_right
from typing import Any, Dict, List, Tuple

import numpy as np

from ..config import ProcessingConfig
from ..parsers.psm_parser import AMINOACID_MASS, ELEMENTS


def calculate_theoretical_ions(
    aa_sequence: List[str], sequence_mass: List[float], ion_type: str = "b", max_charge: int = 1
) -> Tuple[List[str], List[float]]:
    """Calculate theoretical fragment ions"""
    aa_seq = list(aa_sequence)
    mass_list = list(sequence_mass)
    base_mass = 0.0

    if ion_type.lower() == "y":
        aa_seq.reverse()
        mass_list.reverse()
        base_mass = ELEMENTS["H"] * 2 + ELEMENTS["O"]  # H2O

    labels, mzs = [], []

    for charge in range(1, max_charge + 1):
        charged_add = ELEMENTS["H_ion"] * charge + base_mass
        cum_mass = 0.0

        for idx, mass in enumerate(mass_list, start=1):
            cum_mass += mass
            ion_label = f"{ion_type}{idx}_{''.join(aa_seq[:idx])}_{charge}"
            mz_val = (cum_mass + charged_add) / charge
            labels.append(ion_label)
            mzs.append(mz_val)

    return labels, mzs


def find_ion_matches(
    theoretical_mzs: np.ndarray, observed_mzs: np.ndarray, tol_ppm: float = 20.0
) -> Tuple[List[int], List[int]]:
    """Match theoretical and observed m/z values within tolerance"""
    theoretical_indices, observed_indices = [], []

    if len(theoretical_mzs) == 0 or len(observed_mzs) == 0:
        return theoretical_indices, observed_indices

    observed_sorted = np.sort(observed_mzs)

    for i, theo_mz in enumerate(theoretical_mzs):
        tol = theo_mz * tol_ppm / 1e6
        left = bisect_left(observed_sorted, theo_mz - tol)
        right = bisect_right(observed_sorted, theo_mz + tol)

        for j in range(left, right):
            theoretical_indices.append(i)
            observed_indices.append(j)

    return theoretical_indices, observed_indices


def get_ms1_pattern(precursor_scans: List[Tuple], precursor_mz: float, tol_ppm: float) -> List[float]:
    """Extract MS1 pattern from precursor scans"""
    ms1_intensities = []

    for scan in precursor_scans:
        scan_intensity = scan[1]
        scan_mz = scan[2]

        # Find matches to precursor m/z
        matched_theo, matched_obs = find_ion_matches(np.array([precursor_mz]), scan_mz, tol_ppm)

        if matched_obs:
            max_intensity = np.max(scan_intensity[matched_obs])
            ms1_intensities.append(max_intensity)

    return ms1_intensities


def analyze_fragments(precursor_data: Dict[str, List[Tuple]], config: ProcessingConfig) -> Dict[str, Dict[str, Any]]:
    """
    Analyze fragments for all precursors in the data

    Returns:
        results: {precursor_id: fragment_analysis_result}
    """
    results = {}

    for precursor_id, scans in precursor_data.items():
        if not scans:
            continue

        # Get PSM info from first scan
        psm_info = scans[0][5]
        aa_tokens = [tok[0] for tok in psm_info["mod_seq_elements"]]
        aa_masses = psm_info["mod_seq_elements_mass"]
        charge_state = int(psm_info["charge"]) - 1
        precursor_mz = float(psm_info["precursor_mz"])

        if config.mode == "dia":
            result = _analyze_dia_fragments(
                scans, aa_tokens, aa_masses, charge_state, precursor_mz, precursor_data, config
            )
        else:
            result = _analyze_dda_fragments(scans, aa_tokens, aa_masses, charge_state, config)

        if result:
            results[precursor_id] = result

    return results


def _analyze_dia_fragments(
    scans: List[Tuple],
    aa_tokens: List[str],
    aa_masses: List[float],
    charge_state: int,
    precursor_mz: float,
    all_precursor_data: Dict[str, List[Tuple]],
    config: ProcessingConfig,
) -> Dict[str, Any]:
    """Analyze DIA fragments with deconvolution"""

    # Calculate theoretical ions
    b_labels, b_mzs = calculate_theoretical_ions(aa_tokens, aa_masses, "b", charge_state)
    y_labels, y_mzs = calculate_theoretical_ions(aa_tokens, aa_masses, "y", charge_state)
    theo_labels = np.array(b_labels + y_labels)
    theo_mzs = np.array(b_mzs + y_mzs)

    # Get MS1 pattern if enabled
    ms1_pattern = []
    if config.ms1_flag:
        ms1_pattern = get_ms1_pattern(scans, precursor_mz, config.tol_ppm)

    # Process scans with deconvolution
    valid_scans = []

    for scan in scans:
        scan_num, intensities, mzs = scan[0], scan[1], scan[2]
        shared_precursors = scan[9]

        # Find ion matches
        matched_theo_idx, matched_obs_idx = find_ion_matches(theo_mzs, mzs, config.tol_ppm)

        if len(matched_theo_idx) < config.min_fragments:
            continue

        # Deconvolution: calculate intensity ratios
        matched_labels = set(theo_labels[i] for i in matched_theo_idx)
        deconv_ratios = {}

        for shared_prec_id in shared_precursors:
            if shared_prec_id in all_precursor_data:
                shared_scans = all_precursor_data[shared_prec_id]
                if shared_scans:
                    shared_psm = shared_scans[0][5]
                    shared_aa_tokens = [tok[0] for tok in shared_psm["mod_seq_elements"]]
                    shared_aa_masses = shared_psm["mod_seq_elements_mass"]
                    shared_charge = int(shared_psm["charge"]) - 1

                    # Calculate shared theoretical ions
                    shared_b_labels, shared_b_mzs = calculate_theoretical_ions(
                        shared_aa_tokens, shared_aa_masses, "b", shared_charge
                    )
                    shared_y_labels, shared_y_mzs = calculate_theoretical_ions(
                        shared_aa_tokens, shared_aa_masses, "y", shared_charge
                    )
                    shared_labels = set(shared_b_labels + shared_y_labels)

                    # Find overlapping fragments
                    overlap = matched_labels & shared_labels
                    for label in overlap:
                        if label not in deconv_ratios:
                            deconv_ratios[label] = 0.0
                        deconv_ratios[label] += float(shared_scans[0][6])  # intensity ratio

        # Apply deconvolution ratios
        final_ratios = {}
        for label in matched_labels:
            if label in deconv_ratios and deconv_ratios[label] > 0:
                ratio = scan[6] / deconv_ratios[label]
                if ratio >= config.frag_ratio_thresh:
                    final_ratios[label] = ratio

        if not final_ratios:
            continue

        # Check coverage
        coverage = len(final_ratios) / len(theo_labels)
        if coverage < config.min_coverage:
            continue

        # Store scan info
        scan_info = {
            "scan_num": scan_num,
            "matched_theo_idx": matched_theo_idx,
            "matched_obs_idx": matched_obs_idx,
            "matched_intensities": intensities[matched_obs_idx],
            "matched_mzs": mzs[matched_obs_idx],
            "matched_labels": [theo_labels[i] for i in matched_theo_idx],
            "deconv_ratios": final_ratios,
        }
        valid_scans.append(scan_info)

    if not valid_scans:
        return None

    # Summarize fragments
    return _summarize_fragment_scans(valid_scans, theo_labels, ms1_pattern, config)


def _analyze_dda_fragments(
    scans: List[Tuple], aa_tokens: List[str], aa_masses: List[float], charge_state: int, config: ProcessingConfig
) -> Dict[str, Any]:
    """Analyze DDA fragments (simple summation)"""

    # Calculate theoretical ions
    b_labels, b_mzs = calculate_theoretical_ions(aa_tokens, aa_masses, "b", charge_state)
    y_labels, y_mzs = calculate_theoretical_ions(aa_tokens, aa_masses, "y", charge_state)
    theo_labels = b_labels + y_labels
    theo_mzs = np.array(b_mzs + y_mzs)

    # Sum intensities across scans
    frag_intensity_sum = np.zeros_like(theo_mzs)
    frag_mz_sum = np.zeros_like(theo_mzs)
    frag_count = np.zeros_like(theo_mzs)

    for scan in scans:
        intensities, mzs = scan[1], scan[2]
        matched_theo_idx, matched_obs_idx = find_ion_matches(theo_mzs, mzs, config.tol_ppm)

        if len(matched_theo_idx) < config.min_fragments:
            continue

        for theo_idx, obs_idx in zip(matched_theo_idx, matched_obs_idx):
            frag_intensity_sum[theo_idx] += intensities[obs_idx]
            frag_mz_sum[theo_idx] += mzs[obs_idx]
            frag_count[theo_idx] += 1

    # Build fragment pattern
    fragment_pattern = []
    for i, label in enumerate(theo_labels):
        if frag_count[i] > 0 and frag_intensity_sum[i] > 0:
            avg_mz = frag_mz_sum[i] / frag_count[i]
            fragment_pattern.append([frag_intensity_sum[i], avg_mz, label, i])

    if len(fragment_pattern) < 2:
        return None

    coverage = len([f for f in fragment_pattern if f[0] > 0]) / len(theo_labels)
    if coverage < config.min_coverage:
        return None

    return {"ions": fragment_pattern}


def _summarize_fragment_scans(
    valid_scans: List[Dict], theo_labels: np.ndarray, ms1_pattern: List[float], config: ProcessingConfig
) -> Dict[str, Any]:
    """Summarize fragment scans into final result"""

    # Score and select top scans
    scored_scans = []
    for scan in valid_scans:
        intensity_sum = float(np.sum(scan["matched_intensities"]))
        scored_scans.append((intensity_sum, scan))

    top_scans = sorted(scored_scans, key=lambda x: x[0], reverse=True)[: config.top_n]
    selected_scans = [scan for _, scan in top_scans]

    # Aggregate ion information
    ion_data = {}
    scan_intensities = {}

    for scan in selected_scans:
        scan_num = scan["scan_num"]
        scan_intensities[scan_num] = float(np.sum(scan["matched_intensities"]))

        for i, theo_idx in enumerate(scan["matched_theo_idx"]):
            if theo_idx not in ion_data:
                ion_data[theo_idx] = {
                    "intensity": 0.0,
                    "mz": 0.0,
                    "label": theo_labels[theo_idx],
                    "scan_numbers": [],
                    "scan_intensities": [],
                }

            intensity = scan["matched_intensities"][i]
            mz = scan["matched_mzs"][i]
            label = scan["matched_labels"][i]

            if label in scan["deconv_ratios"]:
                intensity *= scan["deconv_ratios"][label]

            ion_data[theo_idx]["intensity"] += intensity
            ion_data[theo_idx]["mz"] = mz  # Use latest m/z
            ion_data[theo_idx]["scan_numbers"].append(scan_num)
            ion_data[theo_idx]["scan_intensities"].append(intensity)

    # Build final ion list
    ions = []
    ion_scan_numbers = {}
    ion_scan_intensities = {}

    for theo_idx in sorted(ion_data.keys()):
        data = ion_data[theo_idx]
        ions.append([data["intensity"], data["mz"], data["label"], theo_idx])
        ion_scan_numbers[theo_idx] = data["scan_numbers"]
        ion_scan_intensities[theo_idx] = data["scan_intensities"]

    # MS1 filtering if enabled
    if config.ms1_flag and ms1_pattern:
        ms2_pattern = np.array([ion[0] for ion in ions])
        ms1_array = np.array(ms1_pattern)

        if len(ms1_array) >= 2 and len(ms2_pattern) >= 2 and len(ms1_array) == len(ms2_pattern):
            correlation = np.corrcoef(ms1_array, ms2_pattern)[0, 1]
            if correlation < 0.3:  # Filter threshold
                return None

    result = {
        "ions": ions,
        "scan_numbers": list(scan_intensities.keys()),
        "scan_total_intensities": list(scan_intensities.values()),
        "ion_scan_numbers": ion_scan_numbers,
        "ion_scan_intensities": ion_scan_intensities,
    }

    if config.ms1_flag and ms1_pattern:
        result["precursor_intensities"] = ms1_pattern

    return result
