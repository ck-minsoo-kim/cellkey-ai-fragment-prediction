#!/bin/bash

# CellKey AI Fragment Prediction - SFTP Bulk Runner
# Simple SFTP bulk runner script (for record keeping)

PSM_DIR="/home/dgwon/Workplace/cellkey-ai-fragment-prediction/data/raw/SBH_Massive"
SFTP_HOST="192.168.0.130"
SFTP_USERNAME="cellkey_hu"
SFTP_PASSWORD="Cellkey_1234"
SFTP_BASE_PATH="/AIBI/2025_SBH_HDD/2_MassIVE_mzML/"
OUTPUT_DIR="/home/dgwon/Workplace/cellkey-ai-fragment-prediction/outputs"
TEMP_DIR="/nvme2/temp"
MEMORY=16  # Total memory limit in GB

echo "Starting SFTP bulk processing..."
echo "PSM directory: $PSM_DIR"
echo "SFTP server: $SFTP_HOST:$SFTP_BASE_PATH"
echo "Output: $OUTPUT_DIR"
echo "Temp: $TEMP_DIR"
echo "Memory: ${MEMORY}GB"

python -m src.preprocessing_new.sftp_bulk_run \
    --psm-dir "$PSM_DIR" \
    --sftp-host "$SFTP_HOST" \
    --sftp-username "$SFTP_USERNAME" \
    --sftp-password "$SFTP_PASSWORD" \
    --sftp-base-path "$SFTP_BASE_PATH" \
    --output-dir "$OUTPUT_DIR" \
    --temp-dir "$TEMP_DIR" \
    --memory $MEMORY \
    --mode dia \
    --engine diann 