#!/usr/bin/env python3
"""
Wrapper script to run main.py with proper Python path setup
"""

import os
import sys
from pathlib import Path

# Add the preprocessing directory to Python path
preprocessing_dir = Path(__file__).parent
sys.path.insert(0, str(preprocessing_dir))

# Import and run main
from main import main

if __name__ == "__main__":
    main()
