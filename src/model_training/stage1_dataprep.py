# stage_a_prep.py
# Stage A: 데이터 준비 + 패딩 최적화 설계
# - 입력(tsv/parquet) 로드
# - sequence 길이, fragment 길이 통계
# - 길이 버킷 설계(패딩 최소화용)
# - 버킷 할당 및 메타/결과 저장

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


# ---------------------------
# Utilities
# ---------------------------
def _read_input(path: str) -> pd.DataFrame:
    """
    지원 포맷:
      - .parquet : columns = [sequence, charge, ion_intensity]
      - .tsv     : columns = [precursor_id, ion_intensity] (precursor_id = seq + charge(마지막 1자리))
    ion_intensity는 '1.0,0.2, ...' 형태의 CSV 문자열 또는 리스트가 가능.
    """
    if path.endswith(".parquet"):
        df = pd.read_parquet(path)
        need_cols = {"sequence", "charge", "ion_intensity"}
        missing = need_cols - set(df.columns)
        if missing:
            raise ValueError(f"Parquet columns missing: {missing}")
        # ion_intensity를 문자열로 강제
        df["ion_intensity"] = df["ion_intensity"].astype(str)
        return df[["sequence", "charge", "ion_intensity"]].copy()

    # TSV
    df_raw = pd.read_csv(path, sep="\t")
    need_cols = {"precursor_id", "ion_intensity"}
    missing = need_cols - set(df_raw.columns)
    if missing:
        raise ValueError(f"TSV columns missing: {missing}")

    seq = df_raw["precursor_id"].astype(str).str[:-1]
    charge = df_raw["precursor_id"].astype(str).str[-1].astype(int)
    ion = df_raw["ion_intensity"].astype(str)
    df = pd.DataFrame({"sequence": seq, "charge": charge, "ion_intensity": ion})
    return df


def _parse_frag(s: str) -> List[float]:
    # 안전 파서: 빈 문자열/NaN 방지
    if s is None or (isinstance(s, float) and math.isnan(s)):
        return []
    s = str(s).strip()
    if not s:
        return []
    return [float(x) for x in s.split(",") if x != ""]


def _normalize_frag(v: List[float]) -> List[float]:
    # 필요 시 바꾸어 쓰기. (기본: L1 normalize)
    s = sum(abs(x) for x in v)
    if s <= 1e-12:
        return v
    return [x / s for x in v]


@dataclass
class BucketPlan:
    method: str  # 'quantile' | 'fixed_width' | 'powers_of_two'
    boundaries: List[int]  # 예: [10, 15, 20, 30, 50, ...]  (상한 길이들)
    token_budget: Optional[int]  # 토큰 예산(옵션)
    target_bucket_size: Optional[int]
    notes: str = ""


@dataclass
class StageAStats:
    n_samples: int
    pep_len_min: int
    pep_len_p50: int
    pep_len_p75: int
    pep_len_p90: int
    pep_len_max: int
    frag_len_min: int
    frag_len_p50: int
    frag_len_p75: int
    frag_len_p90: int
    frag_len_max: int
    corr_pep_frag: float  # pep_len vs frag_len 상관


# ---------------------------
# Bucket design
# ---------------------------
def design_buckets_by_quantile(lengths: np.ndarray, q_points: List[float]) -> List[int]:
    """
    분위수 기반 버킷 경계(상한) 반환. 경계는 단조 증가·중복 제거.
    """
    qs = np.quantile(lengths, q_points, method="nearest")
    b = sorted(set(int(x) for x in qs if x > 0))
    return b


def design_buckets_fixed_width(max_len: int, width: int) -> List[int]:
    return list(range(width, max_len + width, width))


def design_buckets_powers_of_two(max_len: int) -> List[int]:
    b = []
    p = 8  # 최소 8에서 시작(원하면 4/8/16 조정)
    while p < max_len:
        b.append(p)
        p *= 2
    if b and b[-1] < max_len:
        b.append(max_len)
    elif not b:
        b = [max_len]
    return b


def assign_bucket(length: int, boundaries: List[int]) -> int:
    """
    length가 들어갈 bucket 인덱스(0-based) 반환.
    boundaries = [b0, b1, ...] : 각 버킷 상한.
    """
    for i, b in enumerate(boundaries):
        if length <= b:
            return i
    return len(boundaries) - 1


# ---------------------------
# Core Stage A
# ---------------------------
def stage_a_prepare(
    input_path: str,
    out_dir: str,
    *,
    normalize: bool = False,
    bucket_method: str = "quantile",
    token_budget: Optional[int] = None,
    target_bucket_size: int = 50000,
    quantile_points: Optional[List[float]] = None,
    fixed_width: int = 10,
    save_format: str = "parquet",  # 'parquet' | 'csv'
) -> None:
    """
    Stage A 파이프라인:
      - 입력 로드
      - 길이 계산(pep_len, frag_len)
      - 통계/히스토그램
      - 버킷 경계 설계
      - 버킷 할당
      - 결과/메타 저장
    """
    os.makedirs(out_dir, exist_ok=True)
    df = _read_input(input_path)

    # lengths
    df["pep_len"] = df["sequence"].astype(str).str.len()
    df["frag_list"] = df["ion_intensity"].apply(_parse_frag)
    if normalize:
        df["frag_list"] = df["frag_list"].apply(_normalize_frag)
    df["frag_len"] = df["frag_list"].apply(len)

    # 기본 통계
    pep_len = df["pep_len"].to_numpy()
    frag_len = df["frag_len"].to_numpy()
    stats = StageAStats(
        n_samples=len(df),
        pep_len_min=int(np.min(pep_len)) if len(pep_len) else 0,
        pep_len_p50=int(np.percentile(pep_len, 50)) if len(pep_len) else 0,
        pep_len_p75=int(np.percentile(pep_len, 75)) if len(pep_len) else 0,
        pep_len_p90=int(np.percentile(pep_len, 90)) if len(pep_len) else 0,
        pep_len_max=int(np.max(pep_len)) if len(pep_len) else 0,
        frag_len_min=int(np.min(frag_len)) if len(frag_len) else 0,
        frag_len_p50=int(np.percentile(frag_len, 50)) if len(frag_len) else 0,
        frag_len_p75=int(np.percentile(frag_len, 75)) if len(frag_len) else 0,
        frag_len_p90=int(np.percentile(frag_len, 90)) if len(frag_len) else 0,
        frag_len_max=int(np.max(frag_len)) if len(frag_len) else 0,
        corr_pep_frag=float(np.corrcoef(pep_len, frag_len)[0, 1]) if len(df) > 1 else 0.0,
    )

    # 버킷 설계
    plan: BucketPlan
    if bucket_method == "quantile":
        if quantile_points is None:
            # 대략적으로 샘플 균등 분할(과도한 버킷 수 방지)
            quantile_points = [0.50, 0.70, 0.85, 0.93, 0.97, 0.99, 1.0]
        boundaries = design_buckets_by_quantile(pep_len, quantile_points)
        plan = BucketPlan(
            method="quantile",
            boundaries=boundaries,
            token_budget=token_budget,
            target_bucket_size=target_bucket_size,
            notes="quantile-based boundaries (pep_len)",
        )

    elif bucket_method == "fixed_width":
        boundaries = design_buckets_fixed_width(int(stats.pep_len_max), fixed_width)
        plan = BucketPlan(
            method="fixed_width",
            boundaries=boundaries,
            token_budget=token_budget,
            target_bucket_size=target_bucket_size,
            notes=f"width={fixed_width}",
        )

    elif bucket_method == "powers_of_two":
        boundaries = design_buckets_powers_of_two(int(stats.pep_len_max))
        plan = BucketPlan(
            method="powers_of_two",
            boundaries=boundaries,
            token_budget=token_budget,
            target_bucket_size=target_bucket_size,
            notes="powers-of-two upper bounds",
        )
    else:
        raise ValueError(f"Unknown bucket_method: {bucket_method}")

    if len(plan.boundaries) == 0:
        plan.boundaries = [int(stats.pep_len_max)]

    # 버킷 할당
    df["bucket_id"] = [assign_bucket(int(l), plan.boundaries) for l in df["pep_len"].tolist()]

    # (옵션) 토큰 예산 기반 배치 권장 사이즈 계산(버킷별)
    # 토큰 예산이 주어지면: batch_size ≈ floor(token_budget / (avg_pep_len + 2(special)))
    # 여기선 대략적으로 +2를 가정
    bucket_summaries = []
    for b in range(len(plan.boundaries)):
        sub = df[df["bucket_id"] == b]
        if len(sub) == 0:
            avg_len = 0
            rec_bs = None
        else:
            avg_len = float(sub["pep_len"].mean())
            rec_bs = int(token_budget // (avg_len + 2)) if token_budget else None
        bucket_summaries.append(
            {
                "bucket_id": b,
                "upper_bound_len": plan.boundaries[b],
                "count": int(len(sub)),
                "avg_pep_len": avg_len,
                "recommended_batch_size": rec_bs,
            }
        )

    # 결과 저장
    # - 준비 데이터: sequence, charge, frag_list, pep_len, frag_len, bucket_id
    #   (Stage B/C에서 collate 시 버킷 단위로 로딩/패딩 최적화)
    out_prepared = os.path.join(out_dir, "prepared.parquet" if save_format == "parquet" else "prepared.csv")
    if save_format == "parquet":
        # 리스트 컬럼도 parquet로 잘 들어감(pyarrow 필요)
        df_out = df[["sequence", "charge", "frag_list", "pep_len", "frag_len", "bucket_id"]].copy()
        df_out.to_parquet(out_prepared, index=False)
    else:
        # CSV는 리스트를 문자열로 저장
        df_out = df[["sequence", "charge", "pep_len", "frag_len", "bucket_id"]].copy()
        df_out["ion_intensity"] = df["frag_list"].apply(lambda v: ",".join(str(x) for x in v))
        df_out.to_csv(out_prepared, index=False)

    # 메타 저장
    meta = {
        "input_path": input_path,
        "out_dir": out_dir,
        "normalize": normalize,
        "save_format": save_format,
        "stats": asdict(stats),
        "bucket_plan": asdict(plan),
        "bucket_summaries": bucket_summaries,
        "notes": "Stage A result. Use bucket_id to group by similar lengths and minimize padding.",
    }
    with open(os.path.join(out_dir, "stage_a_meta.json"), "w") as f:
        json.dump(meta, f, indent=2)

    print(f"[Stage A] Done.")
    print(f"  prepared: {out_prepared}")
    print(f"  meta    : {os.path.join(out_dir, 'stage_a_meta.json')}")


# ---------------------------
# CLI
# ---------------------------
def main():
    p = argparse.ArgumentParser("Stage A - Data prep & padding optimization")
    p.add_argument("--input", required=True, help="Input .parquet or .tsv path")
    p.add_argument("--out_dir", required=True, help="Output directory")
    p.add_argument("--normalize", action="store_true", help="Normalize fragment intensities (L1)")
    p.add_argument("--bucket_method", default="quantile", choices=["quantile", "fixed_width", "powers_of_two"])
    p.add_argument(
        "--token_budget", type=int, default=None, help="Optional token budget per step (for batch recommendation)"
    )
    p.add_argument("--target_bucket_size", type=int, default=50000)
    p.add_argument("--quantiles", type=str, default="", help="e.g. '0.5,0.7,0.85,0.93,0.97,0.99,1.0'")
    p.add_argument("--fixed_width", type=int, default=10)
    p.add_argument("--save_format", default="parquet", choices=["parquet", "csv"])
    args = p.parse_args()

    quantile_points = None
    if args.quantiles:
        quantile_points = [float(x) for x in args.quantiles.split(",")]

    stage_a_prepare(
        input_path=args.input,
        out_dir=args.out_dir,
        normalize=args.normalize,
        bucket_method=args.bucket_method,
        token_budget=args.token_budget,
        target_bucket_size=args.target_bucket_size,
        quantile_points=quantile_points,
        fixed_width=args.fixed_width,
        save_format=args.save_format,
    )


if __name__ == "__main__":
    main()
