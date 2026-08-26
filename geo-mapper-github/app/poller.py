import contextlib
import logging
import os
import queue
import threading
import time

from . import config, db, pihole, resolver

log = logging.getLogger("geo.poller")

resolve_q: "queue.Queue[str]" = queue.Queue(maxsize=5000)
_pending: set[str] = set()
_pending_lock = threading.Lock()


def _enqueue(domain: str) -> bool:
    with _pending_lock:
        if domain in _pending:
            return False
        try:
            resolve_q.put_nowait(domain)
        except queue.Full:
            return False
        _pending.add(domain)
        return True


def _mark_done(domain: str):
    with _pending_lock:
        _pending.discard(domain)


def _poll_once(ph: pihole.PiholeClient):
    now = int(time.time())
    last_raw = db.get_meta("last_poll_ts")
    last = int(last_raw) if last_raw else now - 600  # first run: recent window
    frm = max(0, last - config.POLL_OVERLAP_S)

    queries = ph.get_queries(frm, now)
    rows, new_domains, named = [], set(), {}
    for q in queries:
        try:
            ts = int(float(q.get("time") or 0))
        except (TypeError, ValueError):
            continue
        domain = str(q.get("domain") or "").lower().strip(".")
        raw_client = q.get("client") or ""
        cname = None
        if isinstance(raw_client, dict):
            client = str(raw_client.get("ip") or "").split("%")[0]
            cname = raw_client.get("name") or None
        else:
            parts = str(raw_client).split("|")
            client = parts[0].split("%")[0]
            if len(parts) > 1 and parts[1]:
                cname = parts[1]
        if not ts or not domain or not client:
            continue
        if cname:
            named[client] = cname
        if db.should_skip(domain):
            continue
        rows.append((ts, domain, client))
        new_domains.add(domain)

    inserted = db.insert_queries(rows) if rows else 0
    if named:
        db.upsert_clients(sorted(named.items()))
    enqueued = 0
    for d in sorted(new_domains):
        if _enqueue(d):
            enqueued += 1

    db.set_meta("last_poll_ts", str(now))
    log.info("polled %d queries (%d new), %d new domains queued, %d pending",
             len(rows), inserted, enqueued, resolve_q.qsize())


def poll_loop():
    ph = pihole.PiholeClient(config.PIHOLE_URL, config.PIHOLE_PASSWORD)
    last_agg = 0.0
    while True:
        try:
            _poll_once(ph)
        except Exception as e:
            log.error("poll failed: %s", e.__class__.__name__)
        if time.time() - last_agg > 6 * 3600:
            try:
                removed = db.aggregate_old_rows(int(time.time()))
                if removed:
                    log.info("aggregated %d raw rows older than %dd",
                             removed, config.AGGREGATE_AFTER_DAYS)
            except Exception as e:
                log.error("aggregate failed: %s", e.__class__.__name__)
            last_agg = time.time()
        time.sleep(config.POLL_INTERVAL)


def resolve_loop():
    # workers drain the live queue, then sweep DB for retries/stale entries
    idle_swept = 0.0
    while True:
        try:
            domain = resolve_q.get(timeout=30)
            if domain:
                with contextlib.suppress(Exception):
                    resolver.resolve_one(domain)
                    _mark_done(domain)
            continue
        except queue.Empty:
            pass
        if time.time() - idle_swept < 900:
            continue
        idle_swept = time.time()
        try:
            for row in db.domains_needing_resolution(int(time.time()), limit=2000):
                d = row["domain"]
                if _enqueue(d):
                    break  # let normal draining resume; sweep continues next idle
        except Exception as e:
            log.error("sweep failed: %s", e.__class__.__name__)


def start_background():
    os.makedirs(os.path.dirname(config.DB_PATH), exist_ok=True)
    threading.Thread(target=poll_loop, name="poller", daemon=True).start()
    for i in range(3):
        threading.Thread(
            target=resolve_loop, name=f"resolver-{i}", daemon=True
        ).start()
