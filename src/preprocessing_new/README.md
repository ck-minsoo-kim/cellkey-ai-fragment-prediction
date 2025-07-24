# CellKey AI Fragment Prediction - Preprocessing Pipeline v2.0

새로운 파일별 파이프라인 처리를 통한 메모리 효율적인 전처리 시스템

## 🚀 주요 개선사항

### 메모리 효율성
- **파일별 파이프라인**: 각 mzML 파일이 독립적으로 전체 파이프라인을 실행
- **즉시 메모리 해제**: 각 파일 처리 완료 즉시 메모리 해제
- **메모리 사용량 일정**: 파일 수와 무관하게 일정한 메모리 사용량

### 처리 속도 향상
- **병렬 파이프라인**: 빠른 파일이 느린 파일을 기다리지 않음
- **즉시 결과 확인**: 파일별로 완료되는 즉시 결과 확인 가능
- **실패 복구**: 개별 파일 실패가 전체에 영향 주지 않음

### 코드 구조 개선
- **모듈화된 설계**: 기능별로 분리된 깔끔한 모듈 구조
- **간소화된 로그**: 핵심 진행사항만 표시하는 깔끔한 로그
- **통합된 파서**: 검색 엔진별 파서 통합

## 📁 디렉토리 구조

```
preprocessing_new/
├── __init__.py                 # 패키지 초기화
├── config.py                   # 설정 관리
├── main.py                     # 단일 프로젝트 메인
├── bulk_run.py                 # 다중 프로젝트 실행
├── pipeline.py                 # 파이프라인 조정
├── README.md                   # 사용 설명서
├── parsers/                    # PSM 파서들
│   ├── __init__.py
│   └── psm_parser.py           # 통합 PSM 파서
└── processors/                 # 처리 단계들
    ├── __init__.py
    ├── mzml_processor.py       # mzML 파일 처리
    ├── fragment_analyzer.py    # 프래그먼트 분석
    └── csv_exporter.py         # CSV 내보내기
```

## 🔧 사용법

### 1. 단일 프로젝트 처리

```bash
# 기본 사용법 (로컬 파일)
python -m preprocessing_new.main \
    --psm /path/to/psm_file.tsv \
    --mzml /path/to/mzml_directory \
    --output /path/to/output_directory

# SFTP 원격 파일 처리
python -m preprocessing_new.main \
    --psm /path/to/psm_file.tsv \
    --mzml /dummy/path \
    --output /path/to/output_directory \
    --sftp-host 192.168.1.100 \
    --sftp-username user \
    --sftp-password password \
    --sftp-remote-path /remote/project/path \
    --temp-dir /tmp/downloads

# 고급 옵션
python -m preprocessing_new.main \
    --psm /path/to/psm_file.tsv \
    --mzml /path/to/mzml_directory \
    --output /path/to/output_directory \
    --mode dia \
    --engine diann \
    --workers 8 \
    --memory 16 \
    --rt-tol 0.3 \
    --ppm-tol 15.0 \
    --min-frags 3 \
    --top-n 50
```

### 2. 다중 프로젝트 처리 (로컬)

```bash
# 기본 사용법
python -m preprocessing_new.bulk_run \
    --input-dir /path/to/projects_directory \
    --output-dir /path/to/output_directory

# 고급 옵션
python -m preprocessing_new.bulk_run \
    --input-dir /path/to/projects_directory \
    --output-dir /path/to/output_directory \
    --memory 32 \
    --mode dia \
    --engine diann

# 프로젝트 스캔만 (실제 처리 안함)
python -m preprocessing_new.bulk_run \
    --input-dir /path/to/projects_directory \
    --output-dir /path/to/output_directory \
    --dry-run
```

### 3. SFTP 원격 프로젝트 처리

```bash
# 원격 서버의 모든 프로젝트 처리
python -m preprocessing_new.sftp_bulk_run \
    --psm-dir /path/to/local/psm/files \
    --sftp-host 192.168.1.100 \
    --sftp-username user \
    --sftp-password password \
    --sftp-base-path /remote/projects \
    --output-dir /path/to/output \
    --temp-dir /tmp/downloads

# 특정 프로젝트만 처리
python -m preprocessing_new.sftp_bulk_run \
    --psm-dir /path/to/local/psm/files \
    --sftp-host 192.168.1.100 \
    --sftp-username user \
    --sftp-password password \
    --sftp-base-path /remote/projects \
    --output-dir /path/to/output \
    --projects project1 project2

# 원격 프로젝트 목록만 확인
python -m preprocessing_new.sftp_bulk_run \
    --psm-dir /path/to/local/psm/files \
    --sftp-host 192.168.1.100 \
    --sftp-username user \
    --sftp-password password \
    --sftp-base-path /remote/projects \
    --output-dir /path/to/output \
    --dry-run
```

## ⚙️ 설정 옵션

### 필수 옵션
- `--psm`: PSM 파일 경로 (.tsv)
- `--mzml`: mzML 파일 디렉토리
- `--output`: 출력 디렉토리

### 처리 옵션
- `--mode`: 처리 모드 (`dia` 또는 `dda`, 기본값: `dia`)
- `--engine`: 검색 엔진 (`diann`, `sagepro`, `msfragger`, 기본값: `diann`)

### 시스템 리소스
- `--workers`: 최대 워커 수 (기본값: 메모리 기반 자동 계산)
- `--memory`: 메모리 제한 (GB, 기본값: 시스템 메모리의 80%)

### 처리 파라미터
- `--rt-tol`: RT 허용 오차 (기본값: 0.25)
- `--ppm-tol`: PPM 허용 오차 (기본값: 20.0)
- `--min-frags`: 최소 프래그먼트 개수 (기본값: 5)
- `--min-coverage`: 최소 커버리지 (기본값: 0.15)
- `--top-n`: 상위 N개 스캔 (기본값: 100)

### 고급 옵션
- `--no-ms1`: MS1 필터링 비활성화
- `--brute-force`: 강제 재처리 (캐시 무시)
- `--cache-dir`: 캐시 디렉토리 (기본값: output_dir/cache)

## 📊 출력 결과

### 파일 구조
```
output_directory/
├── topAll_sample1_fragment_pattern.csv           # 기본 결과
├── topAll_sample1_fragment_pattern.scaninfo.csv  # DIA 추가 정보
├── topAll_sample2_fragment_pattern.csv
├── topAll_sample2_fragment_pattern.scaninfo.csv
└── cache/                                         # 캐시 파일들
    ├── sample1.pkl
    └── sample2.pkl
```

### CSV 컬럼 설명
**기본 컬럼 (DDA/DIA 공통):**
- `precursor_id`: 프리커서 ID
- `ion_index`: 이온 인덱스
- `ion_mofz`: 이온 m/z 값
- `ion_intensity`: 이온 강도
- `ion_label`: 이온 레이블 (b1, y2 등)

**DIA 추가 컬럼:**
- `scan_numbers`: 스캔 번호들
- `scan_total_intensities`: 스캔별 총 강도
- `ion_scan_numbers`: 이온별 스캔 번호들
- `ion_scan_intensities`: 이온별 스캔 강도들
- `precursor_intensity`: 프리커서 강도 패턴

## 🔍 프로젝트 디렉토리 구조 (Bulk 처리용)

Bulk 처리를 위한 권장 프로젝트 구조:

```
projects_directory/
├── project1/
│   ├── report.tsv              # PSM 파일
│   └── mzML/                   # mzML 디렉토리
│       ├── sample1.mzML
│       └── sample2.mzML
├── project2/
│   ├── psm_results.tsv
│   └── raw/
│       ├── sample3.mzML
│       └── sample4.mzML
└── project3/
    ├── analysis.tsv
    ├── sample5.mzML            # 같은 디렉토리에도 가능
    └── sample6.mzML
```

## 🚨 에러 해결

### 일반적인 문제들

1. **메모리 부족**
   ```bash
   # 메모리 제한 줄이기
   --memory 4
   # 동시 프로젝트 수 줄이기 (bulk 처리시)
   --max-projects 1
   ```

2. **PSM 파일을 찾을 수 없음**
   - PSM 파일이 `.tsv` 형식인지 확인
   - 파일명이 `report.tsv`, `psm.tsv` 등인지 확인

3. **mzML 파일을 찾을 수 없음**
   - mzML 파일이 `.mzML` 또는 `.mzml` 확장자인지 확인
   - PSM 파일의 파일명과 mzML 파일명이 일치하는지 확인

4. **캐시 문제**
   ```bash
   # 캐시 무시하고 재처리
   --brute-force
   ```

## 🔄 기존 시스템과의 차이점

| 구분 | 기존 시스템 | 새로운 시스템 |
|------|-------------|---------------|
| **처리 방식** | 단계별 배치 처리 | 파일별 파이프라인 |
| **메모리 사용** | 모든 결과를 메모리에 보관 | 파일별 즉시 해제 |
| **처리 속도** | 느린 파일이 전체 지연 | 파일별 독립적 처리 |
| **실패 복구** | 전체 재시작 필요 | 실패 파일만 재처리 |
| **진행 확인** | 단계별 완료 후 확인 | 파일별 실시간 확인 |
| **코드 구조** | 복잡한 모놀리스 | 모듈화된 설계 |

이제 메모리 효율적이고 빠른 전처리가 가능합니다! 🎉 