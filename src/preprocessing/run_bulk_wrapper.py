#!/usr/bin/env python3
"""
Wrapper script to run run_bulk.py with proper Python path setup
"""

import os
import sys
from pathlib import Path

# Add the preprocessing directory to Python path
preprocessing_dir = Path(__file__).parent
sys.path.insert(0, str(preprocessing_dir))

# Import and run bulk_run
from run_bulk import bulk_run

if __name__ == "__main__":
    import sys

    if len(sys.argv) < 7:
        print(
            "Usage: python run_bulk_wrapper.py --psm_root <PSM_ROOT> --nas_host <NAS_HOST> --nas_username <NAS_USERNAME> --nas_password <NAS_PASSWORD> --nas_path <NAS_PATH> --output_root <OUTPUT_ROOT> [--temp_dir <TEMP_DIR>]"
        )
        print(
            "Example: python run_bulk_wrapper.py --psm_root /path/to/psm --nas_host 192.168.1.100 --nas_username user --nas_password password --nas_path /nas/projects --output_root /path/to/output"
        )
        exit(1)

    # Import config parser
    from config import create_parser, load_config_from_args

    # Config 파서 사용
    parser = create_parser()
    args = parser.parse_args()

    # Config 객체 생성 및 시스템 정보 출력
    config = load_config_from_args(args)
    config.print_system_info()

    bulk_run(
        config.psm_root,
        config.nas_host,
        config.nas_username,
        config.nas_password,
        config.nas_path,
        config.output_root,
        temp_dir=config.temp_dir,
    )
