#!/usr/bin/env python3
"""
SFTP-based bulk processing script for remote projects
"""

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

from .config import ProcessingConfig
from .pipeline import run_pipeline
from .utils import SFTPDownloader


def find_remote_projects(host: str, username: str, password: str, remote_base_path: str) -> List[str]:
    """Find available projects on remote SFTP server"""
    projects = []

    try:
        with SFTPDownloader(host, username, password) as downloader:
            # List directories in remote base path
            items = downloader.list_directory(remote_base_path)

            for remote_path, is_dir, size in items:
                if is_dir:
                    project_name = os.path.basename(remote_path)
                    projects.append(project_name)

        print(f"[SFTP-BULK] Found {len(projects)} remote projects:")
        for project in projects:
            print(f"  - {project}")

    except Exception as e:
        print(f"[SFTP-BULK] Failed to list remote projects: {e}")

    return projects


def process_remote_project(
    project_name: str,
    psm_base_dir: str,
    host: str,
    username: str,
    password: str,
    remote_base_path: str,
    output_base_dir: str,
    processing_config: Dict[str, Any],
    temp_base_dir: str,
) -> Dict[str, Any]:
    """Process a single remote project"""

    try:
        print(f"[SFTP-BULK] Starting remote project: {project_name}")
        start_time = time.time()

        # Find PSM file
        psm_file = None
        psm_patterns = ["*.tsv", "report.tsv", "psm.tsv", f"{project_name}.tsv"]

        for pattern in psm_patterns:
            psm_files = list(Path(psm_base_dir).glob(pattern))
            if psm_files:
                psm_file = str(psm_files[0])
                break

        if not psm_file:
            return {
                "project": project_name,
                "status": "error",
                "error": "PSM file not found",
                "processed_files": 0,
                "failed_files": 0,
                "total_precursors": 0,
                "elapsed_time": 0,
            }

        # Set up project paths
        remote_project_path = os.path.join(remote_base_path, project_name)
        project_output_dir = os.path.join(output_base_dir, project_name)
        project_temp_dir = os.path.join(temp_base_dir, project_name)

        # Create project-specific config with SFTP settings
        config = ProcessingConfig(
            psm_path=psm_file,
            mzml_dir="",  # Will be set by SFTP download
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
            sftp_host=host,
            sftp_username=username,
            sftp_password=password,
            sftp_remote_path=remote_project_path,
            temp_dir=project_temp_dir,
        )

        # Run pipeline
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


def main():
    """Main SFTP bulk processing function"""
    parser = argparse.ArgumentParser(description="SFTP-based bulk preprocessing for remote projects")

    # Required arguments
    parser.add_argument("--psm-dir", required=True, help="Local directory containing PSM files")
    parser.add_argument("--sftp-host", required=True, help="SFTP server hostname")
    parser.add_argument("--sftp-username", required=True, help="SFTP username")
    parser.add_argument("--sftp-password", required=True, help="SFTP password")
    parser.add_argument("--sftp-base-path", required=True, help="Remote base path containing projects")
    parser.add_argument("--output-dir", required=True, help="Output base directory")

    # Processing options
    parser.add_argument("--mode", choices=["dia", "dda"], default="dia", help="Processing mode")
    parser.add_argument("--engine", choices=["diann", "sagepro", "msfragger"], default="diann", help="Search engine")

    # System resources
    parser.add_argument("--memory", type=float, help="Total memory limit in GB")
    parser.add_argument("--temp-dir", help="Temporary directory for downloads")

    # Processing parameters
    parser.add_argument("--rt-tol", type=float, default=0.25, help="RT tolerance")
    parser.add_argument("--ppm-tol", type=float, default=20.0, help="PPM tolerance")
    parser.add_argument("--min-frags", type=int, default=5, help="Minimum fragments")
    parser.add_argument("--min-coverage", type=float, default=0.15, help="Minimum coverage")
    parser.add_argument("--top-n", type=int, default=100, help="Top N scans")

    # Advanced options
    parser.add_argument("--no-ms1", action="store_true", help="Disable MS1 filtering")
    parser.add_argument("--brute-force", action="store_true", help="Force reprocessing")
    parser.add_argument("--projects", nargs="*", help="Specific projects to process (default: all)")
    parser.add_argument("--dry-run", action="store_true", help="List projects without processing")

    args = parser.parse_args()

    # Set up temporary directory
    if args.temp_dir:
        temp_base_dir = args.temp_dir
        os.makedirs(temp_base_dir, exist_ok=True)
    else:
        temp_base_dir = tempfile.gettempdir()

    # Find remote projects
    print(f"[SFTP-BULK] Scanning remote projects on {args.sftp_host}:{args.sftp_base_path}")
    available_projects = find_remote_projects(
        args.sftp_host, args.sftp_username, args.sftp_password, args.sftp_base_path
    )

    if not available_projects:
        print(f"[SFTP-BULK] No remote projects found")
        return 1

    # Filter projects if specified
    if args.projects:
        projects_to_process = [p for p in available_projects if p in args.projects]
        if not projects_to_process:
            print(f"[SFTP-BULK] None of the specified projects found on remote server")
            return 1
    else:
        projects_to_process = available_projects

    print(f"[SFTP-BULK] Will process {len(projects_to_process)} projects:")
    for project in projects_to_process:
        print(f"  - {project}")

    if args.dry_run:
        print(f"[SFTP-BULK] Dry run completed. {len(projects_to_process)} projects would be processed.")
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

    # Process projects sequentially
    print(f"\n[SFTP-BULK] Processing {len(projects_to_process)} remote projects sequentially")

    results = []
    successful = 0
    failed = 0
    total_start_time = time.time()

    for project_name in projects_to_process:
        try:
            result = process_remote_project(
                project_name,
                args.psm_dir,
                args.sftp_host,
                args.sftp_username,
                args.sftp_password,
                args.sftp_base_path,
                args.output_dir,
                processing_config,
                temp_base_dir,
            )
            results.append(result)

            if result["status"] == "success":
                successful += 1
                print(
                    f"[SFTP-BULK] ✅ {result['project']}: {result['processed_files']} files, "
                    f"{result['total_precursors']} precursors ({result['elapsed_time']:.1f}s)"
                )
            else:
                failed += 1
                error_msg = result.get("error", "No files processed")
                print(f"[SFTP-BULK] ❌ {result['project']}: {error_msg}")

        except Exception as e:
            failed += 1
            print(f"[SFTP-BULK] ❌ {project_name}: Unexpected error - {str(e)}")

    # Final summary
    total_end_time = time.time()
    total_elapsed = total_end_time - total_start_time
    total_precursors = sum(r.get("total_precursors", 0) for r in results)

    print("\n" + "=" * 80)
    print("SFTP BULK PROCESSING SUMMARY")
    print("=" * 80)
    print(f"Total projects: {len(projects_to_process)}")
    print(f"Successful: {successful}")
    print(f"Failed: {failed}")
    print(f"Total precursors processed: {total_precursors}")
    print(f"Total elapsed time: {total_elapsed:.1f} seconds")
    print(f"Output directory: {args.output_dir}")
    print(f"Temporary directory: {temp_base_dir}")

    if successful > 0:
        print(f"\n✅ SFTP bulk processing completed!")
        return 0
    else:
        print(f"\n❌ No projects were processed successfully")
        return 1


if __name__ == "__main__":
    sys.exit(main())
