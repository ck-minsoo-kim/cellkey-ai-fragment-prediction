import pickle
from parser import mzml_parser
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from extractor import pattern_finder
from intervaltree import IntervalTree
from matplotlib.colors import LogNorm


def plot_precursor_fragment_pattern(res: dict, mzml_name: str, precursor_id: str):
    """
    Plots fragment ion intensities for a specific precursor in a given mzML file.
    b-ions are plotted with positive intensity, y-ions with negative intensity.
    Each peak is annotated with its label.

    Args:
        res (dict): Result from `fragment_summation`
        mzml_name (str): mzML file name
        precursor_id (str): Target precursor ID
    """
    if mzml_name not in res or precursor_id not in res[mzml_name]:
        print("Invalid mzML or precursor ID")
        return

    frag_info = res[mzml_name][precursor_id]
    if not frag_info:
        print("No fragment data available for this precursor.")
        return

    mzs = []
    intensities = []
    labels = []

    for intensity, mz, label, _ in frag_info["ions"]:
        # intensity = np.log(intensity)
        mzs.append(mz)
        # Ion type-based polarity
        if label.startswith("b"):
            intensities.append(abs(intensity))  # positive
        elif label.startswith("y"):
            intensities.append(-abs(intensity))  # negative
        else:
            intensities.append(0.0)  # unknown type
        labels.append(label)

    plt.figure(figsize=(12, 5))
    plt.vlines(mzs, 0, intensities, linewidth=2)

    # Annotate peaks with labels
    for mz, intensity, label in zip(mzs, intensities, labels):
        # intensity = np.log(intensity)
        vertical_offset = 5 if intensity >= 0 else -5
        plt.text(
            mz, intensity + vertical_offset, label, ha="center", va="bottom" if intensity >= 0 else "top", fontsize=9
        )

    plt.axhline(0, color="gray", linestyle="--", linewidth=0.5)
    plt.xlabel("m/z")
    plt.ylabel("Log(Intensity) (b+: positive, y+: negative)")
    plt.title(f"Fragment ion pattern for Precursor: {precursor_id} ({mzml_name})")
    plt.tight_layout()
    plt.savefig("./final_plot.png")


def run_pipeline(psm_parser_cls: object, psm_path: str, mzml_dir: str, rt_tol, core=4):
    cache_fname = f"{psm_path}.mzml.pkl"
    cache_path = Path(cache_fname)

    # 1) 캐시 파일이 있으면 PSM parsing 없이 바로 로드
    if cache_path.exists():
        print(f"Loading cached mzmls from {cache_fname}...")
        with cache_path.open("rb") as f:
            mzmls = pickle.load(f)
    else:
        # 2) 캐시가 없으면 기존 흐름: PSM 파싱 → interest_rt 생성 → mzML 처리
        print("Parsing PSM data and building interest RTs...")
        psm_data = psm_parser_cls(psm_path).parse()
        interest_rts = {mzml_name: interest_rt_constructor(psm_data[mzml_name], rt_tol) for mzml_name in psm_data}

        print("Running mzML handler and building mzmls...")
        mzmls = mzml_parser.mzml_handler(mzml_dir, psm_data, interest_rts, core, rt_tol)

        print(f"Saving mzmls to {cache_fname}...")
        with cache_path.open("wb") as f:
            pickle.dump(mzmls, f, protocol=pickle.HIGHEST_PROTOCOL)

    ## 그림 그리기
    # for mzml_name, parsed_scans in mzmls.items():
    #     print(f"Plotting 2D occupancy for {mzml_name}...")
    #     plot_2d_occupancy(parsed_scans)
    #     print(f"Plotting zoomed occupancy for {mzml_name}...")
    #     plot_zoomed_occupancy_with_random_ids(parsed_scans)

    # 3) 이후 단계: 캐시에서 로드되든 새로 생성되든 mzmls 이용해서 각 precursor별로 fragment ion 얻어내기
    res = pattern_finder.get_fragment_patterns(mzmls, psm_path, core)

    # plot_precursor_fragment_pattern(res, "../data/dia/CC20170118_SAM_Specter_Ecolidigest_DIA_01.mzML", "HDIATGATGR2")

    return res


def interest_rt_constructor(psm_records, rt_tol=0.25):
    interest_rt = IntervalTree()
    for row in psm_records:
        rt = float(row["rt"])
        interest_rt[rt - rt_tol : rt + rt_tol] = row

    return interest_rt


def plot_2d_occupancy(res, rt_bin_size=0.1, mz_bin_size=1.0):
    """
    Plot a 2D RT–m/z occupancy heatmap from the 'res' dictionary.

    Parameters:
    - res: dict
        Output from find_peaks(), mapping psm_id to list of frag_pattern entries.
    - rt_bin_size: float
        Bin width for retention time (minutes).
    - mz_bin_size: float
        Bin width for m/z (Da).
    """
    # 1. Flatten points: use psm precursor_mz and scan_rt
    rts = []
    mzs = []
    for patterns in res.values():
        for entry in patterns:
            scan_rt = entry[4]
            psm_info = entry[5]
            precursor_mz = float(psm_info["precursor_mz"])
            rts.append(scan_rt)
            mzs.append(precursor_mz)

    if not rts:
        print("No data points to plot.")
        return

    rts = np.array(rts)
    mzs = np.array(mzs)

    # 2. Define bin edges
    rt_min, rt_max = rts.min(), rts.max()
    mz_min, mz_max = mzs.min(), mzs.max()
    rt_bins = np.arange(rt_min, rt_max + rt_bin_size, rt_bin_size)
    mz_bins = np.arange(mz_min, mz_max + mz_bin_size, mz_bin_size)

    # 3. Compute 2D histogram
    heatmap, xedges, yedges = np.histogram2d(rts, mzs, bins=[rt_bins, mz_bins])

    # 4. Plot
    plt.figure(figsize=(16, 12))
    plt.imshow(
        heatmap.T,
        origin="lower",
        extent=[rt_min, rt_max, mz_min, mz_max],
        aspect="auto",
        norm=LogNorm(vmin=1, vmax=heatmap.max()),
    )
    plt.colorbar(label="Occupancy count")
    plt.xlabel("Retention Time (min)")
    plt.ylabel("Precursor m/z (Da)")
    plt.title("2D RT–m/z Occupancy Heatmap")
    plt.savefig("./2d_occupancies.png")


import random


def plot_zoomed_occupancy_with_random_ids(
    res, rt_range=(30, 40), mz_range=(450, 500), rt_bin_size=1.0, mz_bin_size=2.0, n_random=50
):
    """
    Zoom into a specific RT–m/z region and plot occupancy heatmap,
    annotating only `n_random` randomly selected precursor IDs.
    """
    # 1) Flatten points in the specified region
    points = []
    for psm_id, patterns in res.items():
        for entry in patterns:
            scan_rt = entry[4]
            precursor_mz = float(entry[5]["precursor_mz"])
            if rt_range[0] <= scan_rt <= rt_range[1] and mz_range[0] <= precursor_mz <= mz_range[1]:
                points.append((psm_id, scan_rt, precursor_mz))
    if not points:
        print("No data points in the specified region.")
        return

    # 2) Define bin edges within the zoomed region
    rt_bins = np.arange(rt_range[0], rt_range[1] + rt_bin_size, rt_bin_size)
    mz_bins = np.arange(mz_range[0], mz_range[1] + mz_bin_size, mz_bin_size)

    # 3) Compute 2D histogram
    rts = np.array([pt[1] for pt in points])
    mzs = np.array([pt[2] for pt in points])
    heatmap, _, _ = np.histogram2d(rts, mzs, bins=[rt_bins, mz_bins])

    # 4) Plot heatmap
    fig, ax = plt.subplots(figsize=(10, 8))
    im = ax.imshow(
        heatmap.T,
        origin="lower",
        extent=[rt_range[0], rt_range[1], mz_range[0], mz_range[1]],
        aspect="auto",
        norm=LogNorm(vmin=1, vmax=heatmap.max()),
    )
    cbar = fig.colorbar(im, ax=ax)
    cbar.set_label("Occupancy count")
    ax.set_xlabel("Retention Time (min)")
    ax.set_ylabel("Precursor m/z (Da)")
    ax.set_title(f"Zoomed RT–m/z Occupancy\nRT {rt_range[0]}–{rt_range[1]}, m/z {mz_range[0]}–{mz_range[1]}")

    # 5) Randomly select n_random precursor IDs
    unique_ids = list({pt[0] for pt in points})
    n_plot = min(n_random, len(unique_ids))
    random_ids = random.sample(unique_ids, n_plot)

    # 6) Annotate each selected ID at its first occurrence cell
    for psm_id, scan_rt, precursor_mz in points:
        if psm_id in random_ids:
            i = int((scan_rt - rt_range[0]) // rt_bin_size)
            j = int((precursor_mz - mz_range[0]) // mz_bin_size)
            x_center = rt_range[0] + (i + 0.5) * rt_bin_size
            y_center = mz_range[0] + (j + 0.5) * mz_bin_size
            ax.text(
                x_center,
                y_center,
                psm_id,
                ha="center",
                va="center",
                fontsize=6,
                color="white",
                bbox=dict(boxstyle="round,pad=0.2", facecolor="black", alpha=0.4),
            )
            random_ids.remove(psm_id)
            if not random_ids:
                break

    plt.tight_layout()
    plt.savefig("./2d_occupancies_450_500_30_40.png")
