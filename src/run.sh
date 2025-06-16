#!/bin/bash

# 실행 옵션
MODE="dia"  # or "dda"
PSM_PATH="./data/dia/dia_report.tsv"
MZML_PATH="./data/dia/*.mzML"
ENGINE="diann"  # or "msfragger"

# 파이썬 실행
python main.py \
  --mode "$MODE" \
  --psm "$PSM_PATH" \
  --mzml "$MZML_PATH" \
  --engine "$ENGINE"