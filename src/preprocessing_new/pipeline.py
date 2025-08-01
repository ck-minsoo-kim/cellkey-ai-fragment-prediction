"""
Main pipeline coordinator for file-based processing
"""

import gc
import os
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List

from .config import ProcessingConfig
from .parsers import get_psm_parser
from .processors import analyze_fragments, export_to_csv, process_mzml_file
from .utils import SFTPDownloader


def process_single_mzml_pipeline(args) -> Dict[str, Any]:
    """
    Complete pipeline for processing a single mzML file

    Args:
        args: (mzml_file, psm_data, config)

    Returns:
        result: Processing result summary
    """
    mzml_file, psm_data, config = args
    mzml_name = Path(mzml_file).name

    try:
        # Step 1: Process mzML file
        precursor_data = process_mzml_file(mzml_file, psm_data, config)

        if not precursor_data:
            return {
                "mzml_file": mzml_name,
                "status": "no_data",
                "precursor_count": 0,
                "message": "No valid precursor data found",
            }

        # Step 2: Analyze fragments
        fragment_results = analyze_fragments(precursor_data, config)

        if not fragment_results:
            return {
                "mzml_file": mzml_name,
                "status": "no_fragments",
                "precursor_count": len(precursor_data),
                "message": "No valid fragments found",
            }

        # Step 3: Export to CSV
        csv_path = export_to_csv(mzml_file, fragment_results, config.output_dir, config.mode)

        # Step 4: Memory cleanup
        del precursor_data
        del fragment_results
        gc.collect()

        return {
            "mzml_file": mzml_name,
            "status": "success",
            "precursor_count": len(fragment_results),
            "csv_path": csv_path,
            "message": f"Successfully processed {len(fragment_results)} precursors",
        }

    except Exception as e:
        return {
            "mzml_file": mzml_name,
            "status": "error",
            "precursor_count": 0,
            "error": str(e),
            "message": f"Processing failed: {str(e)}",
        }


def run_pipeline(config: ProcessingConfig) -> Dict[str, Any]:
    """
    Run the complete preprocessing pipeline

    Returns:
        summary: Processing summary
    """
    print(f"[PIPELINE] Starting preprocessing pipeline")
    print(f"[PIPELINE] Mode: {config.mode}, Engine: {config.engine}")
    print(f"[PIPELINE] Memory limit: {config.memory_limit_gb:.1f}GB")

    # Step 1: Handle remote files if SFTP is configured
    mzml_dir = config.mzml_dir
    temp_downloaded_dir = None

    if config.sftp_host and config.sftp_username and config.sftp_password and config.sftp_remote_path:
        print(f"[PIPELINE] SFTP download enabled")
        print(f"[PIPELINE] Remote path: {config.sftp_remote_path}")

        # Set up temporary directory
        if config.temp_dir:
            temp_base_dir = config.temp_dir
            os.makedirs(temp_base_dir, exist_ok=True)
        else:
            temp_base_dir = tempfile.gettempdir()

        try:
            # Download project from SFTP
            with SFTPDownloader(config.sftp_host, config.sftp_username, config.sftp_password) as downloader:
                temp_downloaded_dir = downloader.download_project(config.sftp_remote_path, temp_base_dir)

            if temp_downloaded_dir:
                mzml_dir = temp_downloaded_dir
                print(f"[PIPELINE] Using downloaded files from: {mzml_dir}")
            else:
                print(f"[PIPELINE] SFTP download failed, using local path: {config.mzml_dir}")
                mzml_dir = config.mzml_dir

        except Exception as e:
            print(f"[PIPELINE] SFTP download error: {e}")
            print(f"[PIPELINE] Falling back to local path: {config.mzml_dir}")
            mzml_dir = config.mzml_dir

    try:
        # Step 2: Parse PSM data
        print(f"[PIPELINE] Parsing PSM data from {config.psm_path}")
        psm_parser = get_psm_parser(config.engine, config.psm_path)
        psm_data = psm_parser.parse()

        # Step 3: Find mzML files
        mzml_files = _find_mzml_files(mzml_dir, psm_data.keys())

        if not mzml_files:
            print(f"[PIPELINE] No mzML files found in {mzml_dir}")
            return {"status": "no_files", "processed": 0, "failed": 0}

        print(f"[PIPELINE] Found {len(mzml_files)} mzML files to process")

        # Step 4: Calculate optimal worker count based on file sizes
        max_workers = config.calculate_max_workers(mzml_files)
        print(f"[PIPELINE] Calculated optimal workers: {max_workers} (based on file sizes and memory)")

        # Step 5: Prepare worker arguments
        worker_args = []
        for mzml_file in mzml_files:
            mzml_name = Path(mzml_file).stem
            if mzml_name in psm_data:
                worker_args.append((mzml_file, psm_data[mzml_name], config))
                # Show file size info
                try:
                    file_size_mb = os.path.getsize(mzml_file) / 1024**2
                    print(f"[PIPELINE] {mzml_name}: {file_size_mb:.1f} MB")
                except OSError:
                    print(f"[PIPELINE] {mzml_name}: size unknown")
            else:
                print(f"[PIPELINE] Warning: No PSM data for {mzml_name}")

        if not worker_args:
            print(f"[PIPELINE] No mzML files have corresponding PSM data")
            return {"status": "no_matching_data", "processed": 0, "failed": 0}

        # Step 6: Process files in parallel
        print(f"[PIPELINE] Processing {len(worker_args)} files with {max_workers} workers")

        results = []
        successful = 0
        failed = 0

        with ProcessPoolExecutor(max_workers=max_workers) as executor:
            # Submit all jobs
            future_to_file = {executor.submit(process_single_mzml_pipeline, args): args[0] for args in worker_args}

            # Process completed jobs
            for future in as_completed(future_to_file):
                mzml_file = future_to_file[future]

                try:
                    result = future.result()
                    results.append(result)

                    if result["status"] == "success":
                        successful += 1
                        print(f"[PIPELINE] ✅ {result['mzml_file']}: {result['precursor_count']} precursors")
                    else:
                        failed += 1
                        print(f"[PIPELINE] ❌ {result['mzml_file']}: {result['message']}")

                except Exception as e:
                    failed += 1
                    print(f"[PIPELINE] ❌ {Path(mzml_file).name}: Unexpected error - {str(e)}")
                    results.append(
                        {"mzml_file": Path(mzml_file).name, "status": "error", "error": str(e), "precursor_count": 0}
                    )

        # Step 7: Summary
        total_precursors = sum(r.get("precursor_count", 0) for r in results if r["status"] == "success")

        print(f"\n[PIPELINE] Processing completed:")
        print(f"[PIPELINE] ✅ Successful: {successful}")
        print(f"[PIPELINE] ❌ Failed: {failed}")
        print(f"[PIPELINE] 📊 Total precursors: {total_precursors}")

        return {
            "status": "completed",
            "processed": successful,
            "failed": failed,
            "total_precursors": total_precursors,
            "results": results,
        }

    finally:
        # Clean up temporary downloaded files
        if temp_downloaded_dir and os.path.exists(temp_downloaded_dir):
            try:
                import shutil

                shutil.rmtree(temp_downloaded_dir)
                print(f"[PIPELINE] Cleaned up temporary files: {temp_downloaded_dir}")
            except Exception as e:
                print(f"[PIPELINE] Warning: Failed to cleanup temporary files: {e}")
                print(f"[PIPELINE] Temporary files left at: {temp_downloaded_dir}")


def _find_mzml_files(mzml_dir: str, psm_file_names: List[str]) -> List[str]:
    """Find mzML files that match PSM data"""
    mzml_dir = Path(mzml_dir)
    found_files = []

    # Get all mzML files in directory
    mzml_files = list(mzml_dir.glob("*.mzML")) + list(mzml_dir.glob("*.mzml"))

    # Match with PSM file names
    for mzml_file in mzml_files:
        mzml_name = mzml_file.stem
        if mzml_name in psm_file_names:
            found_files.append(str(mzml_file))

    return found_files
