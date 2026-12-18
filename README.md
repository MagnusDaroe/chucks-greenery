# chucks-greenery

Automatic watering and plant photos on a Raspberry Pi, plus a server that pulls
the photos over Tailscale, keeps the archive and shows the latest photo on a website.

## Layout

```
config/config.toml        everything you set: pumps, plants, lamp, camera, photo schedule
config/server.toml        server only: where the Pi is, archive folder, website port
src/
├── main.py               watering check            (entry points: thin wrappers
├── capture.py            photo check                around the code in greenery/)
├── dispense.py           run a pump by hand
├── pull.py               server: pull the Pi's outbox into the archive
├── web.py                server: the website
└── greenery/
    ├── common/           config, state files + locks, outbox paths, CSV logs, system stats
    ├── pi_status.py      the Pi's status snapshot for the website (outbox/status/pi.json)
    ├── watering/         pumps, watering schedule, the check, --status, dispense
    ├── camera/           Pi camera, photo schedule, timelapse/health/watering photos
    └── server/           pull from the Pi, read the archive, website
tests/                    python3 -m unittest discover tests   (no hardware needed)
deploy/
├── setup.sh              sudo bash deploy/setup.sh pi|server   (once per machine)
├── update.sh             hourly: git pull, check, roll back if broken
├── pi/                   systemd units for the Pi
└── server/               systemd units for the server
data/                     per machine, not in git. Pi: state, locks, outbox/.
                          Server: archive/ (photos + CSVs), pull status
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

## On the server

```bash
python3 src/pull.py --status          # last pull from the Pi
sudo systemctl start greenery-pull.service   # pull right now
journalctl -u greenery-pull.service   # pull log (also greenery-web)
```

The website is at `http://<server>:8080` (port in `config/server.toml`), reachable from
any device in the same Tailscale network:

- `/` latest photo with its date; plant health (leaves counted and estimated per day, fruit,
  leaf cover); per plant the last and next watering; last pull. The Chuck-vision switch draws
  the model's leaf and fruit outlines over the photo (off by default)
- `/growth` where the plant grows (leaf cover map: newest day against an earlier one) and the
  leaf size distribution
- `/timelapse` play a day's timelapse photos (pick the day; arrow keys step, space plays)
- `/waterings` per-plant totals, ml per week, and each watering's before/after photos
- `/system` the Pi (from the status it sends every 15 min: next photos, photos waiting,
  SD card, temps, code version) and the server (CPU, memory, temps, archive disk, uptime)

The leaf numbers, outlines and the test-set calibration come from the companion repo
`chucks-greenery-vision` (its `results/` folder, set in `[vision]` of `config/server.toml`).
