#!/usr/bin/bash

# parser = argparse.ArgumentParser()
# parser.add_argument("--input_glob", type=str, default="*.csv")
# parser.add_argument("--output", type=str, default="aggregated_precursors.parquet")
# parser.add_argument("--n_workers", type=int, default=8)
# parser.add_argument("--test_ratio", type=float, default=0.1)
# parser.add_argument("--random_seed", type=int, default=42)

python aggregate_multi_csvs.py \
  --input_glob "./*.csv" \
  --output "ecoli_aggregated_precursors.parquet" \
  --n_workers 8 \
  --test_ratio 0.1 \
  --random_seed 42
