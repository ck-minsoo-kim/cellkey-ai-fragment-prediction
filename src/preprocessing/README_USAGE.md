# Preprocessing System - 실행 방법

## Import 오류 해결 완료

Python의 상대 import 문제를 해결하여 모든 스크립트가 정상적으로 실행됩니다.

## 실행 방법

### 1. 단일 프로젝트 처리

#### 방법 1: 래퍼 스크립트 사용 (권장)
```bash
cd src/preprocessing
python run_main.py --psm /path/to/report.tsv --mzml /path/to/mzml/files
```

#### 방법 2: 직접 실행
```bash
cd src/preprocessing
python main.py --psm /path/to/report.tsv --mzml /path/to/mzml/files
```

#### 방법 3: 모듈로 실행
```bash
cd src
python -m preprocessing.main --psm /path/to/report.tsv --mzml /path/to/mzml/files
```

### 2. 대량 처리

#### 방법 1: 래퍼 스크립트 사용 (권장)
```bash
cd src/preprocessing
python run_bulk_wrapper.py \
    --psm_root /path/to/psm/dirs \
    --nas_host 192.168.1.100 \
    --nas_username user \
    --nas_password password \
    --nas_path /nas/projects \
    --output_root /path/to/output
```

#### 방법 2: 직접 실행
```bash
cd src/preprocessing
python run_bulk.py \
    --psm_root /path/to/psm/dirs \
    --nas_host 192.168.1.100 \
    --nas_username user \
    --nas_password password \
    --nas_path /nas/projects \
    --output_root /path/to/output
```

## 해결된 문제

### 1. Import 오류
```
ImportError: attempted relative import beyond top-level package
```

**해결 방법**:
- 상대 import (`from ..config import config`) → 절대 import (`from config import config`)
- Python path 자동 설정으로 import 경로 문제 해결
- `__init__.py` 파일 추가로 패키지 구조 완성

### 2. 실행 경로 문제
**해결 방법**:
- 래퍼 스크립트로 실행 경로 자동 설정
- `sys.path.insert()` 로 import 경로 동적 추가
- 다양한 실행 방법 제공

## 파일 구조

```
src/preprocessing/
├── __init__.py                 # 패키지 초기화
├── config.py                   # 설정 관리
├── main.py                     # 단일 프로젝트 처리
├── run_bulk.py                 # 대량 처리
├── run_main.py                 # main.py 래퍼 (권장)
├── run_bulk_wrapper.py         # run_bulk.py 래퍼 (권장)
├── parser/
│   ├── __init__.py
│   ├── mzml_parser.py
│   └── ...
├── extractor/
│   ├── __init__.py
│   ├── pattern_finder.py
│   └── ...
└── pipeline/
    ├── __init__.py
    ├── dia_pipeline.py
    └── ...
```

## 사용 예시

### 기본 사용법
```bash
# 단일 프로젝트 (DIA 모드)
python run_main.py \
    --mode dia \
    --psm report.tsv \
    --mzml mzml_dir \
    --engine diann \
    --output_dir ./results

# 단일 프로젝트 (DDA 모드)
python run_main.py \
    --mode dda \
    --psm report.tsv \
    --mzml mzml_dir \
    --engine diann \
    --output_dir ./results

# 대량 처리
python run_bulk_wrapper.py \
    --psm_root /path/to/psm/dirs \
    --nas_host 192.168.1.100 \
    --nas_username user \
    --nas_password password \
    --nas_path /nas/projects \
    --output_root /path/to/output \
    --mode dia \
    --engine diann
```

### 고급 옵션
```bash
# 메모리 최적화
python run_main.py \
    --psm report.tsv \
    --mzml mzml_dir \
    --est_mem_per_job_gb 0.5 \
    --max_mem_gb 32.0

# 처리 파라미터 조정
python run_main.py \
    --psm report.tsv \
    --mzml mzml_dir \
    --rt_tol 0.25 \
    --top_n 100 \
    --tol_ppm 20.0 \
    --min_fragments 5 \
    --min_coverage 0.15
```

## 문제 해결

### 1. 여전히 Import 오류가 발생하는 경우
```bash
# Python path 확인
python -c "import sys; print('\n'.join(sys.path))"

# 현재 디렉토리 확인
pwd

# 래퍼 스크립트 사용
python run_main.py --help
```

### 2. 권한 오류
```bash
# 실행 권한 부여
chmod +x run_main.py run_bulk_wrapper.py
```

### 3. 의존성 오류
```bash
# requirements.txt 설치
pip install -r requirements.txt
```

## 성능 최적화 팁

### 1. 메모리 사용량 조정
```bash
# 메모리 부족 시
python run_main.py --est_mem_per_job_gb 0.3 --max_mem_gb 16.0

# 메모리 여유 시
python run_main.py --est_mem_per_job_gb 1.5 --max_mem_gb 64.0
```

### 2. CPU 사용량 확인
```bash
# 시스템 정보 확인
python -c "from config import config; config.print_system_info()"
```

### 3. 캐시 활용
```bash
# 캐시 디렉토리 지정
python run_main.py --cache_dir ./cache --brute_force
```

이제 모든 스크립트가 정상적으로 실행됩니다! 