def run_pipeline(psm_parser_cls: object, psm_path: str, mzml_dir: str):
    psms = psm_parser_cls(psm_path).parse()

    return []
