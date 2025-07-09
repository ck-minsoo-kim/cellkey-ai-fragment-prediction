#!/bin/bash

# 실행 옵션
MODE="dia"  # or "dda"
PSM_PATH="../../data/dia/dia_report.tsv"
MZML_DIR="../../data/dia"
ENGINE="diann"  # or "msfragger"
CORE=30

# 파이썬 실행
python main.py \
  --mode "$MODE" \
  --psm "$PSM_PATH" \
  --mzml "$MZML_DIR" \
  --engine "$ENGINE" \
  --core $CORE \
  --output_dir "" \
  --rt_tol 0.25 \