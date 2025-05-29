import functools
import time
import timeit
from datetime import datetime
from pathlib import Path

import pandas as pd
from mass_info import MSFRAGGER_MODIFICATIONS


def timeit_decorator(func):
    """simple timeit decorator to track function process time"""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        start_real_time = time.time()
        start_cpu_time = timeit.default_timer()

        result = func(*args, **kwargs)

        end_real_time = time.time()
        end_cpu_time = timeit.default_timer()

        real_time_elapsed = end_real_time - start_real_time
        cpu_time_elapsed = end_cpu_time - start_cpu_time

        print(f"Function '{func.__name__}'")
        print(f"  Real Time: {real_time_elapsed:.6f} seconds")
        print(f"  CPU Time: {cpu_time_elapsed:.6f} seconds")

        return result

    return wrapper


@timeit_decorator
def name_to_path(pathes: list[Path]) -> dict:
    """retrive {name: path} dict

    Args:
        pathes (list[Path]): list of path (psm or mzml)

    Returns:
        dict: {name: path}
    """
    res = dict()

    for filepath in pathes:
        stem = filepath.stem.split(".")[0]
        res[stem] = filepath

    return res


@timeit_decorator
def write_result(res: dict, out_path: Path):
    """Write result for process_multi_parallel output dict
    using res.values()["row"] to write new lines of new file

    Args:
        res (dict): process_multi_parallel output dict
            ex. {"peptide-charge": {score: float, row: [peptide, charge, score, fragment_info, fragment_intensity]}}
        out_path (Path): output file path
    """
    new_lines = list()
    for value in res.values():
        row = [str(item) for item in value["row"]]
        line = ",".join(row)
        if not line:
            print("novalue", value)
            continue
        new_lines.append(line)

    new_lines = sorted(new_lines)
    with open(out_path, "w") as w_fh:
        w_fh.write("peptide_sequence,charge,psm_score,fragment_ions,fragment_mass,fragment_intensity\n")
        for line in new_lines:
            w_fh.write(f"{line}\n")


def write_result_for_NIA(res: dict, out_path: Path):
    new_lines = list()
    col = [
        "ID",
        "RSLT_ID",
        "RSLT_FILE_NM",
        "PEP_SCAN_ID",
        "MASS_SPECTRM_MASS_DATA",
        "MASS_SPECTRM_INTSY_DAT",
        "CRTN_YM",
        "UPDATE_YM",
        "ESB_TX_I",
        "ESB_STATE_C",
        "ESB_TIME",
    ]
    id = 1
    date = datetime.now().strftime("%Y%m%d")
    w_fh = open(out_path, "w")
    w_fh.write(",".join(col))
    w_fh.write("\n")
    for value in res:
        row = [str(item) for item in value]
        # mass = [float(i) for i in row[4].split(";")]
        # intensity = [float(i) for i in row[5].split(";")]
        row = [id, "CPTAC_Proteome", row[-1], row[-2], row[4], row[5], date, "", "", "", ""]
        row = [str(i) for i in row]
        id += 1

        w_fh.write(",".join(row))
        w_fh.write("\n")
        # line = dict(zip(col, row))
        # if not line:
        #     print("novalue", value)
        #     continue
        # new_lines.append(line)

    # pd.DataFrame(new_lines).to_csv(out_path, index=False)

    # new_lines = sorted(new_lines)
    # with open(out_path, "w") as w_fh:
    #     header = ",".join(col)
    #     w_fh.write(f"{header}\n")
    #     for line in new_lines:
    #         w_fh.write(f"{line}\n")


def handling_msfragger(working_dir: Path):
    """modify msfragger psm into MSGF manner. this change psm name for each psm.tsv
    and change column name and delete unused columns

    Args:
        working_dir (Path): MSFragger result dir which could have exp_1/psm.tsv and filename.mzml
    """
    pepxml_files = working_dir.rglob("*.pepXML")  # find name key for subdir psm.tsv

    for pepxml_file in pepxml_files:
        print(f"working on pepxml: {pepxml_file}")
        corresponding_psm_file = pepxml_file.parent / "psm.tsv"
        base_name = pepxml_file.stem

        write_new_psm(corresponding_psm_file, pepxml_file.parent.parent, base_name)


def write_new_psm(psm_file: Path, dir: Path, name: str):
    """takes msfragger psm.tsv and change the columns as MSGF column manner

    Args:
        psm_file (Path): psm file path
        dir (Path): working dir, msfragger result path
        name (str): new psm name which is same as mzml filename
    """
    w_fh = open(f"{dir}/{name}.psm", "w")
    w_fh.write("PeptideSequence\tScanNum\tOriginalCharge\tHyperscore\tPeptideSequenceNomod\n")

    col = []
    with open(psm_file) as fh:
        for line in fh:
            split_line = line.strip().split("\t")
            if not col:
                col = split_line
                continue

            row = dict(zip(col, split_line))

            peptide_no_modi = row["Peptide"]
            peptide_sequence = row["Modified Peptide"]
            if not peptide_sequence:
                peptide_sequence = peptide_no_modi

            peptide_sequence = modification_process(peptide_sequence)

            # Spectrum format: filename.scannum.scannum.charge
            # ex. 20220716_RS60K_top30_HCD30_50cm_temp50_HeLa_200ng_test1_01.02502.02502.2
            split_spectrum_name = row["Spectrum"].split(".")
            scan_number = split_spectrum_name[-2]
            charge = split_spectrum_name[-1]
            psm_score = row["Hyperscore"]

            w_fh.write(f"{peptide_sequence}\t{scan_number}\t{charge}\t{psm_score}\t{peptide_no_modi}\n")


def modification_process(peptide_sequence: str) -> str:
    """change modification format as MSGF

    Args:
        peptide_sequence (str): MSFRAgger style modification sequence

    Returns:
        str: MSGF style modification sequence
    """
    res = peptide_sequence
    for modification, mass in MSFRAGGER_MODIFICATIONS.items():
        aa = modification[0]
        mass = float(mass)
        res = res.replace(modification, f"{aa}+{mass}")

    res = res.replace("n+", "+")
    return res
