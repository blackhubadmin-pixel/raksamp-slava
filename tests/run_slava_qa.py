"""Compatibility entry point for the offline tutorial tests."""
from pathlib import Path
import sys


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from slava.tests.run_qa import main

    sys.exit(main())
