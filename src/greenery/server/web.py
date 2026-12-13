"""The website: latest photo, a day's timelapse, and how the server is doing.

    python3 src/web.py               # serve on the host/port from server.toml

Run all the time by deploy/server/greenery-web.service.
Routes:  /                        latest photo + date, last waterings, last pull
         /timelapse[?day=DATE]    play one day's timelapse photos (default: newest day)
         /server                  CPU, memory, temperatures, disk, uptime
         /latest.jpg              the newest photo
         /images/...              any photo in the archive
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import shutil
import sys
from datetime import date, datetime
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from greenery.common.config import ConfigError
from greenery.common.paths import DEFAULT_DATA, DEFAULT_SERVER_CONFIG
from greenery.common.state import read_json
from greenery.server import archive, system
from greenery.server.pull import STATUS_FILE
from greenery.server.settings import ServerSettings, load_server_settings

log = logging.getLogger("web")
e = html.escape

STYLE = """
  body { font-family: system-ui, sans-serif; margin: 0; background: #f4f6f1; color: #1f2a1c; }
  main { max-width: 960px; margin: 0 auto; padding: 1rem 1rem 3rem; }
  nav { display: flex; gap: 1.2rem; align-items: baseline; margin-bottom: 1rem; flex-wrap: wrap; }
  nav strong { font-size: 1.2rem; margin-right: .5rem; }
  nav a { color: #3d6b2f; text-decoration: none; }
  nav a.here { font-weight: 600; border-bottom: 2px solid #3d6b2f; }
  .card { background: #fff; border-radius: 10px; overflow: hidden;
          box-shadow: 0 1px 4px rgba(0,0,0,.12); }
  .card img { display: block; width: 100%; height: auto; }
  .caption { padding: .75rem 1rem; display: flex; justify-content: space-between;
             flex-wrap: wrap; gap: .5rem; align-items: center; }
  .big { font-size: 1.15rem; font-weight: 600; }
  .muted { color: #5d6b58; }
  .empty { padding: 3rem 1rem; text-align: center; }
  table { border-collapse: collapse; }
  td, th { text-align: left; padding: .3rem 1.2rem .3rem 0; }
  th { font-weight: 600; color: #5d6b58; }
  section { margin-top: 1.5rem; }
  h2 { font-size: 1rem; }
  .error { color: #a3261b; }
  .controls { display: flex; gap: .75rem; align-items: center; padding: .75rem 1rem; flex-wrap: wrap; }
  .controls input[type=range] { flex: 1; min-width: 150px; }
  button, select { font: inherit; padding: .3rem .7rem; }
  .days { display: flex; gap: .75rem; align-items: center; margin-bottom: .75rem; flex-wrap: wrap; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 1rem; }
  .stat { padding: 1rem; }
  .bar { height: 10px; background: #e3e8de; border-radius: 5px; overflow: hidden; margin: .5rem 0 .25rem; }
  .bar div { height: 100%; background: #5b9a45; }
  .bar div.warn { background: #d69a2d; } .bar div.hot { background: #c0432f; }
"""


def layout(title: str, here: str, body: str, refresh: int | None = None) -> str:
    links = "".join(
        f'<a href="{href}"{" class=here" if name == here else ""}>{name}</a>'
        for name, href in (("Latest", "/"), ("Timelapse", "/timelapse"), ("Server", "/server")))
    meta = f'<meta http-equiv="refresh" content="{refresh}">' if refresh else ""
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">{meta}'
            f'<title>{e(title)} · Chuck\'s Greenery</title><style>{STYLE}</style></head>'
            f'<body><main><nav><strong>Chuck\'s Greenery</strong>{links}</nav>{body}</main></body></html>')


def _ago(when: datetime, now: datetime) -> str:
    minutes = int((now - when).total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} h ago"
    return f"{hours // 24} days ago"


def _label(photo: archive.Photo) -> str:
    label = photo.kind.replace("-", " ")
    if photo.plant:
        label += f" ({photo.plant.replace('-', ' ')})"
    return label


# ---------------------------------------------------------------------------
# Latest
# ---------------------------------------------------------------------------
def render_page(settings: ServerSettings, data_dir: Path, now: datetime) -> str:
    photo = archive.latest_photo(settings.archive_dir)
    if photo:
        photo_html = (
            f'<div class="card"><a href="/{e(photo.relative_to(settings.archive_dir))}">'
            f'<img src="/latest.jpg?{photo.taken:%Y%m%d%H%M%S}" alt="Latest photo"></a>'
            f'<div class="caption"><span class="big">{photo.taken:%A %d %B %Y, %H:%M}</span>'
            f'<span class="muted">{e(_label(photo))} · {e(photo.camera)} · {_ago(photo.taken, now)}</span>'
            f'</div></div>')
    else:
        photo_html = '<div class="card empty muted">No photos pulled from the Pi yet.</div>'

    waterings = archive.last_waterings(settings.archive_dir)
    if waterings:
        rows = []
        for plant, row in sorted(waterings.items()):
            when = datetime.fromisoformat(row["timestamp"])
            rows.append(f"<tr><td>{e(plant)}</td><td>{when:%a %d %b %H:%M}</td>"
                        f"<td>{e(row['amount_ml'])} ml</td></tr>")
        waterings_html = ("<table><tr><th>Plant</th><th>When</th><th>Amount</th></tr>"
                          + "".join(rows) + "</table>")
    else:
        waterings_html = '<p class="muted">None pulled yet.</p>'

    status = read_json(data_dir / STATUS_FILE)
    if status.get("last_success"):
        last = datetime.fromisoformat(status["last_success"])
        pull_html = f"Last pull from the Pi: {last:%d %b %H:%M} ({_ago(last, now)})."
    else:
        pull_html = "No successful pull from the Pi yet."
    if status.get("error"):
        pull_html += f' <span class="error">Last attempt failed: {e(status["error"])}</span>'

    body = (f'{photo_html}<section><h2>Last waterings</h2>{waterings_html}</section>'
            f'<section class="muted">{pull_html}</section>')
    return layout("Latest", "Latest", body, refresh=300)


# ---------------------------------------------------------------------------
# Timelapse of one day
# ---------------------------------------------------------------------------
PLAYER_JS = """
const frames = FRAMES;
const img = document.getElementById('frame'), pos = document.getElementById('pos'),
      when = document.getElementById('when'), play = document.getElementById('play'),
      speed = document.getElementById('speed');
let i = 0, timer = null;
frames.forEach(f => { const p = new Image(); p.src = f.src; });   // preload
function show(n) {
  i = (n + frames.length) % frames.length;
  img.src = frames[i].src; pos.value = i;
  when.textContent = frames[i].time + '  (' + (i + 1) + '/' + frames.length + ')';
}
function stop() { clearInterval(timer); timer = null; play.textContent = '▶ Play'; }
function start() {
  stop(); play.textContent = '❚❚ Pause';
  timer = setInterval(() => show(i + 1), 1000 / speed.value);
}
play.onclick = () => timer ? stop() : start();
speed.onchange = () => { if (timer) start(); };
pos.oninput = () => { stop(); show(+pos.value); };
document.addEventListener('keydown', ev => {
  if (ev.key === 'ArrowRight') { stop(); show(i + 1); }
  if (ev.key === 'ArrowLeft') { stop(); show(i - 1); }
  if (ev.key === ' ') { ev.preventDefault(); timer ? stop() : start(); }
});
show(0);
"""


def render_timelapse(settings: ServerSettings, day: str | None) -> str | None:
    """None if the requested day isn't a valid date."""
    days = archive.days_with_photos(settings.archive_dir, kind="timelapse")
    if day is None:
        day = days[-1] if days else None
    elif not archive.is_day(day):
        return None
    if day is None:
        return layout("Timelapse", "Timelapse",
                      '<div class="card empty muted">No timelapse photos pulled yet.</div>')

    try:
        nice_day = date.fromisoformat(day).strftime("%A %d %B %Y")
    except ValueError:
        return None
    frames = archive.photos_on(settings.archive_dir, day, kind="timelapse")

    # day navigation: previous/next day that has frames, plus a picker
    earlier = [d for d in days if d < day]
    later = [d for d in days if d > day]
    prev_link = (f'<a href="/timelapse?day={earlier[-1]}">‹ {earlier[-1]}</a>'
                 if earlier else '<span class="muted">‹</span>')
    next_link = (f'<a href="/timelapse?day={later[0]}">{later[0]} ›</a>'
                 if later else '<span class="muted">›</span>')
    options = "".join(f'<option value="{d}"{" selected" if d == day else ""}>{d}</option>'
                      for d in reversed(days))
    picker = (f'<form method="get" action="/timelapse" style="margin:0">'
              f'<select name="day" onchange="this.form.submit()">{options}</select></form>')
    nav = f'<div class="days">{prev_link}{picker}{next_link}<span class="big">{nice_day}</span></div>'

    if not frames:
        return layout("Timelapse", "Timelapse",
                      nav + '<div class="card empty muted">No timelapse photos on this day.</div>')

    data = [{"src": "/" + p.relative_to(settings.archive_dir), "time": f"{p.taken:%H:%M}"}
            for p in frames]
    script = PLAYER_JS.replace("FRAMES", json.dumps(data).replace("</", "<\\/"))
    body = (f'{nav}<div class="card"><img id="frame" alt="Timelapse frame">'
            f'<div class="controls"><button id="play">▶ Play</button>'
            f'<input id="pos" type="range" min="0" max="{len(frames) - 1}" value="0">'
            f'<span id="when" class="muted"></span>'
            f'<select id="speed" title="frames per second">'
            f'<option value="1">1 / s</option><option value="2" selected>2 / s</option>'
            f'<option value="5">5 / s</option><option value="10">10 / s</option></select>'
            f'</div></div><p class="muted">← → step through, space plays/pauses.</p>'
            f'<script>{script}</script>')
    return layout(f"Timelapse {day}", "Timelapse", body)


# ---------------------------------------------------------------------------
# Server status
# ---------------------------------------------------------------------------
def _size(n: int | None) -> str:
    if n is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def _bar(percent: float | None, warn: float = 75, hot: float = 90) -> str:
    if percent is None:
        return ""
    cls = "hot" if percent >= hot else "warn" if percent >= warn else ""
    return f'<div class="bar"><div class="{cls}" style="width:{min(percent, 100):.0f}%"></div></div>'


def _pct(used, total) -> float | None:
    return 100.0 * used / total if used is not None and total else None


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    minutes = int(seconds // 60)
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{days} d " if days else "") + f"{hours} h {minutes} min"


def render_server(settings: ServerSettings, info: system.SystemInfo) -> str:
    cards = []
    load = " / ".join(f"{v:.2f}" for v in info.load) if info.load else "?"
    cards.append(
        f'<div class="card stat"><div class="muted">CPU</div>'
        f'<div class="big">{info.cpu_percent if info.cpu_percent is not None else "?"} %</div>'
        f'{_bar(info.cpu_percent)}<div class="muted">{info.cores or "?"} cores · '
        f'load {load} (1/5/15 min)</div></div>')
    mem_pct = _pct(info.mem_used, info.mem_total)
    swap = (f" · swap {_size(info.swap_used)} of {_size(info.swap_total)}"
            if info.swap_total else "")
    cards.append(
        f'<div class="card stat"><div class="muted">Memory</div>'
        f'<div class="big">{_size(info.mem_used)} of {_size(info.mem_total)}</div>'
        f'{_bar(mem_pct)}<div class="muted">{mem_pct or 0:.0f} % used{swap}</div></div>')
    disk_pct = _pct(info.disk_used, info.disk_total)
    cards.append(
        f'<div class="card stat"><div class="muted">Disk (photo archive)</div>'
        f'<div class="big">{_size(info.disk_total - info.disk_used if info.disk_total else None)} free</div>'
        f'{_bar(disk_pct, 80, 95)}<div class="muted">{_size(info.disk_used)} of '
        f'{_size(info.disk_total)} used · {e(info.disk_path or "?")}</div></div>')
    cards.append(
        f'<div class="card stat"><div class="muted">Up for</div>'
        f'<div class="big">{_duration(info.uptime_s)}</div>'
        f'<div class="muted">{e(info.hostname)}</div></div>')

    if info.temperatures:
        hottest = max(t.celsius for t in info.temperatures)
        rows = "".join(
            f'<tr><td>{e(t.chip)}</td><td>{e(t.label)}</td><td>{t.celsius:.0f} °C</td>'
            f'<td style="width:40%">{_bar(t.celsius, 70, 85)}</td></tr>'
            for t in info.temperatures)
        temps = (f'<section><h2>Temperatures <span class="muted">(hottest {hottest:.0f} °C)</span>'
                 f'</h2><div class="card stat"><table style="width:100%">'
                 f'<tr><th>Sensor</th><th></th><th>Temp</th><th></th></tr>{rows}</table></div></section>')
    else:
        temps = '<section class="muted">No temperature sensors found.</section>'

    body = (f'<div class="grid">{"".join(cards)}</div>{temps}'
            f'<p class="muted">Refreshes every 30 s.</p>')
    return layout("Server", "Server", body, refresh=30)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "greenery"

    def __init__(self, *args, settings: ServerSettings, data_dir: Path, **kwargs):
        self.settings = settings
        self.data_dir = data_dir
        super().__init__(*args, **kwargs)

    def log_message(self, fmt, *args):     # route request logs through logging
        log.debug("%s %s", self.address_string(), fmt % args)

    def do_GET(self):
        url = urlsplit(self.path)
        path = unquote(url.path)
        if path == "/":
            self._html(render_page(self.settings, self.data_dir, datetime.now()))
        elif path == "/timelapse":
            day = parse_qs(url.query).get("day", [None])[0]
            page = render_timelapse(self.settings, day)
            if page is None:
                self._send(HTTPStatus.NOT_FOUND, "text/plain", b"no such day")
            else:
                self._html(page)
        elif path == "/server":
            self._html(render_server(self.settings, system.gather(self.settings.archive_dir)))
        elif path == "/latest.jpg":
            photo = archive.latest_photo(self.settings.archive_dir)
            self._send_file(photo.path if photo else None, cache=False)
        elif path.startswith("/images/") and path.endswith(".jpg"):
            root = self.settings.archive_dir.resolve()
            target = (root / path.lstrip("/")).resolve()
            self._send_file(target if target.is_relative_to(root / "images") else None, cache=True)
        else:
            self._send(HTTPStatus.NOT_FOUND, "text/plain", b"not found")

    def _html(self, page: str):
        self._send(HTTPStatus.OK, "text/html; charset=utf-8", page.encode(), cache=False)

    def _send(self, status, ctype, body: bytes, cache=False):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path | None, cache: bool):
        if path is None or not path.is_file():
            self._send(HTTPStatus.NOT_FOUND, "text/plain", b"no such photo")
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(path.stat().st_size))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.end_headers()
        with path.open("rb") as f:
            shutil.copyfileobj(f, self.wfile)


def make_server(settings: ServerSettings, data_dir: Path,
                host: str | None = None, port: int | None = None) -> ThreadingHTTPServer:
    handler = partial(Handler, settings=settings, data_dir=data_dir)
    return ThreadingHTTPServer((host or settings.web_host,
                                settings.web_port if port is None else port), handler)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Serve the Chuck's Greenery website.")
    p.add_argument("--server-config", type=Path, default=DEFAULT_SERVER_CONFIG)
    p.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    p.add_argument("--port", type=int, help="override the port from server.toml")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        settings = load_server_settings(args.server_config, args.data_dir)
    except ConfigError as e:
        log.error("%s", e)
        return 2

    server = make_server(settings, args.data_dir, port=args.port)
    host, port = server.server_address[:2]
    log.info("serving on http://%s:%d (archive %s)", host, port, settings.archive_dir)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
