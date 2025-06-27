#!/bin/bash
python compare_results.py \
    --dia_csv topAll_CC20170118_SAM_Specter_Ecolidigest_DIA_01_fragment_pattern.csv \
    --dda_csv topAll_CC20170118_SAM_Specter_Ecolidigest_DDA_01_01_01_fragment_pattern.csv \
    --out_tsv dia_dda_similarity.tsv