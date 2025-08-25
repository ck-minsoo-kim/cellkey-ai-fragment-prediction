# bulk_run.sh 사용법

`bulk_run.sh`는 `run_bulk.py`를 실행하는 스크립트로, 여러 프로젝트의 PSM 파일과 mzML 파일을 일괄 처리합니다.
프로젝트 단위로 순회한다고 생각하면 좋습니다. main.py는 하나의 프로젝트에 대해서만 실행되어서 여러 프로젝트에 대해 수행하는 wrapper를 만들었다고 생각하시면 됩니다.

## 파라미터

1. **PSM_ROOT** - PSM 파일이 있는 project들이 모여 있는 루트 디렉토리
2. **NAS_HOST** - NAS 서버 IP 주소 (SFTP download용)
3. **NAS_USERNAME** - NAS 사용자명
4. **NAS_PASSWORD** - NAS 비밀번호
5. **NAS_PATH** - NAS에서 프로젝트들이 있는 경로 (반드시 아래에 PSM_ROOT와 같은 이름의 project가 있어야 함)
6. **OUTPUT_ROOT** - 결과 출력 디렉토리
7. **TEMP_DIR** - 임시 다운로드 디렉토리 (선택사항인데 없으면 아마 현재 디렉터리 쓸겁니다. 한 프로젝트 안에 MZML이 너무 클 경우를 상정하여 Chunk로 나눠서 각 chunk당 150GB인가 단위로 잘라서 수행하도록 짜뒀으므로 참고하세요)

## 데이터 구조

### 첫 번째 파라미터 (PSM_ROOT)
PSM 파일들이 프로젝트별로 구분되어 있는 디렉토리 구조:

```
/home/dgwon/Workplace/cellkey-ai-fragment-prediction/data/raw/Astral_Second/
├── Project_A/
│   ├── report.tsv
│   └── other_files/
├── Project_B/
│   ├── report.tsv
│   └── other_files/
└── Project_C/
    ├── report.tsv
    └── other_files/
```

각 프로젝트 폴더에는 반드시 `report.tsv` 파일이 있어야 합니다.

### 다섯 번째 파라미터 (NAS_PATH)
NAS에서 mzML 파일들이 프로젝트별로 구분되어 있는 경로:

```
/AIBI/2025_SBH_HDD/Astral_Second/
├── Project_A/
│   ├── sample1.mzML
│   ├── sample2.mzML
│   └── sample3.mzML
├── Project_B/
│   ├── sample1.mzML
│   └── sample2.mzML
└── Project_C/
    ├── sample1.mzML
    ├── sample2.mzML
    └── sample3.mzML
```

각 프로젝트 폴더에는 해당 프로젝트의 mzML 파일들이 저장되어 있어야 합니다.

## 실행 예시

```bash
./bulk_run.sh
```

스크립트는 PSM_ROOT의 각 프로젝트를 순회하며:
1. NAS에서 해당 프로젝트의 mzML 파일들을 다운로드
2. PSM 파일과 mzML 파일을 처리하여 결과 생성
3. OUTPUT_ROOT에 결과 저장
