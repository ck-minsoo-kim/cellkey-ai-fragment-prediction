"""
mzML file processing module
"""

import os
import pickle
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pymzml
from intervaltree import IntervalTree

from ..config import ProcessingConfig


def build_interest_rt_tree(psm_data: List[Dict], rt_tol: float) -> IntervalTree:
    """Build interval tree for retention time windows of interest"""
    tree = IntervalTree()
    for psm in psm_data:
        rt = float(psm["rt"])
        tree[rt - rt_tol : rt + rt_tol] = psm
    return tree


def process_mzml_file(mzml_path: str, psm_data: List[Dict], config: ProcessingConfig) -> Dict[str, List[Tuple]]:
    """
    Process single mzML file and extract fragment patterns

    Returns:
        precursor_data: {precursor_id: [scan_tuples]}
    """
    mzml_path = Path(mzml_path)
    base_name = mzml_path.stem
    cache_path = Path(config.cache_dir) / f"{base_name}.pkl"

    # Check cache first
    if cache_path.exists() and not config.brute_force:
        with open(cache_path, "rb") as f:
            return pickle.load(f)

    # Build RT interest tree
    rt_tree = build_interest_rt_tree(psm_data, config.rt_tol)

    # Process mzML file
    precursor_data = {}

    try:
        with pymzml.run.Reader(str(mzml_path)) as reader:
            for spectrum in reader:
                if spectrum.ms_level != 2:
                    continue

                # Extract spectrum data
                scan_num = spectrum.index
                rt = spectrum.scan_time_in_minutes()
                mz_array = spectrum.mz
                intensity_array = spectrum.i

                if len(mz_array) == 0:
                    continue

                # Get isolation window info
                isolation_info = _extract_isolation_info(spectrum)
                if not isolation_info:
                    continue

                isolation_mz, isolation_width = isolation_info

                # Find overlapping PSMs
                overlapping_psms = list(rt_tree[rt])
                if not overlapping_psms:
                    continue

                # Filter PSMs within isolation window
                valid_psms = []
                for interval in overlapping_psms:
                    psm = interval.data
                    precursor_mz = float(psm["precursor_mz"])
                    if abs(precursor_mz - isolation_mz) <= isolation_width / 2:
                        valid_psms.append(psm)

                if not valid_psms:
                    continue

                # Group by precursor ID
                for psm in valid_psms:
                    precursor_id = psm["id"]
                    if precursor_id not in precursor_data:
                        precursor_data[precursor_id] = []

                    # Create scan tuple
                    scan_tuple = (
                        scan_num,  # 0: scan number
                        intensity_array,  # 1: intensity array
                        mz_array,  # 2: m/z array
                        isolation_mz,  # 3: isolation m/z
                        rt,  # 4: retention time
                        psm,  # 5: PSM info
                        1.0,  # 6: intensity ratio (placeholder)
                        isolation_width,  # 7: isolation width
                        len(valid_psms),  # 8: shared precursor count
                        [p["id"] for p in valid_psms],  # 9: shared precursor IDs
                    )

                    precursor_data[precursor_id].append(scan_tuple)

    except Exception as e:
        print(f"[ERROR] Failed to process {mzml_path}: {e}")
        return {}

    # Save to cache
    os.makedirs(config.cache_dir, exist_ok=True)
    with open(cache_path, "wb") as f:
        pickle.dump(precursor_data, f, protocol=pickle.HIGHEST_PROTOCOL)

    return precursor_data


def _extract_isolation_info(spectrum) -> Tuple[float, float]:
    """Extract isolation m/z and width from spectrum"""
    try:
        # Try to get isolation window info
        isolation_mz = None
        isolation_width = None

        # Look for isolation window in spectrum metadata
        for key, value in spectrum.params.items():
            if "isolation window target m/z" in key.lower():
                isolation_mz = float(value)
            elif "isolation window" in key.lower() and "width" in key.lower():
                isolation_width = float(value)

        # Fallback: use precursor m/z if available
        if isolation_mz is None and hasattr(spectrum, "selected_precursors"):
            if spectrum.selected_precursors:
                isolation_mz = spectrum.selected_precursors[0]["mz"]

        # Default width if not found
        if isolation_width is None:
            isolation_width = 25.0  # Default 25 Da window

        if isolation_mz is None:
            return None

        return isolation_mz, isolation_width

    except Exception:
        return None
