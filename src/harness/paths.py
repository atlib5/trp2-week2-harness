"""Where runtime evidence is written (samples, archive, molds, world surface).

Defaults to ./data. Tests point HARNESS_DATA_DIR at a temp directory so they can never
write into the real evidence files.
"""
import os
from pathlib import Path


def data_dir() -> Path:
    return Path(os.environ.get("HARNESS_DATA_DIR") or "data")
