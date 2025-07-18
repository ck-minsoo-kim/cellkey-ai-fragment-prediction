import csv
import os
import random

import matplotlib.pyplot as plt


def plot_precursor_xic(
    csv_path,
    out_dir="xic_plots",
    n_random=3,
    rt_map=None,  # scan_num -> RT dict, 없으면 scan_num 그대로 x축
):
    """
    각 precursor별로 fragment ion의 XIC(line plot)를 그리고 저장합니다.
    - x축: scan_number (또는 RT)
    - y축: deconvoluted intensity
    - label: ion_label
    - 첫 번째 precursor 1개 + 랜덤 N개만 그림

    Args:
        csv_path: export_fragment_patterns_with_scaninfo로 생성된 csv 파일 경로
        out_dir: 그림 저장 폴더
        n_random: 랜덤하게 추가로 그릴 precursor 개수
        rt_map: scan_num -> RT dict (optional)
    """
    os.makedirs(out_dir, exist_ok=True)
    precursors = []

    # 1. CSV 파싱
    with open(csv_path) as f:
        reader = csv.DictReader(f)
        for row in reader:
            precursors.append(row)

    if not precursors:
        print("No precursor found in", csv_path)
        return

    # 2. 그릴 precursor 선정 (맨 앞 1개 + 랜덤 N개)
    # idxs = [0]
    # if len(precursors) > 1:
    #     idxs += random.sample(range(1, len(precursors)), min(n_random, len(precursors) - 1))

    for i in range(len(precursors)):
        row = precursors[i]
        precursor_id = row["precursor_id"]
        ion_labels = row["ion_label"].split(",")
        ion_scan_numbers = row["ion_scan_numbers"].split(";")
        ion_scan_intensities = row["ion_scan_intensities"].split(";")

        precursor_intensity = row.get("precursor_intensity", "").split(";")

        plt.figure(figsize=(8, 5))
        for label, scans_str, ints_str in zip(ion_labels, ion_scan_numbers, ion_scan_intensities):
            if not scans_str or not ints_str:
                continue
            scan_nums = [int(x) for x in scans_str.split(",") if x]
            intensities = [float(x) for x in ints_str.split(",") if x]
            if rt_map:
                x = [rt_map.get(s, s) for s in scan_nums]
                xlabel = "Retention Time (min)"
            else:
                x = scan_nums
                xlabel = "Scan Number"
            # --- RT(또는 scan) 기준으로 정렬 ---
            if len(x) > 1:
                zipped = sorted(zip(x, intensities))
                x, intensities = zip(*zipped)
            plt.plot(x, intensities, marker="o", label=label)

        # precursor intensity도 추가
        if precursor_intensity:
            precursor_intensity = [float(x) for i, x in enumerate(precursor_intensity)]
            plt.plot(
                x,
                precursor_intensity[: len(x)],
                marker="x",
                linestyle="--",
                color="black",
                label="Precursor Intensity",
            )
        else:
            print(f"Warning: Precursor intensity data missing or length mismatch for {precursor_id}")
            print(f"Expected length: {len(x)}, Got: {len(precursor_intensity)}")

        plt.title(f"Precursor: {precursor_id}")
        plt.xlabel(xlabel)
        plt.ylabel("Deconvoluted Intensity")
        plt.tight_layout()
        # legend를 plot 밖에 위치하게
        plt.legend(bbox_to_anchor=(1.05, 1), loc="upper left", borderaxespad=0.0)
        out_path = os.path.join(out_dir, f"xic_{precursor_id}.png")
        plt.savefig(out_path, bbox_inches="tight")
        plt.close()
        print(f"Saved: {out_path}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True, help="fragment pattern csv (with scaninfo)")
    parser.add_argument("--out_dir", default="xic_plots", help="output directory for plots")
    parser.add_argument("--n_random", type=int, default=3, help="number of random precursors to plot")
    parser.add_argument("--rt_map", default=None, help="Optional: CSV file with scan_num,rt mapping")
    args = parser.parse_args()

    rt_map = None
    if args.rt_map:
        rt_map = {}
        with open(args.rt_map) as f:
            for line in f:
                scan, rt = line.strip().split(",")
                rt_map[int(scan)] = float(rt)

    plot_precursor_xic(args.csv, args.out_dir, args.n_random, rt_map)
