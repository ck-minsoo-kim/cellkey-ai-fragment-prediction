import os
import pickle
import sys
from parser import mzml_parser
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from extractor import pattern_finder
from intervaltree import IntervalTree
from matplotlib.colors import LogNorm

# Add the parent directory to Python path for imports
parent_dir = Path(__file__).parent.parent
if str(parent_dir) not in sys.path:
    sys.path.insert(0, str(parent_dir))

from config import config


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
        print("[DIA_PIPELINE] Invalid mzML or precursor ID")
        return

    frag_info = res[mzml_name][precursor_id]
    if not frag_info:
        print("[DIA_PIPELINE] No fragment data available for this precursor.")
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


def run_pipeline(psm_parser_cls: object, psm_path: str, mzml_dir: str, rt_tol=None, core=None, brute_force=None):
    """
    mzML별로 개별 pkl 캐시를 저장/로드하여 처리하는 DIA 파이프라인.
    """
    # Config에서 기본값 사용
    if rt_tol is None:
        rt_tol = config.rt_tol
    if core is None:
        core = config.n_cpu
    if brute_force is None:
        brute_force = config.brute_force

    # 1. 캐시 디렉터리 지정 (psm_path 기준)
    cache_dir = f"{mzml_dir}/mzml_cache"
    os.makedirs(cache_dir, exist_ok=True)

    # 2. PSM 파싱 및 RT interval 생성
    print("[DIA_PIPELINE] Parsing PSM data and building interest RTs...")
    psm_data = psm_parser_cls(psm_path).parse()
    interest_rts = {mzml_name: interest_rt_constructor(psm_data[mzml_name], rt_tol) for mzml_name in psm_data}

    # 2.5. summation.pkl 파일들이 이미 모두 있는지 확인 (전체 파이프라인 건너뛰기용)
    print("[DIA_PIPELINE] Checking for existing summation files...")
    existing_summation_files = {}
    missing_summation_files = []

    for mzml_name in psm_data.keys():
        base_name = os.path.splitext(mzml_name)[0]  # 확장자 제거
        summation_pkl_path = os.path.join(cache_dir, f"{base_name}_summation.pkl")

        if os.path.exists(summation_pkl_path):
            # summation.pkl이 있으면 가상의 mzML 경로와 매핑
            mzml_path = os.path.join(mzml_dir, mzml_name)
            existing_summation_files[mzml_path] = summation_pkl_path
            file_size_mb = os.path.getsize(summation_pkl_path) / 1024 / 1024
            print(f"[DIA_PIPELINE] Found existing summation: {base_name}_summation.pkl ({file_size_mb:.1f}MB)")
        else:
            missing_summation_files.append(mzml_name)
            print(f"[DIA_PIPELINE] Missing summation: {base_name}_summation.pkl")

    # 모든 summation.pkl 파일이 있으면 전체 파이프라인 건너뛰기
    if not missing_summation_files:
        print(f"\n[DIA_PIPELINE] ✅ All {len(existing_summation_files)} summation files already exist!")
        print("[DIA_PIPELINE] Skipping mzML parsing, deconvolution, and summation")
        print("[DIA_PIPELINE] Returning existing summation results")
        return existing_summation_files

    # 일부만 있는 경우 정보 출력
    if existing_summation_files:
        print(f"\n[DIA_PIPELINE] Found {len(existing_summation_files)} existing summation files")
        print(f"[DIA_PIPELINE] Need to process {len(missing_summation_files)} files for complete pipeline")
    else:
        print(f"\n[DIA_PIPELINE] No existing summation files found")
        print(f"[DIA_PIPELINE] Will process all {len(psm_data)} files")

    # 3. mzML별로 개별 pkl 캐시 생성/로드
    print("[DIA_PIPELINE] Running mzML handler and building per-mzML pkl files...")

    # 먼저 기존 pkl 파일들을 확인 (summation이 없는 파일들만 대상)
    print("[DIA_PIPELINE] Checking for existing pkl files...")
    existing_pkl_map = {}
    missing_mzml_files_for_pkl = []

    # summation이 없는 파일들만 확인 (summation이 있으면 pkl도 건너뛰기)
    files_needing_processing = missing_summation_files

    for mzml_name in files_needing_processing:
        # pkl 파일 경로 생성 (mzML 파일명 기반)
        base_name = os.path.splitext(mzml_name)[0]  # 확장자 제거
        pkl_path = os.path.join(cache_dir, f"{base_name}.pkl")

        if os.path.exists(pkl_path):
            # pkl 파일이 존재하면 가상의 mzML 경로와 매핑
            mzml_path = os.path.join(mzml_dir, mzml_name)
            existing_pkl_map[mzml_path] = pkl_path
            print(f"[DIA_PIPELINE] Found existing pkl: {base_name}.pkl")
        else:
            missing_mzml_files_for_pkl.append(mzml_name)
            print(f"[DIA_PIPELINE] Missing pkl for: {mzml_name}")

    print(f"[DIA_PIPELINE] Found {len(existing_pkl_map)} existing pkl files (for files needing processing)")
    print(f"[DIA_PIPELINE] Need to process {len(missing_mzml_files_for_pkl)} mzML files")

    # 새로 처리해야 할 mzML 파일들만 처리
    if missing_mzml_files_for_pkl:
        print("[DIA_PIPELINE] Processing missing mzML files...")
        # PSM 데이터와 interest_rts를 필요한 파일들만 필터링
        filtered_psm_data = {name: psm_data[name] for name in missing_mzml_files_for_pkl if name in psm_data}
        filtered_interest_rts = {
            name: interest_rts[name] for name in missing_mzml_files_for_pkl if name in interest_rts
        }

        # mzML 처리 실행 (반환값은 사용하지 않음, 에러 발생 시에만 예외 발생)
        try:
            mzml_parser.mzml_handler(
                mzml_dir,
                filtered_psm_data,
                filtered_interest_rts,
                n_jobs=core,
                rt_tol=rt_tol,
                cache_dir=cache_dir,
                brute_force=brute_force,
            )
            print("[DIA_PIPELINE] mzML processing completed successfully")
        except Exception as e:
            print(f"[DIA_PIPELINE] ❌ mzML processing failed: {str(e)}")
            raise  # 에러를 그대로 전파하여 전체 프로세스 중단

        # 실제 생성된 pkl 파일들을 glob으로 찾아서 new_mzml_pkl_map 구성
        print("[DIA_PIPELINE] Building pkl map from actual generated files...")

        new_mzml_pkl_map = {}

        for mzml_name in missing_mzml_files_for_pkl:
            base_name = os.path.splitext(mzml_name)[0]  # 확장자 제거
            pkl_path = os.path.join(cache_dir, f"{base_name}.pkl")

            if os.path.exists(pkl_path):
                mzml_path = os.path.join(mzml_dir, mzml_name)
                new_mzml_pkl_map[mzml_path] = pkl_path
                file_size_mb = os.path.getsize(pkl_path) / 1024 / 1024
                print(f"[DIA_PIPELINE] ✓ Generated: {base_name}.pkl ({file_size_mb:.1f}MB)")
            else:
                print(f"[DIA_PIPELINE] ✗ Missing expected pkl: {base_name}.pkl")

        # 예상한 파일 수와 실제 생성된 파일 수 검증
        expected_count = len(missing_mzml_files_for_pkl)
        actual_count = len(new_mzml_pkl_map)

        if actual_count != expected_count:
            missing_files = []
            for mzml_name in missing_mzml_files_for_pkl:
                base_name = os.path.splitext(mzml_name)[0]
                pkl_path = os.path.join(cache_dir, f"{base_name}.pkl")
                if not os.path.exists(pkl_path):
                    missing_files.append(f"{base_name}.pkl")

            error_msg = f"mzML processing incomplete: Expected {expected_count} pkl files, found {actual_count}"
            print(f"[DIA_PIPELINE] ❌ CRITICAL ERROR: {error_msg}")
            print(f"[DIA_PIPELINE] Missing files: {missing_files}")
            raise RuntimeError(f"{error_msg}. Missing files: {missing_files}")

        print(f"[DIA_PIPELINE] ✅ Successfully generated all {actual_count} expected pkl files")

        # 기존 pkl과 새로 생성된 pkl 합치기
        mzml_pkl_map = {**existing_pkl_map, **new_mzml_pkl_map}
    else:
        print("[DIA_PIPELINE] All required pkl files already exist, skipping mzML processing")
        mzml_pkl_map = existing_pkl_map

    # mzml_pkl_map: {mzml_file: pkl_path} (summation이 없는 파일들만)

    # 디버깅: mzml_pkl_map 확인
    print(f"[DIA_PIPELINE] Total mzml_pkl_map has {len(mzml_pkl_map)} entries (for processing)")
    if mzml_pkl_map:
        print(f"[DIA_PIPELINE] Sample entries:")
        for i, (mzml_file, pkl_path) in enumerate(mzml_pkl_map.items()):
            pkl_exists = "✓" if os.path.exists(pkl_path) else "✗"
            print(f"  {i+1}. {os.path.basename(mzml_file)} -> {os.path.basename(pkl_path)} {pkl_exists}")
            if i >= 2:  # 처음 3개만 표시
                break
    else:
        print(f"[DIA_PIPELINE] mzml_pkl_map is empty (no files need processing)")

    # 4. pattern_finder로 deconvolution + summation 수행 (누락된 파일들만)
    if mzml_pkl_map:
        print("[DIA_PIPELINE] Running pattern_finder for missing summation files...")
        new_summation_results = pattern_finder.get_fragment_patterns(mzml_pkl_map, psm_path, core, cache_dir=cache_dir)
    else:
        print("[DIA_PIPELINE] No files need deconvolution/summation processing")
        new_summation_results = {}

    # 5. 기존 summation 파일들과 새로 처리된 결과 합치기
    final_results = {}
    final_results.update(existing_summation_files)  # 기존 summation.pkl 파일들
    final_results.update(new_summation_results)  # 새로 처리된 결과들

    # 최종 결과 요약
    print(f"\n[DIA_PIPELINE] ✅ Pipeline completed:")
    print(f"[DIA_PIPELINE] - Existing summation files: {len(existing_summation_files)}")
    print(f"[DIA_PIPELINE] - Newly processed files: {len(new_summation_results)}")
    print(f"[DIA_PIPELINE] - Total files: {len(final_results)}")

    return final_results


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
        print("[DIA_PIPELINE] No data points to plot.")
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
        print("[DIA_PIPELINE] No data points in the specified region.")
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
