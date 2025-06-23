import csv

from .psm_base import BasePSMParser


class DIANNParser(BasePSMParser):
    def parse(self) -> dict[list[dict]]:
        res = dict()
        using_cols = {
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
        with open(self.filepath) as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                mzml_name = row["Run"]
                if mzml_name not in res:
                    res[mzml_name] = list()

                new_row = {name: row[item] for item, name in using_cols.items()}

                mod_seq_elements = self.parse_modified_sequence(new_row["modified_sequence"])
                mod_seq_elements_mass = self.calc_peptide_mass(mod_seq_elements, "diann")
                new_row["mod_seq_elements"] = mod_seq_elements
                new_row["mod_seq_elements_mass"] = mod_seq_elements_mass
                new_row["precursor_mz"] = self.calc_precursor_mz(mod_seq_elements_mass, int(new_row["charge"]))
                res[mzml_name].append(new_row)

        return res
