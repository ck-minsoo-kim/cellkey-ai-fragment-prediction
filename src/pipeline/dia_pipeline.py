from parser import mzml_parser


def run_pipeline(psm_parser_cls: object, psm_path: str, mzml_dir: str, core=4):
    psms = psm_parser_cls(psm_path).parse()

    mzmls = mzml_parser.mzml_handler(mzml_dir, psms, core)

    return []
