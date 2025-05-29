import csv
from datetime import datetime
from multiprocessing import Pool
from pathlib import Path

import pymzml
from tqdm import tqdm


def process_mzml_file_to_temp(mzml_file: Path, temp_dir: Path):
    """
    Process a single mzML file and write results to a temporary CSV file.

    Args:
        mzml_file (Path): Path to the mzML file.
        temp_dir (Path): Path to the temporary directory for storing results.
    """
    temp_file = temp_dir / f"{mzml_file.stem}_temp.csv"
    with open(temp_file, mode="w", newline="") as csvfile:
        writer = csv.writer(csvfile)
        # Write header
        writer.writerow(
            [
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
        )

        mzml_generator = pymzml.run.Reader(mzml_file)
        for spectrum in tqdm(mzml_generator, desc=f"Processing {mzml_file.name}"):
            scannum = int(spectrum.ID)  # PEP_SCAN_ID
            intensity = spectrum.i
            mofz = spectrum.mz
            # Write data
            writer.writerow(
                [
                    "",  # Placeholder for ID (to be assigned during merge)
                    "CPTAC_Proteome",  # Placeholder for RSLT_ID
                    mzml_file.name,  # RSLT_FILE_NM
                    scannum,  # PEP_SCAN_ID
                    list(mofz),  # MASS_SPECTRM_MASS_DATA
                    list(intensity),  # MASS_SPECTRM_INTSY_DAT
                    datetime.now().strftime("%Y%m%d"),
                    "",
                    "",
                    "",
                    "",  # Empty placeholders for last 4 columns
                ]
            )


def merge_temp_files(temp_dir: Path, output_file: Path):
    """
    Merge all temporary files in the given directory into the output CSV file.

    Args:
        temp_dir (Path): Path to the temporary directory containing partial results.
        output_file (Path): Path to the final output CSV file.
    """
    with open(output_file, mode="w", newline="") as csvfile:
        writer = csv.writer(csvfile)
        # Write header
        writer.writerow(
            [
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
        )

        current_id = 1  # Start ID from 1
        for temp_file in sorted(temp_dir.iterdir())[:100]:
            if temp_file.suffix == ".csv":
                with open(temp_file, mode="r") as infile:
                    reader = csv.reader(infile)
                    next(reader)  # Skip header
                    for row in reader:
                        row[0] = current_id  # Assign global ID
                        writer.writerow(row)
                        current_id += 1


def parallel_process_mzml_with_temp(mzml_files, output_file, temp_dir, num_workers=4):
    """
    Process multiple mzML files in parallel and merge results using temporary files.

    Args:
        mzml_files (list): List of mzML file paths.
        output_file (Path): Path to the output CSV file.
        temp_dir (Path): Path to the temporary directory.
        num_workers (int): Number of parallel workers.
    """
    # Create temporary directory
    temp_dir.mkdir(parents=True, exist_ok=True)

    # Process mzML files in parallel
    with Pool(processes=num_workers) as pool:
        pool.starmap(process_mzml_file_to_temp, [(mzml_file, temp_dir) for mzml_file in mzml_files])

    # Merge temporary files into final output
    merge_temp_files(temp_dir, output_file)

    # Clean up temporary files
    for temp_file in temp_dir.iterdir():
        temp_file.unlink()


if __name__ == "__main__":
    import os
    import sys

    working_dir = Path(sys.argv[1])
    # 입력 파일 리스트
    input_files = list(working_dir.rglob("*.mzML*"))[:100]

    # 출력 파일 경로
    output_csv = Path(f"{working_dir}/{working_dir.name}_fragment_pattern.csv")

    # 임시 디렉터리 설정
    temp_dir = Path(f"{working_dir}/tempresults")
    # 병렬 처리 작업자 수 설정 (CPU 코어 수 기반으로 조정 가능)
    TOTAL_CORES = os.cpu_count()
    # Set the number of cores to use (leave 4 cores)
    MAX_WORKER = max(1, TOTAL_CORES - 4)

    # 병렬 mzML 처리 및 결과 병합
    # parallel_process_mzml_with_temp(input_files, output_csv, temp_dir, MAX_WORKER)

    merge_temp_files(temp_dir, output_csv)

    print(f"Processing complete! Results saved to {output_csv}")
