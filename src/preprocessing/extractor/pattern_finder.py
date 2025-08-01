import concurrent.futures
import os
import pickle
import sys
import time
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import psutil
import tqdm

# Add the parent directory to Python path for imports
parent_dir = Path(__file__).parent.parent
if str(parent_dir) not in sys.path:
    sys.path.insert(0, str(parent_dir))

from config import config

from .ion_calculator import calculate_ions, find_ion_matches


def find_shared_fragments_for_file(precursors: dict):
    """
    For one mzML file:
      1) Build theoretical (label, m/z) cache per precursor

    Returns:
      theo_prec_ions: { precursor_id: List[(label, mz)] }
    """
    # 1) Build theory cache: list of (label, mz)
    theo_prec_ions = {}
    for pid, scans in precursors.items():
        info = scans[0][5]
        aa_tokens = [tok[0] for tok in info["mod_seq_elements"]]
        aa_masses = info["mod_seq_elements_mass"]
        charge_state = int(info["charge"]) - 1

        b_labels, b_mzs = calculate_ions(aa_tokens, aa_masses, ion_type="b", max_charge=charge_state)
        y_labels, y_mzs = calculate_ions(aa_tokens, aa_masses, ion_type="y", max_charge=charge_state)
        labels = b_labels + y_labels
        mzs = b_mzs + y_mzs
        theo_prec_ions[pid] = {"labels": np.array(labels), "mzs": np.array(mzs)}

    return theo_prec_ions


def get_fragment_patterns(mzml_pkl_map: dict, psm_path: Path, n_jobs=None, mode="dia", cache_dir=""):
    # mzml_pkl_map: {mzml_file: pkl_path}
    if n_jobs is None:
        n_jobs = config.n_cpu

    print(f"[INFO] Processing {len(mzml_pkl_map)} mzML files")

    if mode == "dia":
        print("\n[DIA] Starting deconvolution scans...")
        fragment_deconvolution(
            mzml_pkl_map,
            n_jobs=n_jobs,
            deconv_cache_dir=cache_dir,
            tol_ppm=config.tol_ppm,
            frag_ratio_thresh=config.frag_ratio_thresh,
            min_fragments=config.min_fragments,
            min_coverage=config.min_coverage,
            ms1_flag=config.ms1_flag,
        )

        print("\n[DIA] Starting summation scans...")
        fragment_patterns = fragment_summation(
            mzml_pkl_map,  # 원본 mzml_pkl_map 전달
            top_n=config.top_n,
            n_jobs=n_jobs,
            ms1_flag=config.ms1_flag,
            est_mem_per_job_gb=config.get_optimal_memory_per_job(),
            max_mem_gb=config.get_max_memory_limit(),
            cache_dir=cache_dir,
        )

        # 최종 결과 요약 - 실제 파일 존재 여부만 확인
        print("\n[DIA] Final results:")
        completed_count = 0
        for mzml_name in mzml_pkl_map.keys():
            base_name = os.path.splitext(os.path.basename(mzml_name))[0]
            summation_cache_path = os.path.join(cache_dir, f"{base_name}_summation.pkl")

            if os.path.exists(summation_cache_path):
                file_size_mb = os.path.getsize(summation_cache_path) / 1024 / 1024
                print(f"[INFO] {os.path.basename(mzml_name)}: Summation complete ({file_size_mb:.1f}MB)")
                completed_count += 1
            else:
                print(f"[WARN] {os.path.basename(mzml_name)}: No summation file")

        print(f"[INFO] Total completed: {completed_count}/{len(mzml_pkl_map)} files")

        # 파일 기반 결과 반환 (하위 호환성을 위해 딕셔너리 형태로)
        file_based_results = {}
        for mzml_name in mzml_pkl_map.keys():
            base_name = os.path.splitext(os.path.basename(mzml_name))[0]
            summation_cache_path = os.path.join(cache_dir, f"{base_name}_summation.pkl")
            if os.path.exists(summation_cache_path):
                file_based_results[mzml_name] = summation_cache_path

                return file_based_results
    elif mode == "dda":
        print("\n[DDA] Mode: summing MS2 peaks per precursor")
        fragment_patterns = fragment_summation_dda(
            mzml_pkl_map,
            tol_ppm=config.tol_ppm,
            min_fragments=config.min_fragments,
            min_coverage=config.min_coverage,
            n_jobs=n_jobs,
            est_mem_per_job_gb=config.get_optimal_memory_per_job(),
            max_mem_gb=config.get_max_memory_limit(),
        )

        # DDA 최종 결과 - 실제 파일 존재 여부 확인 (DDA는 직접 데이터 반환)
        print("\n[DDA] Final results:")
        if isinstance(fragment_patterns, dict):
            for mzml_name in mzml_pkl_map.keys():
                if mzml_name in fragment_patterns:
                    precursor_data = fragment_patterns[mzml_name]
                    precursor_count = len(precursor_data) if precursor_data else 0
                    print(f"[INFO] {os.path.basename(mzml_name)}: {precursor_count} precursors (final)")
                else:
                    print(f"[WARN] {os.path.basename(mzml_name)}: No DDA processing result")

            print(f"[INFO] Total processed: {len(fragment_patterns)}/{len(mzml_pkl_map)} files")
        else:
            print(f"[WARN] DDA processing returned unexpected result type: {type(fragment_patterns)}")

        return fragment_patterns
    else:
        raise ValueError("mode must be 'dia' or 'dda'")


def fragment_summation_file_worker(args):
    """
    파일 기반 summation worker - deconv.pkl 파일을 직접 로드해서 처리
    """
    mzml_name, deconv_cache_path, summary_method, top_n, ms1_flag, cache_dir = args

    # 캐시 파일 경로 생성
    base_name = os.path.splitext(os.path.basename(mzml_name))[0]
    summation_cache_path = os.path.join(cache_dir, f"{base_name}_summation.pkl")

    # 이미 캐시 파일이 있으면 성공으로 반환
    if os.path.exists(summation_cache_path):
        print(f"[SUMMATION] Using cached summation: {summation_cache_path}")
        return mzml_name, summation_cache_path, True  # (mzml_name, cache_path, is_cached)

    print(f"[SUMMATION] Processing {os.path.basename(mzml_name)} from {os.path.basename(deconv_cache_path)}...")

    # deconv.pkl 파일에서 데이터 로드
    try:
        with open(deconv_cache_path, "rb") as f:
            precursor_fragment_scans = pickle.load(f)
        print(f"[SUMMATION] Loaded {len(precursor_fragment_scans)} precursors from deconv cache")
    except Exception as e:
        print(f"[SUMMATION] Failed to load {deconv_cache_path}: {str(e)}")
        return mzml_name, None, False

    file_res = dict()

    for precursor_id, (fragment_scans_info, precursor_pattern) in precursor_fragment_scans.items():
        scored_scans = []
        for fragment_scan in fragment_scans_info:
            intensity_sum = float(np.sum(fragment_scan["matched_intensity"]))
            scored_scans.append((intensity_sum, fragment_scan))

        top_scans = sorted(scored_scans, key=lambda x: x[0], reverse=True)[:top_n]
        top_fragment_scans = [scan for _, scan in top_scans]

        precursor_scan_intensity = {}
        ion_scan_numbers = dict()
        ion_scan_intensities = dict()
        precursor_res = dict()
        for fragment_scan in top_fragment_scans:
            scan_num = fragment_scan["scan_num"]
            intensity_sum = float(np.sum(fragment_scan["matched_intensity"]))
            precursor_scan_intensity[scan_num] = intensity_sum

            matched_labels = fragment_scan["matched_labels"]
            matched_intensities = fragment_scan["matched_intensity"]
            matched_ion_index = fragment_scan["matched_ion_idx"]
            matched_scan_mofz = fragment_scan["matched_scan_mofz"]
            deconv_ratio = fragment_scan["deconv_ratio"]

            for idx, matched_label in enumerate(matched_labels):
                ion_index = int(matched_ion_index[idx])

                ion_mofz = matched_scan_mofz[idx]
                ion_intensity = matched_intensities[idx]
                int_ratio = deconv_ratio[matched_label]
                ion_intensity = ion_intensity * int_ratio

                if ion_index not in precursor_res:
                    precursor_res[ion_index] = [0, 0, "", ion_index]
                    ion_scan_numbers[ion_index] = []
                    ion_scan_intensities[ion_index] = []

                precursor_res[ion_index][0] += ion_intensity
                precursor_res[ion_index][1] = ion_mofz
                precursor_res[ion_index][2] = matched_label
                ion_scan_numbers[ion_index].append(scan_num)
                ion_scan_intensities[ion_index].append(ion_intensity)

        sorted_values = [precursor_res[k] for k in sorted(precursor_res.keys())]

        # MS1 pattern filtering
        ms1_pattern = []
        if ms1_flag:
            # compare ms2 fragment pattern to ms1 pattern and filter out if similarity is below 0.5 pcc
            ms2_fragment_pattern = np.array([scan[0] for scan in sorted_values]).flatten()
            try:
                ms1_pattern_ori = np.array(precursor_pattern[precursor_id])
            except ValueError:
                print(f"[MS1 Filter] Precursor {precursor_id} has non-numeric MS1 pattern, skipping...")
                print(precursor_pattern[precursor_id])
            # print(ms1_pattern)
            try:
                ms1_pattern = ms1_pattern_ori.flatten()
            except ValueError:
                print(f"[MS1 Filter] Precursor {precursor_id} has non-numeric MS1 pattern, skipping...")
                print(ms1_pattern, ms2_fragment_pattern)
                print(ms1_pattern.shape, ms2_fragment_pattern.shape)
                assert False, f"Non-numeric MS1 pattern for precursor {precursor_id}: {ms1_pattern}"

            if len(ms1_pattern) < 2 or len(ms2_fragment_pattern) < 2:
                continue
            if len(ms1_pattern) != len(ms2_fragment_pattern):
                # print(
                #     f"[MS1 Filter] Precursor {precursor_id} has different length MS1 {len(ms1_pattern)} and MS2 patterns {len(ms2_fragment_pattern)}, skipping..."
                # )
                continue
            pcc = np.corrcoef(ms1_pattern, ms2_fragment_pattern)[0, 1]
            if pcc < 0.3:
                print(f"[MS1 Filter] Precursor {precursor_id} filtered out due to low PCC: {pcc:.3f}")
                continue

        if sorted_values:
            file_res[precursor_id] = {
                "ions": sorted_values,
                "scan_numbers": list(precursor_scan_intensity.keys()),
                "scan_total_intensities": list(precursor_scan_intensity.values()),
                "ion_scan_numbers": {k: ion_scan_numbers[k] for k in sorted(ion_scan_numbers.keys())},
                "ion_scan_intensities": {k: ion_scan_intensities[k] for k in sorted(ion_scan_intensities.keys())},
                "precursor_intensities": ms1_pattern,
            }

    # 결과를 pkl 파일로 저장
    try:
        with open(summation_cache_path, "wb") as f:
            pickle.dump(file_res, f, protocol=pickle.HIGHEST_PROTOCOL)
        precursor_count = len(file_res)
        print(f"[SUMMATION] Saved {precursor_count} precursors to: {summation_cache_path}")

        # 메모리 해제
        del file_res
        del precursor_fragment_scans
        import gc

        gc.collect()

        return mzml_name, summation_cache_path, False  # (mzml_name, cache_path, is_cached)

    except Exception as e:
        print(f"[SUMMATION] Failed to save cache {summation_cache_path}: {str(e)}")
        # 저장 실패 시에도 메모리 해제
        del file_res
        del precursor_fragment_scans
        import gc

        gc.collect()
        return mzml_name, None, False  # 실패 시 None 반환


def fragment_summation(
    mzml_pkl_map: dict,
    summary_method: str = "sum",
    top_n: int = 100,
    n_jobs: int = 4,
    ms1_flag: bool = False,
    est_mem_per_job_gb: float = None,
    max_mem_gb: float = None,
    cache_dir: str = None,
):
    """
    파일 기반 독립적 summation 처리
    deconv.pkl 파일들을 직접 찾아서 summation 수행
    """
    print(f"[SUMMATION] Starting summation for {len(mzml_pkl_map)} mzML files...")

    # cache_dir이 지정되지 않으면 기본값 사용
    if cache_dir is None:
        cache_dir = "."

    # ✅ STEP 1: 필수 입력 파일 검증 (_deconv.pkl 파일)
    print("[SUMMATION] Validating required _deconv.pkl input files...")
    expected_mzml_count = len(mzml_pkl_map)
    missing_deconv_files = []
    found_deconv_files = []

    for mzml_name in mzml_pkl_map.keys():
        # mzML 이름에서 _deconv.pkl 파일 경로 구성
        base_name = os.path.basename(mzml_name).replace(".mzML", "").replace(".mzml", "")
        deconv_pkl_path = os.path.join(cache_dir, f"{base_name}_deconv.pkl")

        if not os.path.exists(deconv_pkl_path):
            missing_deconv_files.append((mzml_name, deconv_pkl_path))
        else:
            found_deconv_files.append((mzml_name, deconv_pkl_path))
            print(f"[SUMMATION]   ✓ {os.path.basename(mzml_name)}: {os.path.basename(deconv_pkl_path)}")

    # 필수 파일이 없으면 에러 발생
    if missing_deconv_files:
        print(f"[SUMMATION] ❌ CRITICAL ERROR: Missing {len(missing_deconv_files)} required _deconv.pkl files:")
        for mzml_name, deconv_path in missing_deconv_files:
            print(f"[SUMMATION]   ✗ {os.path.basename(mzml_name)}: {deconv_path}")

        print(f"[SUMMATION] Cache directory: {cache_dir}")

        # 캐시 디렉토리 상태 확인
        if os.path.exists(cache_dir):
            cache_files = [f for f in os.listdir(cache_dir) if f.endswith(".pkl")]
            print(f"[SUMMATION] Found {len(cache_files)} .pkl files in cache directory:")
            for cache_file in sorted(cache_files):
                print(f"[SUMMATION]   - {cache_file}")
        else:
            print(f"[SUMMATION] Cache directory does not exist: {cache_dir}")

        raise RuntimeError(
            f"Summation cannot proceed: {len(missing_deconv_files)}/{expected_mzml_count} required _deconv.pkl files are missing. "
            f"These files should have been created by deconvolution step. "
            f"Please check if deconvolution completed successfully."
        )

    print(f"[SUMMATION] ✅ All {expected_mzml_count} required _deconv.pkl files are present")

    # 각 mzML 파일에 대한 deconv.pkl 파일 경로 생성 및 존재 확인
    deconv_cache_paths = {}
    missing_deconv_files = []

    for mzml_name, pkl_path in mzml_pkl_map.items():
        base_name = os.path.splitext(os.path.basename(mzml_name))[0]
        deconv_cache_path = os.path.join(cache_dir, f"{base_name}_deconv.pkl")

        if os.path.exists(deconv_cache_path):
            file_size_mb = os.path.getsize(deconv_cache_path) / 1024 / 1024
            deconv_cache_paths[mzml_name] = deconv_cache_path
            print(f"[SUMMATION] Found deconv cache: {os.path.basename(deconv_cache_path)} ({file_size_mb:.1f}MB)")
        else:
            missing_deconv_files.append(mzml_name)
            print(f"[SUMMATION] Missing deconv cache for: {os.path.basename(mzml_name)}")

    if missing_deconv_files:
        print(f"[SUMMATION] WARNING: Missing {len(missing_deconv_files)} deconv files")
        for missing_file in missing_deconv_files:
            print(f"[SUMMATION] Missing: {os.path.basename(missing_file)}")

    if not deconv_cache_paths:
        print("[SUMMATION] No deconv cache files found")
        return {}

    print(f"[SUMMATION] Processing {len(deconv_cache_paths)} deconv cache files")

    # 파일 크기 기반 메모리 요구사항 계산
    file_memory_reqs = {}
    total_estimated_memory = 0.0
    multiplier = 60.0  # 실측: 500MB pkl → 28GB (60배 안전 여유)
    min_memory_gb = 2.0

    for mzml_name, deconv_path in deconv_cache_paths.items():
        try:
            file_size_mb = os.path.getsize(deconv_path) / (1024 * 1024)
            estimated_memory_gb = max(min_memory_gb, (file_size_mb / 1024) * multiplier)
            file_memory_reqs[mzml_name] = estimated_memory_gb
            total_estimated_memory += estimated_memory_gb
            print(
                f"[MEMORY] {os.path.basename(mzml_name)}: {file_size_mb:.1f}MB → {estimated_memory_gb:.1f}GB estimated"
            )
        except Exception as e:
            print(f"[MEMORY] Failed to get size for {deconv_path}: {str(e)}")
            file_memory_reqs[mzml_name] = min_memory_gb
            total_estimated_memory += min_memory_gb

    if max_mem_gb is None:
        max_mem_gb = config.get_max_memory_limit()

    print(f"[SUMMATION] Total estimated memory needed: {total_estimated_memory:.1f}GB")
    print(f"[SUMMATION] Max memory limit: {max_mem_gb:.1f}GB")

    # 각 deconv.pkl 파일에 대한 작업 목록 생성
    args_list = []
    for mzml_name, deconv_path in deconv_cache_paths.items():
        args_list.append((mzml_name, deconv_path, summary_method, top_n, ms1_flag, cache_dir))

    # 파일 기반 병렬 처리
    summation_results = {}
    summation_executor_map(fragment_summation_file_worker, args_list, file_memory_reqs, max_mem_gb, summation_results)

    # 결과 요약
    print(f"\n[SUMMATION] Summation completed:")
    cache_info = {}
    for mzml_name, result in summation_results.items():
        if isinstance(result, tuple) and len(result) >= 2:
            cache_path, is_cached = result[0], result[1]
            if cache_path and os.path.exists(cache_path):
                cache_info[mzml_name] = cache_path
                status = "cached" if is_cached else "processed"
                print(f"[INFO] {os.path.basename(mzml_name)}: {status}")
            else:
                print(f"[WARN] {os.path.basename(mzml_name)}: No summation cache file")
        else:
            # 하위 호환성 - 직접 데이터 반환된 경우
            cache_info[mzml_name] = result
            precursor_count = len(result) if isinstance(result, dict) else 0
            print(f"[INFO] {os.path.basename(mzml_name)}: {precursor_count} precursors (direct)")

    print(f"[INFO] Total processed: {len(cache_info)}/{len(mzml_pkl_map)} files")
    return cache_info


def fragment_summation_dda_worker(args):
    mzml_name, pkl_path, tol_ppm, min_fragments, min_coverage = args
    with open(pkl_path, "rb") as f:
        precursor_scans = pickle.load(f)
    file_res = dict()
    print(f"[DDA_SUMMATION] Processing {mzml_name}")
    print(f"[DDA_SUMMATION] Found {len(precursor_scans)} precursors")
    for precursor_id, scans in precursor_scans.items():
        if not scans:
            print(f"[DDA_SUMMATION] Empty scans for precursor {precursor_id}: {scans}")
            continue
        info = scans[0][5]
        aa_tokens = [tok[0] for tok in info["mod_seq_elements"]]
        aa_masses = info["mod_seq_elements_mass"]
        charge_state = int(info["charge"]) - 1
        b_labels, b_mzs = calculate_ions(aa_tokens, aa_masses, ion_type="b", max_charge=charge_state)
        y_labels, y_mzs = calculate_ions(aa_tokens, aa_masses, ion_type="y", max_charge=charge_state)
        labels = b_labels + y_labels
        mzs = np.array(b_mzs + y_mzs)

        frag_intensity_sum = np.zeros_like(mzs)
        frag_mz_sum = np.zeros_like(mzs)
        frag_count = np.zeros_like(mzs)
        for scan in scans:
            scan_intensity = np.array(scan[1])
            scan_mz = np.array(scan[2])
            matched_ion_idx, matched_scan_idx = find_ion_matches(mzs, scan_mz, tol_ppm)
            if len(matched_ion_idx) < min_fragments:
                continue
            for ion_idx, scan_idx in zip(matched_ion_idx, matched_scan_idx):
                frag_intensity_sum[ion_idx] += scan_intensity[scan_idx]
                frag_mz_sum[ion_idx] += scan_mz[scan_idx]
                frag_count[ion_idx] += 1

        frag_pattern = []
        for i, label in enumerate(labels):
            if frag_count[i] > 0 and frag_intensity_sum[i] > 0:
                avg_mz = frag_mz_sum[i] / frag_count[i]
                frag_pattern.append([frag_intensity_sum[i], avg_mz, label, i])
        if len(frag_pattern) < 2:
            continue
        coverage = len([f for f in frag_pattern if f[0] > 0]) / len(labels)
        if coverage < min_coverage:
            continue
        file_res[precursor_id] = frag_pattern
    return mzml_name, file_res


def fragment_summation_dda(
    mzmls: dict,
    tol_ppm: float = 40.0,
    min_fragments: int = 1,
    min_coverage: float = 0.00,
    n_jobs: int = 4,
    est_mem_per_job_gb: float = None,
    max_mem_gb: float = None,
):
    res = dict()
    print(f"[DDA] Starting DDA summation for {len(mzmls)} mzML files...")

    # ✅ STEP 1: 필수 입력 파일 검증 (.pkl 파일)
    print("[DDA] Validating required .pkl input files...")
    expected_mzml_count = len(mzmls)
    missing_pkl_files = []
    found_pkl_files = []

    for mzml_name, pkl_path in mzmls.items():
        if isinstance(pkl_path, (tuple, list)):
            pkl_path = pkl_path[0]  # 튜플인 경우 첫 번째 요소가 경로

        if not os.path.exists(pkl_path):
            missing_pkl_files.append((mzml_name, pkl_path))
        else:
            found_pkl_files.append((mzml_name, pkl_path))
            print(f"[DDA]   ✓ {os.path.basename(mzml_name)}: {os.path.basename(pkl_path)}")

    # 필수 파일이 없으면 에러 발생
    if missing_pkl_files:
        print(f"[DDA] ❌ CRITICAL ERROR: Missing {len(missing_pkl_files)} required .pkl files:")
        for mzml_name, pkl_path in missing_pkl_files:
            print(f"[DDA]   ✗ {os.path.basename(mzml_name)}: {pkl_path}")

        raise RuntimeError(
            f"DDA summation cannot proceed: {len(missing_pkl_files)}/{expected_mzml_count} required .pkl files are missing. "
            f"These files should have been created by mzML parsing step. "
            f"Please check if mzML parsing completed successfully."
        )

    print(f"[DDA] ✅ All {expected_mzml_count} required .pkl files are present")

    # 파일 크기 기반 메모리 요구사항 계산 (실측 데이터 기반)
    file_memory_reqs, total_estimated_memory = calculate_memory_requirements_for_summation(
        mzmls, multiplier=60.0, min_memory_gb=2.0  # 실측: 500MB pkl → 28GB (60배 안전 여유)
    )

    if max_mem_gb is None:
        max_mem_gb = config.get_max_memory_limit()

    print(f"[DDA] Total estimated memory needed: {total_estimated_memory:.1f}GB")
    print(f"[DDA] Max memory limit: {max_mem_gb:.1f}GB")

    args_list = [(mzml_name, pkl_path, tol_ppm, min_fragments, min_coverage) for mzml_name, pkl_path in mzmls.items()]

    # 파일 크기 기반 동적 메모리 관리
    dda_results = {}
    summation_executor_map(fragment_summation_dda_worker, args_list, file_memory_reqs, max_mem_gb, dda_results)

    for mzml_name, file_res in dda_results.items():
        res[mzml_name] = file_res
        precursor_count = len(file_res) if file_res else 0
        print(f"[DDA] {os.path.basename(mzml_name)}: {precursor_count} precursors processed")

    # 최종 DDA 결과 요약
    print(f"\n[DDA] DDA summation completed:")
    for mzml_name, file_res in res.items():
        precursor_count = len(file_res) if file_res else 0
        print(f"[INFO] {os.path.basename(mzml_name)}: {precursor_count} precursors (final)")

    return res


def get_ms1_pattern(precursor_scans_info, tol_ppm):
    """
    Get MS1 intensity pattern from precursor scans info.
    Returns:
        ms1_pattern: { precursor_id: List[(scan_num, scan_intensity, scan_mofz, scan_energy, scan_rt, psm_info)] }
    """
    ms1_pattern = {}
    for precursor_id, scans in precursor_scans_info.items():
        theo_precursor_mz = scans[0][5]["precursor_mz"]
        ms1_pattern[precursor_id] = []
        for scan in scans:
            scan_intensity = scan[1]
            scan_mofz = scan[2]
            # if scan_mofz is in the precursor mz tolerence, records on ms1_pattern
            matched_ion_idx, matched_scan_idx = find_ion_matches(np.array([theo_precursor_mz]), scan_mofz, tol_ppm)
            if matched_ion_idx:
                matched_intensity = max(scan_intensity[matched_scan_idx])
                ms1_pattern[precursor_id].append(matched_intensity)

    return ms1_pattern


def fragment_deconvolution_worker(args):
    import gc

    mzml_name, pkl_path, tol_ppm, frag_ratio_thresh, min_fragments, min_coverage, ms1_flag, deconv_cache_dir = args

    # 캐시 파일 경로 설정
    base = os.path.splitext(os.path.basename(mzml_name))[0]
    cache_path = os.path.join(deconv_cache_dir, f"{base}_deconv.pkl") if deconv_cache_dir is not None else None

    # 이미 캐시 파일이 있으면 스킵
    if cache_path and os.path.exists(cache_path):
        # 캐시 파일 크기 정보와 함께 반환
        file_size_mb = os.path.getsize(cache_path) / 1024 / 1024
        return mzml_name, cache_path, True, file_size_mb  # True는 캐시에서 로드했음을 의미

    with open(pkl_path, "rb") as f:
        precursor_scans_info = pickle.load(f)

    # if ms1_flag is True, get ms1 pattern from mzml file or get cached ms1 pattern
    precursor_ms1_pattern = None
    if ms1_flag:
        ms1_cache_path = pkl_path.replace(".pkl", "_ms1.pkl")
        if os.path.exists(ms1_cache_path):
            with open(ms1_cache_path, "rb") as f:
                precursor_ms1_pattern = pickle.load(f)
            print(f"[DECONV] Loaded MS1 pattern from cache: {ms1_cache_path}")
        else:
            print(f"[DECONV] Getting MS1 pattern for {mzml_name}")
            precursor_ms1_pattern = get_ms1_pattern(precursor_scans_info, tol_ppm)
            print(f"[DECONV] MS1 patterns: {len(precursor_ms1_pattern)} precursors")
            with open(ms1_cache_path, "wb") as f:
                pickle.dump(precursor_ms1_pattern, f, protocol=pickle.HIGHEST_PROTOCOL)

    theo_prec_ions = find_shared_fragments_for_file(precursor_scans_info)
    file_dict = {}

    for precursor_id, parsed_scans in tqdm.tqdm(precursor_scans_info.items(), desc=f"{mzml_name}"):
        theo_fragments_info = theo_prec_ions[precursor_id]
        n_theo = len(theo_fragments_info["labels"])
        total_scan_info = list()

        for scan in parsed_scans:
            shared_precursors: list = scan[9]
            scan_num = scan[0]
            scan_intensity = scan[1]
            scan_mofz = scan[2]

            matched_ion_idx, matched_scan_idx = find_ion_matches(theo_fragments_info["mzs"], scan_mofz, tol_ppm)
            matched_mofz = scan_mofz[matched_scan_idx]
            matched_intensity = scan_intensity[matched_scan_idx]
            matched_labels = set(theo_fragments_info["labels"][i] for i in matched_ion_idx)

            deconv_ratio = {}
            for shared_prec in shared_precursors:
                shared_prec_ions = set(theo_prec_ions[shared_prec]["labels"])
                shared_frags = matched_labels & shared_prec_ions
                for shared_frag in shared_frags:
                    deconv_ratio.setdefault(shared_frag, 0.0)
                    deconv_ratio[shared_frag] += float(precursor_scans_info[shared_prec][0][6])
            deconv_ratio = {k: scan[6] / v for k, v in deconv_ratio.items() if v > 0}

            deconv_ratio = {lbl: (r if r >= frag_ratio_thresh else 0.0) for lbl, r in deconv_ratio.items()}
            if not deconv_ratio:
                continue

            matched_count = len(deconv_ratio)
            coverage = matched_count / n_theo
            if matched_count < min_fragments or coverage < min_coverage:
                continue

            total_scan_info.append(
                {
                    "scan_num": scan_num,
                    "matched_ion_idx": matched_ion_idx,
                    "matched_scan_mofz": matched_mofz,
                    "matched_intensity": matched_intensity,
                    "matched_labels": [str(theo_fragments_info["labels"][i]) for i in matched_ion_idx],
                    "deconv_ratio": {str(k): v for k, v in deconv_ratio.items()},
                }
            )
        file_dict[precursor_id] = (total_scan_info, precursor_ms1_pattern)

    # 저장 전에 요약 정보 수집
    precursor_count = len(file_dict)

    # Worker에서 직접 pkl 파일로 저장
    file_size_mb = 0
    if cache_path:
        os.makedirs(deconv_cache_dir, exist_ok=True)
        with open(cache_path, "wb") as f:
            pickle.dump(file_dict, f, protocol=pickle.HIGHEST_PROTOCOL)
        file_size_mb = os.path.getsize(cache_path) / 1024 / 1024
        print(f"[DECONV] Saved {cache_path} ({precursor_count} precursors, {file_size_mb:.1f}MB)")

    # 메모리 해제
    del file_dict
    del precursor_scans_info
    del theo_prec_ions
    if precursor_ms1_pattern:
        del precursor_ms1_pattern
    gc.collect()

    # 캐시 파일 경로와 요약 정보 반환
    return mzml_name, cache_path, False, file_size_mb  # False는 새로 처리했음을 의미


def fragment_deconvolution(
    mzml_pkl_map: dict,
    tol_ppm: float = 20.0,
    frag_ratio_thresh: float = 0.01,
    min_fragments: int = 5,
    min_coverage: float = 0.15,
    n_jobs: int = 4,
    est_mem_per_job_gb: int = 4,
    max_mem_gb: int = None,
    deconv_cache_dir: str = None,
    ms1_flag: bool = False,
):
    print(f"[DECONV] Starting deconvolution for {len(mzml_pkl_map)} mzML files...")

    # ✅ STEP 1: 필수 입력 파일 검증 (.pkl 파일)
    print("[DECONV] Validating required .pkl input files...")
    expected_mzml_count = len(mzml_pkl_map)
    missing_pkl_files = []
    found_pkl_files = []

    for mzml_name, pkl_path in mzml_pkl_map.items():
        if isinstance(pkl_path, (tuple, list)):
            pkl_path = pkl_path[0]  # 튜플인 경우 첫 번째 요소가 경로

        if not os.path.exists(pkl_path):
            missing_pkl_files.append((mzml_name, pkl_path))
        else:
            found_pkl_files.append((mzml_name, pkl_path))
            print(f"[DECONV]   ✓ {os.path.basename(mzml_name)}: {os.path.basename(pkl_path)}")

    # 필수 파일이 없으면 에러 발생
    if missing_pkl_files:
        print(f"[DECONV] ❌ CRITICAL ERROR: Missing {len(missing_pkl_files)} required .pkl files:")
        for mzml_name, pkl_path in missing_pkl_files:
            print(f"[DECONV]   ✗ {os.path.basename(mzml_name)}: {pkl_path}")

        raise RuntimeError(
            f"Deconvolution cannot proceed: {len(missing_pkl_files)}/{expected_mzml_count} required .pkl files are missing. "
            f"These files should have been created by mzML parsing step. "
            f"Please check if mzML parsing completed successfully."
        )

    print(f"[DECONV] ✅ All {expected_mzml_count} required .pkl files are present")

    # 파일 크기 기반 메모리 요구사항 계산
    file_memory_reqs, total_estimated_memory = calculate_memory_requirements_from_mzml_map(
        mzml_pkl_map, multiplier=1.0, min_memory_gb=0.2  # pkl 파일 크기만큼 메모리 필요 (1:1 비율)
    )

    if max_mem_gb is None:
        max_mem_gb = config.get_max_memory_limit()

    print(f"[DECONV] Processing {len(mzml_pkl_map)} mzML files for deconvolution...")
    print(f"[DECONV] Total estimated memory needed: {total_estimated_memory:.1f}GB")
    print(f"[DECONV] Max memory limit: {max_mem_gb:.1f}GB")

    args_list = []
    cached_results = {}

    # 기존 캐시 파일 확인
    for mzml_name, pkl_path in mzml_pkl_map.items():
        base = os.path.splitext(os.path.basename(mzml_name))[0]
        cache_path = os.path.join(deconv_cache_dir, f"{base}_deconv.pkl") if deconv_cache_dir is not None else None

        if cache_path and os.path.exists(cache_path):
            # 캐시 파일의 크기만 확인 (메모리에 로드하지 않음)
            try:
                file_size = os.path.getsize(cache_path)
                print(f"[DECONV] Found cache: {cache_path} ({file_size / 1024 / 1024:.1f}MB)")
                cached_results[mzml_name] = cache_path
            except Exception as e:
                print(f"[DECONV] Cache file error for {cache_path}: {e}, will reprocess")
                args_list.append(
                    (
                        mzml_name,
                        pkl_path,
                        tol_ppm,
                        frag_ratio_thresh,
                        min_fragments,
                        min_coverage,
                        ms1_flag,
                        deconv_cache_dir,
                    )
                )
        else:
            args_list.append(
                (
                    mzml_name,
                    pkl_path,
                    tol_ppm,
                    frag_ratio_thresh,
                    min_fragments,
                    min_coverage,
                    ms1_flag,
                    deconv_cache_dir,
                )
            )

    if args_list:
        # 파일 크기 기반 동적 메모리 관리
        process_results = {}
        deconvolution_executor_map(
            fragment_deconvolution_worker, args_list, file_memory_reqs, max_mem_gb, process_results
        )

        # 처리 결과를 cached_results에 통합
        for mzml_name, result in process_results.items():
            if isinstance(result, tuple) and len(result) >= 3:
                cache_path, is_cached, file_size_mb = result[0], result[1], result[2]
                cached_results[mzml_name] = cache_path  # 파일 경로만 저장
            else:
                print(f"[DECONV] Unexpected result format for {mzml_name}: {result}")

    # 최종 deconvolution 결과 요약 - 실제 파일 존재 여부 기준
    print(f"\n[DECONV] Deconvolution completed:")
    final_cache_paths = {}

    for mzml_name, pkl_path in mzml_pkl_map.items():
        base_name = os.path.splitext(os.path.basename(mzml_name))[0]
        expected_cache_path = os.path.join(deconv_cache_dir, f"{base_name}_deconv.pkl") if deconv_cache_dir else None

        if expected_cache_path and os.path.exists(expected_cache_path):
            file_size_mb = os.path.getsize(expected_cache_path) / 1024 / 1024
            final_cache_paths[mzml_name] = expected_cache_path
            print(f"[INFO] {os.path.basename(mzml_name)}: Cache ready ({file_size_mb:.1f}MB)")
        else:
            print(f"[WARN] {os.path.basename(mzml_name)}: Cache file missing")

    print(f"[INFO] Total deconv cache files: {len(final_cache_paths)}/{len(mzml_pkl_map)}")

    # 파일 경로만 반환 (메모리 절약)
    return final_cache_paths


def get_actual_available_memory_gb():
    """
    Linux의 buffer/cache를 고려한 실제 사용 가능한 메모리를 계산합니다.
    MemAvailable이 없으면 MemFree + Buffers + Cached로 계산합니다.
    """
    try:
        with open("/proc/meminfo", "r") as f:
            meminfo = {}
            for line in f:
                parts = line.split()
                if len(parts) >= 2:
                    key = parts[0].rstrip(":")
                    value = int(parts[1]) * 1024  # kB to bytes
                    meminfo[key] = value

        # MemAvailable이 있으면 사용 (Linux 3.14+)
        if "MemAvailable" in meminfo:
            available_bytes = meminfo["MemAvailable"]
        else:
            # 없으면 MemFree + Buffers + Cached로 계산
            available_bytes = meminfo.get("MemFree", 0) + meminfo.get("Buffers", 0) + meminfo.get("Cached", 0)

        return available_bytes / 1024**3  # bytes to GB
    except:
        # fallback to psutil
        return psutil.virtual_memory().available / 1024**3


def calculate_memory_requirements_from_mzml_map(mzml_pkl_map, multiplier=1.0, min_memory_gb=0.2):
    """
    mzML/pkl 맵에서 pkl 파일 크기를 우선으로 메모리 요구사항을 계산합니다.
    경험적 데이터:
    - deconv: pkl 파일 크기와 동일한 메모리 필요 (기본 multiplier=1.0)
    - summation: 500MB pkl → 28GB (56배) - 실제 측정값

    Args:
        mzml_pkl_map: {mzml_path: pkl_path} 딕셔너리
        multiplier: pkl 파일 크기 대비 메모리 배수 (기본값: 1.0 - deconv용)
        min_memory_gb: 최소 메모리 요구량 (기본값: 0.2GB)

    Returns:
        tuple: (file_memory_reqs, total_estimated_memory)
    """
    file_memory_reqs = []
    total_estimated_memory = 0

    for mzml_path, pkl_path in mzml_pkl_map.items():
        # pkl 파일 크기 확인 (경험적 데이터 적용)
        if pkl_path and os.path.exists(pkl_path):
            pkl_size_gb = os.path.getsize(pkl_path) / 1024**3
            # 경험적 데이터: pkl 크기 기반으로 메모리 계산
            estimated_memory_gb = max(pkl_size_gb * multiplier, min_memory_gb)
            file_memory_reqs.append((mzml_path, pkl_size_gb, estimated_memory_gb))
            total_estimated_memory += estimated_memory_gb
            print(
                f"[MEMORY] {os.path.basename(mzml_path)}: {pkl_size_gb:.1f}GB pkl → {estimated_memory_gb:.1f}GB memory needed"
            )
        elif os.path.exists(mzml_path):
            # pkl이 없지만 mzML이 있는 경우 - mzML 크기로 추정
            mzml_size_gb = os.path.getsize(mzml_path) / 1024**3
            # mzML 크기의 multiplier배로 추정
            estimated_memory_gb = max(mzml_size_gb * multiplier, min_memory_gb)
            file_memory_reqs.append((mzml_path, mzml_size_gb, estimated_memory_gb))
            total_estimated_memory += estimated_memory_gb
            print(
                f"[MEMORY] {os.path.basename(mzml_path)}: {mzml_size_gb:.1f}GB mzML → {estimated_memory_gb:.1f}GB memory needed"
            )
        else:
            # 파일이 없으면 최소값 사용
            estimated_memory_gb = min_memory_gb
            file_memory_reqs.append((mzml_path, 0, estimated_memory_gb))
            total_estimated_memory += estimated_memory_gb
            print(f"[MEMORY] {os.path.basename(mzml_path)}: No file, using {estimated_memory_gb:.1f}GB default")

    return file_memory_reqs, total_estimated_memory


def calculate_memory_requirements_for_summation(
    fragment_deconvolution_info: dict, multiplier: float = 60.0, min_memory_gb: float = 2.0
) -> tuple:
    """
    summation 작업에 필요한 메모리 요구사항을 계산한다.
    deconvolution pkl 파일 크기 기준으로 summation 메모리를 추정.

    Args:
        fragment_deconvolution_info: deconvolution 결과 정보 (파일 경로 또는 데이터)
        multiplier: pkl 파일 크기 대비 메모리 배수 (기본값: 60배)
        min_memory_gb: 최소 메모리 할당량 (GB)

    Returns:
        (file_memory_requirements_dict, total_estimated_memory)
    """
    import os

    file_memory_reqs = {}
    total_estimated_memory = 0.0

    for mzml_name, cache_data in fragment_deconvolution_info.items():
        cache_path = None
        existing_file_size_mb = None

        # cache_data에서 파일 경로 추출
        if isinstance(cache_data, tuple) and len(cache_data) >= 1:
            cache_path = cache_data[0]
            # 정확히 4개 요소 튜플인 경우 (deconvolution worker 결과) 파일 크기 정보 활용
            if len(cache_data) == 4 and isinstance(cache_data[3], (int, float)):
                # file_size_mb가 이미 있으면 사용 (더 정확함)
                existing_file_size_mb = cache_data[3]
        elif isinstance(cache_data, str):
            cache_path = cache_data

        if cache_path and os.path.exists(cache_path):
            try:
                # pkl 파일 크기 확인 (튜플에서 이미 제공된 크기 정보 우선 사용)
                if existing_file_size_mb is not None:
                    file_size_mb = existing_file_size_mb
                else:
                    file_size_mb = os.path.getsize(cache_path) / (1024 * 1024)

                estimated_memory_gb = max(min_memory_gb, (file_size_mb / 1024) * multiplier)

                file_memory_reqs[mzml_name] = estimated_memory_gb
                total_estimated_memory += estimated_memory_gb

                print(
                    f"[MEMORY] {os.path.basename(mzml_name)}: {file_size_mb:.1f}MB pkl → {estimated_memory_gb:.1f}GB estimated"
                )

            except Exception as e:
                print(f"[MEMORY] Failed to get size for {cache_path}: {str(e)}")
                file_memory_reqs[mzml_name] = min_memory_gb
                total_estimated_memory += min_memory_gb
        else:
            # 파일이 없거나 경로가 유효하지 않으면 기본값 사용
            file_memory_reqs[mzml_name] = min_memory_gb
            total_estimated_memory += min_memory_gb
            print(f"[MEMORY] {os.path.basename(mzml_name)}: No cache file, using default {min_memory_gb}GB")

    return file_memory_reqs, total_estimated_memory


def deconvolution_executor_map(worker_fn, args_list, file_memory_reqs, max_mem_gb, results):
    """
    Deconvolution 전용 실행자 - fragment_deconvolution_worker만 처리
    """
    import concurrent.futures
    import time

    # file_memory_reqs가 리스트인 경우 딕셔너리로 변환
    if isinstance(file_memory_reqs, list):
        memory_dict = {}
        for i, req in enumerate(file_memory_reqs):
            if len(req) >= 3:
                mzml_path, file_size, estimated_memory = req[0], req[1], req[2]
                memory_dict[mzml_path] = estimated_memory
            else:
                if i < len(args_list):
                    mzml_path = args_list[i][0]
                    memory_dict[mzml_path] = 2.0
        file_memory_reqs = memory_dict

    max_workers = min(8, len(args_list)) if args_list else 1

    print(f"[DECONV_EXECUTOR] Starting deconvolution executor with {len(args_list)} tasks")
    print(f"[DECONV_EXECUTOR] Max workers: {max_workers}, Max memory: {max_mem_gb:.1f}GB")
    print(f"[DECONV_EXECUTOR] Each worker will process 1 task and then terminate (max_tasks_per_child=1)")

    with concurrent.futures.ProcessPoolExecutor(max_workers=max_workers, max_tasks_per_child=1) as executor:
        futures = []
        pending_tasks = list(enumerate(args_list))

        while pending_tasks or futures:
            # 메모리 상태 확인
            system_avail_gb = get_actual_available_memory_gb()
            futures = [(f, task_info) for f, task_info in futures if not f.done()]

            # 실행 중인 작업들의 메모리 요구량 합산
            running_memory_gb = sum(task_info[2] for f, task_info in futures)

            # 실제 여유 메모리 = 시스템 여유 메모리 - 실행 중인 작업들의 예상 메모리
            actual_avail_gb = system_avail_gb - running_memory_gb

            # 새로운 작업 시작 가능한지 확인
            if pending_tasks and len(futures) < max_workers:
                task_idx, task_args = pending_tasks[0]
                mzml_file = task_args[0]

                required_memory = file_memory_reqs.get(mzml_file, 2.0)
                required_with_buffer = required_memory * 1.3
                min_available = max_mem_gb * 0.3

                # 새 작업을 추가한 후의 여유 메모리 계산
                projected_avail_gb = actual_avail_gb - required_memory
                projected_available_percent = (projected_avail_gb / max_mem_gb) * 100

                # 실제 여유 메모리가 충분하고, 새 작업 추가 후에도 15% 이상 여유가 있는지 확인
                can_add_worker = actual_avail_gb > required_with_buffer and projected_available_percent >= 15

                if can_add_worker:
                    future = executor.submit(worker_fn, task_args)
                    futures.append((future, (task_idx, mzml_file, required_memory)))
                    pending_tasks.pop(0)

                    print(
                        f"[DECONV_EXECUTOR] Started task {task_idx+1}/{len(args_list)}: {os.path.basename(mzml_file)}"
                    )
                    print(
                        f"[DECONV_EXECUTOR]   System: {system_avail_gb:.1f}GB, Running: {running_memory_gb:.1f}GB, Projected: {projected_avail_gb:.1f}GB"
                    )
                else:
                    if len(pending_tasks) > 0:
                        print(
                            f"[DECONV_EXECUTOR] Memory limited: need {required_memory:.1f}GB, actual available {actual_avail_gb:.1f}GB"
                        )
                        print(
                            f"[DECONV_EXECUTOR]   System: {system_avail_gb:.1f}GB, Running tasks using: {running_memory_gb:.1f}GB"
                        )

            # 완료된 작업 수집
            completed = [(f, task_info) for f, task_info in futures if f.done()]
            for future, (task_idx, mzml_file, used_memory) in completed:
                try:
                    result = future.result()

                    if result and len(result) >= 4:
                        # deconvolution worker: (mzml_name, cache_path, is_cached, file_size_mb)
                        key, cache_path, is_cached, file_size_mb = result[0], result[1], result[2], result[3]
                        results[key] = (cache_path, is_cached, file_size_mb)
                        print(
                            f"[DECONV_EXECUTOR] ✅ Completed: {os.path.basename(mzml_file)} -> {os.path.basename(cache_path)} ({file_size_mb:.1f}MB)"
                        )
                    else:
                        print(f"[DECONV_EXECUTOR] ❌ Task {task_idx+1} returned invalid result: {result}")

                except Exception as e:
                    print(f"[DECONV_EXECUTOR] ❌ Task {task_idx+1} failed: {str(e)}")

            if not completed and (pending_tasks or futures):
                time.sleep(0.5)

    print(f"[DECONV_EXECUTOR] ✅ All {len(args_list)} deconvolution tasks completed")
    print(f"[DECONV_EXECUTOR] Results: {len(results)} successful")
    return results


def summation_executor_map(worker_fn, args_list, file_memory_reqs, max_mem_gb, results):
    """
    Summation 전용 실행자 - fragment_summation_file_worker만 처리
    """
    import concurrent.futures
    import time

    # file_memory_reqs가 딕셔너리 형태인지 확인
    if isinstance(file_memory_reqs, list):
        memory_dict = {}
        for i, req in enumerate(file_memory_reqs):
            if len(req) >= 3:
                mzml_path, file_size, estimated_memory = req[0], req[1], req[2]
                memory_dict[mzml_path] = estimated_memory
            else:
                if i < len(args_list):
                    mzml_path = args_list[i][0]
                    memory_dict[mzml_path] = 2.0
        file_memory_reqs = memory_dict

    max_workers = min(8, len(args_list)) if args_list else 1

    print(f"[SUMMATION_EXECUTOR] Starting summation executor with {len(args_list)} tasks")
    print(f"[SUMMATION_EXECUTOR] Max workers: {max_workers}, Max memory: {max_mem_gb:.1f}GB")
    print(f"[SUMMATION_EXECUTOR] Each worker will process 1 task and then terminate (max_tasks_per_child=1)")

    with concurrent.futures.ProcessPoolExecutor(max_workers=max_workers, max_tasks_per_child=1) as executor:
        futures = []
        pending_tasks = list(enumerate(args_list))

        while pending_tasks or futures:
            # 메모리 상태 확인
            system_avail_gb = get_actual_available_memory_gb()
            futures = [(f, task_info) for f, task_info in futures if not f.done()]

            # 실행 중인 작업들의 메모리 요구량 합산
            running_memory_gb = sum(task_info[2] for f, task_info in futures)

            # 실제 여유 메모리 = 시스템 여유 메모리 - 실행 중인 작업들의 예상 메모리
            actual_avail_gb = system_avail_gb - running_memory_gb

            # 새로운 작업 시작 가능한지 확인
            if pending_tasks and len(futures) < max_workers:
                task_idx, task_args = pending_tasks[0]
                mzml_file = task_args[0]

                required_memory = file_memory_reqs.get(mzml_file, 2.0)
                required_with_buffer = required_memory * 1.3
                min_available = max_mem_gb * 0.3

                # 새 작업을 추가한 후의 여유 메모리 계산
                projected_avail_gb = actual_avail_gb - required_memory
                projected_available_percent = (projected_avail_gb / max_mem_gb) * 100

                # 실제 여유 메모리가 충분하고, 새 작업 추가 후에도 15% 이상 여유가 있는지 확인
                can_add_worker = actual_avail_gb > required_with_buffer and projected_available_percent >= 15

                if can_add_worker:
                    future = executor.submit(worker_fn, task_args)
                    futures.append((future, (task_idx, mzml_file, required_memory)))
                    pending_tasks.pop(0)

                    print(
                        f"[SUMMATION_EXECUTOR] Started task {task_idx+1}/{len(args_list)}: {os.path.basename(mzml_file)}"
                    )
                    print(
                        f"[SUMMATION_EXECUTOR]   System: {system_avail_gb:.1f}GB, Running: {running_memory_gb:.1f}GB, Projected: {projected_avail_gb:.1f}GB"
                    )
                else:
                    if len(pending_tasks) > 0:
                        print(
                            f"[SUMMATION_EXECUTOR] Memory limited: need {required_memory:.1f}GB, actual available {actual_avail_gb:.1f}GB"
                        )
                        print(
                            f"[SUMMATION_EXECUTOR]   System: {system_avail_gb:.1f}GB, Running tasks using: {running_memory_gb:.1f}GB"
                        )

            # 완료된 작업 수집
            completed = [(f, task_info) for f, task_info in futures if f.done()]
            for future, (task_idx, mzml_file, used_memory) in completed:
                try:
                    result = future.result()

                    if result and len(result) >= 3:
                        # summation worker: (mzml_name, cache_path, is_cached)
                        key, cache_path, is_cached = result[0], result[1], result[2]
                        results[key] = (cache_path, is_cached)
                        print(
                            f"[SUMMATION_EXECUTOR] ✅ Completed: {os.path.basename(mzml_file)} -> {os.path.basename(cache_path) if cache_path else 'None'}"
                        )
                    else:
                        print(f"[SUMMATION_EXECUTOR] ❌ Task {task_idx+1} returned invalid result: {result}")

                except Exception as e:
                    print(f"[SUMMATION_EXECUTOR] ❌ Task {task_idx+1} failed: {str(e)}")

            if not completed and (pending_tasks or futures):
                time.sleep(0.5)

    print(f"[SUMMATION_EXECUTOR] ✅ All {len(args_list)} summation tasks completed")
    print(f"[SUMMATION_EXECUTOR] Results: {len(results)} successful")
    return results
