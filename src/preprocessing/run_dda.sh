#!/bin/bash

# 실행 옵션
MODE="dda"  # or "dda"
PSM_PATH="../data/dda/report_ecoli_dda.tsv"
MZML_DIR="../data/dda"
ENGINE="sagepro"  # or "msfragger"
CORE=30

# 파이썬 실행
python main.py \
  --mode "$MODE" \
  --psm "$PSM_PATH" \
  --mzml "$MZML_DIR" \
  --engine "$ENGINE" \
  --core $CORE