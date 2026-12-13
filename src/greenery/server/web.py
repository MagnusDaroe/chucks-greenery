"""The website: latest photo + when it was taken, last pull, last waterings.

    python3 src/web.py               # serve on the host/port from server.toml

Run all the time by deploy/server/greenery-web.service.
Routes:  /             the page (refreshes itself every 5 min)
         /latest.jpg   the newest photo
         /images/...   any photo in the archive
"""

from __future__ import annotations

import argparse
import html
import logging
import shutil
import sys
from datetime import datetime
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from greenery.common.config import ConfigError
from greenery.common.paths import DEFAULT_DATA, DEFAULT_SERVER_CONFIG
from greenery.common.state import read_json
from greenery.server import archive
from greenery.server.pull import STATUS_FILE
from greenery.server.settings import ServerSettings, load_server_settings

log = logging.getLogger("web")
REFRESH_S = 300

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="{refresh}">
<title>Chuck's Greenery</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 0; background: #f4f6f1; color: #1f2a1c; }}
  main {{ max-width: 960px; margin: 0 auto; padding: 1.5rem 1rem 3rem; }}
  h1 {{ font-size: 1.4rem; margin: 0 0 1rem; }}
  .photo {{ background: #fff; border-radius: 10px; overflow: hidden;
            box-shadow: 0 1px 4px rgba(0,0,0,.12); }}
  .photo img {{ display: block; width: 100%; height: auto; }}
  .caption {{ padding: .75rem 1rem; display: flex; justify-content: space-between;
              flex-wrap: wrap; gap: .5rem; }}
  .when {{ font-size: 1.15rem; font-weight: 600; }}
  .muted {{ color: #5d6b58; }}
  .empty {{ padding: 3rem 1rem; text-align: center; }}
  table {{ border-collapse: collapse; margin-top: .5rem; }}
  td, th {{ text-align: left; padding: .3rem 1.2rem .3rem 0; }}
  th {{ font-weight: 600; color: #5d6b58; }}
  section {{ margin-top: 1.5rem; }}
  .error {{ color: #a3261b; }}
</style>
</head>
<body><main>
<h1>Chuck's Greenery</h1>
{photo}
<section>
<h2 style="font-size:1rem">Last waterings</h2>
{waterings}
</section>
<section class="muted">{pull}</section>
</main></body>
</html>
"""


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


def render_page(settings: ServerSettings, data_dir: Path, now: datetime) -> str:
    e = html.escape
    photo = archive.latest_photo(settings.archive_dir)
    if photo:
        label = photo.kind.replace("-", " ")
        if photo.plant:
            label += f" ({photo.plant.replace('-', ' ')})"
        photo_html = (
            f'<div class="photo"><a href="/{e(photo.relative_to(settings.archive_dir))}">'
            f'<img src="/latest.jpg?{photo.taken:%Y%m%d%H%M%S}" alt="Latest photo"></a>'
            f'<div class="caption"><span class="when">{photo.taken:%A %d %B %Y, %H:%M}</span>'
            f'<span class="muted">{e(label)} · {e(photo.camera)} · {_ago(photo.taken, now)}</span>'
            f'</div></div>')
    else:
        photo_html = '<div class="photo empty muted">No photos pulled from the Pi yet.</div>'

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

    return PAGE.format(refresh=REFRESH_S, photo=photo_html,
                       waterings=waterings_html, pull=pull_html)


class Handler(BaseHTTPRequestHandler):
    server_version = "greenery"

    def __init__(self, *args, settings: ServerSettings, data_dir: Path, **kwargs):
        self.settings = settings
        self.data_dir = data_dir
        super().__init__(*args, **kwargs)

    def log_message(self, fmt, *args):     # route request logs through logging
        log.debug("%s %s", self.address_string(), fmt % args)

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        if path == "/":
            body = render_page(self.settings, self.data_dir, datetime.now()).encode()
            self._send(HTTPStatus.OK, "text/html; charset=utf-8", body, cache=False)
        elif path == "/latest.jpg":
            photo = archive.latest_photo(self.settings.archive_dir)
            self._send_file(photo.path if photo else None, cache=False)
        elif path.startswith("/images/") and path.endswith(".jpg"):
            root = self.settings.archive_dir.resolve()
            target = (root / path.lstrip("/")).resolve()
            self._send_file(target if target.is_relative_to(root / "images") else None, cache=True)
        else:
            self._send(HTTPStatus.NOT_FOUND, "text/plain", b"not found")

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
