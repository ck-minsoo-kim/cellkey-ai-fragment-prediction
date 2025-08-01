import argparse
import csv

import matplotlib.pyplot as plt
import numpy as np
from matplotlib_venn import venn2
from scipy.stats import pearsonr


def load_fragment_patterns(csv_path):
    patterns = dict()
    with open(csv_path, newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            precursor_id = row["precursor_id"]
            ion_indices = row["ion_index"].split(",")
            if not ion_indices or ion_indices == [""]:
                continue
            ion_mofz = [float(x) for x in row["ion_mofz"].split(",")]
            ion_intensity = [float(x) for x in row["ion_intensity"].split(",")]
            ion_label = row["ion_label"].split(",")
            patterns[precursor_id] = {
                idx: (mz, inten, label)
                for idx, mz, inten, label in zip(ion_indices, ion_mofz, ion_intensity, ion_label)
            }
    return patterns


def cosine_similarity(intens1, intens2):
    v1 = np.array(intens1)
    v2 = np.array(intens2)
    if np.linalg.norm(v1) == 0 or np.linalg.norm(v2) == 0:
        return 0.0
    return float(np.dot(v1, v2) / (np.linalg.norm(v1) * np.linalg.norm(v2)))


def pcc_similarity(intens1, intens2):
    v1 = np.array(intens1)
    v2 = np.array(intens2)
    if np.std(v1) == 0 or np.std(v2) == 0:
        return 0.0
    return float(pearsonr(v1, v2)[0])


def compare_patterns(dia_patterns, dda_patterns, output_tsv, metric="cosine"):
    results = []
    for precursor_id in dia_patterns:
        if precursor_id not in dda_patterns:
            continue
        dia_ions = dia_patterns[precursor_id]
        dda_ions = dda_patterns[precursor_id]
        # 합집합 ion index
        all_indices = sorted(set(dia_ions.keys()) | set(dda_ions.keys()), key=int)
        if not all_indices:
            continue
        dia_intens = [float(dia_ions[idx][1]) if idx in dia_ions else 0.0 for idx in all_indices]
        dda_intens = [float(dda_ions[idx][1]) if idx in dda_ions else 0.0 for idx in all_indices]
        dia_intens = np.array(dia_intens, dtype=float)
        dda_intens = np.array(dda_intens, dtype=float)
        if dia_intens.max() > 0:
            dia_intens = dia_intens / dia_intens.max()
        if dda_intens.max() > 0:
            dda_intens = dda_intens / dda_intens.max()
        if metric == "cosine":
            sim = cosine_similarity(dia_intens, dda_intens)
        elif metric == "pcc":
            sim = pcc_similarity(dia_intens, dda_intens)
        else:
            raise ValueError("metric must be 'cosine' or 'pcc'")
        results.append([precursor_id, len(all_indices), sim, ",".join(all_indices)])

    # similarity 기준 내림차순 정렬
    results.sort(key=lambda x: x[2], reverse=True)

    with open(output_tsv, "w", newline="") as f:
        writer = csv.writer(f, delimiter="\t")
        writer.writerow(["precursor_id", "num_union_ions", f"{metric}_similarity", "union_ion_indices"])
        for precursor_id, num_union_ions, sim, union_ion_indices in results:
            writer.writerow([precursor_id, num_union_ions, f"{sim:.4f}", union_ion_indices])
    print(f"[COMPARE] Saved: {output_tsv}")
    return results


def plot_venn(dia_patterns, dda_patterns, out_path="precursor_venn.png"):
    dia_ids = set(dia_patterns.keys())
    dda_ids = set(dda_patterns.keys())
    plt.figure(figsize=(6, 6))
    venn2([dia_ids, dda_ids], set_labels=("DIA", "DDA"))
    plt.title("Precursor Overlap (DIA vs DDA)")
    plt.savefig(out_path)
    plt.close()
    print(f"[COMPARE] Venn diagram saved to {out_path}")


def plot_similarity_hist(similarities, out_path="similarity_hist.png"):
    plt.figure(figsize=(7, 5))
    plt.hist(similarities, bins=30, color="skyblue", edgecolor="k")
    plt.xlabel("Similarity")
    plt.ylabel("Count")
    plt.title("Similarity Distribution (overlapping precursors)")
    plt.savefig(out_path)
    plt.close()
    print(f"[COMPARE] Similarity histogram saved to {out_path}")


def main():
    parser = argparse.ArgumentParser(description="Compare DIA and DDA fragment patterns by precursor and plot results")
    parser.add_argument(
        "--dia_csv", required=True, help="DIA fragment pattern CSV (from export_fragment_patterns_as_lists)"
    )
    parser.add_argument(
        "--dda_csv", required=True, help="DDA fragment pattern CSV (from export_fragment_patterns_as_lists)"
    )
    parser.add_argument("--out_tsv", required=True, help="Output TSV file for similarity results")
    parser.add_argument(
        "--metric", choices=["cosine", "pcc"], default="cosine", help="Similarity metric (cosine or pcc)"
    )
    parser.add_argument("--venn_png", default="precursor_venn.png", help="Output path for venn diagram")
    parser.add_argument("--hist_png", default="similarity_hist.png", help="Output path for similarity histogram")
    args = parser.parse_args()

    print(f"[COMPARE] Loading DIA patterns from {args.dia_csv}")
    dia_patterns = load_fragment_patterns(args.dia_csv)
    print(f"[COMPARE] Loading DDA patterns from {args.dda_csv}")
    dda_patterns = load_fragment_patterns(args.dda_csv)

    # Venn diagram
    plot_venn(dia_patterns, dda_patterns, args.venn_png)

    # Similarity calculation & histogram
    results = compare_patterns(dia_patterns, dda_patterns, args.out_tsv, metric=args.metric)
    similarities = [sim for _, _, sim, _ in results]
    plot_similarity_hist(similarities, args.hist_png)


if __name__ == "__main__":
    main()
