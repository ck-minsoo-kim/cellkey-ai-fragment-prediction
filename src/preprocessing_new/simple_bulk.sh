#!/bin/bash

# CellKey AI Fragment Prediction - Preprocessing Pipeline v2.0
# Simplified bulk runner

INPUT_DIR="/home/dgwon/Workplace/cellkey-ai-fragment-prediction/data/raw/SBH_Massive"
OUTPUT_DIR="/home/dgwon/Workplace/cellkey-ai-fragment-prediction/outputs"
MEMORY=16  # Total memory limit in GB

echo "Starting bulk processing..."
echo "Input: $INPUT_DIR"
echo "Output: $OUTPUT_DIR" 
echo "Memory: ${MEMORY}GB"

python -m src.preprocessing_new.bulk_run \
    --input-dir "$INPUT_DIR" \
    --output-dir "$OUTPUT_DIR" \
    --memory $MEMORY \
    --mode dia \
    --engine diann 