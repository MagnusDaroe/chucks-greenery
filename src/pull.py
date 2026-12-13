"""Pull photos and CSVs from the Pi into the archive.

    python3 src/pull.py              # pull now
    python3 src/pull.py --status     # last pull

The code lives in greenery/server/pull.py; this file is only the entry point.
"""

import sys

from greenery.server.pull import main

if __name__ == "__main__":
    sys.exit(main())
