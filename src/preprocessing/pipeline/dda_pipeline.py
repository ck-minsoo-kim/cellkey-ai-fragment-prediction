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


def run_pipeline(psm_parser_cls: object, psm_path: str, mzml_dir: str, core=None, cache_fname="mzmls_dda.pkl"):
    # Config에서 기본값 사용
    if core is None:
        core = config.n_cpu
    cache_path = Path(cache_fname)

    # 1) 캐시 파일이 있으면 바로 로드
    if cache_path.exists():
        print(f"Loading cached mzmls from {cache_fname}...")
        with cache_path.open("rb") as f:
            mzmls = pickle.load(f)

    else:
        print("Parsing PSM data and building interest scans...")
        psm_data = psm_parser_cls(psm_path).parse()
        interest_scans = {mzml_name: interest_scan_constructor(psm_data[mzml_name]) for mzml_name in psm_data}
        for mzml_name, scans in interest_scans.items():
            print(f"{mzml_name} has {len(scans)} interest scans.")
        mzmls = mzml_parser.mzml_handler(mzml_dir, psm_data, interest_scans, core, "dda")
        with cache_path.open("wb") as f:
            pickle.dump(mzmls, f, protocol=pickle.HIGHEST_PROTOCOL)
    for mzmlname in mzmls:
        print(f"Loaded {mzmlname} with {len(mzmls[mzmlname])} precursors.")
        total_scans = 0
        for precursor_id in mzmls[mzmlname]:
            total_scans += len(mzmls[mzmlname][precursor_id])
            # print(f"  Precursor {precursor_id} has {len(mzmls[mzmlname][precursor_id])} scans.")
    print(f"Total scans across all precursors: {total_scans}")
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
