"""
CSV export module for fragment patterns
"""

import csv
import os
from pathlib import Path
from typing import Any, Dict

import pandas as pd


def export_to_csv(
    mzml_file: str, fragment_results: Dict[str, Dict[str, Any]], output_dir: str, mode: str = "dia"
) -> str:
    """
    Export fragment analysis results to CSV

    Returns:
        csv_path: Path to the created CSV file
    """
    # Create output filename
    mzml_name = Path(mzml_file).stem
    csv_filename = f"topAll_{mzml_name}_fragment_pattern.csv"
    csv_path = os.path.join(output_dir, csv_filename)

    # Ensure output directory exists
    os.makedirs(output_dir, exist_ok=True)

    # Export common columns
    _export_common_columns(fragment_results, csv_path)

    # Add DIA-specific columns if needed
    if mode == "dia":
        _add_dia_scan_info(fragment_results, csv_path)

    return csv_path


def _export_common_columns(fragment_results: Dict[str, Dict[str, Any]], csv_path: str):
    """Export common columns (DDA/DIA compatible)"""
    with open(csv_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["precursor_id", "ion_index", "ion_mofz", "ion_intensity", "ion_label"])

        for precursor_id, result in fragment_results.items():
            ions = result.get("ions", [])
            if not ions:
                continue

            # Extract ion information
            ion_indices = []
            ion_mzs = []
            ion_intensities = []
            ion_labels = []

            for intensity, mz, label, ion_index in ions:
                ion_indices.append(str(ion_index))
                ion_mzs.append(f"{mz:.4f}")
                ion_intensities.append(f"{intensity:.2f}")
                ion_labels.append(label)

            writer.writerow(
                [
                    precursor_id,
                    ",".join(ion_indices),
                    ",".join(ion_mzs),
                    ",".join(ion_intensities),
                    ",".join(ion_labels),
                ]
            )


def _add_dia_scan_info(fragment_results: Dict[str, Dict[str, Any]], csv_path: str):
    """Add DIA-specific scan information columns"""
    # Read existing CSV
    df = pd.read_csv(csv_path)

    # Add new columns
    df["scan_numbers"] = ""
    df["scan_total_intensities"] = ""
    df["ion_scan_numbers"] = ""
    df["ion_scan_intensities"] = ""
    df["precursor_intensity"] = ""

    # Fill scan information
    for idx, (precursor_id, result) in enumerate(fragment_results.items()):
        if idx >= len(df):  # Safety check
            break

        scan_numbers = result.get("scan_numbers", [])
        scan_total_intensities = result.get("scan_total_intensities", [])
        ion_scan_numbers = result.get("ion_scan_numbers", {})
        ion_scan_intensities = result.get("ion_scan_intensities", {})
        precursor_intensities = result.get("precursor_intensities", [])

        # Get ion indices from ions data
        ions = result.get("ions", [])
        ion_indices = [str(ion[3]) for ion in ions]  # ion_index is 4th element

        # Build scan number/intensity strings for each ion
        ion_scan_numbers_strs = []
        ion_scan_intensities_strs = []

        for ion_index in ion_indices:
            ion_idx = int(ion_index)
            scans = ion_scan_numbers.get(ion_idx, [])
            scan_ints = ion_scan_intensities.get(ion_idx, [])

            ion_scan_numbers_strs.append(",".join(map(str, scans)))
            ion_scan_intensities_strs.append(",".join(f"{x:.2f}" for x in scan_ints))

        # Update DataFrame
        df.loc[idx, "scan_numbers"] = "|".join(map(str, scan_numbers))
        df.loc[idx, "scan_total_intensities"] = "|".join(f"{x:.2f}" for x in scan_total_intensities)
        df.loc[idx, "ion_scan_numbers"] = ";".join(ion_scan_numbers_strs)
        df.loc[idx, "ion_scan_intensities"] = ";".join(ion_scan_intensities_strs)
        df.loc[idx, "precursor_intensity"] = ";".join(f"{x:.2f}" for x in precursor_intensities)

    # Save updated CSV
    scaninfo_path = csv_path.replace(".csv", ".scaninfo.csv")
    df.to_csv(scaninfo_path, index=False)

    return scaninfo_path
