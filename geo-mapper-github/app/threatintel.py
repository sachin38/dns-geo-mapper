import logging
import threading
import time

import httpx

from . import db

log = logging.getLogger("geo.threatintel")

FEED_URLS = {
    "feodo": "https://feodotracker.abuse.ch/downloads/ipblocklist.txt",
    "threatfox": "https://threatfox.abuse.ch/export/json/recent/",
}
REFRESH_S = 12 * 3600

_lock = threading.Lock()
_set: set[str] = set()


def _parse_feodo(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        ip = line.split()[0]
        if ":" in ip or "." in ip:  # v6 or v4 literal only
            out.append(ip)
    return out


def _parse_threatfox(text: str) -> list[str]:
    import json

    try:
        data = json.loads(text)
    except ValueError:
        return []
    if isinstance(data, dict) and "data" in data:
        data = data["data"]
    out = []
    for items in data.values():
        for ind in items:
            if ind.get("ioc_type") == "ip:port" and ind.get("ioc_value"):
                out.append(ind["ioc_value"].rsplit(":", 1)[0])
    return out


FEEDS = {
    "feodo": (FEED_URLS["feodo"], _parse_feodo),
    "threatfox": (FEED_URLS["threatfox"], _parse_threatfox),
}


def load():
    global _set
    ips = {r["ip"] for r in db.conn().execute("SELECT ip FROM threats")}
    with _lock:
        _set = ips


def refresh_once():
    rows = []
    now = int(time.time())
    with httpx.Client(
        timeout=60, follow_redirects=True,
        headers={"User-Agent": "dns-geo-mapper/1.0"},
    ) as cli:
        for source, (url, parser) in FEEDS.items():
            try:
                r = cli.get(url)
                r.raise_for_status()
                ips = dict.fromkeys(parser(r.text))
                rows.extend((ip, source, now) for ip in ips)
                log.info("feed %s: %d IPs", source, len(ips))
            except Exception as e:
                log.warning("feed %s failed: %s", source, e.__class__.__name__)
    if rows:
        db.replace_threats(rows)
    load()
    log.info("threat feeds loaded: %d IPs", len(_set))


def is_threat(ip) -> bool:
    if not ip:
        return False
    with _lock:
        return ip in _set


def count() -> int:
    with _lock:
        return len(_set)


def loop():
    while True:
        try:
            refresh_once()
        except Exception as e:
            log.error("refresh failed: %s", e.__class__.__name__)
        time.sleep(REFRESH_S)


def start_background():
    threading.Thread(target=loop, name="threatintel", daemon=True).start()
