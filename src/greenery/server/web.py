"""The website: latest photo, timelapse, waterings, and how the Pi and server are doing.

    python3 src/web.py               # serve on the host/port from server.toml

Run all the time by deploy/server/greenery-web.service.
Routes:  /                        latest photo + date, per plant last/next watering
         /timelapse[?day=DATE]    play one day's timelapse photos (default: newest day)
         /waterings               history per plant, ml per week, before/after photos
         /system                  Pi and server: CPU, memory, temperatures, disk, ...
         /server                  same as /system (old link)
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
from datetime import date, datetime, timedelta
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from greenery.common.config import ConfigError, load_config
from greenery.common.paths import DEFAULT_CONFIG, DEFAULT_DATA, DEFAULT_SERVER_CONFIG
from greenery.common.state import read_json
from greenery.common import system
from greenery.server import archive, health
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
  .stat { padding: 1rem; overflow-wrap: anywhere; }
  .bar { height: 10px; background: #e3e8de; border-radius: 5px; overflow: hidden; margin: .5rem 0 .25rem; }
  .bar div { height: 100%; background: #5b9a45; }
  .bar div.warn { background: #d69a2d; } .bar div.hot { background: #c0432f; }
  h2 .muted, h3 .muted { font-weight: normal; }
  h3 { font-size: .95rem; margin: 0 0 .5rem; }
  .warnbox { background: #fdf3df; border-left: 4px solid #d69a2d; padding: .6rem 1rem; margin: .5rem 0; }
  ul.plain { margin: .25rem 0; padding-left: 1.2rem; }
  /* weekly ml chart: one small chart per plant, shared scale */
  .weeks { display: flex; align-items: flex-end; gap: 2px; height: 110px;
           border-bottom: 1px solid #c9d1c3; margin-top: 1.2rem; }
  .weeks .col { flex: 1; height: 100%; display: flex; flex-direction: column;
                justify-content: flex-end; align-items: center; position: relative; }
  .weeks .col:hover { background: #eef2ea; }
  .weeks .b { width: 70%; background: #5b9a45; border-radius: 4px 4px 0 0; min-height: 0; }
  .weeks .v { position: absolute; font-size: .75rem; color: #1f2a1c; white-space: nowrap; }
  .axis { display: flex; justify-content: space-between; font-size: .75rem; color: #5d6b58;
          margin-top: .25rem; }
  .pair { display: grid; grid-template-columns: 1fr 1fr; gap: 2px; background: #fff; }
  .pair figure { margin: 0; }
  .pair figcaption { font-size: .8rem; color: #5d6b58; padding: .3rem .5rem; }
  .pair .none { aspect-ratio: 2166 / 2592; display: flex; align-items: center;
                justify-content: center; background: #eef2ea; color: #5d6b58; font-size: .85rem; }
  .pair.open { cursor: zoom-in; }
  .pair.open:hover { outline: 3px solid #5b9a45; }
  /* before/after viewer: both photos full screen, zoom + pan move both together */
  #cmp { position: fixed; inset: 0; background: #111; color: #eee; z-index: 10;
         display: grid; grid-template-rows: auto minmax(0, 1fr); }
  #cmp[hidden] { display: none; }
  #cmp .bar { display: flex; gap: .5rem; align-items: center; padding: .45rem .7rem;
              background: #1d1d1d; white-space: nowrap; min-width: 0; }
  #cmp .bar .t { font-weight: 600; margin-right: auto; overflow: hidden; text-overflow: ellipsis; }
  #cmp .bar button { background: #333; color: #eee; border: 1px solid #555; border-radius: 5px; }
  #cmp .bar button.on { background: #5b9a45; border-color: #5b9a45; }
  #cmp .view { display: flex; gap: 4px; min-height: 0; }
  #cmp .view.stack { flex-direction: column; }      /* portrait phone: before above after */
  #cmp .pane { min-width: 0; min-height: 0; }
  #cmp .pane { flex: 1; position: relative; overflow: hidden; touch-action: none; cursor: grab; }
  #cmp .pane.drag { cursor: grabbing; }
  #cmp .pane img { position: absolute; left: 0; top: 0; transform-origin: 0 0;
                   max-width: none; user-select: none; -webkit-user-drag: none; }
  #cmp .pane .lbl { position: absolute; left: .5rem; top: .5rem; background: rgba(0,0,0,.65);
                    padding: .2rem .5rem; border-radius: 4px; font-size: .9rem; z-index: 1; }
  #cmp .pane .missing { position: absolute; inset: 0; display: flex; align-items: center;
                        justify-content: center; color: #888; }
  /* leaf counts from chucks-greenery-vision (main page) */
  .tiles { display: flex; flex-wrap: wrap; gap: .5rem 2rem; margin: .25rem 0 1rem; }
  .tile .n { font-size: 1.5rem; font-weight: 600; line-height: 1.2; }
  .tile .l { font-size: .8rem; color: #5d6b58; }
  .tile[title] { cursor: help; }
  .charthead { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem;
               flex-wrap: wrap; font-size: .85rem; color: #5d6b58; }
  .legend { display: flex; gap: 1rem; font-size: .8rem; color: #5d6b58; }
  .legend i { display: inline-block; width: 16px; border-top: 2px solid #3d6b2f; vertical-align: middle; margin-right: .3rem; }
  .legend i.est { border-top: 2px dashed #a8641c; }
  .trendbox { position: relative; margin-top: 1rem; touch-action: pan-y; cursor: crosshair; }
  .trendbox .yl { position: absolute; left: 0; transform: translateY(-115%); font-size: .7rem; color: #8a9585; }
  .trend { width: 100%; height: 160px; display: block; overflow: visible; }
  .trend * { vector-effect: non-scaling-stroke; }
  .trend .grid { stroke: #eef1ea; stroke-width: 1; }
  .trend .range { fill: #5b9a45; opacity: .16; }
  .trend .line { fill: none; stroke: #3d6b2f; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
  .trend .estrange { fill: #a8641c; opacity: .10; }
  .trend .estline { fill: none; stroke: #a8641c; stroke-width: 2; stroke-dasharray: 6 4; }
  .trendbox .mk { position: absolute; width: 8px; height: 8px; margin: -4px 0 0 -4px; border-radius: 50%;
                  background: #3d6b2f; box-shadow: 0 0 0 2px #fff; pointer-events: none; }
  .trendbox .mk.hc { width: 12px; height: 12px; margin: -6px 0 0 -6px; }
  .trendbox .mk.he { width: 12px; height: 12px; margin: -6px 0 0 -6px; background: #a8641c; }
  .trendbox .cross { position: absolute; top: 0; bottom: 0; border-left: 1px solid #c9d1c3; pointer-events: none; }
  .trendbox .tip { position: absolute; top: 0; background: #fff; border: 1px solid #dfe5da; border-radius: 8px;
                   box-shadow: 0 2px 8px rgba(0,0,0,.12); padding: .45rem .65rem; font-size: .8rem;
                   white-space: nowrap; pointer-events: none; z-index: 2; }
  .trendbox .tip b { display: block; margin-bottom: .2rem; }
  .trendbox .tip i { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #3d6b2f; margin-right: .4rem; }
  .trendbox .tip i.e { background: #a8641c; }
  .trendbox .tip span { color: #8a9585; margin-left: .3rem; }
  .trendbox .tip .sub { color: #5d6b58; margin-top: .2rem; }
  .foot { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; flex-wrap: wrap;
          font-size: .78rem; margin-top: .6rem; }
  .foot details { font-size: .85rem; }
  details summary { cursor: pointer; color: #3d6b2f; }
  /* growth page */
  .growmap { aspect-ratio: 2166 / 2592; background: #e9ede5; }      /* keeps its shape before the photo loads */
  .growmap img { width: 100%; height: 100%; object-fit: cover; filter: saturate(.35) brightness(1.08); }
  .growmap svg { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
  .growmap .new { fill: #22b14c; opacity: .62; }
  .growmap .gone { fill: #f07a2a; opacity: .62; }
  .growmap .shift { stroke: #1f2a1c; stroke-width: 2; vector-effect: non-scaling-stroke; }
  .growmap .cdot { position: absolute; width: 14px; height: 14px; margin: -7px 0 0 -7px; border-radius: 50%;
                   box-shadow: 0 0 0 2px #fff; }
  .growmap .cdot.then { background: #fff; border: 3px solid #1f2a1c; box-sizing: border-box; }
  .growmap .cdot.now { background: #1f2a1c; }
  .key { display: inline-flex; align-items: center; gap: .35rem; margin-right: 1rem; font-size: .85rem; }
  .key i { width: .8rem; height: .8rem; border-radius: 2px; display: inline-block; }
  .key i.new { background: #22b14c; } .key i.gone { background: #f07a2a; }
  .key i.then { border-radius: 50%; border: 2px solid #1f2a1c; background: #fff; }
  .key i.now { border-radius: 50%; background: #1f2a1c; }
  .hist { display: flex; align-items: flex-end; gap: 3px; height: 150px; border-bottom: 1px solid #c9d1c3;
          margin-top: 1rem; }
  .hist .col { flex: 1; height: 100%; position: relative; display: flex; align-items: flex-end; }
  .hist .col:hover { background: #eef2ea; }
  .hist .b { width: 100%; background: #5b9a45; border-radius: 4px 4px 0 0; }
  .hist .then { position: absolute; left: -1px; right: -1px; border-top: 2px solid #1f2a1c; }
  .hist .tipc { display: none; position: absolute; bottom: calc(100% + 6px); left: 50%; transform: translateX(-50%);
                background: #fff; border: 1px solid #dfe5da; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,.12);
                padding: .4rem .6rem; font-size: .8rem; white-space: nowrap; z-index: 2; }
  .hist .col:first-child .tipc { left: 0; transform: none; } .hist .col:last-child .tipc { left: auto; right: 0; transform: none; }
  .hist .col:hover .tipc { display: block; }
  .histaxis { position: relative; height: 1.2rem; font-size: .72rem; color: #8a9585; }
  .histaxis span { position: absolute; transform: translateX(-50%); top: .2rem; }
  .key i.bar { background: #5b9a45; } .key i.tick { height: 0; border-top: 2px solid #1f2a1c; border-radius: 0; }
  /* Chuck-vision: the model's leaf/fruit outlines over a photo (off by default) */
  .cv { position: relative; }
  .cv svg.cvo { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
  .cv svg.cvo polygon { vector-effect: non-scaling-stroke; stroke-linejoin: round; }
  .cv svg.cvo .leaf { fill: rgba(255, 225, 77, .16); stroke: #ffe14d; stroke-width: 1.5; }
  .cv svg.cvo .fruit { fill: rgba(255, 63, 164, .28); stroke: #ff3fa4; stroke-width: 2.5; }
  .cvsw { display: inline-flex; gap: .4rem; align-items: center; cursor: pointer; font-weight: 600; color: #3d6b2f; }
  .cvsw input { accent-color: #3d6b2f; width: 1.1rem; height: 1.1rem; }
  .cv-info { font-size: .85rem; }
  .cv-info .sw { display: inline-block; width: .8rem; height: .8rem; border-radius: 2px; vertical-align: -1px; margin: 0 .25rem 0 .5rem; }
  .cv-info .sw.leaf { background: #ffe14d; } .cv-info .sw.fruit { background: #ff3fa4; }
  .list { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 1rem; }
"""


def layout(title: str, here: str, body: str, refresh: int | None = None) -> str:
    links = "".join(
        f'<a href="{href}"{" class=here" if name == here else ""}>{name}</a>'
        for name, href in (("Latest", "/"), ("Growth", "/growth"), ("Timelapse", "/timelapse"),
                           ("Waterings", "/waterings"), ("System", "/system")))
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


def _until(when: datetime, now: datetime) -> str:
    minutes = int((when - now).total_seconds() // 60)
    if minutes < 1:
        return "now"
    if minutes < 60:
        return f"in {minutes} min"
    hours = minutes // 60
    if hours < 48:
        return f"in {hours} h"
    return f"in {hours // 24} days"


def _local(text: str | None) -> datetime | None:
    """An ISO timestamp (with or without offset) as naive local time, or None."""
    if not text:
        return None
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    return when.astimezone().replace(tzinfo=None) if when.tzinfo else when


PI_STALE = timedelta(minutes=45)     # the Pi reports every 15 min, the server pulls every 15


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
        vision = settings.vision_counts is not None
        photo_html = (
            f'<div class="card"><div class="cv" data-photo="{e(_photo_key(photo, settings.archive_dir))}">'
            f'<a href="/{e(photo.relative_to(settings.archive_dir))}">'
            f'<img src="/latest.jpg?{photo.taken:%Y%m%d%H%M%S}" alt="Latest photo"></a></div>'
            f'<div class="caption"><span class="big">{photo.taken:%A %d %B %Y, %H:%M}</span>'
            f'<span class="muted">{e(_label(photo))} · {e(photo.camera)} · {_ago(photo.taken, now)}</span>'
            f'</div>{f"<div class=caption>{CV_SWITCH}</div><script>{CV_JS}</script>" if vision else ""}</div>')
    else:
        photo_html = '<div class="card empty muted">No photos pulled from the Pi yet.</div>'

    waterings_html = _plants_table(settings.archive_dir, archive.pi_status(settings.archive_dir), now)

    status = read_json(data_dir / STATUS_FILE)
    if status.get("last_success"):
        last = datetime.fromisoformat(status["last_success"])
        pull_html = f"Last pull from the Pi: {last:%d %b %H:%M} ({_ago(last, now)})."
    else:
        pull_html = "No successful pull from the Pi yet."
    if status.get("error"):
        pull_html += f' <span class="error">Last attempt failed: {e(status["error"])}</span>'

    pi = archive.pi_status(settings.archive_dir)
    reported = _local(pi.get("generated"))
    if reported:
        pull_html += f" The Pi last reported {reported:%d %b %H:%M} ({_ago(reported, now)})."
        if now - reported > PI_STALE:
            pull_html += ' <span class="error">That is longer ago than expected.</span>'

    body = (f'{photo_html}{_health_section(settings, now)}<section><h2>Watering</h2>{waterings_html}</section>'
            f'<section class="muted">{pull_html}</section>')
    return layout("Latest", "Latest", body, refresh=300)


def _camera_plants() -> dict[str, tuple[str, ...]]:
    try:
        return {name: cam.plants for name, cam in load_config(DEFAULT_CONFIG).cameras.items()}
    except (ConfigError, OSError):
        return {}


def _nice_top(value: float) -> int:
    for step in (10, 20, 25, 50, 100, 200, 250, 500, 1000):
        if value <= step * 5:
            return max(step, int(-(-value // step) * step))
    return int(value) + 1


def _nice_floor(value: float, top: int) -> int:
    step = max(top // 4, 1)
    low = int(value // step * step)
    return 0 if low < step else low


def _trend_svg(days: list[health.Day], camera: str, est: dict | None = None) -> str:
    """Leaves per day: counted (solid, band = the day's lowest-highest) and, with a test-set
    calibration, estimated real (dashed, band = its uncertainty). Hovering anywhere snaps to a day."""
    w, h, top, bottom = 640, 160, 8, 8                 # axis text and the hover box are HTML
    lows = [d.low for d in days] + ([d.leaves * est["low"] for d in days] if est else [])
    highs = [d.high for d in days] + ([d.leaves * est["high"] for d in days] if est else [])
    ymax = _nice_top(max(highs) * 1.08)
    ymin = _nice_floor(min(lows) * 0.9, ymax)
    first, last = days[0].day.toordinal(), days[-1].day.toordinal()
    span = max(last - first, 1)
    pad = 12
    def X(d: health.Day) -> float:
        return pad + (w - 2 * pad) * ((d.day.toordinal() - first) / span if last > first else .5)
    def Y(v: float) -> float:
        return top + (h - top - bottom) * (1 - (v - ymin) / (ymax - ymin))
    ticks = (ymin, (ymin + ymax) // 2, ymax)
    grid = "".join(f'<line class="grid" x1="0" x2="{w}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>' for v in ticks)
    ylabels = "".join(f'<span class="yl" style="top:{100 * Y(v) / h:.1f}%">{v}</span>' for v in ticks)

    def series(cls_band: str, cls_line: str, mid, lo, hi) -> str:
        if len(days) < 2:
            return ""
        band = [f"{X(d):.1f},{Y(hi(d)):.1f}" for d in days] + [f"{X(d):.1f},{Y(lo(d)):.1f}" for d in reversed(days)]
        line = " ".join(f"{X(d):.1f},{Y(mid(d)):.1f}" for d in days)
        return f'<polygon class="{cls_band}" points="{" ".join(band)}"/><polyline class="{cls_line}" points="{line}"/>'

    svg = ""
    if est:
        svg += series("estrange", "estline", lambda d: d.leaves * est["factor"],
                      lambda d: d.leaves * est["low"], lambda d: d.leaves * est["high"])
    svg += series("range", "line", lambda d: d.leaves, lambda d: d.low, lambda d: d.high)

    data = []
    for d in days:
        item = {"day": f"{d.day:%a %d %b}", "x": round(100 * X(d) / w, 2), "y": round(100 * Y(d.leaves) / h, 2),
                "n": round(d.leaves), "lo": d.low, "hi": d.high, "photos": d.photos, "fruit": round(d.fruit),
                "area": None if d.leaf_area is None else round(d.leaf_area, 1)}
        if est:
            item.update(ey=round(100 * Y(d.leaves * est["factor"]) / h, 2), e=round(d.leaves * est["factor"]),
                        elo=round(d.leaves * est["low"]), ehi=round(d.leaves * est["high"]))
        data.append(item)
    dots = "".join(f'<span class="mk c" style="left:{x["x"]}%;top:{x["y"]}%"></span>' for x in data)
    xlab = (f'<div class="axis"><span>{days[0].day:%d %b}</span><span>{days[-1].day:%d %b}</span></div>'
            if len(days) > 1 else f'<div class="axis" style="justify-content:center"><span>{days[0].day:%d %b}</span></div>')
    return (f'<div class="trendbox" data-days="{e(json.dumps(data))}">'
            f'<svg class="trend" viewBox="0 0 {w} {h}" preserveAspectRatio="none" role="img" '
            f'aria-label="{e(camera)}: leaves per day, {days[0].day:%d %b} to {days[-1].day:%d %b}">{grid}{svg}</svg>'
            f'{ylabels}{dots}<span class="cross" hidden></span><span class="mk hc" hidden></span>'
            f'<span class="mk he" hidden></span><div class="tip" hidden></div></div>{xlab}')


TREND_JS = """
// hover anywhere over a leaf chart: snap to the nearest day, show its numbers
document.querySelectorAll('.trendbox[data-days]').forEach(box => {
  const days = JSON.parse(box.dataset.days);
  const [cross, hc, he, tip] = ['.cross', '.hc', '.he', '.tip'].map(s => box.querySelector(s));
  function at(ev) {
    const r = box.getBoundingClientRect(), fx = (ev.clientX - r.left) / r.width * 100;
    const d = days.reduce((a, b) => Math.abs(b.x - fx) < Math.abs(a.x - fx) ? b : a);
    cross.style.left = hc.style.left = he.style.left = d.x + '%';
    hc.style.top = d.y + '%'; cross.hidden = hc.hidden = false;
    if (d.e !== undefined) { he.style.top = d.ey + '%'; he.hidden = false; }
    tip.innerHTML = '<b>' + d.day + '</b>'
      + (d.e !== undefined ? '<div><i class="e"></i>≈ ' + d.e + ' estimated <span>' + d.elo + '–' + d.ehi + '</span></div>' : '')
      + '<div><i></i>' + d.n + ' counted <span>' + d.lo + '–' + d.hi + '</span></div>'
      + '<div class="sub">' + d.fruit + ' fruit' + (d.area !== null ? ' · ' + d.area + ' % leaf' : '')
      + ' · ' + d.photos + ' photo' + (d.photos === 1 ? '' : 's') + '</div>';
    tip.hidden = false;
    tip.style.left = d.x > 60 ? '' : 'calc(' + d.x + '% + 12px)';
    tip.style.right = d.x > 60 ? 'calc(' + (100 - d.x) + '% + 12px)' : '';
  }
  box.addEventListener('pointermove', at);
  box.addEventListener('pointerdown', at);
  box.addEventListener('pointerleave', () => { cross.hidden = hc.hidden = he.hidden = tip.hidden = true; });
});
"""


def _health_section(settings: ServerSettings, now: datetime) -> str:
    if settings.vision_counts is None:
        return ""
    cameras = health.by_camera(health.load_counts(settings.vision_counts))
    if not cameras:
        return ('<section><h2>Plant health</h2><div class="card stat muted">No leaf counts yet. '
                'The vision loop counts new photos every hour.</div></section>')
    plants = _camera_plants()
    cal = health.calibration(settings.vision_counts)
    cards = []
    for camera, counts in cameras.items():
        days = health.daily(counts)
        latest, today = counts[-1], days[-1]
        models = {c.model for c in counts}
        est = None
        if cal and cal.get("model") == latest.model and len(models) == 1:
            leaves_cal = cal.get("leaves") or {}
            if leaves_cal.get("factor") and leaves_cal.get("reliable"):
                est = leaves_cal
        week_ago = [d for d in days if (today.day - d.day).days >= 7]
        change = f"{today.leaves - week_ago[-1].leaves:+.0f}" if week_ago else "–"

        def tile(number: str, label: str, hint: str = "") -> str:
            title = f' title="{e(hint)}"' if hint else ""
            return f'<div class="tile"{title}><div class="n">{number}</div><div class="l">{label}</div></div>'
        tiles = "".join([
            tile(str(latest.leaves), "leaves counted", f"{latest.taken:%d %b %H:%M}, {_ago(latest.taken, now)}"),
            tile(f"≈ {latest.leaves * est['factor']:.0f}", "leaves estimated",
                 f"{latest.leaves * est['low']:.0f}-{latest.leaves * est['high']:.0f}") if est else "",
            tile(str(latest.fruit), "fruit"),
            tile(f"{latest.leaf_area:.1f} %" if latest.leaf_area is not None else "–", "leaf cover",
                 "share of the photo covered by leaves"),
            tile(change, "leaves in 7 days", "" if week_ago else "needs a week of counts"),
        ])
        rows = "".join(f"<tr><td>{d.day:%a %d %b}</td><td>{d.leaves:.0f}</td><td>{d.low}-{d.high}</td>"
                       + (f"<td>≈ {d.leaves * est['factor']:.0f}</td>" if est else "") +
                       f"<td>{d.fruit:.0f}</td><td>{'' if d.leaf_area is None else f'{d.leaf_area:.1f} %'}</td>"
                       f"<td>{d.photos}</td></tr>" for d in reversed(days))
        table = ('<details><summary>Per day</summary><table><tr><th>Day</th><th>Counted</th>'
                 '<th>Range</th>' + ('<th>Estimated</th>' if est else '') +
                 '<th>Fruit</th><th>Leaf cover</th><th>Photos</th></tr>' + rows + '</table></details>')
        legend = ('<div class="legend"><span><i></i>counted</span>'
                  + ('<span><i class="est"></i>estimated</span>' if est else '') + '</div>')
        if len(models) > 1:
            note = "Recounting with a newly promoted model."
        else:
            note = f"Model: {e(health.model_label(latest.model))}"
            if est:
                note += (f" · finds {100 / est['factor']:.0f} % of the leaves on {cal['photos']} hand-labelled "
                         f"test photos, so estimated = counted × {est['factor']:.2f}")
            note += " · shading = range"
        watching = plants.get(camera)
        title = f'{e(camera)} <span class="muted">· {e(", ".join(watching))}</span>' if watching else e(camera)
        cards.append(
            f'<div class="card stat"><h3>{title}</h3><div class="tiles">{tiles}</div>'
            f'<div class="charthead"><span>Leaves per day</span>{legend}</div>'
            f'{_trend_svg(days, camera, est)}'
            f'<div class="foot"><span class="muted">{note}</span>{table}</div></div>')
    return f'<section><h2>Plant health</h2>{"".join(cards)}<script>{TREND_JS}</script></section>'


def _runs(mask: list[list[bool]]) -> str:
    """SVG path of the marked cells, one rectangle per horizontal run (keeps the page small)."""
    d = []
    for r, row in enumerate(mask):
        c = 0
        while c < len(row):
            if row[c]:
                start = c
                while c < len(row) and row[c]:
                    c += 1
                d.append(f"M{start} {r}h{c - start}v1h-{c - start}z")
            else:
                c += 1
    return "".join(d)


def _direction(dx: float, dy: float) -> str:
    """Which way the leaves moved, in words (dx, dy as fractions of the photo)."""
    parts = []
    if abs(dy) >= 0.015:
        parts.append("up" if dy < 0 else "down")
    if abs(dx) >= 0.015:
        parts.append("right" if dx > 0 else "left")
    return " and ".join(parts) if parts else "about the same place"


def render_growth(settings: ServerSettings, vs: str | None) -> str | None:
    """Leaf sizes and where the leaves are: the newest day against an earlier one. None = bad ?vs."""
    counts = health.load_counts(settings.vision_counts)
    days = sorted({c.taken.date() for c in counts if c.kind == "timelapse"})
    if len(days) < 2:
        msg = ("Turn on leaf counting first ([vision] in server.toml)." if settings.vision_counts is None
               else "Needs leaf counts from at least two days.")
        return layout("Growth", "Growth", f'<div class="card empty muted">{msg}</div>')
    latest = days[-1]
    if vs is None:
        week = [d for d in days[:-1] if (latest - d).days >= 7]
        then = week[-1] if week else days[0]
    else:
        try:
            then = date.fromisoformat(vs)
        except ValueError:
            return None
        if then not in days[:-1]:
            return None
    now_photos = health.day_leaves(settings.vision_counts, counts, latest)
    then_photos = health.day_leaves(settings.vision_counts, counts, then)
    options = "".join(f'<option value="{d}"{" selected" if d == then else ""}>{d:%a %d %b}</option>'
                      for d in reversed(days[:-1]))
    head = (f'<div class="days"><span class="big">{latest:%a %d %b}</span><span class="muted">compared with</span>'
            f'<form method="get" action="/growth" style="margin:0"><select name="vs" onchange="this.form.submit()">'
            f'{options}</select></form><span class="muted">({(latest - then).days} days earlier)</span></div>')

    # --- where it grows: cells covered on most photos of one day and rarely on the other
    now_cov, then_cov = health.coverage(now_photos), health.coverage(then_photos)
    new, gone = health.changes(now_cov, then_cov)
    cells = health.GRID_W * health.GRID_H
    cover_now = 100 * sum(v >= .5 for row in now_cov for v in row) / cells
    cover_then = 100 * sum(v >= .5 for row in then_cov for v in row) / cells
    c_now, c_then = health.centre(now_cov), health.centre(then_cov)
    backdrop = min((c for c in counts if c.taken.date() == latest and c.kind == "timelapse"),
                   key=lambda c: abs(c.taken.hour * 60 + c.taken.minute - 12 * 60))
    marks = ""
    moved = "–"
    if c_now and c_then:
        w, h = health.GRID_W, health.GRID_H
        marks = (f'<svg viewBox="0 0 {w} {h}" preserveAspectRatio="none" style="position:absolute;inset:0">'
                 f'<line class="shift" x1="{c_then[0] * w:.2f}" y1="{c_then[1] * h:.2f}" '
                 f'x2="{c_now[0] * w:.2f}" y2="{c_now[1] * h:.2f}"/></svg>'
                 f'<span class="cdot then" style="left:{100 * c_then[0]:.1f}%;top:{100 * c_then[1]:.1f}%"></span>'
                 f'<span class="cdot now" style="left:{100 * c_now[0]:.1f}%;top:{100 * c_now[1]:.1f}%"></span>')
        moved = _direction(c_now[0] - c_then[0], c_now[1] - c_then[1])
    growmap = (
        f'<div class="card"><div class="cv growmap"><img src="/images/{e(backdrop.photo)}" alt="Leaves now and then">'
        f'<svg viewBox="0 0 {health.GRID_W} {health.GRID_H}" preserveAspectRatio="none">'
        f'<path class="new" d="{_runs(new)}"/><path class="gone" d="{_runs(gone)}"/></svg>{marks}</div>'
        f'<div class="caption"><span><span class="key"><i class="new"></i>leaves now, not then</span>'
        f'<span class="key"><i class="gone"></i>leaves then, not now</span>'
        f'<span class="key"><i class="then"></i><i class="now"></i>centre of the leaves, then → now</span></span></div></div>')
    map_tiles = (f'<div class="tiles"><div class="tile"><div class="n">{cover_then:.1f} → {cover_now:.1f} %</div>'
                 f'<div class="l">leaf cover</div></div>'
                 f'<div class="tile"><div class="n" style="font-size:1.15rem;padding-top:.35rem">{moved}</div>'
                 f'<div class="l">the leaves moved</div></div></div>')

    # --- leaf sizes
    now_hist, then_hist = health.size_histogram(now_photos), health.size_histogram(then_photos)
    top = max(now_hist + then_hist) or 1
    edges = health.SIZE_EDGES
    cols = []
    for i, (a, b) in enumerate(zip(now_hist, then_hist)):
        tip = (f"<b>{edges[i]:g}-{edges[i + 1]:g} % of the photo</b><br>"
               f"{latest:%d %b}: {a:.1f} leaves per photo<br>{then:%d %b}: {b:.1f}")
        cols.append(f'<div class="col"><div class="b" style="height:{100 * a / top:.1f}%"></div>'
                    f'<div class="then" style="bottom:{100 * b / top:.1f}%"></div><div class="tipc">{tip}</div></div>')
    n = len(now_hist)
    axis = "".join(f'<span style="left:{100 * k / n:.1f}%">{edges[k]:g} %</span>' for k in (2, 4, 6, 8, 10))
    def per_photo(hist, lo, hi):
        return sum(v for k, v in enumerate(hist) if lo <= edges[k] and edges[k + 1] <= hi)
    young_then, young_now = per_photo(then_hist, 0, 0.1), per_photo(now_hist, 0, 0.1)
    big_then, big_now = per_photo(then_hist, 0.4, 99), per_photo(now_hist, 0.4, 99)
    med_then, med_now = health.median_size(then_photos), health.median_size(now_photos)
    size_tiles = (
        f'<div class="tiles">'
        f'<div class="tile"><div class="n">{med_then or 0:.2f} → {med_now or 0:.2f} %</div><div class="l">median leaf size</div></div>'
        f'<div class="tile"><div class="n">{young_then:.0f} → {young_now:.0f}</div><div class="l">small leaves (&lt; 0.1 %)</div></div>'
        f'<div class="tile"><div class="n">{big_then:.0f} → {big_now:.0f}</div><div class="l">large leaves (≥ 0.4 %)</div></div></div>')
    sizes = (f'<div class="card stat">{size_tiles}'
             f'<div class="charthead"><span>Leaves per photo, by size (share of the photo)</span>'
             f'<span><span class="key"><i class="bar"></i>{latest:%d %b}</span>'
             f'<span class="key"><i class="tick"></i>{then:%d %b}</span></span></div>'
             f'<div class="hist">{"".join(cols)}</div><div class="histaxis">{axis}</div>'
             f'<p class="muted" style="font-size:.78rem;margin:.4rem 0 0">Sizes as the camera sees them: leaves further '
             f'from the lens look smaller, so compare days rather than single leaves. Averaged over each day\'s '
             f'timelapse photos ({latest:%d %b}: {len(now_photos)}, {then:%d %b}: {len(then_photos)}).</p></div>')

    body = (f'{head}<section style="margin-top:0"><h2>Where it grows</h2>{map_tiles}{growmap}</section>'
            f'<section><h2>Leaf sizes</h2>{sizes}</section>')
    return layout("Growth", "Growth", body)


def _plants_table(archive_dir: Path, pi: dict, now: datetime) -> str:
    """Per plant: last watering (from the CSVs) and the next one (from the Pi's status)."""
    last = archive.last_waterings(archive_dir)
    plants = {p["name"]: p for p in pi.get("plants", []) if "name" in p}
    names = list(plants) + sorted(n for n in last if n not in plants)
    if not names:
        return '<p class="muted">Nothing pulled from the Pi yet.</p>'
    rows = []
    for name in names:
        row, info = last.get(name), plants.get(name, {})
        when = _local(row["timestamp"]) if row else None
        last_html = (f"{when:%a %d %b %H:%M} · {float(row['amount_ml']):.0f} ml"
                     if when else '<span class="muted">never</span>')
        due = _local(info.get("next_due"))
        if due is None:
            next_html = '<span class="muted">?</span>' if info else '<span class="muted">not scheduled</span>'
        elif due <= now:
            next_html = "<strong>due now</strong>"
        else:
            next_html = f"{due:%a %d %b %H:%M} ({_until(due, now)})"
        plan = (f'{info["amount_ml"]:.0f} ml every {_every(info.get("every_hours"))}'
                + (f' at {info["at"]}' if info.get("at") else "")) if info else ""
        rows.append(f"<tr><td>{e(name)}</td><td>{last_html}</td><td>{next_html}</td>"
                    f'<td class="muted">{e(plan)}</td></tr>')
    return ("<table><tr><th>Plant</th><th>Last watered</th><th>Next</th><th>Schedule</th></tr>"
            + "".join(rows) + "</table>")


def _every(hours: float | None) -> str:
    if not hours:
        return "?"
    if hours % 24 == 0:
        days = int(hours // 24)
        return "day" if days == 1 else f"{days} days"
    return f"{hours:g} h"


# ---------------------------------------------------------------------------
# Timelapse of one day
# ---------------------------------------------------------------------------
CV_JS = """
// Chuck-vision: draw the model's outlines over photos in a .cv box. Off by default, remembered per browser.
const CV = {on: localStorage.getItem('chuckVision') === '1', cache: new Map()};
function cvGet(key) {
  if (!CV.cache.has(key))
    CV.cache.set(key, fetch('/outlines/' + key.replace(/\\.jpg$/, '.json'))
      .then(r => r.ok ? r.json() : null).catch(() => null));
  return CV.cache.get(key);
}
function cvInfo(html) { document.querySelectorAll('.cv-info').forEach(el => el.innerHTML = html); }
async function cvShow(box, key) {
  box.dataset.photo = key;
  let svg = box.querySelector('svg.cvo');
  if (!CV.on) { if (svg) svg.remove(); cvInfo(''); return; }
  const d = await cvGet(key);
  if (box.dataset.photo !== key || !CV.on) return;          // a newer frame was asked for meanwhile
  if (!svg) {
    svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'cvo'); svg.setAttribute('viewBox', '0 0 1 1');
    svg.setAttribute('preserveAspectRatio', 'none'); box.appendChild(svg);
  }
  if (!d) { svg.innerHTML = ''; cvInfo('no outlines for this photo yet'); return; }
  svg.innerHTML = ['leaf', 'fruit'].map(k => (d[k] || []).map(p => '<polygon class="' + k + '" points="' + p + '"/>').join('')).join('');
  cvInfo('<span class="sw leaf"></span>' + d.leaf.length + ' leaves<span class="sw fruit"></span>' + d.fruit.length + ' fruit');
}
document.querySelectorAll('.cv-on').forEach(sw => {
  sw.checked = CV.on;
  sw.onchange = () => {
    CV.on = sw.checked; localStorage.setItem('chuckVision', CV.on ? '1' : '0');
    document.querySelectorAll('.cv-on').forEach(o => o.checked = CV.on);
    document.querySelectorAll('.cv[data-photo]').forEach(b => cvShow(b, b.dataset.photo));
  };
});
document.querySelectorAll('.cv[data-photo]').forEach(b => cvShow(b, b.dataset.photo));
"""

CV_SWITCH = ('<label class="cvsw" title="Show the leaves and fruit the model finds">'
             '<input type="checkbox" class="cv-on"> Chuck-vision</label><span class="cv-info muted"></span>')


def _photo_key(photo: archive.Photo, archive_dir: Path) -> str:
    """'images/2026-12-14/x.jpg' → '2026-12-14/x.jpg' (how the vision repo names its outlines)."""
    return photo.relative_to(archive_dir).split("/", 1)[1]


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
  if (window.cvShow) cvShow(document.getElementById('framebox'), frames[i].key);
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

    data = [{"src": "/" + p.relative_to(settings.archive_dir), "time": f"{p.taken:%H:%M}",
             "key": _photo_key(p, settings.archive_dir)} for p in frames]
    script = PLAYER_JS.replace("FRAMES", json.dumps(data).replace("</", "<\\/"))
    vision = settings.vision_counts is not None
    body = (f'{nav}<div class="card"><div class="cv" id="framebox"><img id="frame" alt="Timelapse frame"></div>'
            f'<div class="controls"><button id="play">▶ Play</button>'
            f'<input id="pos" type="range" min="0" max="{len(frames) - 1}" value="0">'
            f'<span id="when" class="muted"></span>'
            f'<select id="speed" title="frames per second">'
            f'<option value="1">1 / s</option><option value="2" selected>2 / s</option>'
            f'<option value="5">5 / s</option><option value="10">10 / s</option></select>'
            f'{CV_SWITCH if vision else ""}'
            f'</div></div><p class="muted">← → step through, space plays/pauses.</p>'
            f'<script>{CV_JS if vision else ""}{script}</script>')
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


def _machine_cards(info: system.SystemInfo, disk_label: str) -> list[str]:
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
        f'<div class="card stat"><div class="muted">{e(disk_label)}</div>'
        f'<div class="big">{_size(info.disk_total - info.disk_used if info.disk_total else None)} free</div>'
        f'{_bar(disk_pct, 80, 95)}<div class="muted">{_size(info.disk_used)} of '
        f'{_size(info.disk_total)} used · {e(info.disk_path or "?")}</div></div>')
    cards.append(
        f'<div class="card stat"><div class="muted">Up for</div>'
        f'<div class="big">{_duration(info.uptime_s)}</div>'
        f'<div class="muted">{e(info.hostname)}</div></div>')
    return cards


def _temperatures(info: system.SystemInfo) -> str:
    if info.temperatures:
        hottest = max(t.celsius for t in info.temperatures)
        rows = "".join(
            f'<tr><td>{e(t.chip)}</td><td>{e(t.label)}</td><td>{t.celsius:.0f} °C</td>'
            f'<td style="width:40%">{_bar(t.celsius, 70, 85)}</td></tr>'
            for t in info.temperatures)
        return (f'<section><h3>Temperatures <span class="muted">(hottest {hottest:.0f} °C)</span>'
                f'</h3><div class="card stat"><table style="width:100%">'
                f'<tr><th>Sensor</th><th></th><th>Temp</th><th></th></tr>{rows}</table></div></section>')
    return '<section class="muted">No temperature sensors found.</section>'


def _pi_section(pi: dict, now: datetime) -> str:
    reported = _local(pi.get("generated"))
    if not pi or reported is None:
        return ('<section><h2>Pi</h2><div class="card empty muted">No status from the Pi yet. '
                'It sends one after every watering check (every 15 min).</div></section>')
    info = system.from_dict(pi.get("system") or {})
    head = (f'<h2>Pi: {e(info.hostname)} <span class="muted">· reported {reported:%H:%M} '
            f'({_ago(reported, now)})</span></h2>')
    if now - reported > PI_STALE:
        head += (f'<div class="warnbox">The Pi hasn\'t reported for {_ago(reported, now).replace(" ago", "")}. '
                 'It may be off, offline, or the pull may be failing. The numbers below are from then.</div>')
    for w in pi.get("warnings", []):
        head += f'<div class="warnbox">Config warning: {e(w)}</div>'

    cards = _machine_cards(info, "Disk (SD card)")
    box = pi.get("outbox", {})
    cards.append(
        f'<div class="card stat"><div class="muted">Waiting on the Pi</div>'
        f'<div class="big">{box.get("photos_waiting", "?")} photos</div>'
        f'<div class="muted">{_size(box.get("bytes_waiting"))} not yet pulled by the server</div></div>')
    lamp = pi.get("lamp")
    if lamp:
        cards.append(
            f'<div class="card stat"><div class="muted">Lamp (by schedule)</div>'
            f'<div class="big">{"on" if lamp.get("is_on") else "off"}</div>'
            f'<div class="muted">on {e(lamp.get("on", "?"))} – off {e(lamp.get("off", "?"))}</div></div>')
    photos = pi.get("photos", {})
    nxt = [(kind, _local(when)) for kind, when in photos.get("next", {}).items()]
    nxt += [(f'after watering ({p.get("plant", "?")})', _local(p.get("due")))
            for p in photos.get("pending_after_watering", [])]
    rows = "".join(f"<li>{e(kind)}: {when:%a %H:%M} ({_until(when, now)})</li>"
                   for kind, when in sorted((k, w) for k, w in nxt if w) )
    cards.append(f'<div class="card stat"><div class="muted">Next photos</div>'
                 f'<ul class="plain">{rows or "<li>none planned</li>"}</ul></div>')
    version = pi.get("version") or {}
    if version:
        cards.append(
            f'<div class="card stat"><div class="muted">Code on the Pi</div>'
            f'<div class="big">{e(version.get("commit", "?"))}</div>'
            f'<div class="muted">{e(version.get("subject", ""))}'
            f'{" · " + e(version["date"][:16].replace("T", " ")) if version.get("date") else ""}</div></div>')
    return f'<section>{head}<div class="grid">{"".join(cards)}</div>{_temperatures(info)}</section>'


def render_system(settings: ServerSettings, info: system.SystemInfo, pi: dict, now: datetime) -> str:
    server = (f'<section><h2>Server: {e(info.hostname)}</h2>'
              f'<div class="grid">{"".join(_machine_cards(info, "Disk (photo archive)"))}</div>'
              f'{_temperatures(info)}</section>')
    body = (f'{_pi_section(pi, now)}{server}'
            f'<p class="muted">Refreshes every 30 s. The Pi\'s numbers update every 15 min.</p>')
    return layout("System", "System", body, refresh=30)


# ---------------------------------------------------------------------------
# Waterings
# ---------------------------------------------------------------------------
WEEKS = 12


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _weekly_chart(plant: str, mine: list[archive.Watering], weeks: list[date], top: float) -> str:
    per_week = {w: [0.0, 0] for w in weeks}
    for w in mine:
        week = _week_start(w.when.date())
        if week in per_week:
            per_week[week][0] += w.amount_ml
            per_week[week][1] += 1
    peak = max(reversed(weeks), key=lambda w: per_week[w][0])   # ties: newest
    cols = []
    for week in weeks:
        ml, n = per_week[week]
        height = 100 * ml / top if top else 0
        label = (f'<span class="v" style="bottom:calc({height:.1f}% + 2px)">{ml:.0f} ml</span>'
                 if week == peak and ml else "")
        tip = f"week of {week:%d %b}: {ml:.0f} ml ({n} watering{'s' if n != 1 else ''})"
        cols.append(f'<div class="col" title="{e(tip)}">{label}'
                    f'<div class="b" style="height:{height:.1f}%"></div></div>')
    axis = (f'<div class="axis"><span>{weeks[0]:%d %b}</span>'
            f'<span>week of {weeks[-1]:%d %b}</span></div>')
    return (f'<div class="card stat"><h3>{e(plant)} <span class="muted">· ml per week</span></h3>'
            f'<div class="weeks" role="img" aria-label="{e(plant)}: ml watered per week">'
            f'{"".join(cols)}</div>{axis}</div>')


def _figure(photo: archive.Photo | None, archive_dir: Path, what: str) -> str:
    if photo is None:
        return f'<figure><div class="none">no {what} photo</div><figcaption>{what}</figcaption></figure>'
    src = "/" + photo.relative_to(archive_dir)
    return (f'<figure><img src="{e(src)}" loading="lazy" alt="{what} watering">'
            f'<figcaption>{what} · {photo.taken:%H:%M}</figcaption></figure>')


def _photo_data(photo: archive.Photo | None, archive_dir: Path) -> dict | None:
    if photo is None:
        return None
    return {"src": "/" + photo.relative_to(archive_dir), "time": f"{photo.taken:%H:%M}"}


COMPARE_HTML = """
<div id="cmp" hidden>
  <div class="bar"><span class="t" id="cmp-t"></span>
    <button id="cmp-side" class="on" title="Both photos next to each other (S). Scroll or pinch to zoom both, drag to move both.">Side by side</button>
    <button id="cmp-flip" title="One photo, switching between before and after in place (F). Space switches by hand.">Flip</button>
    <button id="cmp-reset" title="Show the whole photos again (0 or double-click)">Fit</button>
    <button id="cmp-prev" title="Older watering (←)">‹</button><button id="cmp-next" title="Newer watering (→)">›</button>
    <button id="cmp-close" title="Close (Esc)">✕</button>
  </div>
  <div class="view"><div class="pane" id="pa"></div><div class="pane" id="pb"></div></div>
</div>"""

COMPARE_JS = """
const W = WATERINGS;
const box = document.getElementById('cmp'), pa = document.getElementById('pa'),
      pb = document.getElementById('pb'), title = document.getElementById('cmp-t');
let idx = 0, mode = 'side', showAfter = false, flipTimer = null;
let z = 1, x = 0, y = 0, base = 1;          // shared view: same zoom and position in both panes
let moved = false;                          // the viewer zoomed/panned: a late-loading photo must not reset it
const view = box.querySelector('.view');

function fill(pane, photo, what) {
  pane.innerHTML = photo
    ? '<span class="lbl">' + what + ' · ' + photo.time + '</span><img draggable="false" src="' + photo.src + '">'
    : '<div class="missing">no ' + what + ' photo</div>';
  const img = pane.querySelector('img');
  if (img) img.onload = () => { if (!moved) fit(); };
}
function imgs() { return [...box.querySelectorAll('.pane img')]; }
function apply() {
  for (const img of imgs()) img.style.transform = `translate(${x}px,${y}px) scale(${z * base})`;
}
function fit() {                            // whole photo visible, centred, in the first visible pane
  const img = imgs().find(i => i.naturalWidth); if (!img) return;
  const iw = img.naturalWidth, ih = img.naturalHeight, v = view.getBoundingClientRect();
  // two panes: side by side or stacked, whichever shows the photos bigger
  const stack = mode === 'side' && Math.min(v.width / iw, v.height / 2 / ih) > Math.min(v.width / 2 / iw, v.height / ih);
  view.classList.toggle('stack', stack);
  moved = false;
  const r = pa.getBoundingClientRect();
  base = Math.min(r.width / img.naturalWidth, r.height / img.naturalHeight);
  z = 1; x = (r.width - img.naturalWidth * base) / 2; y = (r.height - img.naturalHeight * base) / 2;
  apply();
}
function render() {
  const w = W[idx];
  title.textContent = w.plant + ' · ' + w.when + ' · ' + w.ml + ' ml  (' + (idx + 1) + '/' + W.length + ')';
  clearInterval(flipTimer); flipTimer = null; moved = false;
  if (mode === 'side') {
    pb.hidden = false; fill(pa, w.before, 'before'); fill(pb, w.after, 'after');
  } else {
    pb.hidden = true; fill(pa, showAfter ? w.after : w.before, showAfter ? 'after' : 'before');
    flipTimer = setInterval(flip, 900);
  }
  document.getElementById('cmp-side').classList.toggle('on', mode === 'side');
  document.getElementById('cmp-flip').classList.toggle('on', mode === 'flip');
  requestAnimationFrame(fit);
}
function flip() {                           // swap the photo but keep the view exactly where it is
  const w = W[idx]; showAfter = !showAfter;
  const photo = showAfter ? w.after : w.before, what = showAfter ? 'after' : 'before';
  const img = pa.querySelector('img'), lbl = pa.querySelector('.lbl');
  if (photo && img) { img.src = photo.src; lbl.textContent = what + ' · ' + photo.time; }
}
function open(i) { idx = i; showAfter = false; box.hidden = false; document.body.style.overflow = 'hidden'; render(); }
function close() { box.hidden = true; clearInterval(flipTimer); document.body.style.overflow = ''; }
function zoomAt(px, py, factor) {
  const nz = Math.min(Math.max(z * factor, 1), 20); moved = true;
  x = px - (px - x) * nz / z; y = py - (py - y) * nz / z; z = nz; apply();
}
for (const pane of [pa, pb]) {
  pane.addEventListener('wheel', ev => {
    ev.preventDefault(); const r = pane.getBoundingClientRect();
    zoomAt(ev.clientX - r.left, ev.clientY - r.top, ev.deltaY < 0 ? 1.25 : 0.8);
  }, {passive: false});
  const pts = new Map(); let last = null, pinch = null;
  pane.addEventListener('pointerdown', ev => { pane.setPointerCapture(ev.pointerId); pts.set(ev.pointerId, ev);
    pane.classList.add('drag'); last = ev; });
  pane.addEventListener('pointermove', ev => {
    if (!pts.has(ev.pointerId)) return; pts.set(ev.pointerId, ev);
    if (pts.size === 2) {                   // pinch zoom on phones
      const [a, b] = [...pts.values()], d = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
      const r = pane.getBoundingClientRect();
      if (pinch) zoomAt((a.clientX + b.clientX) / 2 - r.left, (a.clientY + b.clientY) / 2 - r.top, d / pinch);
      pinch = d; return;
    }
    x += ev.clientX - last.clientX; y += ev.clientY - last.clientY; last = ev; moved = true; apply();
  });
  const up = ev => { pts.delete(ev.pointerId); pinch = null; if (!pts.size) pane.classList.remove('drag'); last = ev; };
  pane.addEventListener('pointerup', up); pane.addEventListener('pointercancel', up);
  pane.addEventListener('dblclick', fit);
}
document.querySelectorAll('.pair.open').forEach(el => el.onclick = () => open(+el.dataset.i));
document.getElementById('cmp-close').onclick = close;
document.getElementById('cmp-reset').onclick = fit;
document.getElementById('cmp-side').onclick = () => { mode = 'side'; render(); };
document.getElementById('cmp-flip').onclick = () => { mode = 'flip'; render(); };
document.getElementById('cmp-prev').onclick = () => { idx = (idx + 1) % W.length; render(); };
document.getElementById('cmp-next').onclick = () => { idx = (idx - 1 + W.length) % W.length; render(); };
document.addEventListener('keydown', ev => {
  if (box.hidden) return;
  if (ev.key === 'Escape') close();
  else if (ev.key === ' ') { ev.preventDefault(); if (mode === 'flip') { clearInterval(flipTimer); flipTimer = null; flip(); } else { mode = 'flip'; render(); } }
  else if (ev.key === 'f' || ev.key === 'F') { mode = 'flip'; render(); }
  else if (ev.key === 's' || ev.key === 'S') { mode = 'side'; render(); }
  else if (ev.key === '0') fit();
  else if (ev.key === 'ArrowLeft') document.getElementById('cmp-prev').click();
  else if (ev.key === 'ArrowRight') document.getElementById('cmp-next').click();
});
window.addEventListener('resize', () => { if (!box.hidden) fit(); });
setInterval(() => { if (box.hidden) location.reload(); }, 300000);   // refresh, but never under the viewer
"""


def render_waterings(settings: ServerSettings, now: datetime, recent: int = 30) -> str:
    history = archive.waterings(settings.archive_dir)
    if not history:
        return layout("Waterings", "Waterings",
                      '<div class="card empty muted">No waterings pulled from the Pi yet.</div>')

    plants = sorted({w.plant for w in history}, key=str.lower)
    by_plant = {p: [w for w in history if w.plant == p] for p in plants}

    # summary
    rows = []
    for plant in plants:
        mine = by_plant[plant]
        ml7 = sum(w.amount_ml for w in mine if now - w.when <= timedelta(days=7))
        ml30 = sum(w.amount_ml for w in mine if now - w.when <= timedelta(days=30))
        gaps = [(b.when - a.when).total_seconds() / 86400 for a, b in zip(mine, mine[1:])]
        avg = f"{sum(gaps) / len(gaps):.1f} days" if gaps else "–"
        rows.append(f"<tr><td>{e(plant)}</td><td>{len(mine)}</td><td>{ml7:.0f} ml</td>"
                    f"<td>{ml30:.0f} ml</td><td>{avg}</td><td>{mine[-1].when:%a %d %b %H:%M}</td></tr>")
    summary = ("<table><tr><th>Plant</th><th>Waterings</th><th>Last 7 days</th>"
               "<th>Last 30 days</th><th>Avg. interval</th><th>Last</th></tr>"
               + "".join(rows) + "</table>")

    # ml per week, last WEEKS weeks, same scale for every plant
    this_week = _week_start(now.date())
    weeks = [this_week - timedelta(weeks=n) for n in range(WEEKS - 1, -1, -1)]
    totals = [sum(w.amount_ml for w in by_plant[p] if _week_start(w.when.date()) == wk)
              for p in plants for wk in weeks]
    top = max(totals) if totals else 0
    charts = "".join(_weekly_chart(p, by_plant[p], weeks, top) for p in plants)

    # newest waterings with their before/after photos
    cards, viewer = [], []
    for w in reversed(history[-recent:]):
        before, after = archive.watering_photos(settings.archive_dir, w)
        has_photo = before is not None or after is not None
        attrs = ""
        if has_photo:
            attrs = f' class="pair open" data-i="{len(viewer)}" title="Compare before and after"'
            viewer.append({"plant": w.plant, "when": f"{w.when:%a %d %b %H:%M}", "ml": round(w.amount_ml),
                           "before": _photo_data(before, settings.archive_dir),
                           "after": _photo_data(after, settings.archive_dir)})
        cards.append(
            f'<div class="card"><div{attrs or " class=\"pair\""}>'
            f'{_figure(before, settings.archive_dir, "before")}'
            f'{_figure(after, settings.archive_dir, "after")}</div>'
            f'<div class="caption"><span class="big">{e(w.plant)}</span>'
            f'<span class="muted">{w.when:%a %d %b %H:%M} · {w.amount_ml:.0f} ml · '
            f'{w.seconds:.1f} s on {e(w.pump)}</span></div></div>')

    body = (f'<section style="margin-top:0"><h2>Per plant</h2>{summary}</section>'
            f'<section><h2>Water per week <span class="muted">(last {WEEKS} weeks, hover a bar)</span></h2>'
            f'<div class="grid">{charts}</div></section>'
            f'<section><h2>Recent waterings <span class="muted">(newest first, before and 30 min after)'
            f'</span></h2><div class="list">{"".join(cards)}</div></section>')
    if viewer:
        body += (f'<p class="muted">Click a pair to compare both photos full screen.</p>{COMPARE_HTML}'
                 f'<script>{COMPARE_JS.replace("WATERINGS", json.dumps(viewer).replace("</", "<" + chr(92) + "/"))}'
                 f'</script>')
        return layout("Waterings", "Waterings", body)     # the script refreshes, except while comparing
    return layout("Waterings", "Waterings", body, refresh=300)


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
        elif path == "/growth":
            page = render_growth(self.settings, parse_qs(url.query).get("vs", [None])[0])
            if page is None:
                self._send(HTTPStatus.NOT_FOUND, "text/plain", b"no such day")
            else:
                self._html(page)
        elif path == "/waterings":
            self._html(render_waterings(self.settings, datetime.now()))
        elif path in ("/system", "/server"):
            self._html(render_system(self.settings, system.gather(self.settings.archive_dir),
                                     archive.pi_status(self.settings.archive_dir), datetime.now()))
        elif path.startswith("/outlines/") and path.endswith(".json"):
            found = health.outlines(self.settings.vision_counts, path[len("/outlines/"):-len(".json")] + ".jpg")
            if found is None:
                self._send(HTTPStatus.NOT_FOUND, "application/json", b"null")
            else:
                self._send(HTTPStatus.OK, "application/json", json.dumps(found).encode(), cache=False)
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
