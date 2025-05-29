```cmd
## Execution command
python main.py [target_dir] --engine [MSFragger | MSGF]
## ex> target_dir: ./hela_data, ./ecoli_data, ../NIA_DATA/GBM, ... etc. in AI Voucher server
```

# Readme in English
## Purpose
- Processes psm, mzml files generated from various sources such as CPTAC, in-house data, etc. into training/test data for Fragment prediction model.
- Responds to various search engines such as MSGF, MSFragger, etc.
- Handling for peptides found as duplicates
    - Currently, we only keep the peptide with the highest psm_score and drop the rest.
    - Need to develop logic to summarize all peptide fragmentation patterns in the future (weighted sum, etc.)

## Version
- Python 3.12 or up

## Set up the environment
- conda env create -f environment.yml

## Structure
```
ROOT
├── main.py
├── cptac_handler.py
├── environment.yml
├── ion_calculator.py
├── mass_info.py
├── rsync_NAS_CPTAC.py
├── utils.py
├── test_code
│ ├── test_cptac_handler.py
│ └── test_ion_calculator.py
└── README.md
```

## Functions
- See the docstring for each module, function for detailed functionality.
- Reads a pair of psm-mzml files.
- Calculate the theoretical ion mass of a peptide.
- Find the ion mass peak in the psm matched spectrum for each peptide.
- If there are multiple identical peptide-charge pairs, keep only the one with the highest psm score. (modification required)
- Process into training data format.

Translated with www.DeepL.com/Translator (free version)


# 한국어 README
## 목적
- CPTAC, inhouse data등 여러 소스에서 생성됨 psm, mzml 파일들을 처리하여 Fragment prediction model의 training/test 데이터로 가공.
- MSGF, MSFragger 등 다양한 search engine에 대응
- 중복으로 발견되는 peptide에 대한 처리
    - 현재는 가장 높은 psm_score를 갖는 Peptide만 남기고 나머지는 drop
    - 추후 모든 peptide fragmentation pattern을 summation하는 로직 개발 필요 (weighted sum 등)

## 버전
- Python 3.12 or up

## 환경설정
- conda env create -f environment.yml

## 구조
```
ROOT
├── main.py
├── cptac_handler.py
├── environment.yml
├── ion_calculator.py
├── mass_info.py
├── rsync_NAS_CPTAC.py
├── utils.py
├── test_code
│   ├── test_cptac_handler.py
│   └── test_ion_calculator.py
└── README.md
```

## 기능
- 자세한 기능은 각 모듈, 함수마다 docstring 참조할 것.
- psm-mzml 파일 pair를 읽는다.
- peptide의 이론적인 ion mass를 계산한다.
- peptide 별로 psm 매칭된 spectrum에서 ion mass peak을 찾는다.
- 동일한 peptide-charge pair가 여럿 있을 경우 가장 높은 psm score를 갖는 경우만 남긴다. (수정 필요)
- training data 형식으로 가공한다.
