import re

import numpy as np
from mass_info import (
    AMINOACID_MASS,
    DIANN_MODIFICATIONS,
    ELEMENTS,
    MSFRAGGER_MODIFICATIONS,
)


class BasePSMParser:
    def __init__(self, filepath: str):
        self.filepath = filepath
        self.filename = filepath.split("/")[-1]  # Extract filename from path

    def parse(self) -> dict[list[dict]]:
        """
        run(mzml)별로 따로 결과 정리해야 함
        {
            "filename": [
                {score: 8, RT: 8, peptide: "ASDF"},
            ]
        }
        """
        raise NotImplementedError("Must implement in subclass")

    def parse_modified_sequence(self, sequence):
        pattern = r"([A-Z])(?:\[(.+?)\]|\((.+?)\))?"
        result = []

        for match in re.finditer(pattern, sequence):
            aa = match.group(1)
            mod = match.group(2) or match.group(3)  # +57.02 or UniMod:4
            result.append((aa, mod))  # mod is None if unmodified

        return result

    def calc_peptide_mass(self, parsed_seq, mass_mod="diann"):
        if mass_mod == "diann":
            mod_mass_dict = DIANN_MODIFICATIONS
        elif mass_mod == "msfragger":
            mod_mass_dict = MSFRAGGER_MODIFICATIONS
        else:
            raise KeyError("no mod mass for this searchengine")

        elements_mass = list()
        for aa, mod in parsed_seq:
            mass = AMINOACID_MASS[aa]
            if mod:
                mass = mod_mass_dict.get(mod, 0.0)
            elements_mass.append(mass)
        return elements_mass

    def calc_precursor_mz(self, elements_mass: list, charge: int) -> float:
        return (sum(elements_mass) + charge * ELEMENTS["H_ion"]) / charge
