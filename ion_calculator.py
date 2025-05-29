"""This module is developed for peptide-spectrum prediction
but it can be used any other purpose 
"""

import math
import re
from bisect import bisect_left, bisect_right

import matplotlib.pyplot as plt
import numpy as np

from mass_info import AMINOACID_MASS, ELEMENTS


def ion_calculator(aa_sequence: list, sequence_mass: list, ion_type="b", charge=1) -> tuple[list, list]:
    """
    Calculate ion and mass from the peptide sequence info from get_seqeunce_mass(). with consideration of modification
    This is considered as MSGF search result format, which is that sequence always contains modification mass
        ex> +229.163C+57.021HAANPNGR

    This calculation will consider charge, if charge > 1, this add h_ion as much as charge and devide total mass as charge
        ex> charge 2, (ion_mass + H-ion*2) / 2 as result of ion_2 (ion_name and charge)

    Args:
        aa_sequence (list): aa separated list from get_sequence_mass()
        sequence_mass (list): separated mass list from get_sequence_mass()

    Returns:
        tuple[list, list]: ion list, ion mass list (same order)
    """
    ions = list()
    mz_of_ions = list()

    # set base mass
    base_mass = 0
    if ion_type == "y":
        base_mass = ELEMENTS.get("H") * 2 + ELEMENTS.get("O")  # H2O and H+(* charge)

        aa_sequence = aa_sequence[::-1]
        sequence_mass = sequence_mass[::-1]

    # calc ion mass
    for charge_index in range(1, charge + 1):
        charged_base_mass = base_mass + ELEMENTS.get("H_ion") * charge_index  # charge H+ ion
        for index in range(len(aa_sequence)):
            partial_sequence = aa_sequence[: index + 1]
            ion = "".join(partial_sequence)

            ions.append(f"{ion_type}{index + 1}_{ion}_{charge_index}")

            mass_of_ion = sum(sequence_mass[: index + 1]) + charged_base_mass
            mass_of_charge = mass_of_ion / charge_index
            mz_of_ions.append(mass_of_charge)

    return ions, mz_of_ions


def get_sequence_mass(peptide_sequence: str) -> tuple[list, list]:
    """
    Get aa mass list as peptide sequence order

    Args:
        peptide_sequence (str): peptide sequence with modifications

    Returns:
        list1: amino acid list without modifications [C, D, N, A, ..]
        list2: Decimal peptide mass list with modifications [103.009190, 115.026943, 114.042927, ...]
    """
    aa_sequence = list()
    sequence_mass = list()  # Decimal list for precision calculation

    pattern = r"([\+\-]\d+\.\d+|[A-Za-z])"  # separate "float with +-" and "amino acid" ex. +229.163C+57.021HAANPNG
    seq_element = re.findall(pattern, peptide_sequence)

    # save tag mass like tmt or itraq for N-term
    pre_tag_mass = 0
    if seq_element[0] not in AMINOACID_MASS:
        pre_tag_mass = seq_element.pop(0)  # remove tag mass from seq_element

    # get element mass list with modificaiton if there are [C, +10.0], this add 10.0 to mass of C
    for element in seq_element:
        if element_mass := AMINOACID_MASS.get(element, 0):  # membership check and retrive mass (0 if element is not aa)
            sequence_mass.append(element_mass)

            aa_sequence.append(element)
        else:  # modification
            sequence_mass[-1] += float(element)

    sequence_mass[0] += float(pre_tag_mass)  # add tag mass to the N term amino acid

    return aa_sequence, sequence_mass


def find_ion_on_fragments(ions: list, fragments_mz: list, tol=20) -> tuple[list, list]:
    """
    find fragment pick with given ions with certain tolerance (ex. 20 ppm)

    Args:
        ions (list): sorted list with ions (b, y)
        fragments_mz (list): sorted list with ms2 fragment peaks (mz)
        tol (int, optional): ppm tolerance. Defaults to 20.

    Returns:
        list1: sorted list of index of matched ions (theoretical)
        list2: sorted list of index of matched fragments (spectrum)
    """
    matched_ion_index = list()
    matched_frag_index = list()

    fragments_mz = sorted(fragments_mz)

    for index, ion in enumerate(ions):
        tolerance = ion * tol / 1e6
        # tolerance = 0.02
        lower_bound = ion - tolerance
        upper_bound = ion + tolerance

        # 이진 탐색을 사용해 하한과 상한 인덱스를 찾음
        left = bisect_left(fragments_mz, lower_bound)
        right = bisect_right(fragments_mz, upper_bound)

        # 찾은 인덱스 범위에 있는 프래그먼트를 수집
        for i in range(left, right):
            matched_ion_index.append(index)
            matched_frag_index.append(i)

    return matched_ion_index, matched_frag_index


def draw_spectrum_and_ions(
    real_mz: list,
    real_intensity: list,
    b_ions: list,
    b_fragments: list,
    y_ions: list,
    y_fragments: list,
    out_name: str,
):
    """Draw horizontal attatched plot for given spectrum and calculated ion intensities
    This function is for check eye test

    Args:
        real_mz (list): real spectrum mofz list
        real_intensity (list): real spectrum intensity list
        b_ions (list): bion mass
        b_fragments (list): bion name
        y_ions (list): yion mass
        y_fragments (list): yion name
        out_name (str): output plot name, usualy peptide sequence of ions
    """
    max_intensity = math.log10(max(real_intensity))
    fixed_intensity = max_intensity * 0.7

    # 플롯 설정
    fig, ax = plt.subplots(figsize=(10, 6))

    # 실제 스펙트럼 데이터 플로팅
    for mz, intensity in zip(real_mz, real_intensity):
        ax.plot([mz, mz], [0, math.log10(intensity)], color="black")

    # 이론적인 b, y ion 데이터 플로팅 (아래쪽 플롯 반전하여 같은 플롯에 그림)
    for mz, frag in zip(b_ions, b_fragments):
        ax.plot([mz, mz], [0, -fixed_intensity], color="blue")
        ax.annotate(
            f"{frag}\n({mz})",
            xy=(mz, -fixed_intensity),
            xytext=(0, -20),
            textcoords="offset points",
            ha="center",
            color="blue",
        )

    for mz, frag in zip(y_ions, y_fragments):
        ax.plot([mz, mz], [0, -fixed_intensity], color="red")
        ax.annotate(
            f"{frag}\n({mz})",
            xy=(mz, -fixed_intensity),
            xytext=(0, -40),
            textcoords="offset points",
            ha="center",
            color="red",
        )

    # 레이블 및 제목 설정
    ax.set_xlabel("m/z")
    ax.set_ylabel("Intensity")
    ax.set_title("Real Spectrum and Theoretical b, y ions with Annotations")

    # y축 가운데에서 반전되도록 설정
    ax.axhline(0, color="black", linewidth=0.5)

    # y축 범위 설정
    ax.set_ylim(-max_intensity - max_intensity * 0.05, max_intensity + max_intensity * 0.05)

    # y축 레이블을 양수로 표시
    y_labels = ax.get_yticks()
    ax.set_yticklabels([f"{abs(int(label))}" for label in y_labels])

    # 그래프 표시
    plt.tight_layout()
    plt.savefig(out_name)
