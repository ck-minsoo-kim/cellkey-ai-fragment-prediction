"""
Configuration management for preprocessing pipeline
"""

import argparse
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import psutil


@dataclass
class ProcessingConfig:
    """Processing configuration parameters"""

    # Input/Output paths
    psm_path: str
    mzml_dir: str
    output_dir: str

    # Processing mode
    mode: str = "dia"  # "dia" or "dda"
    engine: str = "diann"  # "diann", "sagepro", "msfragger"

    # System resources
    memory_limit_gb: Optional[float] = None

    # Processing parameters
    rt_tol: float = 0.25
    tol_ppm: float = 20.0
    frag_ratio_thresh: float = 0.01
    min_fragments: int = 5
    min_coverage: float = 0.15
    top_n: int = 100
    ms1_flag: bool = True

    # Advanced options
    brute_force: bool = False
    cache_dir: Optional[str] = None

    # SFTP options (for remote file access)
    sftp_host: Optional[str] = None
    sftp_username: Optional[str] = None
    sftp_password: Optional[str] = None
    sftp_remote_path: Optional[str] = None
    temp_dir: Optional[str] = None

    def __post_init__(self):
        """Initialize computed properties"""
        if self.memory_limit_gb is None:
            # Use 80% of available system memory
            total_gb = psutil.virtual_memory().total / 1024**3
            self.memory_limit_gb = total_gb * 0.8

        if self.cache_dir is None:
            self.cache_dir = os.path.join(self.output_dir, "cache")

        # Ensure directories exist
        os.makedirs(self.output_dir, exist_ok=True)
        os.makedirs(self.cache_dir, exist_ok=True)

    def calculate_max_workers(self, mzml_files: list) -> int:
        """Calculate maximum concurrent workers based on mzML file sizes"""
        if not mzml_files:
            return 1

        available_memory_bytes = self.memory_limit_gb * 1024**3

        # Estimate memory requirement for each file
        file_memory_requirements = []
        for mzml_file in mzml_files:
            try:
                file_size_bytes = os.path.getsize(mzml_file)
                # Memory requirement = file_size * 2 (processing overhead)
                required_memory = file_size_bytes * 2
                file_memory_requirements.append(required_memory)
            except OSError:
                # If can't get file size, use conservative estimate (1GB)
                file_memory_requirements.append(1024**3)

        # Sort by memory requirement (largest first)
        file_memory_requirements.sort(reverse=True)

        # Calculate how many files we can process concurrently
        total_memory_used = 0
        max_workers = 0

        for memory_req in file_memory_requirements:
            if total_memory_used + memory_req <= available_memory_bytes:
                total_memory_used += memory_req
                max_workers += 1
            else:
                break

        # Ensure at least 1 worker, but cap at reasonable limit
        return max(1, min(max_workers, 16))


def create_config_from_args() -> ProcessingConfig:
    """Create configuration from command line arguments"""
    parser = argparse.ArgumentParser(description="CellKey AI Fragment Prediction Preprocessing")

    # Required arguments
    parser.add_argument("--psm", required=True, help="Path to PSM file")
    parser.add_argument("--mzml", required=True, help="Path to mzML directory")
    parser.add_argument("--output", required=True, help="Output directory")

    # Processing options
    parser.add_argument("--mode", choices=["dia", "dda"], default="dia", help="Processing mode")
    parser.add_argument("--engine", choices=["diann", "sagepro", "msfragger"], default="diann", help="Search engine")

    # System resources
    parser.add_argument("--memory", type=float, help="Memory limit in GB (default: 80% of system memory)")

    # Processing parameters
    parser.add_argument("--rt-tol", type=float, default=0.25, help="RT tolerance")
    parser.add_argument("--ppm-tol", type=float, default=20.0, help="PPM tolerance")
    parser.add_argument("--min-frags", type=int, default=5, help="Minimum fragments")
    parser.add_argument("--min-coverage", type=float, default=0.15, help="Minimum coverage")
    parser.add_argument("--top-n", type=int, default=100, help="Top N scans")

    # Advanced options
    parser.add_argument("--no-ms1", action="store_true", help="Disable MS1 filtering")
    parser.add_argument("--brute-force", action="store_true", help="Force reprocessing")
    parser.add_argument("--cache-dir", help="Cache directory")

    # SFTP options (for remote file access)
    parser.add_argument("--sftp-host", help="SFTP server hostname")
    parser.add_argument("--sftp-username", help="SFTP username")
    parser.add_argument("--sftp-password", help="SFTP password")
    parser.add_argument("--sftp-remote-path", help="Remote path on SFTP server")
    parser.add_argument("--temp-dir", help="Temporary directory for downloaded files")

    args = parser.parse_args()

    return ProcessingConfig(
        psm_path=args.psm,
        mzml_dir=args.mzml,
        output_dir=args.output,
        mode=args.mode,
        engine=args.engine,
        memory_limit_gb=args.memory,
        rt_tol=args.rt_tol,
        tol_ppm=args.ppm_tol,
        min_fragments=args.min_frags,
        min_coverage=args.min_coverage,
        top_n=args.top_n,
        ms1_flag=not args.no_ms1,
        brute_force=args.brute_force,
        cache_dir=args.cache_dir,
        sftp_host=args.sftp_host,
        sftp_username=args.sftp_username,
        sftp_password=args.sftp_password,
        sftp_remote_path=args.sftp_remote_path,
        temp_dir=args.temp_dir,
    )
