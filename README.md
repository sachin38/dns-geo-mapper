# dns-geo-mapper

A self-hosted world map of where your network's DNS queries actually go.

dns-geo-mapper sits beside your Pi-hole v6 + Unbound setup, ingests Pi-hole's
query log, resolves every unique domain through your own recursive resolver,
geo-locates the destination IPs with a local MaxMind-format MMDB database, and
renders it all on a dark Leaflet map — circle markers sized by query volume,
coloured by source device.

No cloud. No third-party lookups. Every resolution and geo query stays on
your hardware.

![map](docs/screenshot.png)

## Features

- **Live map** of DNS destinations — marker size = query count, colour = device
- **Pi-hole v6 API ingestion** — idempotent polling with overlap windows; safe
  across restarts
- **Resolves via your Unbound** (or any DNS server) on a configurable port —
  never the system resolver
- **GeoIP from a local MMDB** — auto-downloads free DB-IP Lite City+ASN monthly,
  or point it at MaxMind GeoLite2 with `GEOLITE_DB` / `GEOLITE_ASN_DB`
- **Threat intel overlay** — Feodo Tracker + Threatfox feeds flag known-bad IPs
- **Analytics panel** — activity chart, top networks (ASN), top countries
- **Per-device breakdown**, live query ticker, click-any-marker dossier with
  reverse DNS, first/last seen, domains and originators
- **PWA** — installable on phones, mobile bottom-sheet layout
- Single container, SQLite storage, ~60 MB RAM, runs on a Raspberry Pi

## Requirements

- Docker + docker-compose
- A Pi-hole v6 instance (Core 6.x) whose API is reachable from this container
- A DNS resolver for domain lookups — Unbound recommended (e.g. listening on
  `5335` behind Pi-hole)
- That's it. GeoIP databases fetch themselves (see below to use MaxMind instead).

## Quick start

```bash
git clone https://github.com/YOURNAME/dns-geo-mapper.git
cd dns-geo-mapper
cp .env.example .env
nano .env            # set PIHOLE_PASSWORD at minimum
docker compose up -d --build
```

Open **http://<host-ip>:8088**. Within minutes of live traffic the map starts
filling in.

### Pi-hole side

Nothing to configure — the app authenticates with your web UI password via
`POST /api/auth` and polls `GET /api/queries`. Use a dedicated API-only
approach if you prefer: any valid web password works.

### Resolver side

Point `UNBOUND_HOST` / `UNBOUND_PORT` at anything speaking DNS. For a typical
Unbound forwarding config listening on `5335`:

```
server:
    interface: 127.0.0.1
    port: 5335
```

If Unbound runs on the host (not in a container), make sure it listens on an
interface the container can reach.

## Configuration (env vars)

| Variable            | Default                 | Purpose |
|---------------------|-------------------------|---------|
| `PIHOLE_PASSWORD`   | *(required)*            | Pi-hole v6 web password |
| `PIHOLE_URL`        | `http://192.168.1.100`  | Base URL of your Pi-hole |
| `UNBOUND_HOST`      | `192.168.1.100`         | DNS server used for resolutions |
| `UNBOUND_PORT`      | `5335`                  | DNS port of that server |
| `POLL_INTERVAL`     | `60`                    | Seconds between Pi-hole polls (min 15) |
| `RESOLVE_TTL_DAYS`  | `7`                     | Re-resolve domains older than N days |
| `LISTEN_PORT`       | `8088`                  | Web UI / API port |
| `HOME_LAT/HOME_LON`| `0.0`                   | Your location — draws the HOME marker |
| `GEOLITE_DB`        | *(unset)*               | Path to a MaxMind GeoLite2-City mmdb |
| `GEOLITE_ASN_DB`    | *(unset)*               | Path to a GeoLite2-ASN mmdb |
| `DATA_DIR`          | `/data`                 | SQLite lives here (mount a volume!) |

### Using MaxMind GeoLite2 instead of DB-IP

Without env vars the app auto-downloads the free [DB-IP Lite](https://db-ip.com/db/lite.php)
City and ASN databases each month. If you prefer MaxMind's GeoLite2 (free
account required):

1. Sign up at <https://www.maxmind.com/en/geolite2/signup>
2. Download `GeoLite2-City.mmdb` and `GeoLite2-ASN.mmdb`
3. Drop them in `./data/geo/` and set:

```yaml
environment:
  GEOLITE_DB: /data/geo/GeoLite2-City.mmdb
  GEOLITE_ASN_DB: /data/geo/GeoLite2-ASN.mmdb
```

## Security

This app has **no authentication** — it exposes your LAN's DNS browsing history.
Bind it to your LAN only and do not port-forward it. To restrict further,
publish the port on a specific interface:

```yaml
ports:
  - "192.168.1.10:8088:8088"
```

Put it behind a reverse proxy with auth (or a VPN like WireGuard/Tailscale) if
you want remote access.

## API

All JSON, consumed by the bundled UI but handy for your own tooling:

| Endpoint | Description |
|----------|-------------|
| `/healthz` | DB writability + Pi-hole reachability |
| `/api/map?range=24h&client=` | Geo points with counts, domains, clients |
| `/api/top?range=&limit=` | Top domains in window |
| `/api/stats?range=` | Top countries/ASNs/devices |
| `/api/timeseries?range=` | Bucketed query volume |
| `/api/ipinfo?ip=` | Full dossier for one destination IP |
| `/api/recent?limit=` | Latest queries |
| `/api/status` | Row counts, queue depth, geo db state |

Ranges: `1h`, `24h`, `7d`, `30d`, `all`.

## How it works

```
LAN devices → Pi-hole (FTL) → Unbound → internet
                  │
                  ▼  REST poll (60s)
          ┌───────────────────┐
          │   geo-mapper      │  resolve new domains via Unbound:5335
          │  FastAPI+SQLite   │  geoip lookup in local MMDB
          │  poller·resolvers │  threat feeds (Feodo/Threatfox, 12h)
          └───────────────────┘
                  │
                  ▼
        Leaflet dark map @ :8088
```

- Raw queries are aggregated per domain+client+hour after 30 days
- Unresolvable/no-geo domains get exponential-backoff retries (10 min → 24 h max)
- Local/special domains (`.local`, `.lan`, `home.arpa`, PTR, single-label) skipped

## FAQ

**Why don't markers sit exactly on the real server?**
IP geolocation is registration-based. Country-level is reliable; city-level is
best-effort. Anycast CDNs (Cloudflare etc.) pin wherever the provider registers
the IP, not the PoP you hit.

**Does it see HTTPS traffic content?**
No. This is DNS-metadata only — which domains were asked for, by which device.

**Where's my historical data?**
It starts learning from install time. (Backfilling from Pi-hole's own
`pihole-FTL.db` is a possible contribution!)

## License

MIT — see [LICENSE](LICENSE).

---

*Disclaimer: This project was vibe-coded with AI assistance. It works for my home
network but hasn't been battle-tested across many environments. PRs and issue
reports welcome!*
