"""Take the photos that are due: timelapse, health, after-watering.

    python3 src/capture.py              # real run (needs the Pi camera)
    python3 src/capture.py --dry-run    # log what would be taken
    python3 src/capture.py --status     # last photos, pending, due now

The code lives in greenery/camera/run.py; this file is only the entry point.
"""

import sys

from greenery.camera.run import main

if __name__ == "__main__":
    sys.exit(main())
