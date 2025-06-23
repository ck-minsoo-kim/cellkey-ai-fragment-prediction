import math
import re
from bisect import bisect_left, bisect_right
from pathlib import Path
from typing import List, Optional, Tuple

import matplotlib.pyplot as plt
import numpy as np

from mass_info import AMINOACID_MASS, ELEMENTS


def calculate_ions(
    aa_sequence: List[str], sequence_mass: List[float], ion_type: str = "b", max_charge: int = 1
) -> Tuple[List[str], List[float]]:
    """
    Compute theoretical fragment ions (b or y) up to max_charge.

    Args:
        aa_sequence: List of residues
        sequence_mass: Corresponding mass list
        ion_type: 'b' or 'y'
        max_charge: maximum charge state to consider
    Returns:
        ion_labels: List like ['b1_ACT_1', 'b1_ACT_2', ...]
        ion_mzs: List of m/z values
    """
    # prepare sequence for y-ions by reversing
    aa_seq = list(aa_sequence)
    mass_list = list(sequence_mass)
    base_mass = 0.0
    if ion_type.lower() == "y":
        aa_seq.reverse()
        mass_list.reverse()
        # add H2O and proton mass
        base_mass = ELEMENTS["H"] * 2 + ELEMENTS["O"]

    labels: List[str] = []
    mzs: List[float] = []

    for charge in range(1, max_charge + 1):
        charged_add = ELEMENTS["H_ion"] * charge + base_mass
        cum_mass = 0.0
        for idx, mass in enumerate(mass_list, start=1):
            cum_mass += mass
            ion_label = f"{ion_type}{idx}_{''.join(aa_seq[:idx])}_{charge}"
            mz_val = (cum_mass + charged_add) / charge
            labels.append(ion_label)
            mzs.append(mz_val)
    return labels, mzs


def find_ion_matches(ions: np.ndarray, fragments_mz: np.ndarray, tol_ppm: float = 20.0) -> Tuple[List[int], List[int]]:
    """
    Match theoretical ions to observed fragment m/z within ppm tolerance.

    Args:
        ions: sorted theoretical m/z list
        fragments_mz: sorted observed m/z list
        tol_ppm: tolerance in ppm
    Returns:
        Tuple of lists (ion_indices, fragment_indices)
    """
    matches_i: List[int] = []
    matches_f: List[int] = []
    if not ions.any() or not fragments_mz.any():
        return matches_i, matches_f

    # ensure sorted
    frags = sorted(fragments_mz)
    for i, ion_mz in enumerate(ions):
        tol = ion_mz * tol_ppm / 1e6
        left = bisect_left(frags, ion_mz - tol)
        right = bisect_right(frags, ion_mz + tol)
        for j in range(left, right):
            matches_i.append(i)
            matches_f.append(j)
    return matches_i, matches_f


def draw_spectrum_and_ions(
    fragments_mz: List[float],
    intensities: List[float],
    b_labels: List[str],
    b_mzs: List[float],
    y_labels: List[str],
    y_mzs: List[float],
    out_path: Path,
) -> None:
    """
    Draw spectrum with theoretical b/y ions annotated.
    """
    fig, ax = plt.subplots(figsize=(10, 6))
    max_log = math.log10(max(intensities) + 1)
    # plot observed spectrum
    for mz, inten in zip(fragments_mz, intensities):
        ax.vlines(mz, 0, math.log10(inten + 1), color="black")
    # plot theoretical ions below axis
    for mz, label in zip(b_mzs, b_labels):
        ax.vlines(mz, 0, -max_log * 0.7, color="blue")
        ax.text(mz, -max_log * 0.7, label, rotation=90, va="bottom", ha="center", fontsize=6, color="blue")
    for mz, label in zip(y_mzs, y_labels):
        ax.vlines(mz, 0, -max_log * 0.9, color="red")
        ax.text(mz, -max_log * 0.9, label, rotation=90, va="bottom", ha="center", fontsize=6, color="red")

    ax.axhline(0, color="black", lw=0.5)
    ax.set_xlabel("m/z")
    ax.set_ylabel("log(Intensity)")
    plt.tight_layout()
    plt.savefig(str(out_path))
    plt.close(fig)
