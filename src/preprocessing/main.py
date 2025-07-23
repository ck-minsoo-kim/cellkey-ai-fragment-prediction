import csv
import os
import sys
from pathlib import Path

# Add the current directory to Python path for imports
current_dir = Path(__file__).parent
sys.path.insert(0, str(current_dir))

from parser.psm_diann import DIANNParser
from parser.psm_msfragger import MSFraggerParser
from parser.psm_sagepro import SageProParser

import pandas as pd
from config import create_parser, load_config_from_args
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
    try:
        parser = create_parser()
        args = parser.parse_args()

        # Config 객체 생성 및 시스템 정보 출력
        config = load_config_from_args(args)
        config.print_system_info()

        psm_parser_cls = get_parser_cls(config.engine)

        outdir = config.output_dir
        if not os.path.exists(outdir):
            os.makedirs(outdir)

        if config.mode == "dda":
            result = run_dda(psm_parser_cls, config.psm_path, config.mzml_dir, config.rt_tol, config.n_cpu)
            print("Processing complete. export to csv:")
            export_fragment_patterns_common(result, output_dir=config.output_dir)
        else:
            result = run_dia(
                psm_parser_cls, config.psm_path, config.mzml_dir, config.rt_tol, config.n_cpu, config.brute_force
            )
            print("Processing complete. export to csv:")
            export_fragment_patterns_common(result, output_dir=config.output_dir)
            add_scaninfo_to_csv(result, output_dir=config.output_dir)

        # print(result)  # or save to file if needed
    except Exception as e:
        import traceback

        print(f"[ERROR] Main processing failed: {str(e)}")
        print(f"[ERROR] Traceback: {traceback.format_exc()}")
        raise


if __name__ == "__main__":
    main()
