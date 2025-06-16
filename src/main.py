import argparse
from parser.psm_diann import DIANNParser
from parser.psm_msfragger import MSFraggerParser

from pipeline.dda_pipeline import run_pipeline as run_dda
from pipeline.dia_pipeline import run_pipeline as run_dia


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

    args = parser.parse_args()
    psm_parser_cls = get_parser_cls(args.engine)

    if args.mode == "dda":
        result = run_dda(psm_parser_cls, args.psm, args.mzml)
    else:
        result = run_dia(psm_parser_cls, args.psm, args.mzml)

    print("Processing complete. First 3 entries:")
    print(result[:3])  # or save to file if needed


if __name__ == "__main__":
    main()
