from bisect import bisect_left, bisect_right
from parser import mzml_parser

from intervaltree import Interval, IntervalTree


def run_pipeline(psm_parser_cls: object, psm_path: str, mzml_dir: str, core=4):
    psm_data = psm_parser_cls(psm_path).parse()
    interest_rts = dict()

    for mzml_name in psm_data.keys():
        interest_rts[mzml_name] = interest_rt_constructor(psm_data[mzml_name])

    print("run mzml handler")
    mzmls = mzml_parser.mzml_handler(mzml_dir, psm_data, interest_rts, core, rt_base=True)

    return []


def interest_rt_constructor(psm_records, rt_tol=0.5):
    interest_rt = IntervalTree()
    for row in psm_records:
        rt = float(row["rt"])
        interest_rt[rt - rt_tol : rt + rt_tol] = row["id"]

    return interest_rt


# def get_psms_in_window(lower, upper, mz_list):
#     i = bisect_left(mz_list, lower)
#     j = bisect_right(mz_list, upper)
#     return psms_sorted_by_mz[i:j]
