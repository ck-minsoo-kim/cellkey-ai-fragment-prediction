import argparse
import os
from typing import Optional

import psutil


class Config:
    """전역 설정 관리 클래스"""

    def __init__(self):
        self.mode: str = "dia"
        self.psm_path: str = ""
        self.mzml_dir: str = ""
        self.engine: str = "diann"
        self.rt_tol: float = 0.25
        self.output_dir: str = "."
        self.cache_dir: str = ""
        self.brute_force: bool = False
        self.top_n: int = 100
        self.tol_ppm: float = 20.0
        self.frag_ratio_thresh: float = 0.01
        self.min_fragments: int = 5
        self.min_coverage: float = 0.15
        self.est_mem_per_job_gb: Optional[float] = None
        self.max_mem_gb: Optional[float] = None
        self.ms1_flag: bool = False

        # NAS 관련 설정
        self.nas_host: str = ""
        self.nas_username: str = ""
        self.nas_password: str = ""
        self.nas_path: str = ""
        self.psm_root: str = ""
        self.output_root: str = ""
        self.temp_dir: Optional[str] = None

        # 동적 CPU/메모리 설정
        self._cpu_count = psutil.cpu_count()
        self._total_memory_gb = psutil.virtual_memory().total / 1024**3

    @property
    def n_cpu(self) -> int:
        """가용 CPU의 80%를 사용"""
        return max(1, int(self._cpu_count * 0.8))

    @property
    def total_memory_gb(self) -> float:
        """전체 메모리 (GB)"""
        return self._total_memory_gb

    @property
    def available_memory_gb(self) -> float:
        """사용 가능한 메모리 (GB)"""
        return psutil.virtual_memory().available / 1024**3

    def calculate_memory_for_files(self, file_paths_or_sizes, multiplier=1.5, min_memory_gb=2.0):
        """
        파일 크기 기반 메모리 요구사항 계산

        Args:
            file_paths_or_sizes: 파일 경로 리스트 또는 크기(GB) 리스트
            multiplier: 파일 크기 대비 메모리 배수 (기본 1.5배)
            min_memory_gb: 최소 메모리 보장 (GB)

        Returns:
            tuple: (개별 메모리 요구량 리스트, 총 메모리 요구량)
        """
        memory_requirements = []
        total_memory = 0

        for item in file_paths_or_sizes:
            if isinstance(item, str):
                # 파일 경로인 경우
                if os.path.exists(item):
                    file_size_gb = os.path.getsize(item) / 1024**3
                else:
                    file_size_gb = 0
            else:
                # 이미 크기(GB)인 경우
                file_size_gb = float(item)

            required_memory = max(file_size_gb * multiplier, min_memory_gb)
            memory_requirements.append(required_memory)
            total_memory += required_memory

        return memory_requirements, total_memory

    def get_optimal_memory_per_job(self) -> float:
        """
        시스템에 따른 최적 메모리 per job 계산 - 파일 크기 기반으로 변경됨
        이제 이 함수는 주로 fallback용으로 사용
        """
        if self.est_mem_per_job_gb is not None:
            return self.est_mem_per_job_gb

        total_mem_gb = self.total_memory_gb
        if total_mem_gb >= 64:
            return 4.0  # 64GB 이상: 4GB per job (파일 크기 기반 사용 권장)
        elif total_mem_gb >= 32:
            return 3.0  # 32GB 이상: 3GB per job
        else:
            return 2.0  # 32GB 미만: 2GB per job

    def get_max_memory_limit(self) -> float:
        """최대 메모리 사용 제한"""
        if self.max_mem_gb is not None:
            return self.max_mem_gb
        return self.total_memory_gb * 0.8  # 전체 메모리의 80% 사용

    def get_max_workers_for_files(self, file_paths_or_sizes, multiplier=1.5, min_memory_gb=2.0):
        """
        파일 크기 기반 최대 워커 수 계산

        Args:
            file_paths_or_sizes: 파일 경로 리스트 또는 크기(GB) 리스트
            multiplier: 파일 크기 대비 메모리 배수
            min_memory_gb: 최소 메모리 보장

        Returns:
            tuple: (최대 동시 실행 수, 개별 메모리 요구량, 총 메모리 요구량)
        """
        memory_reqs, total_memory = self.calculate_memory_for_files(file_paths_or_sizes, multiplier, min_memory_gb)
        max_mem_limit = self.get_max_memory_limit()

        if total_memory <= max_mem_limit:
            max_concurrent = len(file_paths_or_sizes)
        else:
            # 메모리 제한으로 동시 실행 수 조정
            avg_memory = total_memory / len(file_paths_or_sizes)
            max_concurrent = max(1, int(max_mem_limit * 0.8 / avg_memory))

        return max_concurrent, memory_reqs, total_memory

    def get_max_workers(self, task_count: int) -> int:
        """최대 워커 수 계산 - fallback용"""
        est_mem = self.get_optimal_memory_per_job()
        max_mem = self.get_max_memory_limit()
        max_workers_by_memory = int(max_mem / est_mem)
        return min(max_workers_by_memory, task_count, self.n_cpu)

    def print_system_info(self):
        """시스템 정보 출력"""
        print(f"[CONFIG] System Info:")
        print(f"[CONFIG]   CPU cores: {self._cpu_count} (using {self.n_cpu})")
        print(f"[CONFIG]   Total memory: {self.total_memory_gb:.1f}GB")
        print(f"[CONFIG]   Available memory: {self.available_memory_gb:.1f}GB")
        print(f"[CONFIG]   Memory per job: {self.get_optimal_memory_per_job():.1f}GB")
        print(f"[CONFIG]   Max memory limit: {self.get_max_memory_limit():.1f}GB")


def create_parser() -> argparse.ArgumentParser:
    """공통 argument parser 생성"""
    parser = argparse.ArgumentParser(description="Fragment pattern extractor")

    # 기본 파라미터
    parser.add_argument("--mode", choices=["dda", "dia"], default="dia", help="Analysis mode")
    parser.add_argument("--psm", required=True, help="Path to PSM file")
    parser.add_argument("--mzml", required=True, help="Path to mzML file")
    parser.add_argument(
        "--engine", choices=["diann", "msfragger", "sagepro"], default="diann", help="Search engine type"
    )
    parser.add_argument("--rt_tol", type=float, default=0.25, help="RT tolerance")
    parser.add_argument("--output_dir", default=".", help="Directory to save output CSV files")
    parser.add_argument("--cache_dir", default="", help="Cache directory for intermediate files")

    # 처리 파라미터
    parser.add_argument("--brute_force", action="store_true", help="Force reprocessing even if cache exists")
    parser.add_argument("--top_n", type=int, default=100, help="Top N scans to use for summation")
    parser.add_argument("--tol_ppm", type=float, default=20.0, help="Tolerance in ppm for fragment matching")
    parser.add_argument("--frag_ratio_thresh", type=float, default=0.01, help="Fragment ratio threshold")
    parser.add_argument("--min_fragments", type=int, default=5, help="Minimum number of fragments required")
    parser.add_argument("--min_coverage", type=float, default=0.15, help="Minimum coverage threshold")
    parser.add_argument("--ms1_flag", action="store_true", help="Enable MS1 pattern filtering")

    # 메모리 관리 파라미터
    parser.add_argument("--est_mem_per_job_gb", type=float, help="Estimated memory per job (GB)")
    parser.add_argument("--max_mem_gb", type=float, help="Maximum memory limit (GB)")

    # NAS 관련 파라미터 (bulk processing용)
    parser.add_argument("--nas_host", help="NAS host address")
    parser.add_argument("--nas_username", help="NAS username")
    parser.add_argument("--nas_password", help="NAS password")
    parser.add_argument("--nas_path", help="NAS project path")
    parser.add_argument("--psm_root", help="PSM root directory")
    parser.add_argument("--output_root", help="Output root directory")
    parser.add_argument("--temp_dir", help="Temporary directory")

    return parser


def load_config_from_args(args: argparse.Namespace) -> Config:
    """ArgumentParser 결과로부터 Config 객체 생성"""
    config = Config()

    # 기본 파라미터
    config.mode = args.mode
    config.psm_path = args.psm
    config.mzml_dir = args.mzml
    config.engine = args.engine
    config.rt_tol = args.rt_tol
    config.output_dir = args.output_dir
    config.cache_dir = args.cache_dir

    # 처리 파라미터
    config.brute_force = args.brute_force
    config.top_n = args.top_n
    config.tol_ppm = args.tol_ppm
    config.frag_ratio_thresh = args.frag_ratio_thresh
    config.min_fragments = args.min_fragments
    config.min_coverage = args.min_coverage
    config.ms1_flag = args.ms1_flag

    # 메모리 관리 파라미터
    config.est_mem_per_job_gb = args.est_mem_per_job_gb
    config.max_mem_gb = args.max_mem_gb

    # NAS 관련 파라미터
    config.nas_host = args.nas_host or ""
    config.nas_username = args.nas_username or ""
    config.nas_password = args.nas_password or ""
    config.nas_path = args.nas_path or ""
    config.psm_root = args.psm_root or ""
    config.output_root = args.output_root or ""
    config.temp_dir = args.temp_dir

    return config


# 전역 설정 인스턴스
config = Config()
