"""Watering check: water the plants that are due.

    python3 src/main.py              # real run (needs the Pi + gpiozero)
    python3 src/main.py --dry-run    # just log what would happen
    python3 src/main.py --status     # last watered / next due per plant

The code lives in greenery/watering/run.py; this file is only the entry point.
"""

import sys

from greenery.watering.run import main

if __name__ == "__main__":
    sys.exit(main())
