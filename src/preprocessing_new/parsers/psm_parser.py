"""
Unified PSM parser for different search engines
"""

import csv
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np

# Mass constants (copied from original mass_info.py)
ELEMENTS = {
    "H": 1.007825,
    "C": 12.000000,
    "N": 14.003074,
    "O": 15.994915,
    "S": 31.972071,
    "H_ion": 1.007276,
}

AMINOACID_MASS = {
    "A": 71.037114,
    "R": 156.101111,
    "N": 114.042927,
    "D": 115.026943,
    "C": 103.009185,
    "E": 129.042593,
    "Q": 128.058578,
    "G": 57.021464,
    "H": 137.058912,
    "I": 113.084064,
    "L": 113.084064,
    "K": 128.094963,
    "M": 131.040485,
    "F": 147.068414,
    "P": 97.052764,
    "S": 87.032028,
    "T": 101.047679,
    "W": 186.079313,
    "Y": 163.063329,
    "V": 99.068414,
}

# Common modifications
DIANN_MODIFICATIONS = {
    "UniMod:4": 57.021464,  # Carbamidomethyl (C)
    "UniMod:35": 15.994915,  # Oxidation (M)
    # Add more as needed
}


class PSMParser(ABC):
    """Base class for PSM parsers"""

    def __init__(self, filepath: str):
        self.filepath = Path(filepath)

    @abstractmethod
    def get_column_mapping(self) -> Dict[str, str]:
        """Return mapping from file columns to standard names"""
        pass

    @abstractmethod
    def get_file_column(self) -> str:
        """Return the column name for mzML file"""
        pass

    def parse(self) -> Dict[str, List[Dict[str, Any]]]:
        """Parse PSM file and return structured data"""
        results = {}
        column_mapping = self.get_column_mapping()
        file_column = self.get_file_column()

        with open(self.filepath, "r") as f:
            reader = csv.DictReader(f, delimiter="\t")
            for row in reader:
                mzml_name = row[file_column]
                if mzml_name not in results:
                    results[mzml_name] = []

                # Map columns to standard names
                parsed_row = {std_name: row[file_col] for file_col, std_name in column_mapping.items()}

                # Parse modified sequence and calculate masses
                mod_seq_elements = self._parse_modified_sequence(parsed_row["modified_sequence"])
                mod_seq_elements_mass = self._calc_peptide_mass(mod_seq_elements)

                parsed_row.update(
                    {
                        "mod_seq_elements": mod_seq_elements,
                        "mod_seq_elements_mass": mod_seq_elements_mass,
                        "precursor_mz": self._calc_precursor_mz(mod_seq_elements_mass, int(parsed_row["charge"])),
                    }
                )

                results[mzml_name].append(parsed_row)

        return results

    def _parse_modified_sequence(self, sequence: str) -> List[Tuple[str, str]]:
        """Parse modified sequence into (amino_acid, modification) pairs"""
        pattern = r"([A-Z])(?:\[(.+?)\]|\((.+?)\))?"
        result = []

        for match in re.finditer(pattern, sequence):
            aa = match.group(1)
            mod = match.group(2) or match.group(3)  # Either [mod] or (mod)
            result.append((aa, mod))

        return result

    def _calc_peptide_mass(self, parsed_seq: List[Tuple[str, str]]) -> List[float]:
        """Calculate mass for each amino acid including modifications"""
        masses = []
        for aa, mod in parsed_seq:
            mass = AMINOACID_MASS[aa]
            if mod and mod in DIANN_MODIFICATIONS:
                mass += DIANN_MODIFICATIONS[mod]
            masses.append(mass)
        return masses

    def _calc_precursor_mz(self, masses: List[float], charge: int) -> float:
        """Calculate precursor m/z"""
        return (sum(masses) + charge * ELEMENTS["H_ion"]) / charge


class DIANNParser(PSMParser):
    """Parser for DIANN output files"""

    def get_column_mapping(self) -> Dict[str, str]:
        return {
            "Precursor.Id": "id",
            "Precursor.Charge": "charge",
            "RT": "rt",
            "Q.Value": "q_value",
            "Stripped.Sequence": "stripped_sequence",
            "Modified.Sequence": "modified_sequence",
            "Proteotypic": "unique",
            "CScore": "se_score",
            "MS2.Scan": "scannum",
            "Precursor.Quantity": "precursor_intensity",
        }

    def get_file_column(self) -> str:
        return "Run"


class SageProParser(PSMParser):
    """Parser for SagePro output files"""

    def get_column_mapping(self) -> Dict[str, str]:
        return {
            "Precursor.Id": "id",
            "Precursor.Charge": "charge",
            "RT": "rt",
            "Q.Value": "q_value",
            "Stripped.Sequence": "stripped_sequence",
            "Modified.Sequence": "modified_sequence",
            "CScore": "se_score",
            "MS2.Scan": "scannum",
            "Precursor.Quantity": "precursor_intensity",
        }

    def get_file_column(self) -> str:
        return "File.Name"


class MSFraggerParser(PSMParser):
    """Parser for MSFragger output files"""

    def get_column_mapping(self) -> Dict[str, str]:
        # Add MSFragger specific column mapping
        return {}

    def get_file_column(self) -> str:
        return "spectrum"


def get_psm_parser(engine: str, filepath: str) -> PSMParser:
    """Factory function to create appropriate PSM parser"""
    parsers = {
        "diann": DIANNParser,
        "sagepro": SageProParser,
        "msfragger": MSFraggerParser,
    }

    if engine not in parsers:
        raise ValueError(f"Unsupported search engine: {engine}")

    return parsers[engine](filepath)
