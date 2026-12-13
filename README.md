# chucks-greenery

Automatic watering and plant photos on a Raspberry Pi, with a server (later) that
collects the photos, shows the latest one and makes timelapses.

## Layout

```
config/config.toml        everything you set: pumps, plants, lamp, camera, photo schedule
src/
├── main.py               watering check            (entry points: thin wrappers
├── capture.py            photo check                around the code in greenery/)
├── dispense.py           run a pump by hand
└── greenery/
    ├── common/           config, state files + locks, outbox paths, CSV logs
    ├── watering/         pumps, watering schedule, the check, --status, dispense
    └── camera/           Pi camera, photo schedule, timelapse/health/watering photos
tests/                    python3 -m unittest discover tests   (no hardware needed)
deploy/
├── setup.sh              sudo bash deploy/setup.sh pi   (run once per machine)
├── update.sh             hourly: pull, check, roll back if broken
└── pi/                   systemd units for the Pi
data/                     per machine, not in git: state, locks, outbox/ (for the server)
```

## Everyday commands (on the Pi, from the repo folder)

```bash
python3 src/main.py --status          # last watered / next due per plant
python3 src/capture.py --status       # last photos, pending, due now
python3 src/main.py --dry-run         # what a watering check would do
python3 src/dispense.py pump2 --seconds 2

systemctl list-timers 'greenery*'     # when things run next
journalctl -u greenery.service -f     # watering log (also greenery-capture, greenery-update)
```

Change things by editing `config/config.toml` on your laptop and pushing; the Pi
pulls within the hour. Don't edit or commit on the Pi: local changes block updates.
