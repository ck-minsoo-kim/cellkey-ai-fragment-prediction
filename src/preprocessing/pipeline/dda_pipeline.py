import os
import pickle
import sys
from parser import mzml_parser
from pathlib import Path

from extractor import pattern_finder

# Add the parent directory to Python path for imports
parent_dir = Path(__file__).parent.parent
if str(parent_dir) not in sys.path:
    sys.path.insert(0, str(parent_dir))

from config import config


def run_pipeline(
    psm_parser_cls: object, psm_path: str, mzml_dir: str, core=None, cache_fname="mzmls_dda.pkl", cache_dir=None
):
    # Config에서 기본값 사용
    if core is None:
        core = config.n_cpu
    cache_path = Path(cache_fname)

    # cache_dir가 지정되지 않으면 기본값 사용
    if cache_dir is None:
        cache_dir = os.path.dirname(psm_path)  # PSM 파일과 같은 디렉토리

    # 1) 전체 캐시 파일이 있으면 바로 로드 (기존 방식)
    if cache_path.exists():
        print(f"[DDA] Loading cached mzmls from {cache_fname}...")
        with cache_path.open("rb") as f:
            mzmls = pickle.load(f)
    else:
        print("[DDA] Parsing PSM data and building interest scans...")
        psm_data = psm_parser_cls(psm_path).parse()
        interest_scans = {mzml_name: interest_scan_constructor(psm_data[mzml_name]) for mzml_name in psm_data}

        # 개별 pkl 파일 확인 (DIA와 동일한 방식)
        print("[DDA] Checking for existing individual pkl files...")
        existing_pkl_map = {}
        missing_mzml_files = []

        for mzml_name in psm_data.keys():
            base_name = os.path.splitext(mzml_name)[0]
            pkl_path = os.path.join(cache_dir, f"{base_name}.pkl")

            if os.path.exists(pkl_path):
                mzml_path = os.path.join(mzml_dir, mzml_name)
                existing_pkl_map[mzml_path] = pkl_path
                print(f"[DDA] Found existing pkl: {base_name}.pkl")
            else:
                missing_mzml_files.append(mzml_name)
                print(f"[DDA] Missing pkl for: {mzml_name}")

        # 새로 처리해야 할 파일들만 처리
        if missing_mzml_files:
            print(f"[DDA] Processing {len(missing_mzml_files)} missing mzML files...")
            filtered_psm_data = {name: psm_data[name] for name in missing_mzml_files if name in psm_data}
            filtered_interest_scans = {
                name: interest_scans[name] for name in missing_mzml_files if name in interest_scans
            }

            for mzml_name, scans in filtered_interest_scans.items():
                print(f"{mzml_name} has {len(scans)} interest scans.")

            # mzML 처리 실행 (반환값은 사용하지 않음, 에러 발생 시에만 예외 발생)
            try:
                mzml_parser.mzml_handler(mzml_dir, filtered_psm_data, filtered_interest_scans, core, "dda")
                print("[DDA] mzML processing completed successfully")
            except Exception as e:
                print(f"[DDA] ❌ mzML processing failed: {str(e)}")
                raise  # 에러를 그대로 전파하여 전체 프로세스 중단

            # 실제 생성된 pkl 파일들을 확인하고 new_mzmls 구성
            print("[DDA] Building data map from actual generated pkl files...")
            new_mzmls = {}

            for mzml_name in missing_mzml_files:
                base_name = os.path.splitext(mzml_name)[0]  # 확장자 제거
                pkl_path = os.path.join(cache_dir, f"{base_name}.pkl")

                if os.path.exists(pkl_path):
                    try:
                        with open(pkl_path, "rb") as f:
                            mzml_data = pickle.load(f)
                        mzml_path = os.path.join(mzml_dir, mzml_name)
                        new_mzmls[mzml_path] = mzml_data
                        file_size_mb = os.path.getsize(pkl_path) / 1024 / 1024
                        print(f"[DDA] ✓ Loaded: {base_name}.pkl ({file_size_mb:.1f}MB)")
                    except Exception as e:
                        print(f"[DDA] ✗ Failed to load {pkl_path}: {str(e)}")
                        raise RuntimeError(f"Failed to load generated pkl file {pkl_path}: {str(e)}")
                else:
                    print(f"[DDA] ✗ Missing expected pkl: {base_name}.pkl")

            # 예상한 파일 수와 실제 생성된 파일 수 검증
            expected_count = len(missing_mzml_files)
            actual_count = len(new_mzmls)

            if actual_count != expected_count:
                missing_files = []
                for mzml_name in missing_mzml_files:
                    base_name = os.path.splitext(mzml_name)[0]
                    pkl_path = os.path.join(cache_dir, f"{base_name}.pkl")
                    if not os.path.exists(pkl_path):
                        missing_files.append(f"{base_name}.pkl")

                error_msg = f"DDA mzML processing incomplete: Expected {expected_count} pkl files, found {actual_count}"
                print(f"[DDA] ❌ CRITICAL ERROR: {error_msg}")
                print(f"[DDA] Missing files: {missing_files}")
                raise RuntimeError(f"{error_msg}. Missing files: {missing_files}")

            print(f"[DDA] ✅ Successfully loaded all {actual_count} expected pkl files")

            # 기존 pkl에서 로드한 데이터와 새로 처리한 데이터 합치기
            mzmls = {}

            # 기존 pkl 파일들 로드
            for mzml_path, pkl_path in existing_pkl_map.items():
                try:
                    with open(pkl_path, "rb") as f:
                        mzml_data = pickle.load(f)
                    mzmls[mzml_path] = mzml_data
                    print(f"[DDA] Loaded existing data for {os.path.basename(mzml_path)}")
                except Exception as e:
                    print(f"[DDA] Failed to load {pkl_path}: {str(e)}")

            # 새로 처리된 데이터 추가
            mzmls.update(new_mzmls)
        else:
            print("[DDA] All pkl files already exist, loading from individual files")
            mzmls = {}
            for mzml_path, pkl_path in existing_pkl_map.items():
                try:
                    with open(pkl_path, "rb") as f:
                        mzml_data = pickle.load(f)
                    mzmls[mzml_path] = mzml_data
                    print(f"[DDA] Loaded existing data for {os.path.basename(mzml_path)}")
                except Exception as e:
                    print(f"[DDA] Failed to load {pkl_path}: {str(e)}")

        # 전체 캐시 파일로도 저장 (하위 호환성)
        try:
            with cache_path.open("wb") as f:
                pickle.dump(mzmls, f, protocol=pickle.HIGHEST_PROTOCOL)
            print(f"[DDA] Saved combined cache to {cache_fname}")
        except Exception as e:
            print(f"[DDA] Failed to save combined cache: {str(e)}")

    print(f"[DDA] Total loaded: {len(mzmls)} mzML files")
    for mzmlname in mzmls:
        print(f"[DDA] {os.path.basename(mzmlname)}: {len(mzmls[mzmlname])} precursors")
        total_scans = 0
        for precursor_id in mzmls[mzmlname]:
            total_scans += len(mzmls[mzmlname][precursor_id])
        print(f"[DDA] Total scans in {os.path.basename(mzmlname)}: {total_scans}")

    res = pattern_finder.get_fragment_patterns(mzmls, "dda")
    return res


def interest_scan_constructor(psm_records):
    res = dict()
    for row in psm_records:
        scan = int(row["scannum"])
        score = float(row["se_score"])
        res.setdefault(scan, []).append((score, row))
    # 각 scan별로 score 기준 내림차순 정렬 후 상위 3개만 남김
    for scan in res:
        res[scan] = [row for score, row in sorted(res[scan], key=lambda x: x[0], reverse=True)[:3]]
    return res
