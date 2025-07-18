import argparse
import csv
import os
from parser.psm_diann import DIANNParser
from parser.psm_msfragger import MSFraggerParser
from parser.psm_sagepro import SageProParser

import pandas as pd
from pipeline.dda_pipeline import run_pipeline as run_dda
from pipeline.dia_pipeline import run_pipeline as run_dia


def export_fragment_patterns_common(res: dict, output_dir: str = "."):
    """
    Save fragment pattern summaries per mzML file into a CSV.
    DDA/DIA 공통 컬럼만 저장.
    """
    os.makedirs(output_dir, exist_ok=True)
    for mzml_name, precursor_dict in res.items():
        filename = os.path.splitext(os.path.basename(mzml_name))[0]
        csv_path = os.path.join(output_dir, f"topAll_{filename}_fragment_pattern.csv")
        with open(csv_path, mode="w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["precursor_id", "ion_index", "ion_mofz", "ion_intensity", "ion_label"])
            for precursor_id, ion_entries in precursor_dict.items():
                ion_indices, ion_mofz, ion_intensities, ion_labels = [], [], [], []
                for intensity, mofz, label, ion_index in (
                    ion_entries if isinstance(ion_entries, list) else ion_entries.get("ions", [])
                ):
                    ion_indices.append(str(ion_index))
                    ion_mofz.append(f"{mofz:.4f}")
                    ion_intensities.append(f"{intensity:.2f}")
                    ion_labels.append(label)
                writer.writerow(
                    [
                        precursor_id,
                        ",".join(ion_indices),
                        ",".join(ion_mofz),
                        ",".join(ion_intensities),
                        ",".join(ion_labels),
                    ]
                )
        print(f"Saved: {csv_path}")


def add_scaninfo_to_csv(res: dict, output_dir: str = "."):
    """
    DIA용: 공통 CSV에 scaninfo 컬럼을 pandas로 추가.
    """
    for mzml_name, precursor_dict in res.items():
        filename = os.path.splitext(os.path.basename(mzml_name))[0]
        csv_path = os.path.join(output_dir, f"topAll_{filename}_fragment_pattern.csv")
        df = pd.read_csv(csv_path)
        df["scan_numbers"] = ""
        df["scan_total_intensities"] = ""
        df["ion_scan_numbers"] = ""
        df["ion_scan_intensities"] = ""
        for idx, (precursor_id, info) in enumerate(precursor_dict.items()):
            scan_numbers = info.get("scan_numbers", [])
            scan_total_intensities = info.get("scan_total_intensities", [])
            ion_scan_numbers = info.get("ion_scan_numbers", {})
            ion_scan_intensities = info.get("ion_scan_intensities", {})
            precursor_intensity = info.get("precursor_intensities", {})
            ion_entries = info.get("ions", [])
            ion_indices = [str(ion_index) for _, _, _, ion_index in ion_entries]
            ion_scan_numbers_strs = []
            ion_scan_intensities_strs = []
            for ion_index in ion_indices:
                scans = ion_scan_numbers.get(int(ion_index), [])
                scan_ints = ion_scan_intensities.get(int(ion_index), [])
                ion_scan_numbers_strs.append(",".join(map(str, scans)))
                ion_scan_intensities_strs.append(",".join(f"{x:.2f}" for x in scan_ints))
            df.loc[idx, "scan_numbers"] = "|".join(map(str, scan_numbers))
            df.loc[idx, "scan_total_intensities"] = "|".join(str(x) for x in scan_total_intensities)
            df.loc[idx, "ion_scan_numbers"] = ";".join(ion_scan_numbers_strs)
            df.loc[idx, "ion_scan_intensities"] = ";".join(ion_scan_intensities_strs)
            df.loc[idx, "precursor_intensity"] = ";".join(
                f"{precursor_intensity}" for precursor_intensity in precursor_intensity
            )
        df.to_csv(f"{csv_path}.scaninfo.csv", index=False)
        print(f"Updated with scaninfo: {csv_path}")


def get_parser_cls(search_engine: str):
    match search_engine.lower():
        case "diann":
            return DIANNParser
        case "msfragger":
            return MSFraggerParser
        case "sagepro":
            return SageProParser
        case _:  # TODO: msgf+, sagepro, ...
            raise ValueError(f"Unsupported search engine: {search_engine}")


def main():
    parser = argparse.ArgumentParser(description="Fragment pattern extractor")
    parser.add_argument("--mode", choices=["dda", "dia"], required=True, help="Analysis mode")
    parser.add_argument("--psm", required=True, help="Path to PSM file")
    parser.add_argument("--mzml", required=True, help="Path to mzML file")
    parser.add_argument("--engine", choices=["diann", "msfragger", "sagepro"], required=True, help="Search engine type")
    parser.add_argument("--rt_tol", type=float, default=0.25, help="RT tolerance")
    parser.add_argument("--core", type=int, help="core to use for multiproc.", required=True)
    parser.add_argument("--output_dir", default=".", help="Directory to save output CSV files")

    args = parser.parse_args()
    psm_parser_cls = get_parser_cls(args.engine)

    outdir = args.output_dir
    if not os.path.exists(outdir):
        os.makedirs(outdir)

    if args.mode == "dda":
        result = run_dda(psm_parser_cls, args.psm, args.mzml, args.rt_tol, args.core)
        print("Processing complete. export to csv:")
        export_fragment_patterns_common(result, output_dir=args.output_dir)
    else:
        result = run_dia(psm_parser_cls, args.psm, args.mzml, args.rt_tol, args.core)
        print("Processing complete. export to csv:")
        export_fragment_patterns_common(result, output_dir=args.output_dir)
        add_scaninfo_to_csv(result, output_dir=args.output_dir)

    # print(result)  # or save to file if needed


if __name__ == "__main__":
    main()
