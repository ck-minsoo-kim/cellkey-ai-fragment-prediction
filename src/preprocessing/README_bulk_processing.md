# Bulk Processing with NAS SFTP Download

이 스크립트는 NAS에서 SFTP를 통해 mzML 파일을 다운로드하여 처리하고, 작업 완료 후 임시 파일을 정리합니다.

## 기능

- NAS에서 SFTP를 통해 프로젝트별 mzML 파일 다운로드
- 각 프로젝트 처리 완료 후 임시 파일 자동 정리
- 재귀적 디렉토리 다운로드 지원
- **다운로드 속도 제한 기능** (MB/s 단위)
- **실시간 진행률 표시** (파일별, 전체 진행률)
- 에러 처리 및 로깅

## 설치

필요한 라이브러리를 설치합니다:

```bash
pip install -r requirements.txt
```

## 사용법

### 기본 사용법

```bash
python run_bulk.py <PSM_ROOT> <NAS_HOST> <NAS_USERNAME> <NAS_PASSWORD> <NAS_PATH> <OUTPUT_ROOT>
```

### 속도 제한과 함께 사용

```bash
python run_bulk.py <PSM_ROOT> <NAS_HOST> <NAS_USERNAME> <NAS_PASSWORD> <NAS_PATH> <OUTPUT_ROOT> [TEMP_DIR] [SPEED_LIMIT_MBPS] [SHOW_PROGRESS]
```

### 매개변수

- `PSM_ROOT`: PSM 파일들이 있는 루트 디렉토리
- `NAS_HOST`: NAS 호스트 주소 (IP 또는 도메인)
- `NAS_USERNAME`: NAS 사용자명
- `NAS_PASSWORD`: NAS 비밀번호
- `NAS_PATH`: NAS에서 프로젝트들이 있는 경로
- `OUTPUT_ROOT`: 결과 출력 디렉토리
- `TEMP_DIR`: (선택사항) 임시 다운로드 디렉토리
- `SPEED_LIMIT_MBPS`: (선택사항) 다운로드 속도 제한 (MB/s)
- `SHOW_PROGRESS`: (선택사항) 진행률 표시 여부 (true/false)

### 사용 예시

```bash
# 기본 사용법
python run_bulk.py /path/to/psm 192.168.1.100 user password /nas/projects /path/to/output

# 임시 디렉토리 지정
python run_bulk.py /path/to/psm 192.168.1.100 user password /nas/projects /path/to/output /tmp/mzml_downloads

# 속도 제한 (10 MB/s)과 함께 사용
python run_bulk.py /path/to/psm 192.168.1.100 user password /nas/projects /path/to/output /tmp 10

# 속도 제한 없이 진행률 표시 끄기
python run_bulk.py /path/to/psm 192.168.1.100 user password /nas/projects /path/to/output /tmp "" false
```

### bulk_run.sh 스크립트 사용

```bash
# 속도 제한 없이 실행
./bulk_run.sh

# 속도 제한을 설정하려면 스크립트를 편집
# SPEED_LIMIT_MBPS=10  # 주석 해제하고 원하는 속도 설정
```

## 속도 제한 기능

### 왜 속도 제한이 필요한가?

1. **네트워크 대역폭 관리**: 다른 서비스나 사용자와 네트워크 대역폭을 공유할 때
2. **NAS 부하 감소**: NAS 서버에 과도한 부하를 주지 않기 위해
3. **안정성 향상**: 너무 빠른 다운로드로 인한 연결 끊김 방지
4. **예측 가능한 성능**: 일정한 속도로 다운로드하여 예상 시간 계산 가능

### 속도 제한 설정 예시

```bash
# 5 MB/s로 제한 (느린 네트워크 환경)
SPEED_LIMIT_MBPS=5

# 20 MB/s로 제한 (중간 속도)
SPEED_LIMIT_MBPS=20

# 50 MB/s로 제한 (고속 네트워크)
SPEED_LIMIT_MBPS=50
```

### 진행률 표시

스크립트는 다음과 같은 정보를 실시간으로 표시합니다:

- **전체 파일 수와 크기**: 다운로드 시작 전
- **개별 파일 진행률**: 각 파일의 다운로드 진행 상황
- **전체 진행률**: 전체 다운로드 진행률과 평균 속도
- **최종 통계**: 총 소요 시간과 평균 속도

## 동작 과정

1. **PSM 파일 탐색**: 지정된 PSM_ROOT에서 `*report.tsv` 파일들을 찾습니다.
2. **프로젝트 추출**: PSM 파일 경로에서 프로젝트명을 추출합니다.
3. **NAS 다운로드**: SFTP를 통해 NAS에서 해당 프로젝트의 mzML 파일들을 임시 디렉토리로 다운로드합니다.
   - 속도 제한이 설정된 경우 파일별로 대기 시간을 계산하여 적용
   - 진행률을 실시간으로 표시
4. **처리 실행**: `main.py`를 호출하여 mzML 파일을 처리합니다.
5. **정리**: 처리 완료 후 임시로 다운로드한 파일들을 삭제합니다.

## 디렉토리 구조

### 입력 구조 (PSM_ROOT)
```
PSM_ROOT/
├── project1/
│   └── subfolder/
│       └── report.tsv
├── project2/
│   └── subfolder/
│       └── report.tsv
└── ...
```

### NAS 구조 (NAS_PATH)
```
NAS_PATH/
├── project1/
│   ├── file1.mzML
│   ├── file2.mzML
│   └── ...
├── project2/
│   ├── file1.mzML
│   └── ...
└── ...
```

### 출력 구조 (OUTPUT_ROOT)
```
OUTPUT_ROOT/
├── project1/
│   └── (처리 결과 파일들)
├── project2/
│   └── (처리 결과 파일들)
└── ...
```

## 주의사항

1. **네트워크 연결**: NAS에 안정적인 네트워크 연결이 필요합니다.
2. **디스크 공간**: 임시 다운로드 디렉토리에 충분한 디스크 공간이 필요합니다.
3. **권한**: NAS 접근 권한과 로컬 파일 시스템 쓰기 권한이 필요합니다.
4. **동시 실행**: 여러 프로젝트가 동시에 실행될 수 있으므로 임시 디렉토리 충돌을 방지합니다.
5. **속도 제한**: 너무 낮은 속도 제한은 다운로드 시간을 크게 늘릴 수 있습니다.

## 에러 처리

- NAS 연결 실패 시 해당 프로젝트를 건너뛰고 다음 프로젝트를 처리합니다.
- 파일 다운로드 실패 시 에러 메시지를 출력하고 다음 프로젝트로 진행합니다.
- 처리 중 오류 발생 시 임시 파일은 정리됩니다.
- 속도 제한 설정 오류 시 기본값(제한 없음)으로 실행됩니다.

## 로그 출력

스크립트는 다음과 같은 로그를 출력합니다:

- `[INFO]`: 일반 정보 메시지
- `[WARN]`: 경고 메시지 (처리 가능한 오류)
- `[ERROR]`: 오류 메시지 (처리 불가능한 오류)
- **진행률 정보**: 파일별 다운로드 진행률과 속도
- **통계 정보**: 총 소요 시간과 평균 속도 