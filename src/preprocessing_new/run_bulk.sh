#!/bin/bash

# CellKey AI Fragment Prediction - Preprocessing Pipeline v2.0
# Simple bulk runner script (for record keeping)

python -m src.preprocessing_new.bulk_run \
    --input-dir /home/dgwon/Workplace/cellkey-ai-fragment-prediction/data/raw/SBH_Massive \
    --output-dir /home/dgwon/Workplace/cellkey-ai-fragment-prediction/outputs \
    --mode dia \
    --engine diann \
    --memory 16 \
    --rt-tol 0.25 \
    --ppm-tol 20.0 \
    --min-frags 5 \
    --min-coverage 0.15 \
    --top-n 100 