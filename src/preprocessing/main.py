import csv
import glob
import os
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor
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


def export_fragment_patterns_worker(args):
    """
    단일 mzML 파일의 fragment pattern을 CSV로 저장하는 워커 함수
    """
    mzml_name, precursor_dict, output_dir, mode = args

    try:
        filename = os.path.splitext(os.path.basename(mzml_name))[0]
        csv_path = os.path.join(output_dir, f"topAll_{filename}_fragment_pattern.csv")

        with open(csv_path, mode="w", newline="") as f:
            writer = csv.writer(f)

            if mode == "dia":
                # DIA 전용 컬럼 (scaninfo 포함)
                writer.writerow(
                    [
                        "precursor_id",
                        "ion_index",
                        "ion_mofz",
                        "ion_intensity",
                        "ion_label",
                        "scan_numbers",
                        "scan_total_intensities",
                        "ion_scan_numbers",
                        "ion_scan_intensities",
                    ]
                )

                for precursor_id, info in precursor_dict.items():
                    scan_numbers = info.get("scan_numbers", [])
                    scan_total_intensities = info.get("scan_total_intensities", [])
                    ion_scan_numbers = info.get("ion_scan_numbers", {})
                    ion_scan_intensities = info.get("ion_scan_intensities", {})
                    ion_entries = info.get("ions", [])

                    ion_indices, ion_mofz, ion_intensities, ion_labels = [], [], [], []
                    ion_scan_numbers_strs, ion_scan_intensities_strs = [], []

                    for intensity, mofz, label, ion_index in ion_entries:
                        ion_indices.append(str(ion_index))
                        ion_mofz.append(f"{mofz:.4f}")
                        ion_intensities.append(f"{intensity:.2f}")
                        ion_labels.append(label)

                        # ion별 scan 정보
                        scans = ion_scan_numbers.get(int(ion_index), [])
                        scan_ints = ion_scan_intensities.get(int(ion_index), [])
                        ion_scan_numbers_strs.append(";".join(map(str, scans)))
                        ion_scan_intensities_strs.append(";".join(map(str, scan_ints)))

                    writer.writerow(
                        [
                            precursor_id,
                            ",".join(ion_indices),
                            ",".join(ion_mofz),
                            ",".join(ion_intensities),
                            ",".join(ion_labels),
                            ",".join(map(str, scan_numbers)),
                            ",".join(map(str, scan_total_intensities)),
                            ",".join(ion_scan_numbers_strs),
                            ",".join(ion_scan_intensities_strs),
                        ]
                    )
            else:
                # DDA 공통 컬럼만
                writer.writerow(["precursor_id", "ion_index", "ion_mofz", "ion_intensity", "ion_label"])

                for precursor_id, ion_entries in precursor_dict.items():
                    ion_indices, ion_mofz, ion_intensities, ion_labels = [], [], [], []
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

        return f"[CSV] Saved: {csv_path}"

    except Exception as e:
        return f"[CSV] Error processing {mzml_name}: {str(e)}"


def export_fragment_patterns_parallel(cache_dir: str, output_dir: str, mode: str = "dia", n_workers: int = 4):
    """
    summation pkl 파일들을 읽어서 병렬로 CSV 출력
    """
    os.makedirs(output_dir, exist_ok=True)

    # summation pkl 파일들 찾기
    summation_pkl_files = glob.glob(os.path.join(cache_dir, "*_summation.pkl"))

    if not summation_pkl_files:
        print("[CSV] No summation pkl files found")
        return

    print(f"[CSV] Found {len(summation_pkl_files)} summation pkl files")

    # 각 pkl 파일에서 데이터 로드하여 작업 목록 생성
    tasks = []
    for pkl_file in summation_pkl_files:
        try:
            with open(pkl_file, "rb") as f:
                precursor_dict = pickle.load(f)

            # mzML 이름 추출 (pkl 파일명에서)
            base_name = os.path.basename(pkl_file).replace("_summation.pkl", "")
            mzml_name = f"{base_name}.mzML"  # 가상의 mzML 경로

            if precursor_dict:  # 빈 딕셔너리가 아닌 경우만 처리
                tasks.append((mzml_name, precursor_dict, output_dir, mode))
                print(f"[CSV] Queued: {base_name} ({len(precursor_dict)} precursors)")
            else:
                print(f"[CSV] Skipped empty: {base_name}")

        except Exception as e:
            print(f"[CSV] Failed to load {pkl_file}: {str(e)}")

    if not tasks:
        print("[CSV] No valid tasks to process")
        return

    # 병렬 처리
    print(f"[CSV] Starting parallel CSV export with {n_workers} workers...")
    with ProcessPoolExecutor(max_workers=n_workers) as executor:
        results = list(executor.map(export_fragment_patterns_worker, tasks))

    # 결과 출력
    for result in results:
        print(result)

    print(f"[CSV] Parallel CSV export completed: {len(results)} files processed")


def export_fragment_patterns_common(res: dict, output_dir: str = "."):
    """
    Save fragment pattern summaries per mzML file into a CSV.
    DDA/DIA 공통 컬럼만 저장. (하위 호환성용 - 직접 결과 딕셔너리가 전달될 때)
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
        print(f"[MAIN] Saved: {csv_path}")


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
        print(f"[MAIN] Updated with scaninfo: {csv_path}")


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
            result = run_dda(psm_parser_cls, config.psm_path, config.mzml_dir, config.n_cpu)
            print("[MAIN] DDA Processing complete. export to csv:")
            export_fragment_patterns_common(result, output_dir=config.output_dir)
        else:
            # DIA 모드
            cache_dir = f"{config.mzml_dir}/mzml_cache"
            cache_info = run_dia(
                psm_parser_cls, config.psm_path, config.mzml_dir, config.rt_tol, config.n_cpu, config.brute_force
            )
            print("[MAIN] DIA Processing complete. export to csv:")

            # summation pkl 파일들이 있으면 병렬 CSV 출력 사용
            import glob

            summation_pkl_files = glob.glob(os.path.join(cache_dir, "*_summation.pkl"))

            if summation_pkl_files:
                print(f"[MAIN] Found {len(summation_pkl_files)} summation pkl files, using parallel CSV export")
                export_fragment_patterns_parallel(cache_dir, config.output_dir, mode="dia", n_workers=config.n_cpu)
            else:
                print("[MAIN] No summation pkl files found, checking cache_info for direct data")
                # cache_info에 직접 데이터가 있는 경우 (DDA 호환성)
                direct_data = {k: v for k, v in cache_info.items() if isinstance(v, dict)}
                if direct_data:
                    print(f"[MAIN] Using direct data for {len(direct_data)} files")
                    export_fragment_patterns_common(direct_data, output_dir=config.output_dir)
                    add_scaninfo_to_csv(direct_data, output_dir=config.output_dir)
                else:
                    print("[MAIN] No data available for CSV export")

        print("[MAIN] All processing completed successfully.")

    except KeyboardInterrupt:
        print("\n[MAIN] Processing interrupted by user")
        sys.exit(130)  # 표준 SIGINT 종료 코드

    except ValueError as e:
        print(f"[MAIN] Configuration error: {str(e)}")
        sys.exit(1)

    except FileNotFoundError as e:
        print(f"[MAIN] File not found: {str(e)}")
        sys.exit(1)

    except MemoryError as e:
        print(f"[MAIN] Memory error: {str(e)}")
        print("[MAIN] Try reducing the number of concurrent jobs or file sizes")
        sys.exit(1)

    except Exception as e:
        import traceback

        print(f"[MAIN] Critical error occurred: {str(e)}")
        print(f"[MAIN] Traceback: {traceback.format_exc()}")
        print("[MAIN] Processing failed - temporary files may be preserved for debugging")
        sys.exit(1)  # 명시적으로 오류 상태로 종료


if __name__ == "__main__":
    main()
