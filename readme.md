# structure
project_root/  
├── data/  
│   ├── mzml/             ← mzML 파일  
│   └── psm/              ← 서치엔진별 PSM 파일  
├── config/  
│   └── settings.yaml     ← RT/mz tolerance, format config 등  
├── parser/  
│   ├── mzml_parser.py    ← mzML 공통 파서  
│   ├── psm_base.py       ← PSM 파서 추상클래스  
│   ├── psm_dia_nn.py     ← DIA-NN PSM 파서  
│   ├── psm_msfragger.py  ← MSFragger 등 확장 가능  
├── extractor/  
│   ├── scan_mapper.py    ← RT + isolation window 기반 스캔 매핑  
│   ├── xic_extractor.py  ← fragment m/z 기반 XIC 추출  
│   └── deconvolution.py  ← RT-aware 가중치 분배 or uniform 분배  
├── pipeline/  
│   ├── dda_pipeline.py   ← DDA 전용 처리 로직  
│   ├── dia_pipeline.py   ← DIA 전용 처리 로직  
│   └── common.py         ← 공통 처리 루틴 (예: fragment match)  
├── utils/  
│   └── spectrum_utils.py ← cosine similarity, ppm 계산 등  
├── main.py               ← 진입점: argument에 따라 DDA/DIA 처리  
└── requirements.txt


# DIA pipeline
1. PSM 파싱
2. mzML 로드
3. 각 PSM에 대해:
   a. matching scan 찾기 (RT + isolation window 기준)
   b. 각 fragment ion에 대해:
      - XIC 추출
      - RT filtering (Apex 기준 ± 0.5min)
      - intensity aggregate (max or mean)
   c. fragment별 intensity 분배 (multi-peptide deconvolution)
4. 결과 리턴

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