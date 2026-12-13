"""Server: the website with the latest photo and date, and the last waterings.

    python3 src/web.py               # serve (host/port from config/server.toml)

The code lives in greenery/server/web.py; this file is only the entry point.
"""

import sys

from greenery.server.web import main

if __name__ == "__main__":
    sys.exit(main())
