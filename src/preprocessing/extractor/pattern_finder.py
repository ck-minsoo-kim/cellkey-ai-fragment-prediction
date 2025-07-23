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

    # 각 mzML 파일의 초기 precursor 개수 출력
    for mzml_name, pkl_path in mzml_pkl_map.items():
        try:
            with open(pkl_path, "rb") as f:
                precursor_data = pickle.load(f)
            precursor_count = len(precursor_data) if precursor_data else 0
            print(f"[INFO] {os.path.basename(mzml_name)}: {precursor_count} precursors (initial)")
        except Exception as e:
            print(f"[WARN] Could not read {mzml_name}: {str(e)}")

    if mode == "dia":
        print("\n[DIA] Starting deconvolution scans...")
        fragment_deconvolution_info = fragment_deconvolution(
            mzml_pkl_map,
            n_jobs=n_jobs,
            deconv_cache_dir=cache_dir,
            tol_ppm=config.tol_ppm,
            frag_ratio_thresh=config.frag_ratio_thresh,
            min_fragments=config.min_fragments,
            min_coverage=config.min_coverage,
            ms1_flag=config.ms1_flag,
        )

        # Deconvolution 후 precursor 개수 출력
        print("\n[DIA] Deconvolution results:")
        for mzml_name, precursor_data in fragment_deconvolution_info.items():
            precursor_count = len(precursor_data) if precursor_data else 0
            print(f"[INFO] {os.path.basename(mzml_name)}: {precursor_count} precursors (after deconvolution)")

        print("\n[DIA] Starting summation scans...")
        fragment_patterns = fragment_summation(
            fragment_deconvolution_info,
            top_n=config.top_n,
            n_jobs=n_jobs,
            ms1_flag=config.ms1_flag,
            est_mem_per_job_gb=config.get_optimal_memory_per_job(),
            max_mem_gb=config.get_max_memory_limit(),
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
    mzml_name, precursor_fragment_scans, summary_method, top_n, ms1_flag = args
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
                print(f"Precursor {precursor_id} has low PCC ({pcc:.2f}), skipping...")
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
    return mzml_name, file_res


def fragment_summation(
    fragment_deconvolution_info: dict,
    summary_method: str = "sum",
    top_n: int = 100,
    n_jobs: int = 4,
    ms1_flag: bool = False,
    est_mem_per_job_gb: float = None,
    max_mem_gb: float = None,
):
    res = dict()
    print(f"[SUMMATION] Processing {len(fragment_deconvolution_info)} mzML files for summation...")

    args_list = [
        (mzml_name, precursor_fragment_scans, summary_method, top_n, ms1_flag)
        for mzml_name, precursor_fragment_scans in fragment_deconvolution_info.items()
    ]

    # 동적 메모리 기반 워커 관리 사용
    results = safe_executor_map(fragment_summation_worker, args_list, est_mem_per_job_gb, max_mem_gb)

    for mzml_name, file_res in results:
        res[mzml_name] = file_res
        precursor_count = len(file_res) if file_res else 0
        print(f"[SUMMATION] {os.path.basename(mzml_name)}: {precursor_count} precursors processed")

    # 최종 summation 결과 요약
    print(f"\n[SUMMATION] Summation completed:")
    for mzml_name, file_res in res.items():
        precursor_count = len(file_res) if file_res else 0
        print(f"[INFO] {os.path.basename(mzml_name)}: {precursor_count} precursors (final)")

    return res


def fragment_summation_dda_worker(args):
    mzml_name, pkl_path, tol_ppm, min_fragments, min_coverage = args
    with open(pkl_path, "rb") as f:
        precursor_scans = pickle.load(f)
    file_res = dict()
    print(mzml_name)
    print(len(precursor_scans), "precursors")
    for precursor_id, scans in precursor_scans.items():
        if not scans:
            print(scans)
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

    args_list = [(mzml_name, pkl_path, tol_ppm, min_fragments, min_coverage) for mzml_name, pkl_path in mzmls.items()]

    # 동적 메모리 기반 워커 관리 사용
    results = safe_executor_map(fragment_summation_dda_worker, args_list, est_mem_per_job_gb, max_mem_gb)

    for mzml_name, file_res in results:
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

    mzml_name, pkl_path, tol_ppm, frag_ratio_thresh, min_fragments, min_coverage, ms1_flag = args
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
            print(f"getting MS1 pattern for {mzml_name}")
            precursor_ms1_pattern = get_ms1_pattern(precursor_scans_info, tol_ppm)
            print(f"precursor_ms1_patterns: {len(precursor_ms1_pattern)} precursors")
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

    # 메모리 릴리즈
    del precursor_scans_info, theo_prec_ions, precursor_ms1_pattern
    gc.collect()

    # 현재 메모리 상태 출력
    avail_gb = psutil.virtual_memory().available / 1024**3
    print(f"[DECONV] Memory released after {os.path.basename(mzml_name)}, available: {avail_gb:.1f}GB")

    return mzml_name, file_dict


def fragment_deconvolution(
    mzml_pkl_map: dict,
    tol_ppm: float = 20.0,
    frag_ratio_thresh: float = 0.01,
    min_fragments: int = 5,
    min_coverage: float = 0.15,
    n_jobs: int = 4,
    est_mem_per_job_gb: int = None,
    max_mem_gb: int = None,
    deconv_cache_dir: str = None,
    ms1_flag: bool = False,
):
    # 메모리 사용량을 동적으로 계산 (deconvolution용 매우 보수적 설정)
    if est_mem_per_job_gb is None:
        total_mem_gb = psutil.virtual_memory().total / 1024**3
        # 시스템 메모리에 따라 동적으로 조정 (deconvolution은 메모리를 많이 사용)
        if total_mem_gb >= 64:
            est_mem_per_job_gb = 0.6  # 64GB 이상: 0.6GB per job (기존 1.0에서 대폭 감소)
        elif total_mem_gb >= 32:
            est_mem_per_job_gb = 0.4  # 32GB 이상: 0.4GB per job (기존 0.8에서 대폭 감소)
        else:
            est_mem_per_job_gb = 0.3  # 32GB 미만: 0.3GB per job (기존 0.5에서 감소)

        print(f"[DECONV] System memory: {total_mem_gb:.1f}GB, using {est_mem_per_job_gb}GB per job (conservative)")
    args_list = []
    cached_results = {}

    print(f"[DECONV] Processing {len(mzml_pkl_map)} mzML files for deconvolution...")

    for mzml_name, pkl_path in mzml_pkl_map.items():
        base = os.path.splitext(os.path.basename(mzml_name))[0]
        cache_path = os.path.join(deconv_cache_dir, f"{base}_deconv.pkl") if deconv_cache_dir is not None else None

        if cache_path and os.path.exists(cache_path):
            with open(cache_path, "rb") as f:
                cached_results[mzml_name] = pickle.load(f)
            precursor_count = len(cached_results[mzml_name]) if cached_results[mzml_name] else 0
            print(f"[DECONV] Loaded cache: {cache_path} ({precursor_count} precursors)")
        else:
            args_list.append((mzml_name, pkl_path, tol_ppm, frag_ratio_thresh, min_fragments, min_coverage, ms1_flag))

    results = cached_results

    if args_list:
        computed_results = safe_executor_map(fragment_deconvolution_worker, args_list, est_mem_per_job_gb, max_mem_gb)

        if deconv_cache_dir is not None:
            os.makedirs(deconv_cache_dir, exist_ok=True)
            for mzml_name, file_dict in computed_results.items():
                base = os.path.splitext(os.path.basename(mzml_name))[0]
                out_path = os.path.join(deconv_cache_dir, f"{base}_deconv.pkl")
                with open(out_path, "wb") as f:
                    pickle.dump(file_dict, f, protocol=pickle.HIGHEST_PROTOCOL)
                precursor_count = len(file_dict) if file_dict else 0
                print(f"[DECONV] Saved {out_path} ({precursor_count} precursors)")

        results.update(computed_results)

    # 최종 deconvolution 결과 요약
    print(f"\n[DECONV] Deconvolution completed:")
    for mzml_name, file_dict in results.items():
        precursor_count = len(file_dict) if file_dict else 0
        print(f"[INFO] {os.path.basename(mzml_name)}: {precursor_count} precursors")

    return results


def safe_executor_map(worker_fn, args_list, est_mem_per_job_gb=4.0, max_mem_gb=None, max_retries=3):
    """
    메모리 상황을 체크하며 워커를 동적으로 실행하는 map 함수.
    - worker_fn: 워커 함수
    - args_list: [(mzml_name, pkl_path, ...), ...]
    - est_mem_per_job_gb: 워커 1개당 예상 메모리(GB)
    - max_mem_gb: 전체 사용 허용 메모리(GB), None이면 시스템 메모리의 80%
    - max_retries: ProcessPool 재시작 최대 횟수
    """
    if max_mem_gb is None:
        max_mem_gb = psutil.virtual_memory().total / 1024**3 * 0.7  # 70%로 더 보수적

    print(f"[EXECUTOR] Starting parallel processing with {len(args_list)} tasks")
    print(f"[EXECUTOR] Estimated memory per job: {est_mem_per_job_gb}GB")
    print(f"[EXECUTOR] Max memory limit: {max_mem_gb:.1f}GB")
    print(f"[EXECUTOR] Max concurrent jobs: {int(max_mem_gb / est_mem_per_job_gb)}")

    results = {}
    # 최대 워커 수를 더 보수적으로 설정
    max_workers = min(int(max_mem_gb / est_mem_per_job_gb), len(args_list), 4)  # 최대 4개로 제한
    print(f"[EXECUTOR] Using ProcessPoolExecutor with max_workers={max_workers}")

    for retry in range(max_retries):
        try:
            print(f"[EXECUTOR] Attempt {retry + 1}/{max_retries}")

            with concurrent.futures.ProcessPoolExecutor(max_workers=max_workers) as executor:
                futures = []
                idx = 0

                while idx < len(args_list) or futures:
                    # 현재 실행 중인 워커 수
                    running = [f for f in futures if not f.done()]
                    avail_gb = psutil.virtual_memory().available / 1024**3
                    used_gb = psutil.virtual_memory().used / 1024**3

                    # deconvolution 처리용 극도로 보수적 메모리 조건 (60% 이상 여유 확보)
                    max_concurrent = int(max_mem_gb / est_mem_per_job_gb)
                    required_buffer = est_mem_per_job_gb * 2.0  # 100% 버퍼 필요 (2배 안전 마진)
                    min_available = max_mem_gb * 0.6  # 최소 60% 여유 메모리

                    # 스왑 사용량도 확인
                    swap_percent = psutil.swap_memory().percent

                    can_add_worker = (
                        idx < len(args_list)
                        and len(running) < max_concurrent
                        and avail_gb > required_buffer
                        and avail_gb > min_available
                        and swap_percent < 10  # 스왑 사용률 10% 미만
                    )

                    if can_add_worker:
                        futures.append(executor.submit(worker_fn, args_list[idx]))
                        print(
                            f"[EXECUTOR] Started job {idx+1}/{len(args_list)} (running: {len(running)+1}, avail: {avail_gb:.1f}GB, swap: {swap_percent:.1f}%)"
                        )
                        idx += 1
                    else:
                        # 디버깅 정보 출력 (10초마다)
                        if hasattr(safe_executor_map, "last_debug_time"):
                            if time.time() - safe_executor_map.last_debug_time > 10:
                                print(
                                    f"[EXECUTOR] DEBUG - idx: {idx}/{len(args_list)}, running: {len(running)}, max_concurrent: {max_concurrent}, avail: {avail_gb:.1f}GB, used: {used_gb:.1f}GB, swap: {swap_percent:.1f}%"
                                )
                                print(
                                    f"[EXECUTOR] DEBUG - can_add_worker: {can_add_worker}, required_buffer: {required_buffer:.1f}GB, min_available: {min_available:.1f}GB (60%+ required for deconv)"
                                )
                                safe_executor_map.last_debug_time = time.time()
                        else:
                            safe_executor_map.last_debug_time = time.time()

                        # 완료된 future 결과 수집
                        done_futures = [f for f in futures if f.done()]
                        for f in done_futures:
                            try:
                                res = f.result()
                                # mzml_name, file_dict 등으로 반환된다고 가정
                                results[res[0]] = res[1]
                                futures.remove(f)
                                print(f"[EXECUTOR] Completed job (running: {len(running)-1}, avail: {avail_gb:.1f}GB)")
                            except Exception as e:
                                import traceback

                                print(f"[EXECUTOR] Job failed: {str(e)}")
                                print(f"[EXECUTOR] Traceback: {traceback.format_exc()}")
                                futures.remove(f)

                        if not done_futures:
                            time.sleep(1)  # 대기 시간 단축

            print(f"[EXECUTOR] All {len(args_list)} jobs completed successfully")
            return results

        except concurrent.futures.process.BrokenProcessPool as e:
            print(f"[EXECUTOR] ProcessPool broken on attempt {retry + 1}: {str(e)}")
            print(f"[EXECUTOR] Completed {len(results)} out of {len(args_list)} tasks")

            if retry < max_retries - 1:
                print(f"[EXECUTOR] Retrying with smaller worker pool...")
                max_workers = max(1, max_workers // 2)  # 워커 수를 절반으로 줄임
                est_mem_per_job_gb *= 1.5  # 메모리 추정량 증가
                print(
                    f"[EXECUTOR] Reduced max_workers to {max_workers}, increased memory estimate to {est_mem_per_job_gb:.1f}GB"
                )

                # 미완료 작업만 다시 처리
                remaining_args = [arg for i, arg in enumerate(args_list) if arg[0] not in results]
                args_list = remaining_args
                print(f"[EXECUTOR] Remaining tasks: {len(args_list)}")

                import gc

                gc.collect()  # 강제 가비지 컬렉션
                time.sleep(5)  # 시스템 안정화 대기
            else:
                print(f"[EXECUTOR] Max retries reached. Returning partial results.")
                break

        except Exception as e:
            import traceback

            print(f"[EXECUTOR] Unexpected error on attempt {retry + 1}: {str(e)}")
            print(f"[EXECUTOR] Traceback: {traceback.format_exc()}")
            if retry < max_retries - 1:
                print(f"[EXECUTOR] Retrying...")
                time.sleep(5)
            else:
                print(f"[EXECUTOR] Max retries reached due to unexpected error.")
                break

    print(f"[EXECUTOR] Completed with {len(results)} out of {len(args_list)} tasks")
    return results
