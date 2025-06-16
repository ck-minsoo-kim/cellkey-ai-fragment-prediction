import csv

from .mass_info import DIANN_MODIFICATIONS
from .psm_base import BasePSMParser


class DIANNParser(BasePSMParser):
    def parse(self) -> dict[list[dict]]:
        res = dict()
        using_cols = [
            "Precursor.Id",
            "Precursor.Charge",
            "RT",
            "Q.Value",
            "Stripped.Sequence",
            "Modified.Sequence",
            "Proteotypic",
            "CScore",
        ]
        with open(self.filepath) as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                mzml_name = row["Run"]
                if mzml_name not in res:
                    res[mzml_name] = list()

                new_row = {item: row[item] for item in using_cols}

                mod_seq_elements = self.parse_modified_sequence(new_row["Modified.Sequence"])
                new_row["mod_seq_elements"] = mod_seq_elements
                new_row["seq_element_mass"] = self.calc_peptide_mass(mod_seq_elements, DIANN_MODIFICATIONS)
                res[mzml_name].append(new_row)

        return res
