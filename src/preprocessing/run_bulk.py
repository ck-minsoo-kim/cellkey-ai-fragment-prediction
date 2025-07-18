import os
import subprocess
from glob import glob


def bulk_run(psm_root, mzml_root, output_root, engine="diann", mode="dia"):
    # report.tsv가 실제로 존재하는 모든 경로 탐색
    report_paths = glob(os.path.join(psm_root, "*", "*", "*report.tsv"))
    print(report_paths)
    for psm_path in report_paths:
        # project_name 추출
        project = os.path.basename(os.path.dirname(os.path.dirname(psm_path)))
        mzml_dir = os.path.join(mzml_root, project)
        output_dir = os.path.join(output_root, project)
        print(psm_path, mzml_dir, output_dir)
        if os.path.isdir(mzml_dir):
            os.makedirs(output_dir, exist_ok=True)
            print(f"[INFO] Running {project}")
            subprocess.run(
                [
                    "python",
                    "main.py",
                    "--mode",
                    mode,
                    "--psm",
                    psm_path,
                    "--mzml",
                    mzml_dir,
                    "--engine",
                    engine,
                    "--output_dir",
                    output_dir,
                    "--core",
                    "20",
                ],
                check=True,
            )
        else:
            print(f"[WARN] Skip {project} (mzML dir missing)")
        break


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 3:
        print("Usage: python run_bulk.py <PSM_ROOT> <MZML_ROOT> <OUTPUT_ROOT>")
        exit(1)
    bulk_run(sys.argv[1], sys.argv[2], sys.argv[3])
