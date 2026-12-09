"""Entry point for the EdgeShell app (esapp runs `python run.py` from the version folder)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from streambridge.main import main  # noqa: E402

if __name__ == '__main__':
    main()
