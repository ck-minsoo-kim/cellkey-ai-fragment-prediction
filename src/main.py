import argparse
import csv
import os
from parser.psm_diann import DIANNParser
from parser.psm_msfragger import MSFraggerParser

from pipeline.dda_pipeline import run_pipeline as run_dda
from pipeline.dia_pipeline import run_pipeline as run_dia


def export_fragment_patterns_as_lists(res: dict, output_dir: str = "."):
    """
    Save fragment pattern summaries per mzML file into a CSV.

    Each row contains:
    precursor_id, list of ion_index, list of ion_mofz, list of ion_intensity, list of ion_label

    Args:
        res (dict): Output from `fragment_summation`, structured as:
                    { mzml_name: { precursor_id: List of [intensity, mofz, label, ion_index] } }
        output_dir (str): Directory to save CSV files.
    """
    """
    Save fragment pattern summaries per mzML file into a CSV.
    
    Each row contains:
    precursor_id, comma-separated ion_index, ion_mofz, ion_intensity, ion_label
    
    Args:
        res (dict): Output from `fragment_summation`, structured as:
                    { mzml_name: { precursor_id: List of [intensity, mofz, label, ion_index] } }
        output_dir (str): Directory to save CSV files.
    """
    os.makedirs(output_dir, exist_ok=True)

    for mzml_name, precursor_dict in res.items():
        filename = os.path.splitext(os.path.basename(mzml_name))[0]
        csv_path = os.path.join(output_dir, f"topAll_{filename}_fragment_pattern.csv")

        with open(csv_path, mode="w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["precursor_id", "ion_index", "ion_mofz", "ion_intensity", "ion_label"])

            for precursor_id, ion_entries in precursor_dict.items():
                ion_indices = []
                ion_mofz = []
                ion_intensities = []
                ion_labels = []

                for intensity, mofz, label, ion_index in ion_entries:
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


def export_fragment_patterns(res: dict, output_dir: str = "."):
    """
    Save the fragment pattern summary as CSV files.

    Each file corresponds to one mzML file and contains rows with:
    precursor_id, ion_index, ion_mofz, ion_intensity, ion_label

    Args:
        res (dict): Output from `fragment_summation`, structured as:
                    { mzml_name: { precursor_id: List of [intensity, mofz, label, ion_index] } }
        output_dir (str): Directory to save CSV files. Default is current directory.
    """
    os.makedirs(output_dir, exist_ok=True)

    for mzml_name, precursor_dict in res.items():
        filename = os.path.splitext(os.path.basename(mzml_name))[0]
        csv_path = os.path.join(output_dir, f"top5_{filename}_fragment_pattern.csv")

        with open(csv_path, mode="w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["precursor_id", "ion_index", "ion_mofz", "ion_intensity", "ion_label"])

            for precursor_id, ion_entries in precursor_dict.items():
                for intensity, mofz, label, ion_index in ion_entries:
                    writer.writerow([precursor_id, ion_index, mofz, intensity, label])

        print(f"Saved: {csv_path}")


def get_parser_cls(search_engine: str):
    match search_engine.lower():
        case "diann":
            return DIANNParser
        case "msfragger":
            return MSFraggerParser
        case _:  # TODO: msgf+, sagepro, ...
            raise ValueError(f"Unsupported search engine: {search_engine}")


def main():
    parser = argparse.ArgumentParser(description="Fragment pattern extractor")
    parser.add_argument("--mode", choices=["dda", "dia"], required=True, help="Analysis mode")
    parser.add_argument("--psm", required=True, help="Path to PSM file")
    parser.add_argument("--mzml", required=True, help="Path to mzML file")
    parser.add_argument("--engine", choices=["diann", "msfragger"], required=True, help="Search engine type")
    parser.add_argument("--core", type=int, help="core to use for multiproc.", required=True)

    args = parser.parse_args()
    psm_parser_cls = get_parser_cls(args.engine)

    if args.mode == "dda":
        result = run_dda(psm_parser_cls, args.psm, args.mzml, args.core)
    else:
        result = run_dia(psm_parser_cls, args.psm, args.mzml, args.core)

    print("Processing complete. export to csv:")
    export_fragment_patterns_as_lists(result)
    # print(result)  # or save to file if needed


if __name__ == "__main__":
    main()
