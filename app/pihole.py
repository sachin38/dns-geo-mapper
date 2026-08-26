import logging
import time

import httpx

log = logging.getLogger("geo.pihole")


class PiholeError(Exception):
    pass


class PiholeClient:
    def __init__(self, base_url: str, password: str):
        self.base_url = base_url.rstrip("/")
        self.password = password
        self._sid = None
        self._sid_exp = 0.0
        self._http = httpx.Client(timeout=15)

    def _auth(self):
        r = self._http.post(
            f"{self.base_url}/api/auth", json={"password": self.password}
        )
        r.raise_for_status()
        sess = r.json().get("session", {})
        sid = sess.get("sid")
        ttl = int(sess.get("ttl") or 300)
        if not sid:
            raise PiholeError("auth response missing sid (wrong password?)")
        self._sid = sid
        self._sid_exp = time.time() + max(60, ttl - 30)
        log.info("pihole auth ok (sid ttl=%ss)", ttl)

    def _get(self, path: str, params: dict | None = None):
        if not self._sid or time.time() > self._sid_exp:
            self._auth()
        r = self._http.get(
            f"{self.base_url}{path}",
            params=params,
            headers={"X-FTL-SID": self._sid},
        )
        if r.status_code in (401, 403):
            self._auth()
            r = self._http.get(
                f"{self.base_url}{path}",
                params=params,
                headers={"X-FTL-SID": self._sid},
            )
        r.raise_for_status()
        return r.json()

    def get_queries(self, from_ts: int, until_ts: int) -> list[dict]:
        """Paginate with cursor = last row id of previous page."""
        out: list[dict] = []
        cursor: int | None = None
        for _ in range(500):  # safety cap
            params = {"from": from_ts, "until": until_ts, "limit": 1000}
            if cursor is not None:
                params["cursor"] = cursor
            data = self._get("/api/queries", params)
            qs = data.get("queries") or []
            if not qs:
                break
            out.extend(qs)
            nxt = int(qs[-1]["id"])
            if cursor is not None and nxt >= cursor:
                break  # no progress; avoid loops
            cursor = nxt
        return out


    def close(self):
        self._http.close()
