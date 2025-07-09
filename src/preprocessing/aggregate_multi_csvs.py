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


def agg_entry(args):
    key, vecs, global_max_len = args
    agg = soft_max_aggregate(vecs, global_max_len)
    return (key[0], key[1], agg.astype(np.float32))


def main(input_glob="*.csv", output="aggregated_precursors.parquet", n_workers=8, test_ratio=0.1, random_seed=42):
    precursor_dict = defaultdict(list)
    files = glob(input_glob)
    print(f"[INFO] Found {len(files)} csv files.")
    with ThreadPoolExecutor(max_workers=n_workers) as pool:
        for df in tqdm(pool.map(read_csv, files), total=len(files)):
            for row in df.itertuples(index=False):
                key = (row.sequence, row.charge)
                precursor_dict[key].append(row.int_vec)

    all_lens = [len(v) for vecs in precursor_dict.values() for v in vecs]
    global_max_len = max(all_lens)

    precursor_items = [(key, vecs, global_max_len) for key, vecs in precursor_dict.items()]

    print(f"[INFO] Aggregating {len(precursor_items)} unique precursors...")
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        results = list(tqdm(pool.map(agg_entry, precursor_items), total=len(precursor_items)))

    # Parquet 저장
    df_out = pd.DataFrame(
        [
            {"sequence": seq, "charge": charge, "ion_intensity": ",".join(map(str, agg_vec))}
            for seq, charge, agg_vec in results
        ]
    )

    df_out.to_parquet(output, index=False)
    print(f"[✓] Aggregated data saved to {output}, length: {len(df_out)}")

    # Train/test split
    np.random.seed(random_seed)
    idx = np.random.permutation(len(df_out))
    test_size = int(len(df_out) * test_ratio)
    test_idx = idx[:test_size]
    train_idx = idx[test_size:]

    base = output.replace(".parquet", "")
    train_path = f"{base}_train.parquet"
    test_path = f"{base}_val.parquet"

    df_out.iloc[train_idx].to_parquet(train_path, index=False)
    df_out.iloc[test_idx].to_parquet(test_path, index=False)
    print(
        f"[✓] Train saved to {train_path} length: {len(df_out.iloc[train_idx])}, test saved to {test_path} length: {len(df_out.iloc[test_idx])}"
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--input_glob", type=str, default="*.csv")
    parser.add_argument("--output", type=str, default="aggregated_precursors.parquet")
    parser.add_argument("--n_workers", type=int, default=8)
    parser.add_argument("--test_ratio", type=float, default=0.1)
    parser.add_argument("--random_seed", type=int, default=42)
    args = parser.parse_args()

    main(args.input_glob, args.output, args.n_workers, args.test_ratio, args.random_seed)
