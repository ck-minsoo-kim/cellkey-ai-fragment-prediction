import concurrent.futures
import os
from pathlib import Path

import ion_calculator
import pymzml
import utils
from tqdm import tqdm

# get all core number from system for multi-processing
TOTAL_CORES = os.cpu_count()
# Set the number of cores to use (leave 4 cores)
MAX_WORKER = max(1, TOTAL_CORES - 4)


@utils.timeit_decorator
def psm_reader(psm_file: Path, score_col="MSGFScore") -> dict:
    """read psm file and retrive dict for scannum_manner

    Args:
        psm_file (Path): psm file path

    Returns:
        dict: gather all peptide, charge, psm_scores for each scannumber
            ex.> {scannumber: {"peptides": list(), "charges": list(), "psm_scores": list()}}
    """
    res = dict()

    with open(psm_file) as fh:
        col = list()
        for line in tqdm(fh, desc="### read psm file"):
            split_line = line.strip().split("\t")
            if not col:
                col = split_line
                continue
            row = dict(zip(col, split_line))

            peptide = row["PeptideSequence"]
            scannumber = int(row["ScanNum"])
            charge = row["OriginalCharge"]
            psm_score = float(row[score_col])  # MSGFScore for MSGF, Hyperscore for MSFragger

            if scannumber not in res:
                res[scannumber] = {"peptides": list(), "charges": list(), "psm_scores": list()}

            res[scannumber]["peptides"].append(peptide)
            res[scannumber]["charges"].append(charge)
            res[scannumber]["psm_scores"].append(psm_score)

    return res


@utils.timeit_decorator
def mzml_reader(mzml_file: Path, interested_scannum: set) -> dict:
    """read mzml file and retrive dict for scannum manner

    Args:
        mzml_file (Path): mzml file path
        interested_scannum (set): interested scannumber (from psm)

    Returns:
        dict: gather mz and intensity for given scan
            ex.> {scannum: {"intensity": list(), "mofz": list()}}
    """
    res = dict()

    mzml_generator = pymzml.run.Reader(mzml_file)
    for spectrum in tqdm(mzml_generator, desc="### read mzml file"):
        scannum = int(spectrum.ID)
        intensity = spectrum.i
        mofz = spectrum.mz

        if scannum not in interested_scannum:
            continue

        if scannum not in res:
            res[scannum] = dict()
        res[scannum]["intensity"] = intensity
        res[scannum]["mofz"] = mofz

    return res


@utils.timeit_decorator
def processing_one_sample(psm_info: dict, mzml_info: dict, mzml_name: str, check_draw=False) -> list:
    """takes psm and mzml info and process data generation steps
    step1. calculate theoretical ion mass from given peptide
    step2. match ion mass with observed scan (psm matched scan)
    stem3. takes matched peak information from scan

    Args:
        psm_info (dict): psm reader info (scannum: seqeunce, charge, score)
        mzml_info (dict): mzml reader info {scnanum: mz array, intensity array}
        check_draw (bool, optional): debugging function This draw png with calcaultated ions and observed scan.
                                        Defaults to False.

    Returns:
        list: peptide fragmentation results from one pair of data
            ex. [[peptide, charge, score, fragment_info, fragment_intensity], ...]
    """
    res = list()

    for scannumber in psm_info.keys():
        peptides = psm_info[scannumber]["peptides"]
        charges = psm_info[scannumber]["charges"]
        psm_scores = psm_info[scannumber]["psm_scores"]

        observed_scan_mz = mzml_info[scannumber]["mofz"]
        observed_intensity = mzml_info[scannumber]["intensity"]

        if observed_intensity.size == 0:  # no peaks for this scan
            continue

        for peptide_index in range(len(peptides)):
            peptide = peptides[peptide_index]
            charge = charges[peptide_index]
            psm_score = psm_scores[peptide_index]

            aa_sequence, sequence_mass = ion_calculator.get_sequence_mass(peptide)

            # step 1. calculate theoretical ion mass
            bion_info, bion_mass = ion_calculator.ion_calculator(aa_sequence, sequence_mass, ion_type="b")
            yion_info, yion_mass = ion_calculator.ion_calculator(aa_sequence, sequence_mass, ion_type="y")

            # step 2. Match ion mass with observed scan
            matched_bion_idxs, matched_b_peak_idxs = ion_calculator.find_ion_on_fragments(bion_mass, observed_scan_mz)
            matched_yion_idxs, matched_y_peak_idxs = ion_calculator.find_ion_on_fragments(yion_mass, observed_scan_mz)

            # step 3. takes matched peak information from scan
            b_ion_intensities = [0.0] * len(bion_info)
            y_ion_intensities = [0.0] * len(yion_info)

            for i, match_index in enumerate(matched_bion_idxs):
                b_ion_intensities[match_index] = observed_intensity[matched_b_peak_idxs[i]]
            for i, match_index in enumerate(matched_yion_idxs):
                y_ion_intensities[match_index] = observed_intensity[matched_y_peak_idxs[i]]

            all_ions = yion_info + bion_info
            all_ions_intensities = y_ion_intensities + b_ion_intensities
            all_ions_intensities = [str(item) for item in all_ions_intensities]

            all_ion_mass = bion_mass + yion_mass
            all_ion_mass = sorted(all_ion_mass)
            all_ion_mass = [str(i) for i in all_ion_mass]

            aa_sequence = "".join(aa_sequence)
            res.append(
                [
                    aa_sequence,
                    charge,
                    psm_score,
                    ";".join(all_ions),
                    ";".join(all_ion_mass),
                    ";".join(all_ions_intensities),
                    str(scannumber),
                    str(mzml_name).split("/")[-1],
                ]
            )

            # this is for debugging. manual eyetest.
            if check_draw:
                ion_calculator.draw_spectrum_and_ions(
                    observed_scan_mz,
                    observed_intensity,
                    bion_mass,
                    bion_info,
                    yion_mass,
                    yion_info,
                    f"./figs/0_{aa_sequence}_{charge}_{psm_score}.png",
                )

    return res


@utils.timeit_decorator
def process_sample_broker(psm_name: str, psm_path: Path, mzml_to_path: dict, score_col="MSGFScore") -> list:
    """Multiprocessing broker function

    Args:
        psm_name (str): target psm file name
        psm_path (Path): target psm file path
        mzml_to_path (dict): mzml name to mzml path
        score_col (str, optional): search engine distinguisher. Defaults to "MSGFScore".

    Returns:
        list: peptide fragmentation results from one pair of data
            ex. [[peptide, charge, score, fragment_info, fragment_intensity], ...]
    """
    psm_info = psm_reader(psm_path, score_col)
    mzml_info = mzml_reader(mzml_to_path[psm_name], set(psm_info.keys()))
    file_res = processing_one_sample(psm_info, mzml_info, mzml_to_path[psm_name])

    if not file_res:
        print("no file data", psm_name)

    return file_res


def mzml_maker(mzml_file: Path) -> dict:
    res = list()

    mzml_generator = pymzml.run.Reader(mzml_file)
    for spectrum in tqdm(mzml_generator, desc="### read mzml file"):
        scannum = int(spectrum.ID)
        intensity = spectrum.i
        mofz = spectrum.mz

        res.append(["", "", "", "", list(mofz), list(intensity), scannum, str(mzml_file).split("/")[-1]])

        # if scannum not in res:
        #     res[scannum] = dict()
        # res[scannum]["intensity"] = intensity
        # res[scannum]["mofz"] = mofz

    return res


def process_sample_broker_mzmlonly(psm_name: str, psm_path: Path, mzml_to_path: dict, score_col="MSGFScore") -> list:
    """Multiprocessing broker function

    Args:
        psm_name (str): target psm file name
        psm_path (Path): target psm file path
        mzml_to_path (dict): mzml name to mzml path
        score_col (str, optional): search engine distinguisher. Defaults to "MSGFScore".

    Returns:
        list: peptide fragmentation results from one pair of data
            ex. [[peptide, charge, score, fragment_info, fragment_intensity], ...]
    """
    file_res = mzml_maker(mzml_to_path[psm_name])

    if not file_res:
        print("no file data", psm_name)

    return file_res


@utils.timeit_decorator
def process_multi_parallel(psms_to_path: dict, mzml_to_path: dict, score_col="MSGFScore") -> list:
    """Using multi processing (use [all cpu core - 4] cores)

    Args:
        psms_to_path (dict): psm name to psm path
        mzml_to_path (dict): mzml name to mzml path
        score_col (str, optional): search engine distinguisher. Defaults to "MSGFScore".

    Returns:
        list: peptide fragmentation results from all pairs of data
            ex. [[peptide, charge, score, fragment_info, fragment_intensity], ...]
    """
    total_res = list()
    with concurrent.futures.ProcessPoolExecutor(max_workers=MAX_WORKER) as executor:
        # psms_to_path 사전의 항목들을 병렬로 처리
        futures = [
            executor.submit(process_sample_broker_mzmlonly, psm_name, psm_path, mzml_to_path, score_col)
            for psm_name, psm_path in psms_to_path.items()
        ]

        # 처리 결과 수집
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            if not result:  # 빈 리스트인지 확인
                print(f"Empty result for psm_name: {futures[future]}")
            total_res += result

    return total_res


@utils.timeit_decorator
def processing_multi_sample(psm_pathes: list, mzml_pathes: list, score_col="MSGFScore") -> dict:
    """processing multiple psm and mzml pairs with multi-processing.
    and this drop duplications with lefting highest score for each peptide-charge pair data.
    (This drop mechanism would be updated in near future)

    Args:
        psm_pathes (list): all psm pathes
        mzml_pathes (list): all mzml pathes (matched with psm file with name)
        score_col (str, optional): score column distinguisher MSGFSCore(MSGF) or Hyperscore(msfragger).
                                    Defaults to "MSGFScore".

    Returns:
        dict: peptide fragmentation results data for drop duplication
            {"peptide-charge": {score: float, row: [peptide, charge, score, fragment_info, fragment_intensity]}}
    """

    psms_to_path = utils.name_to_path(psm_pathes[:3])
    mzml_to_path = utils.name_to_path(mzml_pathes)

    print(f"Process total {len(psms_to_path)} sets of files")
    for name in psms_to_path:
        print(name)
        print(psms_to_path[name])
        print(mzml_to_path[name])

    total_res = process_multi_parallel(psms_to_path, mzml_to_path, score_col)

    return total_res

    drop_dup_res = dict()
    for row in total_res:
        key = f"{row[0]}-{row[1]}"
        if key not in drop_dup_res:
            drop_dup_res[key] = {"score": -9999, "row": list()}
        if not row:
            print("what the fuck", row)
        if drop_dup_res[key]["score"] < row[2]:
            drop_dup_res[key]["score"] = row[2]
            drop_dup_res[key]["row"] = row
    return drop_dup_res
