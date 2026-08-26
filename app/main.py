import logging
import os
import time

import uvicorn
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config, db, geoip, poller, threatintel

log = logging.getLogger("geo.main")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def no_static_cache(request, call_next):
    resp = await call_next(request)
    if request.url.path in ("/", "/app.js", "/index.html"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.on_event("startup")
def startup():
    logging.basicConfig(
        level=logging.INFO,
        format='{"t":"%(asctime)s","lvl":"%(levelname)s","src":"%(name)s","msg":"%(message)s"}',
    )
    db.init()
    geoip.ensure_dbs()
    try:
        threatintel.refresh_once()
    except Exception as e:
        log.warning("initial threat feed fetch failed: %s", e.__class__.__name__)
    threatintel.start_background()
    poller.start_background()


@app.get("/healthz")
def healthz():
    checks = {"db": False, "pihole": False, "geo": geoip._city_reader is not None}
    try:
        with db.tx() as c:
            c.execute(
                "INSERT INTO meta(key,value) VALUES('healthz_ts',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(int(time.time())),),
            )
        checks["db"] = True
    except Exception:
        pass
    try:
        import httpx

        r = httpx.head(config.PIHOLE_URL, timeout=5, follow_redirects=True)
        checks["pihole"] = r.status_code < 500
    except Exception:
        pass
    ok = all([checks["db"], checks["pihole"]])
    return JSONResponse(status_code=200 if ok else 503,
                        content={"status": "ok" if ok else "degraded", "checks": checks})


@app.get("/api/map")
def api_map(
    range: str = Query("24h"),
    client: str | None = None,
):
    since = _since_ts(range)
    cond = ["r.lat IS NOT NULL"]
    params: list = []
    if since is not None:
        cond.append("q.t >= ?")
        params.append(since)
    if client:
        cond.append("q.client = ?")
        params.append(client)
    rows = db.conn().execute(
        f"""
        SELECT r.ip, r.lat, r.lon, r.country, r.city, r.asn, COUNT(*) AS total,
               GROUP_CONCAT(DISTINCT q.client) AS clients,
               GROUP_CONCAT(DISTINCT q.domain) AS domains
        FROM all_queries q JOIN resolutions r ON r.domain = q.domain
        WHERE {" AND ".join(cond)}
        GROUP BY r.ip ORDER BY total DESC LIMIT 2000
        """,
        params,
    ).fetchall()
    points = []
    for r in rows:
        domains = (r["domains"] or "").split(",")
        clients = sorted(set((r["clients"] or "").split(",")))
        points.append({
            "ip": r["ip"], "lat": r["lat"], "lon": r["lon"],
            "country": r["country"], "city": r["city"],
            "asn": r["asn"] or "", "flag": geoip.flag_emoji(r["country"] or ""),
            "count": r["total"],
            "domains": domains[:15],
            "clients": clients[:20],
            "threat": threatintel.is_threat(r["ip"]),
        })
    return {"points": points}


@app.get("/api/top")
def api_top(range: str = Query("24h"), limit: int = 50):
    since = _since_ts(range)
    rows = db.conn().execute(
        f"""
        SELECT q.domain, r.country, r.city, r.asn, r.ip, r.lat, COUNT(*) n,
               GROUP_CONCAT(DISTINCT q.client) clients
        FROM all_queries q LEFT JOIN resolutions r ON r.domain = q.domain
        WHERE {'q.t >= ?' if since else '1=1'}
        GROUP BY q.domain ORDER BY n DESC LIMIT ?
        """,
        ([since] if since else []) + [min(limit, 500)],
    ).fetchall()
    return {
        "top": [
            {
                "domain": r["domain"], "count": r["n"], "country": r["country"] or "",
                "city": r["city"] or "", "asn": r["asn"] or "", "ip": r["ip"] or "",
                "flag": geoip.flag_emoji(r["country"] or ""),
                "resolved": r["lat"] is not None,
                "threat": threatintel.is_threat(r["ip"]) if r["ip"] else False,
            }
            for r in rows
        ]
    }


@app.get("/api/clients")
def api_clients():
    rows = db.conn().execute(
        "SELECT DISTINCT client FROM (SELECT client FROM queries UNION ALL "
        "SELECT client FROM query_hourly)"
    ).fetchall()
    names = {r["ip"]: r["hostname"] for r in db.conn().execute(
        "SELECT ip, hostname FROM clients"
    )}
    out = sorted({r["client"] for r in rows})
    return {"clients": [{"ip": ip, "name": names.get(ip)} for ip in out]}


@app.get("/api/config")
def api_config():
    return {"home": {"lat": config.HOME_LAT, "lon": config.HOME_LON}}


@app.get("/api/status")
def api_status():
    c = db.conn()
    q = lambda s: c.execute(s).fetchone()[0]
    return {
        "queries_total": q("SELECT COUNT(*) FROM queries"),
        "hourly_rows": q("SELECT COUNT(*) FROM query_hourly"),
        "domains_seen": q("SELECT COUNT(*) FROM resolutions"),
        "domains_resolved": q("SELECT COUNT(*) FROM resolutions WHERE lat IS NOT NULL"),
        "resolve_queue": poller.resolve_q.qsize(),
        "last_poll": db.get_meta("last_poll_ts"),
        "geo_db_loaded": geoip._city_reader is not None,
        "threat_ips": threatintel.count(),
    }


BUCKETS = {"1h": 60 * 60, "24h": 3600, "7d": 6 * 3600, "30d": 86400, "all": 86400}


@app.get("/api/timeseries")
def api_timeseries(range: str = Query("24h"), client: str | None = None):
    since = _since_ts(range)
    bucket = BUCKETS.get(range, 3600)
    cond, params = [], []
    if since is not None:
        cond.append("t >= ?")
        params.append(since)
    if client:
        cond.append("client = ?")
        params.append(client)
    where = ("WHERE " + " AND ".join(cond)) if cond else ""
    rows = db.conn().execute(
        f"SELECT (t/{bucket})*{bucket} AS b, COUNT(*) AS n FROM all_queries "
        f"{where} GROUP BY b ORDER BY b",
        params,
    ).fetchall()
    return {"bucket": bucket,
            "series": [{"t": r["b"], "n": r["n"]} for r in rows]}


@app.get("/api/stats")
def api_stats(range: str = Query("24h"), client: str | None = None):
    since = _since_ts(range)
    cond, params = [], []
    if since is not None:
        cond.append("q.t >= ?")
        params.append(since)
    if client:
        cond.append("q.client = ?")
        params.append(client)
    w = ("WHERE " + " AND ".join(cond)) if cond else ""

    def agg(expr: str):
        key = expr.split(" AS ")[0]
        sql = (f"SELECT {expr}, COUNT(*) AS n "
               f"FROM all_queries q LEFT JOIN resolutions r ON r.domain = q.domain "
               f"{w} GROUP BY {key} ORDER BY n DESC LIMIT 8")
        return [dict(r) for r in db.conn().execute(sql, params).fetchall()]

    countries = agg("r.country AS key")
    asns = agg("r.asn AS key")

    client_rows = db.conn().execute(
        f"SELECT q.client AS ip, COUNT(*) AS n FROM all_queries q "
        f"{w.replace('q.t', 't').replace('q.client', 'client')} "
        f"GROUP BY q.client ORDER BY n DESC LIMIT 12",
        params,
    ).fetchall()
    names = {r["ip"]: r["hostname"] for r in db.conn().execute(
        "SELECT ip, hostname FROM clients WHERE hostname IS NOT NULL")}
    total = sum(r["n"] for r in client_rows)

    return {
        "countries": [
            {"key": c["key"] or "?", "flag": geoip.flag_emoji(c["key"] or ""),
             "n": c["n"]} for c in countries],
        "asns": [{"key": a["key"] or "unknown", "n": a["n"]} for a in asns],
        "clients": [
            {"ip": r["ip"], "name": names.get(r["ip"]), "n": r["n"],
             "share": round(100 * r["n"] / total, 1) if total else 0}
            for r in client_rows
        ],
    }


@app.get("/api/recent")
def api_recent(limit: int = 14):
    rows = db.conn().execute(
        """SELECT q.t, q.domain, q.client, r.country, r.lat
           FROM all_queries q LEFT JOIN resolutions r ON r.domain = q.domain
           ORDER BY q.t DESC LIMIT ?""",
        (min(limit, 50),),
    ).fetchall()
    names = {r["ip"]: r["hostname"] for r in db.conn().execute(
        "SELECT ip, hostname FROM clients WHERE hostname IS NOT NULL")}
    return {"recent": [
        {"time": r["t"], "domain": r["domain"], "client": r["client"],
         "name": names.get(r["client"]),
         "country": r["country"], "resolved": r["lat"] is not None}
        for r in rows
    ]}


@app.get("/api/ipinfo")
def api_ipinfo(ip: str, range: str = Query("all")):
    import dns.resolver
    from . import config

    row = db.conn().execute(
        "SELECT * FROM resolutions WHERE ip=? AND lat IS NOT NULL LIMIT 1", (ip,)
    ).fetchone()
    if not row:
        return JSONResponse(status_code=404, content={"error": "unknown ip"})
    since = _since_ts(range)
    cond, params = ["r.ip = ?"], [ip]
    if since is not None:
        cond.append("q.t >= ?")
        params.append(since)
    where = " AND ".join(cond)

    doms = db.conn().execute(
        f"""SELECT q.domain AS d, COUNT(*) AS n FROM all_queries q
            JOIN resolutions r ON r.domain = q.domain
            WHERE {where} GROUP BY q.domain ORDER BY n DESC LIMIT 25""",
        params,
    ).fetchall()
    cli = db.conn().execute(
        f"""SELECT q.client AS c, COUNT(*) AS n FROM all_queries q
            JOIN resolutions r ON r.domain = q.domain
            WHERE {where} GROUP BY q.client ORDER BY n DESC LIMIT 12""",
        params,
    ).fetchall()
    span = db.conn().execute(
        f"""SELECT MIN(t) AS first, MAX(t) AS last FROM all_queries q
            JOIN resolutions r ON r.domain = q.domain WHERE {where}""",
        params,
    ).fetchone()
    names = {r["ip"]: r["hostname"] for r in db.conn().execute(
        "SELECT ip, hostname FROM clients WHERE hostname IS NOT NULL")}

    # live reverse DNS through Unbound (best effort)
    ptr = ""
    try:
        r = dns.resolver.Resolver(configure=False)
        r.nameservers = [config.UNBOUND_HOST]
        r.port = config.UNBOUND_PORT
        r.timeout = 3
        r.lifetime = 4
        rev = dns.reversename.from_address(ip)
        ptr = str(r.resolve(rev, "PTR")[0]).rstrip(".")
    except Exception:
        pass

    return {
        "ip": ip,
        "lat": row["lat"], "lon": row["lon"],
        "country": row["country"], "city": row["city"],
        "flag": geoip.flag_emoji(row["country"] or ""),
        "asn": row["asn"] or "",
        "rdns": ptr,
        "threat": threatintel.is_threat(ip),
        "threat_feed": db.threat_sources(ip) if threatintel.is_threat(ip) else "",
        "total": sum(d["n"] for d in doms),
        "first_seen": span["first"], "last_seen": span["last"],
        "domains": [{"domain": d["d"], "n": d["n"]} for d in doms],
        "clients": [
            {"ip": c["c"], "name": names.get(c["c"]), "n": c["n"]} for c in cli
        ],
    }


def _since_ts(range: str) -> int | None:
    secs = {"1h": 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
    if range == "all":
        return None
    return int(time.time()) - secs.get(range, 86400)


app.mount("/", StaticFiles(directory="/app/static", html=True), name="static")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=config.LISTEN_PORT, log_level="warning")
