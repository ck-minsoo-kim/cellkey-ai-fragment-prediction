#!/usr/bin/env python3
"""
Main entry point for CellKey AI Fragment Prediction Preprocessing
"""

import sys
import time
from pathlib import Path

from .config import create_config_from_args
from .pipeline import run_pipeline


def main():
    """Main function"""
    print("=" * 80)
    print("CellKey AI Fragment Prediction - Preprocessing Pipeline v2.0")
    print("=" * 80)

    try:
        # Load configuration
        config = create_config_from_args()

        # Validate inputs
        if not Path(config.psm_path).exists():
            print(f"[ERROR] PSM file not found: {config.psm_path}")
            return 1

        if not Path(config.mzml_dir).exists():
            print(f"[ERROR] mzML directory not found: {config.mzml_dir}")
            return 1

        # Print configuration summary
        print(f"[CONFIG] PSM file: {config.psm_path}")
        print(f"[CONFIG] mzML directory: {config.mzml_dir}")
        print(f"[CONFIG] Output directory: {config.output_dir}")
        print(f"[CONFIG] Processing mode: {config.mode}")
        print(f"[CONFIG] Search engine: {config.engine}")
        print(f"[CONFIG] Memory limit: {config.memory_limit_gb:.1f}GB")
        print(f"[CONFIG] Workers will be calculated based on mzML file sizes")

        # Start processing
        start_time = time.time()

        result = run_pipeline(config)

        end_time = time.time()
        elapsed = end_time - start_time

        # Print final summary
        print("=" * 80)
        print("PROCESSING SUMMARY")
        print("=" * 80)
        print(f"Status: {result['status']}")
        print(f"Processed files: {result['processed']}")
        print(f"Failed files: {result['failed']}")
        print(f"Total precursors: {result.get('total_precursors', 0)}")
        print(f"Elapsed time: {elapsed:.1f} seconds")
        print(f"Output directory: {config.output_dir}")

        if result["processed"] > 0:
            print(f"\n✅ Processing completed successfully!")
            print(f"CSV files are saved in: {config.output_dir}")
            return 0
        else:
            print(f"\n❌ No files were processed successfully")
            return 1

    except KeyboardInterrupt:
        print("\n[INFO] Processing interrupted by user")
        return 130
    except Exception as e:
        print(f"\n[ERROR] Unexpected error: {str(e)}")
        import traceback

        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
