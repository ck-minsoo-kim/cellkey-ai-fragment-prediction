#!/bin/bash

# CellKey AI Fragment Prediction - Preprocessing Pipeline v2.0 Bulk Runner
# Usage: ./bulk_run.sh [OPTIONS]
# 
# This script provides convenient presets for running bulk preprocessing jobs
# You can customize the variables below or override them with command line arguments

set -e  # Exit on any error

# =============================================================================
# CONFIGURATION - Modify these variables according to your setup
# =============================================================================

# Default processing parameters
DEFAULT_MODE="dia"
DEFAULT_ENGINE="diann"
DEFAULT_MEMORY=16

# Advanced parameters
DEFAULT_RT_TOL=0.25
DEFAULT_PPM_TOL=20.0
DEFAULT_MIN_FRAGS=5
DEFAULT_MIN_COVERAGE=0.15
DEFAULT_TOP_N=100

# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

show_help() {
    cat << EOF
CellKey AI Fragment Prediction - Preprocessing Pipeline v2.0 Bulk Runner

USAGE:
    $0 [OPTIONS]

EXAMPLES:
    # Basic usage (uses defaults)
    $0

    # Custom input/output directories
    $0 --input /path/to/projects --output /path/to/output

    # High performance mode
    $0 --max-projects 4 --workers-per-project 8 --memory-per-project 16

    # Conservative mode (low resource usage)
    $0 --max-projects 1 --workers-per-project 2 --memory-per-project 4

    # DDA mode
    $0 --mode dda

    # Dry run (scan projects without processing)
    $0 --dry-run

OPTIONS:
    --input DIR                    Input directory containing projects (default: $DEFAULT_INPUT_DIR)
    --output DIR                   Output directory (default: $DEFAULT_OUTPUT_DIR)
    
    --mode MODE                    Processing mode: dia|dda (default: $DEFAULT_MODE)
    --engine ENGINE                Search engine: diann|sagepro|msfragger (default: $DEFAULT_ENGINE)
    
    --max-projects NUM             Maximum concurrent projects (default: $DEFAULT_MAX_PROJECTS)
    --workers-per-project NUM      Max workers per project (default: $DEFAULT_WORKERS_PER_PROJECT)
    --memory-per-project NUM       Memory limit per project in GB (default: $DEFAULT_MEMORY_PER_PROJECT)
    
    --rt-tol FLOAT                 RT tolerance (default: $DEFAULT_RT_TOL)
    --ppm-tol FLOAT                PPM tolerance (default: $DEFAULT_PPM_TOL)
    --min-frags NUM                Minimum fragments (default: $DEFAULT_MIN_FRAGS)
    --min-coverage FLOAT           Minimum coverage (default: $DEFAULT_MIN_COVERAGE)
    --top-n NUM                    Top N scans (default: $DEFAULT_TOP_N)
    
    --no-ms1                       Disable MS1 filtering
    --brute-force                  Force reprocessing (ignore cache)
    --dry-run                      Show projects without processing
    
    --help, -h                     Show this help message

ENVIRONMENT:
    Set these environment variables to override defaults:
    CELLKEY_INPUT_DIR              Default input directory
    CELLKEY_OUTPUT_DIR             Default output directory
    CELLKEY_MAX_PROJECTS           Default max concurrent projects
    CELLKEY_WORKERS_PER_PROJECT    Default workers per project
    CELLKEY_MEMORY_PER_PROJECT     Default memory per project

NOTES:
    - Projects are auto-discovered based on directory structure
    - Each project directory should contain a PSM file (.tsv) and mzML files
    - Processing is fully parallel and memory-efficient
    - Results are saved as CSV files in the output directory

EOF
}

log_info() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] INFO: $1"
}

log_error() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] ERROR: $1" >&2
}

check_dependencies() {
    if ! command -v python &> /dev/null; then
        log_error "Python is not installed or not in PATH"
        exit 1
    fi
    
    # Check if we're in the right directory
    if [[ ! -d "src/preprocessing_new" ]]; then
        log_error "preprocessing_new directory not found. Please run this script from the project root."
        exit 1
    fi
}

# =============================================================================
# ARGUMENT PARSING
# =============================================================================

# Override defaults with environment variables
INPUT_DIR="${CELLKEY_INPUT_DIR:-$DEFAULT_INPUT_DIR}"
OUTPUT_DIR="${CELLKEY_OUTPUT_DIR:-$DEFAULT_OUTPUT_DIR}"
MODE="${CELLKEY_MODE:-$DEFAULT_MODE}"
ENGINE="${CELLKEY_ENGINE:-$DEFAULT_ENGINE}"
MAX_PROJECTS="${CELLKEY_MAX_PROJECTS:-$DEFAULT_MAX_PROJECTS}"
WORKERS_PER_PROJECT="${CELLKEY_WORKERS_PER_PROJECT:-$DEFAULT_WORKERS_PER_PROJECT}"
MEMORY_PER_PROJECT="${CELLKEY_MEMORY_PER_PROJECT:-$DEFAULT_MEMORY_PER_PROJECT}"

RT_TOL="$DEFAULT_RT_TOL"
PPM_TOL="$DEFAULT_PPM_TOL"
MIN_FRAGS="$DEFAULT_MIN_FRAGS"
MIN_COVERAGE="$DEFAULT_MIN_COVERAGE"
TOP_N="$DEFAULT_TOP_N"

NO_MS1=""
BRUTE_FORCE=""
DRY_RUN=""

# Parse command line arguments
while [[ $# -gt 0 ]]; do
    case $1 in
        --input)
            INPUT_DIR="$2"
            shift 2
            ;;
        --output)
            OUTPUT_DIR="$2"
            shift 2
            ;;
        --mode)
            MODE="$2"
            shift 2
            ;;
        --engine)
            ENGINE="$2"
            shift 2
            ;;
        --max-projects)
            MAX_PROJECTS="$2"
            shift 2
            ;;
        --workers-per-project)
            WORKERS_PER_PROJECT="$2"
            shift 2
            ;;
        --memory-per-project)
            MEMORY_PER_PROJECT="$2"
            shift 2
            ;;
        --rt-tol)
            RT_TOL="$2"
            shift 2
            ;;
        --ppm-tol)
            PPM_TOL="$2"
            shift 2
            ;;
        --min-frags)
            MIN_FRAGS="$2"
            shift 2
            ;;
        --min-coverage)
            MIN_COVERAGE="$2"
            shift 2
            ;;
        --top-n)
            TOP_N="$2"
            shift 2
            ;;
        --no-ms1)
            NO_MS1="--no-ms1"
            shift
            ;;
        --brute-force)
            BRUTE_FORCE="--brute-force"
            shift
            ;;
        --dry-run)
            DRY_RUN="--dry-run"
            shift
            ;;
        --help|-h)
            show_help
            exit 0
            ;;
        *)
            log_error "Unknown option: $1"
            echo "Use --help for usage information"
            exit 1
            ;;
    esac
done

# =============================================================================
# VALIDATION
# =============================================================================

check_dependencies

if [[ ! -d "$INPUT_DIR" ]]; then
    log_error "Input directory does not exist: $INPUT_DIR"
    exit 1
fi

# Create output directory if it doesn't exist
mkdir -p "$OUTPUT_DIR"

# =============================================================================
# EXECUTION
# =============================================================================

log_info "Starting CellKey AI Fragment Prediction Preprocessing v2.0"
log_info "Input directory: $INPUT_DIR"
log_info "Output directory: $OUTPUT_DIR"
log_info "Mode: $MODE, Engine: $ENGINE"
log_info "Max projects: $MAX_PROJECTS, Workers per project: $WORKERS_PER_PROJECT"
log_info "Memory per project: ${MEMORY_PER_PROJECT}GB"

if [[ -n "$DRY_RUN" ]]; then
    log_info "DRY RUN MODE - No actual processing will be performed"
fi

# Build command
CMD="python -m src.preprocessing_new.bulk_run"
CMD="$CMD --input-dir '$INPUT_DIR'"
CMD="$CMD --output-dir '$OUTPUT_DIR'"
CMD="$CMD --mode $MODE"
CMD="$CMD --engine $ENGINE"
CMD="$CMD --max-projects $MAX_PROJECTS"
CMD="$CMD --workers-per-project $WORKERS_PER_PROJECT"
CMD="$CMD --memory-per-project $MEMORY_PER_PROJECT"
CMD="$CMD --rt-tol $RT_TOL"
CMD="$CMD --ppm-tol $PPM_TOL"
CMD="$CMD --min-frags $MIN_FRAGS"
CMD="$CMD --min-coverage $MIN_COVERAGE"
CMD="$CMD --top-n $TOP_N"

if [[ -n "$NO_MS1" ]]; then
    CMD="$CMD $NO_MS1"
fi

if [[ -n "$BRUTE_FORCE" ]]; then
    CMD="$CMD $BRUTE_FORCE"
fi

if [[ -n "$DRY_RUN" ]]; then
    CMD="$CMD $DRY_RUN"
fi

log_info "Executing command: $CMD"
echo ""

# Execute the command
eval $CMD

EXIT_CODE=$?

echo ""
if [[ $EXIT_CODE -eq 0 ]]; then
    log_info "Processing completed successfully!"
    log_info "Results are available in: $OUTPUT_DIR"
else
    log_error "Processing failed with exit code: $EXIT_CODE"
fi

exit $EXIT_CODE 