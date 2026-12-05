# npm-dns-updated

A small daemon that watches the local Docker daemon and keeps three things in sync with running containers, purely from Docker labels:

- **Nginx Proxy Manager (NPM)** — creates/updates/prunes reverse-proxy hosts
- **Pi-hole** — writes local DNS records so container domains resolve to the NPM host
- **A static dashboard** — regenerates an `index.html` with live online/offline badges per service

No database, no separate config file — a container's labels are the source of truth.

## How it works

On startup, and again every time a container starts or dies (after a 60s cooldown to let its network interface settle), the daemon runs a full sync cycle:

1. Authenticate to the NPM API.
2. List all running containers; for each one that carries `npm.domain` + `npm.port`, resolve its internal container IP and create or update the matching NPM proxy host.
3. Prune NPM proxy hosts whose domain ends in `.local` and is no longer seen on any running container (non-`.local` domains are left alone, as a safety net against pruning manually-managed entries).
4. Rewrite Pi-hole's `custom.list` (mapping every active domain to the NPM host's LAN IP) and trigger a DNS reload.
5. Regenerate the dashboard HTML, health-checking every discovered service concurrently.

## Project layout

| File | Responsibility |
|---|---|
| [updater.py](updater.py) | Entrypoint: creates the Docker client, runs the initial sync, then listens for `start`/`die` events |
| [sync.py](sync.py) | Orchestrates one sync cycle: walks containers and calls into the modules below |
| [npm_client.py](npm_client.py) | Nginx Proxy Manager API client — auth, fetch/create/update/prune proxy hosts, label resolution |
| [pihole.py](pihole.py) | Writes Pi-hole's `custom.list` and triggers a DNS reload |
| [dashboard.py](dashboard.py) | Concurrent service health checks + dashboard HTML rendering |
| [config.py](config.py) | All environment-driven configuration in one place |
| [icons.py](icons.py) | Resolves `dashboard.icon` slugs to locally cached icon files (downloads on first use) |
| [fsutil.py](fsutil.py) | Shared atomic-write helper (text or bytes) used by `pihole.py`, `dashboard.py` and `icons.py` |

## Container labels

Set these as Docker labels on any container you want proxied/tracked. Only `npm.domain` and `npm.port` are required — a container without both is ignored entirely.

| Label | Required | Default | Effect |
|---|---|---|---|
| `npm.domain` | Yes | — | Domain to route to this container (also becomes its Pi-hole DNS record) |
| `npm.port` | Yes | — | Container port NPM should forward to |
| `npm.scheme` (or legacy `npm.protocol`) | No | `http` | Forward scheme NPM uses to reach the container (`http` or `https`) |
| `npm.force_ssl` | No | `false` | Forces HTTPS for the public-facing NPM host (`ssl_forced`). Requires a certificate — see [Force SSL](#force-ssl--certificates) below |
| `npm.certificate_id` | No | `NPM_DEFAULT_CERTIFICATE_ID` env var | Overrides which NPM certificate ID is attached when `npm.force_ssl=true` |
| `npm.ignore_ssl_verify` | No | `false` | Adds `proxy_ssl_verify off;` to the host's advanced Nginx config — for containers serving self-signed HTTPS on the backend. Only applies when `npm.scheme=https` |
| `npm.external_scheme` | No | `http` | Scheme used for the dashboard card's link (`http://` or `https://` + domain) |
| `dashboard.name` (or `homepage.name`) | No | container name, title-cased | Display name on the dashboard |
| `dashboard.icon` (or `homepage.icon`) | No | — | Icon slug for the dashboard card — a [selfh.st icons](https://selfh.st/icons/) reference (e.g. `home-assistant`), falling back to a [Simple Icons](https://simpleicons.org/) slug. Downloaded once and cached locally — see [Dashboard icons](#dashboard-icons) |
| `dashboard.group` (or `homepage.group`) | No | `General` | Dashboard grouping/section |
| `dashboard.description` (or `homepage.description`) | No | — | Short description shown on the dashboard card |

### Dashboard icons

Icons are resolved by [icons.py](icons.py) at render time and cached in an `icons/` directory next to the dashboard HTML (`/opt/docker/disk/dashboard/icons` with the compose example below), so the browser never hotlinks a CDN. For each slug the first hit wins:

1. a file already in `icons/` — `<slug>.svg`, `<slug>.png` or `<slug>.webp` (drop a file in yourself for a custom icon)
2. selfh.st icons SVG, then PNG, then WebP (via jsDelivr) — full-colour, broad self-hosted app coverage
3. Simple Icons SVG (cached as `si-<slug>.svg`) — monochrome, auto-inverted on the dark theme

Slugs must match `[a-z0-9-]` (anything else falls back to the 🔗 placeholder). A failed download is retried at most once an hour per file. To refresh an icon, delete its file from `icons/`.

Boolean labels (`npm.force_ssl`, `npm.ignore_ssl_verify`) accept `true`/`1`/`yes`/`on` (case-insensitive); anything else is treated as `false`.

### Force SSL & certificates

`npm.force_ssl=true` only secures a host if NPM actually has a certificate to serve. This script does **not** provision certificates (no Let's Encrypt/ACME automation) — it only attaches an existing certificate ID to the proxy host:

- Set `NPM_DEFAULT_CERTIFICATE_ID` (see below) to a certificate you've already created in NPM, e.g. a self-signed or internal-CA wildcard cert covering your `.local` domains (Let's Encrypt can't issue for non-public domains).
- Individual containers can override it with their own `npm.certificate_id` label if they need a different certificate.
- If `npm.force_ssl=true` and no valid certificate resolves, NPM will force HTTPS with nothing to serve it — this breaks the site rather than securing it, so test on a low-stakes service first.

### What the script preserves vs. manages

Updates to an existing NPM proxy host start from NPM's current record, not a blank payload — so anything configured manually in the NPM UI (access lists, caching, HSTS, `http2_support`, custom `locations`) survives. The script only ever owns and overwrites: `forward_host`, `forward_port`, `forward_scheme`, `ssl_forced`, `certificate_id`, `advanced_config`, `block_exploits`, `allow_websocket_upgrade`, and `domain_names`.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `PIHOLE_CONTAINER` | `pihole` | Container name of the Pi-hole instance to reload after DNS writes |
| `DASHBOARD_HTML_PATH` | `/www/dashboard/index.html` | Where the generated dashboard HTML is written |
| `NPM_API_URL` | `http://nginx-proxy-manager:81/api` | Nginx Proxy Manager API base URL |
| `NPM_USER` | `admin@example.com` | NPM API login |
| `NPM_PASS` | `changeme` | NPM API password |
| `NPM_IP` | `192.168.50.5` | LAN IP where NPM listens on 80/443 — this is what Pi-hole records point to |
| `NPM_DEFAULT_CERTIFICATE_ID` | `0` | NPM certificate ID attached to `npm.force_ssl=true` hosts unless overridden per-container (`0` = none) |

`CUSTOM_LIST_PATH` (Pi-hole's `custom.list` location) is currently hardcoded to `/etc/pihole/hosts/npm-dns-updated` rather than an env var — set the Pi-hole volume mount to match.

## Running it

Built from source via the included [Dockerfile](Dockerfile) (no published image). Needs read access to the Docker socket, a shared network with NPM/Pi-hole, and persistent volumes for the Pi-hole hosts directory and the dashboard output:

```yaml
services:
  npm-dns-updated:
    build: /opt/docker/src/git/npm-dns-updated/
    container_name: npm-dns-updated
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
      - /opt/docker/disk/pihole:/etc/pihole
      - /opt/docker/disk/dashboard:/www/dashboard
    environment:
      - PIHOLE_CONTAINER=pihole
      - NPM_API_URL=http://nginx-proxy-manager:81/api
      - NPM_USER=your-npm-admin@example.com
      - NPM_PASS=change-me
      - NPM_IP=192.168.50.5
      - DASHBOARD_HTML_PATH=/www/dashboard/index.html
      - NPM_DEFAULT_CERTIFICATE_ID=0
    networks:
      - docker_network
    restart: unless-stopped

networks:
  docker_network:
    external: true
```

> Real deployments should keep `NPM_USER`/`NPM_PASS` out of version control (e.g. an untracked `.env` file or Docker secret) rather than inline in a committed compose file.

### Example: a service behind forced SSL with a self-signed backend

```yaml
labels:
  - "npm.domain=unifi.local"
  - "npm.port=8443"
  - "npm.scheme=https"          # UniFi's controller only serves HTTPS
  - "npm.force_ssl=true"        # force HTTPS on the public NPM side too
  - "npm.ignore_ssl_verify=true" # UniFi's own cert on 8443 is self-signed
```

## Known limitations

- **Single network per container**: if a container is attached to multiple Docker networks, the script picks whichever one Docker's API returns first — there's no label to pin a specific network.
- **No event-stream reconnect**: the Docker event listener has no retry/backoff; a Docker daemon restart stops the sync loop until the container itself is restarted.
- **Pruning is `.local`-only**: proxy hosts for other domains are never auto-deleted, even if their container disappears.
- **Health checks hit live URLs every cycle**: `check_service_status` does a real GET against each service's external URL (with TLS verification disabled) on every sync — fine for LAN services, potentially noisy against public/rate-limited endpoints.
