"""Run a pump by hand, by volume or by time.

    python3 src/dispense.py pump1 100            # dispense 100 ml
    python3 src/dispense.py pump1 --seconds 1    # run for exactly 1 s

The code lives in greenery/watering/dispense.py; this file is only the entry point.
"""

import sys

from greenery.watering.dispense import main

if __name__ == "__main__":
    sys.exit(main())
