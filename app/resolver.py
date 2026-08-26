import logging

import dns.resolver

from . import config, db, geoip

log = logging.getLogger("geo.resolver")


def _resolve_ips(domain: str) -> list[str]:
    r = dns.resolver.Resolver(configure=False)
    r.nameservers = [config.UNBOUND_HOST]
    r.port = config.UNBOUND_PORT
    r.timeout = 6
    r.lifetime = 10
    ips = []
    for rdtype in ("A", "AAAA"):
        try:
            ans = r.resolve(domain, rdtype)
            ips.extend(a.to_text() for a in ans)
        except Exception:
            pass
    return ips


def resolve_one(domain: str):
    """Resolve + geo-locate a domain and persist the result."""
    now = int(__import__("time").time())
    ips = _resolve_ips(domain)
    if not ips:
        db.record_resolution(domain, None, None, None, None, None, None,
                             success=False, now=now)
        return False
    for ip in ips:
        geo = geoip.lookup(ip)
        if geo:
            db.record_resolution(
                domain, ip, geo["lat"], geo["lon"], geo["country"], geo["city"],
                geo["asn"], success=True, now=now,
            )
            return True
    # resolvable but no geo (CDN internal ranges etc.) — treat as negative
    db.record_resolution(domain, ips[0], None, None, None, None, None,
                         success=False, now=now)
    return False
