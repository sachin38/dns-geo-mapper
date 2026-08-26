import os

DATA_DIR = os.environ.get("DATA_DIR", "/data")
GEO_DIR = os.environ.get("GEO_DIR", "/data/geo")
DB_PATH = os.path.join(DATA_DIR, "geo_mapper.sqlite3")

PIHOLE_URL = os.environ.get("PIHOLE_URL", "http://192.168.1.100")
PIHOLE_PASSWORD = os.environ.get("PIHOLE_PASSWORD", "")
UNBOUND_HOST = os.environ.get("UNBOUND_HOST", "192.168.1.100")
UNBOUND_PORT = int(os.environ.get("UNBOUND_PORT", "5335"))

POLL_INTERVAL = max(15, int(os.environ.get("POLL_INTERVAL", "60")))
POLL_OVERLAP_S = int(os.environ.get("POLL_OVERLAP_S", "120"))
RESOLVE_TTL_DAYS = int(os.environ.get("RESOLVE_TTL_DAYS", "7"))
AGGREGATE_AFTER_DAYS = int(os.environ.get("AGGREGATE_AFTER_DAYS", "30"))

NEGATIVE_BACKOFF_BASE_S = 600        # first retry after 10 min, doubling...
NEGATIVE_BACKOFF_MAX_S = 86400       # ...capped at 24 h

LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "8088"))

HOME_LON = float(os.environ.get("HOME_LON", "0.0"))

if not PIHOLE_PASSWORD:
    raise SystemExit("PIHOLE_PASSWORD env var is required")
