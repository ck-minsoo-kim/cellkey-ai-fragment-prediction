from parser.psm_diann import DIANNParser

parser = DIANNParser("../data/dia/dia_report.tsv")
for k, v in parser.parse().items():
    print(k)
    print(v[0])
    break
