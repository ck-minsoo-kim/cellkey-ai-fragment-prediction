# Preprocessing System - Refactored

리팩터링된 preprocessing 시스템은 통합된 설정 관리와 동적 CPU/메모리 관리를 제공합니다.

## 주요 개선사항

### 1. 통합 설정 관리 (`config.py`)
- 모든 파라미터를 중앙에서 관리
- argparse 기반 명령행 인터페이스
- 동적 CPU/메모리 계산

### 2. 동적 리소스 관리
- **CPU**: 가용 CPU의 80% 자동 사용
- **메모리**: 시스템 메모리에 따른 최적 워커 수 계산
- **실시간 모니터링**: 메모리 사용량 추적

### 3. 통합 파라미터
- 모든 파라미터를 argparse로 관리
- 기본값 자동 설정
- 일관된 인터페이스

## 사용법

### 1. 단일 프로젝트 처리 (`main.py`)

```bash
# 기본 사용법
python main.py --psm /path/to/report.tsv --mzml /path/to/mzml/files

# DIA 모드 (기본값)
python main.py --mode dia --psm report.tsv --mzml mzml_dir --engine diann

# DDA 모드
python main.py --mode dda --psm report.tsv --mzml mzml_dir --engine diann

# 고급 옵션
python main.py \
    --mode dia \
    --psm report.tsv \
    --mzml mzml_dir \
    --engine diann \
    --rt_tol 0.25 \
    --output_dir ./results \
    --cache_dir ./cache \
    --brute_force \
    --top_n 100 \
    --tol_ppm 20.0 \
    --frag_ratio_thresh 0.01 \
    --min_fragments 5 \
    --min_coverage 0.15 \
    --ms1_flag \
    --est_mem_per_job_gb 1.0 \
    --max_mem_gb 64.0
```

### 2. 대량 처리 (`run_bulk.py`)

```bash
# 기본 사용법
python run_bulk.py \
    --psm_root /path/to/psm/dirs \
    --nas_host 192.168.1.100 \
    --nas_username user \
    --nas_password password \
    --nas_path /nas/projects \
    --output_root /path/to/output

# 추가 옵션
python run_bulk.py \
    --psm_root /path/to/psm/dirs \
    --nas_host 192.168.1.100 \
    --nas_username user \
    --nas_password password \
    --nas_path /nas/projects \
    --output_root /path/to/output \
    --temp_dir /tmp/bulk_processing \
    --mode dia \
    --engine diann \
    --rt_tol 0.25 \
    --brute_force \
    --top_n 100 \
    --tol_ppm 20.0 \
    --frag_ratio_thresh 0.01 \
    --min_fragments 5 \
    --min_coverage 0.15 \
    --ms1_flag \
    --est_mem_per_job_gb 1.0 \
    --max_mem_gb 64.0
```

## 파라미터 설명

### 기본 파라미터
- `--mode`: 분석 모드 (`dda` 또는 `dia`, 기본값: `dia`)
- `--psm`: PSM 파일 경로 (필수)
- `--mzml`: mzML 파일/디렉토리 경로 (필수)
- `--engine`: 검색 엔진 (`diann`, `msfragger`, `sagepro`, 기본값: `diann`)
- `--rt_tol`: RT 허용 오차 (기본값: 0.25)
- `--output_dir`: 출력 디렉토리 (기본값: 현재 디렉토리)
- `--cache_dir`: 캐시 디렉토리 (기본값: 빈 문자열)

### 처리 파라미터
- `--brute_force`: 캐시가 있어도 강제 재처리
- `--top_n`: 합산에 사용할 상위 스캔 수 (기본값: 100)
- `--tol_ppm`: fragment 매칭 허용 오차 (기본값: 20.0)
- `--frag_ratio_thresh`: fragment 비율 임계값 (기본값: 0.01)
- `--min_fragments`: 최소 fragment 수 (기본값: 5)
- `--min_coverage`: 최소 coverage 임계값 (기본값: 0.15)
- `--ms1_flag`: MS1 패턴 필터링 활성화

### 메모리 관리 파라미터
- `--est_mem_per_job_gb`: 작업당 예상 메모리 (GB, 자동 계산)
- `--max_mem_gb`: 최대 메모리 제한 (GB, 자동 계산)

### NAS 관련 파라미터 (bulk processing용)
- `--nas_host`: NAS 호스트 주소
- `--nas_username`: NAS 사용자명
- `--nas_password`: NAS 비밀번호
- `--nas_path`: NAS 프로젝트 경로
- `--psm_root`: PSM 루트 디렉토리
- `--output_root`: 출력 루트 디렉토리
- `--temp_dir`: 임시 디렉토리

## 동적 리소스 관리

### CPU 관리
- 시스템의 가용 CPU 코어 수를 자동 감지
- 기본적으로 80% 사용 (예: 16코어 → 13코어 사용)
- 메모리와 작업 수에 따라 동적 조정

### 메모리 관리
- 시스템 메모리에 따른 최적 설정:
  - **64GB 이상**: 1.0GB per job
  - **32GB 이상**: 0.8GB per job
  - **32GB 미만**: 0.5GB per job
- 최대 메모리 사용량: 전체 메모리의 80%
- 실시간 메모리 모니터링 및 워커 수 조정

### 예시 출력
```
[CONFIG] System Info:
  CPU cores: 16 (using 13)
  Total memory: 64.0GB
  Available memory: 48.5GB
  Memory per job: 1.0GB
  Max memory limit: 51.2GB

[MZML] Starting parallel processing with 56 mzML files
[MZML] Estimated memory per job: 1.0GB
[MZML] Max memory limit: 51.2GB
[MZML] Max concurrent jobs: 51
[MZML] Using Pool with max_workers=51
```

## 완료 플래그 시스템

`run_bulk.py`는 프로젝트 완료 시 플래그 파일을 생성합니다:

```
/path/to/output/project_name.completed
```

- 이미 완료된 프로젝트는 자동으로 건너뜀
- 에러 발생 시 플래그 파일이 생성되지 않아 재처리 가능
- 수동으로 플래그 파일 삭제하여 재처리 가능

## 기존 스크립트와의 호환성

### 기존 명령어
```bash
# 이전
python main.py --mode dia --psm report.tsv --mzml mzml_dir --engine diann --core 20

# 현재 (--core 제거됨)
python main.py --mode dia --psm report.tsv --mzml mzml_dir --engine diann
```

### 기존 bulk 명령어
```bash
# 이전
python run_bulk.py /path/to/psm 192.168.1.100 user password /nas/projects /path/to/output

# 현재
python run_bulk.py --psm_root /path/to/psm --nas_host 192.168.1.100 --nas_username user --nas_password password --nas_path /nas/projects --output_root /path/to/output
```

## 성능 최적화

### 병렬 처리 개선
- **기존**: 고정된 워커 수 (4-20개)
- **현재**: 동적 워커 수 (시스템에 따라 32-128개)

### 메모리 효율성
- **기존**: 과대 예측된 메모리 사용량
- **현재**: 실제 사용량에 맞춘 최적화

### 안정성
- **기존**: 메모리 부족으로 인한 중단
- **현재**: 실시간 모니터링 및 동적 조정

## 문제 해결

### 메모리 부족 오류
```bash
# 메모리 사용량 줄이기
python main.py --est_mem_per_job_gb 0.5 --max_mem_gb 32.0
```

### CPU 사용량 조정
```bash
# 시스템 정보 확인
python -c "from config import config; config.print_system_info()"
```

### 완료 플래그 재설정
```bash
# 특정 프로젝트 재처리
rm /path/to/output/project_name.completed
``` 