import sqlite3
import threading
import time
from contextlib import contextmanager

from . import config

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS queries(
  ts INTEGER NOT NULL,
  domain TEXT NOT NULL,
  client TEXT NOT NULL,
  PRIMARY KEY(ts, domain, client)
);
CREATE INDEX IF NOT EXISTS idx_queries_ts ON queries(ts);
CREATE TABLE IF NOT EXISTS resolutions(
  domain TEXT PRIMARY KEY,
  ip TEXT,
  lat REAL, lon REAL,
  country TEXT, city TEXT, asn TEXT,
  resolved_at INTEGER,
  attempts INTEGER NOT NULL DEFAULT 0,
  next_try INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS query_hourly(
  hour INTEGER NOT NULL,
  domain TEXT NOT NULL,
  client TEXT NOT NULL,
  n INTEGER NOT NULL,
  PRIMARY KEY(hour, domain, client)
);
CREATE TABLE IF NOT EXISTS clients(
  ip TEXT PRIMARY KEY,
  hostname TEXT,
  updated INTEGER
);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS threats(
  ip TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  updated INTEGER NOT NULL
);
CREATE VIEW IF NOT EXISTS all_queries AS
  SELECT ts AS t, domain, client FROM queries
  UNION ALL SELECT hour AS t, domain, client FROM query_hourly;
"""


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(config.DB_PATH, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=10000")
        _local.conn = c
    return c


@contextmanager
def tx():
    c = conn()
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise


def init():
    with tx() as c:
        c.executescript(SCHEMA)


def get_meta(key: str):
    row = conn().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(key: str, value: str):
    with tx() as c:
        c.execute(
            "INSERT INTO meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


SKIP_SUFFIXES = (
    ".local", ".home", ".lan", ".internal",
    ".home.arpa.", ".home.arpa", ".in-addr.arpa", ".in-addr.arpa.",
    ".ip6.arpa", ".ip6.arpa.",
)


def should_skip(domain: str) -> bool:
    d = domain.lower().rstrip(".")
    if not d or "." not in d:
        return True
    if d.endswith(SKIP_SUFFIXES):
        return True
    if d.split(".")[-1].isdigit():  # e.g. 192.168.0.5 style leftovers
        return True
    return False


def insert_queries(rows) -> int:
    """rows: iterable of (ts, domain, client). Returns rows actually inserted."""
    n = 0
    with tx() as c:
        for ts, domain, client in rows:
            cur = c.execute(
                "INSERT OR IGNORE INTO queries(ts,domain,client) VALUES(?,?,?)",
                (ts, domain.lower(), client),
            )
            n += cur.rowcount
    return n


def domains_needing_resolution(now: int, limit: int = 500):
    ttl = config.RESOLVE_TTL_DAYS * 86400
    return conn().execute(
        "SELECT domain FROM resolutions "
        "WHERE (next_try <= ? AND next_try > 0) "
        "   OR (next_try = 0 AND (resolved_at IS NULL OR resolved_at < ?)) "
        "ORDER BY next_try LIMIT ?",
        (now, now - ttl, limit),
    ).fetchall()


def record_resolution(domain, ip, lat, lon, country, city, asn, success, now):
    backoff = min(
        config.NEGATIVE_BACKOFF_BASE_S * (2 ** max(0, _attempts(domain))),
        config.NEGATIVE_BACKOFF_MAX_S,
    )
    with tx() as c:
        if success:
            c.execute(
                "INSERT INTO resolutions(domain,ip,lat,lon,country,city,asn,"
                "resolved_at,attempts,next_try) VALUES(?,?,?,?,?,?,?,?,0,0) "
                "ON CONFLICT(domain) DO UPDATE SET ip=excluded.ip,lat=excluded.lat,"
                "lon=excluded.lon,country=excluded.country,city=excluded.city,"
                "asn=excluded.asn,resolved_at=excluded.resolved_at,attempts=0,next_try=0",
                (domain, ip, lat, lon, country, city, asn, now),
            )
        else:
            c.execute(
                "INSERT INTO resolutions(domain,attempts,next_try) VALUES(?,1,?) "
                "ON CONFLICT(domain) DO UPDATE SET attempts=attempts+1, next_try=?",
                (domain, now + backoff, now + backoff),
            )


def _attempts(domain) -> int:
    row = conn().execute(
        "SELECT attempts FROM resolutions WHERE domain=?", (domain,)
    ).fetchone()
    return row["attempts"] if row else 0


def upsert_clients(pairs):
    now = int(time.time())
    with tx() as c:
        for ip, hostname in pairs:
            c.execute(
                "INSERT INTO clients(ip,hostname,updated) VALUES(?,?,?) "
                "ON CONFLICT(ip) DO UPDATE SET hostname=excluded.hostname, updated=?",
                (ip, hostname, now, now),
            )


def replace_threats(rows):
    """rows: iterable of (ip, source, updated_ts). Full replace."""
    with tx() as c:
        c.execute("DELETE FROM threats")
        c.executemany(
            "INSERT OR REPLACE INTO threats(ip,source,updated) VALUES(?,?,?)",
            list(rows),
        )


def threat_sources(ip: str) -> str:
    row = conn().execute(
        "SELECT GROUP_CONCAT(source) AS s FROM threats WHERE ip=?", (ip,)
    ).fetchone()
    return row["s"] or ""


def aggregate_old_rows(now: int) -> int:
    cutoff = now - config.AGGREGATE_AFTER_DAYS * 86400
    with tx() as c:
        c.execute(
            "INSERT OR REPLACE INTO query_hourly(hour,domain,client,n) "
            "SELECT (ts/3600)*3600, domain, client, COUNT(*) FROM queries "
            "WHERE ts < ? GROUP BY ts/3600, domain, client",
            (cutoff,),
        )
        cur = c.execute("DELETE FROM queries WHERE ts < ?", (cutoff,))
        return cur.rowcount
