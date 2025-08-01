#!/usr/bin/env python3
"""
Bulk processing script for multiple projects
"""

import argparse
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List

from .config import ProcessingConfig
from .pipeline import run_pipeline


def process_project(args) -> Dict[str, Any]:
    """Process a single project"""
    project_name, psm_file, mzml_dir, output_base_dir, processing_config = args

    project_output_dir = os.path.join(output_base_dir, project_name)

    # Create project-specific config
    config = ProcessingConfig(
        psm_path=psm_file,
        mzml_dir=mzml_dir,
        output_dir=project_output_dir,
        mode=processing_config.get("mode", "dia"),
        engine=processing_config.get("engine", "diann"),
        memory_limit_gb=processing_config.get("memory_limit_gb"),
        rt_tol=processing_config.get("rt_tol", 0.25),
        tol_ppm=processing_config.get("tol_ppm", 20.0),
        min_fragments=processing_config.get("min_fragments", 5),
        min_coverage=processing_config.get("min_coverage", 0.15),
        top_n=processing_config.get("top_n", 100),
        ms1_flag=processing_config.get("ms1_flag", True),
        brute_force=processing_config.get("brute_force", False),
    )

    try:
        print(f"[BULK] Starting project: {project_name}")
        start_time = time.time()

        result = run_pipeline(config)

        end_time = time.time()
        elapsed = end_time - start_time

        return {
            "project": project_name,
            "status": "success" if result["processed"] > 0 else "failed",
            "processed_files": result["processed"],
            "failed_files": result["failed"],
            "total_precursors": result.get("total_precursors", 0),
            "elapsed_time": elapsed,
            "output_dir": project_output_dir,
        }

    except Exception as e:
        return {
            "project": project_name,
            "status": "error",
            "error": str(e),
            "processed_files": 0,
            "failed_files": 0,
            "total_precursors": 0,
            "elapsed_time": 0,
        }


def find_projects(base_dir: str) -> List[Dict[str, str]]:
    """Find projects in base directory"""
    base_dir = Path(base_dir)
    projects = []

    for project_dir in base_dir.iterdir():
        if not project_dir.is_dir():
            continue

        # Look for PSM file (various possible names)
        psm_patterns = ["*.tsv", "report.tsv", "psm.tsv", "*_psm.tsv"]
        psm_file = None

        for pattern in psm_patterns:
            psm_files = list(project_dir.glob(pattern))
            if psm_files:
                psm_file = str(psm_files[0])  # Take first match
                break

        # Look for mzML directory
        mzml_dir = None
        mzml_candidates = ["mzML", "mzmls", "raw"]

        for candidate in mzml_candidates:
            candidate_path = project_dir / candidate
            if candidate_path.exists() and candidate_path.is_dir():
                # Check if it contains mzML files
                mzml_files = list(candidate_path.glob("*.mzML")) + list(candidate_path.glob("*.mzml"))
                if mzml_files:
                    mzml_dir = str(candidate_path)
                    break

        # Alternative: project directory itself contains mzML files
        if not mzml_dir:
            mzml_files = list(project_dir.glob("*.mzML")) + list(project_dir.glob("*.mzml"))
            if mzml_files:
                mzml_dir = str(project_dir)

        if psm_file and mzml_dir:
            projects.append(
                {"name": project_dir.name, "psm_file": psm_file, "mzml_dir": mzml_dir, "project_dir": str(project_dir)}
            )
        else:
            print(f"[BULK] Skipping {project_dir.name}: missing PSM file or mzML directory")

    return projects


def main():
    """Main bulk processing function"""
    parser = argparse.ArgumentParser(description="Bulk preprocessing for multiple projects")

    # Required arguments
    parser.add_argument("--input-dir", required=True, help="Base directory containing projects")
    parser.add_argument("--output-dir", required=True, help="Output base directory")

    # Processing options
    parser.add_argument("--mode", choices=["dia", "dda"], default="dia", help="Processing mode")
    parser.add_argument("--engine", choices=["diann", "sagepro", "msfragger"], default="diann", help="Search engine")

    # System resources
    parser.add_argument("--memory", type=float, help="Total memory limit in GB (default: 80% of system memory)")

    # Processing parameters
    parser.add_argument("--rt-tol", type=float, default=0.25, help="RT tolerance")
    parser.add_argument("--ppm-tol", type=float, default=20.0, help="PPM tolerance")
    parser.add_argument("--min-frags", type=int, default=5, help="Minimum fragments")
    parser.add_argument("--min-coverage", type=float, default=0.15, help="Minimum coverage")
    parser.add_argument("--top-n", type=int, default=100, help="Top N scans")

    # Advanced options
    parser.add_argument("--no-ms1", action="store_true", help="Disable MS1 filtering")
    parser.add_argument("--brute-force", action="store_true", help="Force reprocessing")
    parser.add_argument("--dry-run", action="store_true", help="Show projects without processing")

    args = parser.parse_args()

    # Find projects
    print(f"[BULK] Scanning for projects in {args.input_dir}")
    projects = find_projects(args.input_dir)

    if not projects:
        print(f"[BULK] No valid projects found in {args.input_dir}")
        return 1

    print(f"[BULK] Found {len(projects)} projects:")
    for project in projects:
        print(f"  - {project['name']}")

    if args.dry_run:
        print(f"[BULK] Dry run completed. {len(projects)} projects would be processed.")
        return 0

    # Prepare processing configuration
    processing_config = {
        "mode": args.mode,
        "engine": args.engine,
        "memory_limit_gb": args.memory,
        "rt_tol": args.rt_tol,
        "tol_ppm": args.ppm_tol,
        "min_fragments": args.min_frags,
        "min_coverage": args.min_coverage,
        "top_n": args.top_n,
        "ms1_flag": not args.no_ms1,
        "brute_force": args.brute_force,
    }

    # Process projects sequentially (each project uses internal parallelization)
    print(f"\n[BULK] Processing {len(projects)} projects sequentially")
    print(f"[BULK] Each project will use optimal parallelization based on file sizes and memory")

    project_args = [
        (project["name"], project["psm_file"], project["mzml_dir"], args.output_dir, processing_config)
        for project in projects
    ]

    results = []
    successful = 0
    failed = 0
    total_start_time = time.time()

    # Process projects one by one
    for project_name, psm_file, mzml_dir, output_dir, proc_config in project_args:
        try:
            project_args_tuple = (project_name, psm_file, mzml_dir, output_dir, proc_config)
            result = process_project(project_args_tuple)
            results.append(result)

            if result["status"] == "success":
                successful += 1
                print(
                    f"[BULK] ✅ {result['project']}: {result['processed_files']} files, "
                    f"{result['total_precursors']} precursors ({result['elapsed_time']:.1f}s)"
                )
            else:
                failed += 1
                error_msg = result.get("error", "No files processed")
                print(f"[BULK] ❌ {result['project']}: {error_msg}")

        except Exception as e:
            failed += 1
            print(f"[BULK] ❌ {project_name}: Unexpected error - {str(e)}")

    # Final summary
    total_end_time = time.time()
    total_elapsed = total_end_time - total_start_time
    total_precursors = sum(r.get("total_precursors", 0) for r in results)

    print("\n" + "=" * 80)
    print("BULK PROCESSING SUMMARY")
    print("=" * 80)
    print(f"Total projects: {len(projects)}")
    print(f"Successful: {successful}")
    print(f"Failed: {failed}")
    print(f"Total precursors processed: {total_precursors}")
    print(f"Total elapsed time: {total_elapsed:.1f} seconds")
    print(f"Output directory: {args.output_dir}")

    if successful > 0:
        print(f"\n✅ Bulk processing completed!")
        return 0
    else:
        print(f"\n❌ No projects were processed successfully")
        return 1


if __name__ == "__main__":
    sys.exit(main())
