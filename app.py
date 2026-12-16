"""Media Downloader launcher.

Run this file to start the desktop app:

    python app.py

The implementation lives in the ``cadence`` package. See README.md for
requirements and troubleshooting.
"""

from cadence.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
