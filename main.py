from pathlib import Path

import cptac_handler
import utils


@utils.timeit_decorator
def cptac_run(working_dir: str, engine: str):
    """run cptac data processing pipeline, this takes cptac dir and find all psms and all mzmls.
    and this gather all peptide and fragments pattern and merge them as certain method(now just takes hiest psm_score)

    Args:
        working_dir (str): target dir which contains proteom psm and mzmls
        engine (str): psm file format pointer MSGF or MSFragger. (MSFRagger need to be preprocessed for this.)
    """
    working_dir = Path(working_dir)

    score_col = ""
    if engine == "MSGF":
        score_col = "MSGFScore"
    elif engine == "MSFragger":  # this is created for test and future usage. CPTAC has no MSFRAGGER result (only MSGF)
        utils.handling_msfragger(working_dir)  # makes sure that psm and mzml files have same name
        score_col = "Hyperscore"
    else:
        raise "wrong engine"  # not likely raised because argparser controls this

    psm_files = list(working_dir.rglob("*.psm"))
    mzml_files = list(working_dir.rglob("*.mzML*"))  # mzML or mzML.gz

    frag_patterns_with_no_dups = cptac_handler.processing_multi_sample(psm_files, mzml_files, score_col)

    out_file_path = Path(f"{working_dir}/{working_dir.name}_fragment_pattern.csv")
    utils.write_result_for_NIA(frag_patterns_with_no_dups, out_file_path)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Process a directory path.")

    # 디렉토리 경로를 인자로 받습니다.
    parser.add_argument("dir", type=str, help="The directory path to process")
    parser.add_argument(
        "--engine", required=True, choices=["MSGF", "MSFragger"], help="Search engine to use (MSGF or MSFragger)"
    )

    args = parser.parse_args()

    cptac_run(args.dir, args.engine)
