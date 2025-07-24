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
        fragment_deconvolution_cache_paths = fragment_deconvolution(
            mzml_pkl_map,
            n_jobs=n_jobs,
            deconv_cache_dir=cache_dir,
            tol_ppm=config.tol_ppm,
            frag_ratio_thresh=config.frag_ratio_thresh,
            min_fragments=config.min_fragments,
            min_coverage=config.min_coverage,
            ms1_flag=config.ms1_flag,
        )

        # Deconvolution 후 캐시 파일 상태 출력
        print("\n[DIA] Deconvolution results:")
        for mzml_name, cache_info in fragment_deconvolution_cache_paths.items():
            if isinstance(cache_info, tuple) and len(cache_info) >= 3:
                cache_path, is_cached, file_size_mb = cache_info[0], cache_info[1], cache_info[2]
                status = "cached" if is_cached else "processed"
                print(f"[INFO] {os.path.basename(mzml_name)}: {status} ({file_size_mb:.1f}MB)")
            elif isinstance(cache_info, str):
                # 하위 호환성
                if os.path.exists(cache_info):
                    file_size = os.path.getsize(cache_info) / 1024 / 1024
                    print(f"[INFO] {os.path.basename(mzml_name)}: Cache ready ({file_size:.1f}MB)")
                else:
                    print(f"[WARN] {os.path.basename(mzml_name)}: Cache file missing")
            else:
                print(f"[WARN] {os.path.basename(mzml_name)}: Unknown cache info format")

        print("\n[DIA] Starting summation scans...")
        fragment_patterns = fragment_summation(
            fragment_deconvolution_cache_paths,
            top_n=config.top_n,
            n_jobs=n_jobs,
            ms1_flag=config.ms1_flag,
            est_mem_per_job_gb=config.get_optimal_memory_per_job(),
            max_mem_gb=config.get_max_memory_limit(),
            cache_dir=cache_dir,
        )

        # 최종 결과 precursor 개수 출력
        print("\n[DIA] Final results:")
        for mzml_name, precursor_data in fragment_patterns.items():
            precursor_count = len(precursor_data) if precursor_data else 0
            print(f"[INFO] {os.path.basename(mzml_name)}: {precursor_count} precursors (final)")

        return fragment_patterns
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

        # DDA 최종 결과 precursor 개수 출력
        print("\n[DDA] Final results:")
        for mzml_name, precursor_data in fragment_patterns.items():
            precursor_count = len(precursor_data) if precursor_data else 0
            print(f"[INFO] {os.path.basename(mzml_name)}: {precursor_count} precursors (final)")

        return fragment_patterns
    else:
        raise ValueError("mode must be 'dia' or 'dda'")


def fragment_summation_worker(args):
    mzml_name, precursor_fragment_scans, summary_method, top_n, ms1_flag, cache_dir = args

    # 캐시 파일 경로 생성
    base_name = os.path.splitext(os.path.basename(mzml_name))[0]
    summation_cache_path = os.path.join(cache_dir, f"{base_name}_summation.pkl")

    # 이미 캐시 파일이 있으면 성공으로 반환
    if os.path.exists(summation_cache_path):
        print(f"[SUMMATION] Using cached summation: {summation_cache_path}")
        return mzml_name, summation_cache_path, True  # (mzml_name, cache_path, is_cached)

    print(f"[SUMMATION] Processing {os.path.basename(mzml_name)}...")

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
    fragment_deconvolution_info: dict,
    summary_method: str = "sum",
    top_n: int = 100,
    n_jobs: int = 4,
    ms1_flag: bool = False,
    est_mem_per_job_gb: float = None,
    max_mem_gb: float = None,
    cache_dir: str = None,
):
    res = dict()
    print(f"[SUMMATION] Processing {len(fragment_deconvolution_info)} mzML files for summation...")

    # cache_dir이 지정되지 않으면 기본값 사용
    if cache_dir is None:
        cache_dir = "."

    # 디버깅: deconvolution_info 내용 확인
    print(f"[SUMMATION] DEBUG: fragment_deconvolution_info keys: {list(fragment_deconvolution_info.keys())}")
    for mzml_name, cache_data in fragment_deconvolution_info.items():
        print(f"[SUMMATION] DEBUG: {os.path.basename(mzml_name)} -> {type(cache_data)} {cache_data}")

    # fragment_deconvolution_info가 캐시 파일 경로들을 포함하므로 실제 데이터 로드
    loaded_deconv_info = {}
    mzml_files = []

    for mzml_name, cache_data in fragment_deconvolution_info.items():
        mzml_files.append(mzml_name)
        cache_path = None

        # cache_data가 튜플인지 문자열인지 확인
        if isinstance(cache_data, tuple):
            # deconvolution에서 반환된 튜플 형태
            if len(cache_data) >= 1:
                cache_path = cache_data[0]  # 첫 번째는 항상 cache_path
                print(f"[SUMMATION] DEBUG: Tuple format - cache_path: {cache_path}")
            else:
                print(f"[SUMMATION] DEBUG: Empty tuple for {mzml_name}")
                cache_path = None
        elif isinstance(cache_data, str):
            # 직접 캐시 파일 경로
            cache_path = cache_data
            print(f"[SUMMATION] DEBUG: String format - cache_path: {cache_path}")
        else:
            # 이미 로드된 데이터 (하위 호환성)
            print(f"[SUMMATION] DEBUG: Direct data format for {mzml_name}")
            loaded_deconv_info[mzml_name] = cache_data
            continue

        if cache_path and os.path.exists(cache_path):
            # 캐시 파일에서 로드
            try:
                with open(cache_path, "rb") as f:
                    loaded_data = pickle.load(f)
                loaded_deconv_info[mzml_name] = loaded_data
                print(f"[SUMMATION] Loaded deconvolution data from {cache_path} ({len(loaded_data)} entries)")
            except Exception as e:
                print(f"[SUMMATION] ERROR: Failed to load {cache_path}: {str(e)}")
                loaded_deconv_info[mzml_name] = {}
        else:
            print(f"[SUMMATION] Warning: Cache file not found or invalid: {cache_path}")
            # 빈 딕셔너리로 초기화
            loaded_deconv_info[mzml_name] = {}

    print(f"[SUMMATION] DEBUG: Final loaded_deconv_info has {len(loaded_deconv_info)} entries")
    for mzml_name, data in loaded_deconv_info.items():
        print(
            f"[SUMMATION] DEBUG: {os.path.basename(mzml_name)}: {len(data) if isinstance(data, dict) else 'non-dict'} precursors"
        )

    # 파일 크기 기반 메모리 요구사항 계산 (summation용 - 실측 데이터 기반)
    file_memory_reqs, total_estimated_memory = calculate_memory_requirements_for_summation(
        fragment_deconvolution_info, multiplier=60.0, min_memory_gb=2.0  # 실측: 500MB pkl → 28GB (60배 안전 여유)
    )

    if max_mem_gb is None:
        max_mem_gb = config.get_max_memory_limit()

    print(f"[SUMMATION] Total estimated memory needed: {total_estimated_memory:.1f}GB")
    print(f"[SUMMATION] Max memory limit: {max_mem_gb:.1f}GB")

    args_list = [
        (mzml_name, precursor_fragment_scans, summary_method, top_n, ms1_flag, cache_dir)
        for mzml_name, precursor_fragment_scans in loaded_deconv_info.items()
    ]

    # 파일 크기 기반 동적 메모리 관리 사용
    summation_results = {}
    print(f"[SUMMATION] DEBUG: Before executor_map, summation_results: {len(summation_results)}")

    file_based_executor_map(fragment_summation_worker, args_list, file_memory_reqs, max_mem_gb, summation_results)

    print(f"[SUMMATION] DEBUG: After executor_map, summation_results: {len(summation_results)}")
    for key, value in summation_results.items():
        if isinstance(value, tuple) and len(value) >= 2:  # (cache_path, is_cached)
            cache_path, is_cached = value[0], value[1]
            print(f"[SUMMATION] DEBUG: summation_results[{os.path.basename(key)}]: {cache_path} (cached: {is_cached})")
        else:
            print(f"[SUMMATION] DEBUG: summation_results[{os.path.basename(key)}]: {type(value)}")

    # 캐시 파일 경로 정보만 반환 (메모리 절약을 위해 실제 데이터 로드 안함)
    cache_info = {}
    for key, value in summation_results.items():
        if isinstance(value, tuple) and len(value) >= 2:
            cache_path, is_cached = value[0], value[1]
            if cache_path and os.path.exists(cache_path):
                cache_info[key] = cache_path
                print(f"[SUMMATION] {os.path.basename(key)}: Cache file ready (cached: {is_cached})")
            else:
                print(f"[SUMMATION] {os.path.basename(key)}: No cache file available")
        else:
            # 하위 호환성 - 직접 데이터가 전달된 경우 (예: DDA 모드)
            cache_info[key] = value
            precursor_count = len(value) if isinstance(value, dict) else 0
            print(f"[SUMMATION] {os.path.basename(key)}: {precursor_count} precursors processed (direct)")

    # 메모리 해제
    del loaded_deconv_info
    del summation_results
    import gc

    gc.collect()

    # 최종 summation 결과 요약
    print(f"\n[SUMMATION] Summation completed:")
    cache_file_count = sum(1 for v in cache_info.values() if isinstance(v, str) and v.endswith(".pkl"))
    direct_data_count = sum(1 for v in cache_info.values() if isinstance(v, dict))
    print(f"[INFO] Cache files created: {cache_file_count}")
    print(f"[INFO] Direct data entries: {direct_data_count}")
    print(f"[INFO] Total entries: {len(cache_info)}")

    return cache_info  # 캐시 파일 경로 정보만 반환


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
    print(f"[DDA] Processing {len(mzmls)} mzML files for DDA summation...")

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
    file_based_executor_map(fragment_summation_dda_worker, args_list, file_memory_reqs, max_mem_gb, dda_results)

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
    # 파일 크기 기반 메모리 요구사항 계산
    file_memory_reqs, total_estimated_memory = calculate_memory_requirements_from_mzml_map(
        mzml_pkl_map, multiplier=0.05, min_memory_gb=0.2  # 경험적 데이터: 10GB → 500MB (0.05배)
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

    results = cached_results

    if args_list:
        # 파일 크기 기반 동적 메모리 관리
        file_based_executor_map(fragment_deconvolution_worker, args_list, file_memory_reqs, max_mem_gb, results)

    # 최종 deconvolution 결과 요약
    print(f"\n[DECONV] Deconvolution completed:")
    for mzml_name, cache_info in results.items():
        if isinstance(cache_info, tuple) and len(cache_info) >= 3:
            cache_path, is_cached, file_size_mb = cache_info[0], cache_info[1], cache_info[2]
            print(f"[INFO] {os.path.basename(mzml_name)}: Cache ready ({file_size_mb:.1f}MB)")
        elif isinstance(cache_info, str) and os.path.exists(cache_info):
            file_size = os.path.getsize(cache_info) / 1024 / 1024
            print(f"[INFO] {os.path.basename(mzml_name)}: Cache ready ({file_size:.1f}MB)")
        else:
            print(f"[WARN] {os.path.basename(mzml_name)}: Cache file missing")

    return results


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


def calculate_memory_requirements_from_mzml_map(mzml_pkl_map, multiplier=0.05, min_memory_gb=0.2):
    """
    mzML/pkl 맵에서 파일 크기를 기반으로 메모리 요구사항을 계산합니다.
    경험적 데이터:
    - deconv: 10GB mzML → 500MB (0.05배)
    - summation: 500MB pkl → 28GB (56배) - 실제 측정값

    Args:
        mzml_pkl_map: {mzml_path: pkl_path} 딕셔너리
        multiplier: pkl 파일 크기 대비 메모리 배수 (기본값: 0.05 - deconv용)
        min_memory_gb: 최소 메모리 요구량 (기본값: 0.2GB)

    Returns:
        tuple: (file_memory_reqs, total_estimated_memory)
    """
    file_memory_reqs = []
    total_estimated_memory = 0

    for mzml_path, pkl_path in mzml_pkl_map.items():
        # mzML 파일 크기 확인 (경험적 데이터 적용)
        if os.path.exists(mzml_path):
            mzml_size_gb = os.path.getsize(mzml_path) / 1024**3
            # 경험적 데이터: 10GB mzML → 500MB deconv (0.05배)
            estimated_memory_gb = max(mzml_size_gb * multiplier, min_memory_gb)
            file_memory_reqs.append((mzml_path, mzml_size_gb, estimated_memory_gb))
            total_estimated_memory += estimated_memory_gb
            print(
                f"[MEMORY] {os.path.basename(mzml_path)}: {mzml_size_gb:.1f}GB mzML → {estimated_memory_gb:.1f}GB memory needed"
            )
        elif pkl_path and os.path.exists(pkl_path):
            # mzML이 없지만 pkl이 있는 경우 - pkl 크기로 추정
            pkl_size_gb = os.path.getsize(pkl_path) / 1024**3
            # pkl 크기의 5%로 추정 (pkl ≈ mzML 크기라고 가정)
            estimated_memory_gb = max(pkl_size_gb * multiplier, min_memory_gb)
            file_memory_reqs.append((mzml_path, pkl_size_gb, estimated_memory_gb))
            total_estimated_memory += estimated_memory_gb
            print(
                f"[MEMORY] {os.path.basename(mzml_path)}: {pkl_size_gb:.1f}GB pkl → {estimated_memory_gb:.1f}GB memory needed"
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

        # cache_data에서 파일 경로 추출
        if isinstance(cache_data, tuple) and len(cache_data) >= 1:
            cache_path = cache_data[0]
        elif isinstance(cache_data, str):
            cache_path = cache_data

        if cache_path and os.path.exists(cache_path):
            try:
                # pkl 파일 크기 확인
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


def file_based_executor_map(worker_fn, args_list, file_memory_reqs, max_mem_gb, results):
    """
    파일별 메모리 요구사항을 고려한 동적 실행자 매핑

    Args:
        worker_fn: 실행할 워커 함수
        args_list: [(task_args), ...] 형태의 작업 목록
        file_memory_reqs: 파일별 메모리 요구사항 (딕셔너리 또는 리스트)
        max_mem_gb: 최대 메모리 제한 (GB)
        results: 결과를 저장할 딕셔너리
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
                # args_list에서 mzML 경로 추출 시도
                if i < len(args_list):
                    mzml_path = args_list[i][0]  # 첫 번째 인수가 보통 mzML 경로
                    memory_dict[mzml_path] = 2.0  # 기본값
        file_memory_reqs = memory_dict

    max_workers = min(8, len(args_list)) if args_list else 1

    print(f"[EXECUTOR] Starting file-based executor with {len(args_list)} tasks")
    print(f"[EXECUTOR] Max workers: {max_workers}, Max memory: {max_mem_gb:.1f}GB")

    with concurrent.futures.ProcessPoolExecutor(max_workers=max_workers) as executor:
        futures = []  # [(future, (task_idx, mzml_file, required_memory))]
        pending_tasks = list(enumerate(args_list))  # [(idx, task_args)]

        while pending_tasks or futures:
            # 메모리 상태 확인
            avail_gb = get_actual_available_memory_gb()
            futures = [(f, task_info) for f, task_info in futures if not f.done()]

            # 새로운 작업 시작 가능한지 확인
            if pending_tasks and len(futures) < max_workers:
                task_idx, task_args = pending_tasks[0]
                mzml_file = task_args[0]  # 첫 번째 인수가 mzML 파일 경로

                # 해당 파일의 메모리 요구량 확인
                required_memory = file_memory_reqs.get(mzml_file, 2.0)  # 기본 2GB
                required_with_buffer = required_memory * 1.3  # 30% 버퍼
                min_available = max_mem_gb * 0.2  # 전체의 20%는 여유 확보

                can_add_worker = avail_gb > required_with_buffer and avail_gb > min_available

                if can_add_worker:
                    future = executor.submit(worker_fn, task_args)
                    futures.append((future, (task_idx, mzml_file, required_memory)))
                    pending_tasks.pop(0)

                    print(
                        f"[EXECUTOR] Started task {task_idx+1}/{len(args_list)}: {os.path.basename(mzml_file)} "
                        f"(need: {required_memory:.1f}GB, running: {len(futures)}, avail: {avail_gb:.1f}GB)"
                    )
                else:
                    if len(pending_tasks) > 0:
                        print(
                            f"[EXECUTOR] Memory limited: need {required_memory:.1f}GB, available {avail_gb:.1f}GB, "
                            f"running: {len(futures)}, pending: {len(pending_tasks)}"
                        )

            # 완료된 작업 수집
            completed = [(f, task_info) for f, task_info in futures if f.done()]
            for future, (task_idx, mzml_file, used_memory) in completed:
                try:
                    result = future.result()
                    print(f"[EXECUTOR] DEBUG: Task {task_idx+1} result type: {type(result)}")
                    print(f"[EXECUTOR] DEBUG: Task {task_idx+1} result content: {result}")

                    if result:
                        if len(result) >= 3:
                            # summation worker: (mzml_name, cache_path, is_cached)
                            key, cache_path, is_cached = result[0], result[1], result[2]
                            results[key] = (cache_path, is_cached)
                            print(
                                f"[EXECUTOR] Completed task {task_idx+1}: {os.path.basename(mzml_file)} (freed: {used_memory:.1f}GB)"
                            )
                            print(
                                f"[EXECUTOR] DEBUG: Added to results - Key: {key}, Cache: {cache_path}, Cached: {is_cached}"
                            )
                        elif len(result) >= 2:
                            # 기존 형식: (mzml_name, data)
                            key, value = result[0], result[1]
                            results[key] = value
                            print(
                                f"[EXECUTOR] Completed task {task_idx+1}: {os.path.basename(mzml_file)} (freed: {used_memory:.1f}GB)"
                            )
                            print(f"[EXECUTOR] DEBUG: Added to results - Key: {key}, Value type: {type(value)}")
                            if isinstance(value, dict):
                                print(f"[EXECUTOR] DEBUG: Value dict size: {len(value)}")
                        else:
                            print(f"[EXECUTOR] Task {task_idx+1} returned insufficient data: {result}")
                    else:
                        print(f"[EXECUTOR] Task {task_idx+1} returned None")
                except Exception as e:
                    print(f"[EXECUTOR] Task {task_idx+1} failed: {str(e)}")
                    import traceback

                    print(f"[EXECUTOR] Traceback: {traceback.format_exc()}")

            # CPU 사용률 조절을 위한 짧은 대기
            if not completed and (pending_tasks or futures):
                time.sleep(0.5)

    print(f"[EXECUTOR] All {len(args_list)} tasks completed")
    print(f"[EXECUTOR] DEBUG: Final results dict size: {len(results)}")
    for key, value in results.items():
        if isinstance(value, tuple) and len(value) >= 2:
            cache_path, is_cached = value[0], value[1]
            print(f"[EXECUTOR] DEBUG: Result {os.path.basename(key)}: cache={cache_path}, cached={is_cached}")
        elif isinstance(value, dict):
            print(f"[EXECUTOR] DEBUG: Result {os.path.basename(key)}: {len(value)} items (direct data)")
        else:
            print(f"[EXECUTOR] DEBUG: Result {os.path.basename(key)}: {type(value)}")

    if not results:
        print("[EXECUTOR] No results to return")

    return results
