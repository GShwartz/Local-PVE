"""PyInstaller entry point for lpve-agent.exe (PyInstaller can't start a package with ``-m``)."""

import sys

from lpve_agent.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
