import os
import pickle
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from glob import glob

import numpy as np
import pandas as pd
from tqdm import tqdm


def read_csv(filename):
    df = pd.read_csv(filename)
    df["charge"] = df["precursor_id"].str[-1].astype(int)
    df["sequence"] = df["precursor_id"].str[:-1]
    df["int_vec"] = df["ion_intensity"].str.split(",").apply(lambda x: np.array(x, dtype=float))
    return df[["sequence", "charge", "int_vec"]]


def soft_max_aggregate(vectors, global_max_len):
    padded = np.stack([np.pad(v, (0, global_max_len - len(v)), constant_values=0) for v in vectors], axis=0)
    max_val = np.max(padded, axis=0) + 1e-8
    weights = padded / max_val
    weights_sum = np.sum(weights, axis=0) + 1e-8
    weighted = padded * weights
    return np.sum(weighted, axis=0) / weights_sum


def weighted_mean_aggregate(vectors_with_counts, global_max_len):
    """프로젝트 간 aggregation을 위한 weighted mean (샘플 수 고려)"""
    vectors = [vc[0] for vc in vectors_with_counts]
    counts = np.array([vc[1] for vc in vectors_with_counts])

    # 벡터 패딩
    padded = np.stack([np.pad(v, (0, global_max_len - len(v)), constant_values=0) for v in vectors], axis=0)

    # 가중 평균 (스펙트럼 개수로 가중치)
    weighted_sum = (padded * counts[:, None]).sum(axis=0)
    total_count = counts.sum()

    return weighted_sum / total_count


def agg_entry(args):
    key, vecs, global_max_len, mzml_count = args
    agg = soft_max_aggregate(vecs, global_max_len)
    return (key[0], key[1], agg.astype(np.float32), len(vecs), mzml_count)  # 벡터 개수와 mzML 파일 수 반환


def final_agg_entry(args):
    """Final aggregation용 - 프로젝트별 mzML 파일 수를 가중치로 사용"""
    key, vecs_with_counts, global_max_len = args
    agg = weighted_mean_aggregate(vecs_with_counts, global_max_len)
    total_mzml_count = sum(vc[1] for vc in vecs_with_counts)  # 전체 mzML 파일 수
    project_count = len(vecs_with_counts)  # 참여한 프로젝트 수
    return (key[0], key[1], agg.astype(np.float32), total_mzml_count, project_count)


def find_project_csvs(output_dir="outputs"):
    """Hu, Mu로 시작하는 프로젝트의 pattern.csv 파일들을 찾음"""
    project_files = {}

    for project_name in os.listdir(output_dir):
        if not (project_name.startswith("Mu_") or project_name.startswith("Hu_")):
            continue
        if not project_name.endswith("TOF"):
            continue

        project_path = os.path.join(output_dir, project_name)
        if not os.path.isdir(project_path):
            continue

        csv_files = []

        # 직접 pattern.csv 파일 찾기
        for file in os.listdir(project_path):
            if file.endswith("_pattern.csv"):
                csv_files.append(os.path.join(project_path, file))

        # batch 디렉터리 안에서 pattern.csv 파일 찾기
        for item in os.listdir(project_path):
            item_path = os.path.join(project_path, item)
            if os.path.isdir(item_path) and item.startswith("batch_"):
                for file in os.listdir(item_path):
                    if file.endswith("_pattern.csv"):
                        csv_files.append(os.path.join(item_path, file))

        if csv_files:
            project_files[project_name] = csv_files
            print(f"[INFO] Found {len(csv_files)} CSV files in {project_name}")

    return project_files


def aggregate_project(project_name, csv_files, n_workers=8, output_dir="."):
    """하나의 프로젝트에 대해 aggregation 수행"""
    print(f"[INFO] Aggregating project: {project_name}")

    precursor_dict = defaultdict(list)
    precursor_mzml_count = defaultdict(set)  # 각 precursor가 발견된 mzML 파일들 추적

    with ThreadPoolExecutor(max_workers=n_workers) as pool:
        for i, df in enumerate(
            tqdm(pool.map(read_csv, csv_files), total=len(csv_files), desc=f"Reading {project_name}")
        ):
            mzml_id = i  # mzML 파일 인덱스를 ID로 사용
            for row in df.itertuples(index=False):
                key = (row.sequence, row.charge)
                precursor_dict[key].append(row.int_vec)
                precursor_mzml_count[key].add(mzml_id)  # 해당 mzML 파일에서 발견됨

    if not precursor_dict:
        print(f"[WARNING] No data found for {project_name}")
        return None

    all_lens = [len(v) for vecs in precursor_dict.values() for v in vecs]
    global_max_len = max(all_lens)

    precursor_items = [
        (key, vecs, global_max_len, len(precursor_mzml_count[key])) for key, vecs in precursor_dict.items()
    ]

    print(f"[INFO] Processing {len(precursor_items)} unique precursors for {project_name}...")
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        results = list(
            tqdm(pool.map(agg_entry, precursor_items), total=len(precursor_items), desc=f"Aggregating {project_name}")
        )

    df_out = pd.DataFrame(
        [
            {
                "sequence": seq,
                "charge": charge,
                "ion_intensity": ",".join(map(str, agg_vec)),
                "mzml_count": mzml_count,
            }
            for seq, charge, agg_vec, count, mzml_count in results
        ]
    )

    project_output = os.path.join(output_dir, f"{project_name}_aggregated.parquet")
    project_output_csv = os.path.join(output_dir, f"{project_name}_aggregated.csv")
    df_out.to_parquet(project_output, index=False)
    df_out.head(500).to_csv(project_output_csv, index=False)  # CSV는 처음 500행만
    print(
        f"[✓] {project_name} saved to {project_output} (full) and {project_output_csv} (sample 500), length: {len(df_out)}"
    )

    return df_out


def main(
    output_dir="outputs", final_output="all_projects_aggregated.parquet", n_workers=8, test_ratio=0.1, random_seed=42
):
    # 1. 프로젝트별 CSV 파일 찾기
    project_files = find_project_csvs(output_dir)

    if not project_files:
        print("[ERROR] No Hu_/Mu_ projects with pattern.csv files found!")
        return

    # 2. 각 프로젝트별로 aggregation (병렬 처리)
    output_dir_path = os.path.dirname(final_output) or "."

    # 이미 존재하는 프로젝트별 aggregation 파일 확인
    all_project_dfs = []
    projects_to_process = {}

    for project_name, csv_files in project_files.items():
        project_parquet = os.path.join(output_dir_path, f"{project_name}_aggregated.parquet")
        if os.path.exists(project_parquet):
            print(f"[INFO] Found existing aggregation for {project_name}, loading...")
            df = pd.read_parquet(project_parquet)
            all_project_dfs.append(df)
        else:
            projects_to_process[project_name] = csv_files

    # 처리해야 할 프로젝트가 있으면 aggregation 수행
    if projects_to_process:

        def process_project_wrapper(args):
            project_name, csv_files = args
            return aggregate_project(
                project_name, csv_files, max(1, n_workers // len(projects_to_process)), output_dir_path
            )

        if len(projects_to_process) > 1:
            # 여러 프로젝트가 있으면 프로젝트 레벨 병렬화
            with ThreadPoolExecutor(max_workers=min(len(projects_to_process), 4)) as pool:
                project_args = list(projects_to_process.items())
                results = pool.map(process_project_wrapper, project_args)
                all_project_dfs.extend([df for df in results if df is not None])
        else:
            # 프로젝트가 하나면 기존 방식
            for project_name, csv_files in projects_to_process.items():
                df = aggregate_project(project_name, csv_files, n_workers, output_dir_path)
                if df is not None:
                    all_project_dfs.append(df)

    if not all_project_dfs:
        print("[ERROR] No data was aggregated from any project!")
        return

    # 3. 전체 프로젝트 aggregation
    print("[INFO] Starting final aggregation across all projects...")

    precursor_dict = defaultdict(list)
    for df in all_project_dfs:
        for row in df.itertuples(index=False):
            key = (row.sequence, row.charge)
            int_vec = np.array(row.ion_intensity.split(","), dtype=float)
            mzml_count = getattr(row, "mzml_count", 1)  # 기존 파일 호환성
            precursor_dict[key].append((int_vec, mzml_count))

    all_lens = [len(vc[0]) for vecs_counts in precursor_dict.values() for vc in vecs_counts]
    global_max_len = max(all_lens)

    precursor_items = [(key, vecs_counts, global_max_len) for key, vecs_counts in precursor_dict.items()]

    print(f"[INFO] Final aggregation of {len(precursor_items)} unique precursors...")
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        results = list(
            tqdm(pool.map(final_agg_entry, precursor_items), total=len(precursor_items), desc="Final aggregation")
        )

    # 최종 결과 저장
    df_final = pd.DataFrame(
        [
            {
                "sequence": seq,
                "charge": charge,
                "ion_intensity": ",".join(map(str, agg_vec)),
                "total_mzml_count": total_mzml_count,
                "project_count": project_count,
            }
            for seq, charge, agg_vec, total_mzml_count, project_count in results
        ]
    )

    final_output_csv = final_output.replace(".parquet", ".csv")
    df_final.to_parquet(final_output, index=False)
    df_final.head(1000).to_csv(final_output_csv, index=False)  # CSV는 처음 1000행만
    print(
        f"[✓] Final aggregated data saved to {final_output} (full) and {final_output_csv} (sample 1000), length: {len(df_final)}"
    )

    # Train/test split
    np.random.seed(random_seed)
    idx = np.random.permutation(len(df_final))
    test_size = int(len(df_final) * test_ratio)
    test_idx = idx[:test_size]
    train_idx = idx[test_size:]

    base = final_output.replace(".parquet", "")
    train_path = f"{base}_train.parquet"
    test_path = f"{base}_val.parquet"
    train_path_csv = f"{base}_train.csv"
    test_path_csv = f"{base}_val.csv"

    df_final.iloc[train_idx].to_parquet(train_path, index=False)
    df_final.iloc[test_idx].to_parquet(test_path, index=False)
    df_final.iloc[train_idx].head(500).to_csv(train_path_csv, index=False)  # CSV는 처음 500행만
    df_final.iloc[test_idx].head(100).to_csv(test_path_csv, index=False)  # CSV는 처음 100행만
    print(
        f"[✓] Train saved to {train_path} (full)/{train_path_csv} (sample 500) length: {len(df_final.iloc[train_idx])}, test saved to {test_path} (full)/{test_path_csv} (sample 100) length: {len(df_final.iloc[test_idx])}"
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output_dir", type=str, default="outputs", help="Directory containing Hu_/Mu_ project folders"
    )
    parser.add_argument(
        "--final_output", type=str, default="all_projects_aggregated.parquet", help="Final aggregated output file"
    )
    parser.add_argument("--n_workers", type=int, default=8)
    parser.add_argument("--test_ratio", type=float, default=0.1)
    parser.add_argument("--random_seed", type=int, default=42)
    args = parser.parse_args()

    main(args.output_dir, args.final_output, args.n_workers, args.test_ratio, args.random_seed)
