import gzip
import ipaddress
import logging
import os
import tempfile
import time
import urllib.request

log = logging.getLogger("geo.geoip")

DBIP_CITY_URL = "https://download.db-ip.com/free/dbip-city-lite-{y}-{m:02d}.mmdb.gz"
DBIP_ASN_URL = "https://download.db-ip.com/free/dbip-asn-lite-{y}-{m:02d}.mmdb.gz"

_city_reader = None
_asn_reader = None
_warned = False


def _download(url: str, dest: str):
    log.info("downloading geo db: %s", url.split("/")[-1])
    req = urllib.request.Request(url, headers={"User-Agent": "geo-mapper/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r, tempfile.NamedTemporaryFile(
        dir=os.path.dirname(dest), delete=False
    ) as tmp:
        tmp.write(gzip.decompress(r.read()))
        tmpname = tmp.name
    os.replace(tmpname, dest)


def _fresh(dest: str) -> bool:
    if not os.path.exists(dest):
        return False
    age = time.time() - os.path.getmtime(dest)
    return age < 32 * 86400


def ensure_dbs():
    """Load GeoIP readers. Priority: explicit GEOLITE_DB env, else auto DB-IP lite."""
    global _city_reader, _asn_reader, _warned
    import maxminddb

    city_path = os.environ.get("GEOLITE_DB") or ""
    asn_path = os.environ.get("GEOLITE_ASN_DB") or ""
    geo_dir = os.environ.get("GEO_DIR", "/data/geo")
    os.makedirs(geo_dir, exist_ok=True)

    if not city_path:
        city_path = os.path.join(geo_dir, "dbip-city-lite.mmdb")
        asn_path = os.path.join(geo_dir, "dbip-asn-lite.mmdb")
        try:
            now = time.gmtime()
            if not _fresh(city_path):
                _download(DBIP_CITY_URL.format(y=now.tm_year, m=now.tm_mon), city_path)
            if not _fresh(asn_path):
                _download(DBIP_ASN_URL.format(y=now.tm_year, m=now.tm_mon), asn_path)
        except Exception as e:
            if not _warned:
                log.error(
                    "could not auto-download GeoIP dbs (%s); map will stay empty "
                    "until a mmdb is available (GEOLITE_DB or retry)",
                    e.__class__.__name__,
                )
                _warned = True

    try:
        _city_reader = maxminddb.open_database(city_path)
        _asn_reader = (
            maxminddb.open_database(asn_path) if asn_path and os.path.exists(asn_path) else None
        )
        log.info("geo dbs loaded: %s", city_path)
    except Exception as e:
        if not _warned:
            log.error("failed to open geo db %s: %s", city_path, e.__class__.__name__)
            _warned = True


def lookup(ip: str) -> dict | None:
    """Returns dict(lat, lon, country, city, asn, ip) or None if no geo data."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if not addr.is_global:
        return None
    if _city_reader is None:
        return None
    try:
        rec = _city_reader.get(addr)
    except Exception:
        rec = None
    if not rec:
        return None
    loc = (rec.get("location") or {})
    lat, lon = loc.get("latitude"), loc.get("longitude")
    if lat is None or lon is None:
        return None
    country = ((rec.get("country") or {}).get("iso_code")) or ""
    city = (((rec.get("city") or {}).get("names") or {}).get("en")) or ""
    asn = ""
    if _asn_reader is not None:
        try:
            arec = _asn_reader.get(addr) or {}
            n, num = arec.get("autonomous_system_organization"), arec.get(
                "autonomous_system_number"
            )
            if n:
                asn = f"AS{num} {n}" if num else n
        except Exception:
            pass
    return {"ip": ip, "lat": float(lat), "lon": float(lon),
            "country": country, "city": city, "asn": asn}


def flag_emoji(country: str) -> str:
    if len(country) != 2 or not country.isalpha():
        return ""
    return chr(ord(country[0].upper()) + 0x1F1E6 - 65) + chr(
        ord(country[1].upper()) + 0x1F1E6 - 65
    )
