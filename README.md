# npm-dns-updated

A small daemon that watches the local Docker daemon and keeps three things in sync with running containers, purely from Docker labels:

- **Nginx Proxy Manager (NPM)** — creates/updates/prunes reverse-proxy hosts
- **Pi-hole** — writes local DNS records so container domains resolve to the NPM host
- **A static dashboard** — regenerates an `index.html` with live online/offline badges per service

No database, no separate config file — a container's labels are the source of truth.

## How it works

On startup, every time a container starts or dies (after a 60s cooldown to let its network interface settle), and once every `RESYNC_INTERVAL_SECONDS` (default 24h, so local certificates renew without container events), the daemon runs a full sync cycle:

1. Authenticate to the NPM API.
2. List all running containers; for each one that carries `npm.domain` + `npm.port`, resolve its internal container IP and create or update the matching NPM proxy host. Containers with `npm.local_cert=true` first get a certificate from the [local CA](#local-certificates-npmlocal_cert) uploaded to NPM.
3. Prune NPM proxy hosts whose domain ends in `.local` and is no longer seen on any running container (non-`.local` domains are left alone, as a safety net against pruning manually-managed entries).
4. Rewrite Pi-hole's `custom.list` (mapping every active domain to the NPM host's LAN IP) and trigger a DNS reload.
5. Regenerate the dashboard HTML, health-checking every discovered service concurrently.

## Project layout

| File | Responsibility |
|---|---|
| [updater.py](updater.py) | Entrypoint: creates the Docker client, runs the initial sync, then listens for `start`/`die` events |
| [sync.py](sync.py) | Orchestrates one sync cycle: walks containers and calls into the modules below |
| [npm_client.py](npm_client.py) | Nginx Proxy Manager API client — auth, fetch/create/update/prune proxy hosts and local-CA certificates, label resolution |
| [local_ca.py](local_ca.py) | Local root CA (name-constrained to `.local`) + per-domain leaf certificate issuing/renewal for `npm.local_cert` |
| [pihole.py](pihole.py) | Writes Pi-hole's `custom.list` and triggers a DNS reload |
| [dashboard.py](dashboard.py) | Concurrent service health checks + dashboard HTML rendering |
| [favicon.py](favicon.py) | The dashboard favicon, written as `favicon.svg` and `favicon.ico` next to the dashboard HTML (ICO drawn in pure Python from the same shapes) |
| [icons.py](icons.py) | Resolves `dashboard.icon` slugs to locally cached icon files (downloads on first use) |
| [config.py](config.py) | All environment-driven configuration in one place |
| [fsutil.py](fsutil.py) | Shared atomic-write helper (text or bytes) used by `pihole.py`, `dashboard.py` and `icons.py` |

## Container labels

Set these as Docker labels on any container you want proxied/tracked. Only `npm.domain` and `npm.port` are required — a container without both is ignored entirely.

| Label | Required | Default | Effect |
|---|---|---|---|
| `npm.domain` | Yes | — | Domain to route to this container (also becomes its Pi-hole DNS record) |
| `npm.port` | Yes | — | Container port NPM should forward to |
| `npm.scheme` (or legacy `npm.protocol`) | No | `http` | Forward scheme NPM uses to reach the container (`http` or `https`) |
| `npm.force_ssl` | No | `false` | Forces HTTPS for the public-facing NPM host (`ssl_forced`). Requires a certificate — see [Force SSL](#force-ssl--certificates) below |
| `npm.local_cert` | No | `false` | Issues a certificate for `npm.domain` from the local CA, uploads it to NPM, attaches it and forces HTTPS (implies `npm.force_ssl`). See [Local certificates](#local-certificates-npmlocal_cert) |
| `npm.certificate_id` | No | `NPM_DEFAULT_CERTIFICATE_ID` env var | Overrides which NPM certificate ID is attached when `npm.force_ssl=true` (also wins over `npm.local_cert`) |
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

Boolean labels (`npm.force_ssl`, `npm.local_cert`, `npm.ignore_ssl_verify`) accept `true`/`1`/`yes`/`on` (case-insensitive); anything else is treated as `false`.

### Force SSL & certificates

`npm.force_ssl=true` only secures a host if NPM actually has a certificate to serve. Apart from [`npm.local_cert`](#local-certificates-npmlocal_cert), this script does **not** provision certificates (no Let's Encrypt/ACME automation) — it only attaches an existing certificate ID to the proxy host:

- Set `NPM_DEFAULT_CERTIFICATE_ID` (see below) to a certificate you've already created in NPM, e.g. a self-signed or internal-CA wildcard cert covering your `.local` domains (Let's Encrypt can't issue for non-public domains).
- Individual containers can override it with their own `npm.certificate_id` label if they need a different certificate.
- If `npm.force_ssl=true` and no valid certificate resolves, NPM will force HTTPS with nothing to serve it — this breaks the site rather than securing it, so test on a low-stakes service first.

### Local certificates (`npm.local_cert`)

For `.local` domains no public CA will issue a certificate, so the daemon can act as its own small CA:

- On first use it creates a root CA (`ca.key` + `ca.crt`, EC P-256, valid 10 years) in `LOCAL_CA_DIR` (`/data/local-ca`). **Persist that directory** — if it's lost, a new root is generated and every device has to trust it again.
- The root carries a critical **name constraint** (`LOCAL_CA_PERMITTED_DOMAINS`, default `local`): clients refuse any certificate it signs for names outside `.local`, so trusting it can't be abused to impersonate public sites even if the key leaks.
- Per domain it issues a leaf certificate (valid 397 days, cached in `certs/`) and renews it automatically 30 days before expiry — renewal happens on the next sync, and the periodic resync guarantees there is one at least daily.
- It uploads the leaf to NPM as a custom certificate named `local-ca: <domain>`, re-uploading only when the PEM in NPM differs, and attaches it to the proxy host with `ssl_forced` on. NPM does not reload nginx after a certificate upload, so after replacing an existing certificate (renewal) the proxy host is re-saved to force the reload.
- Certificates named `local-ca: …` whose domain no longer asks for one, and that no proxy host uses any more, are deleted from NPM. Certificates with any other name are never touched.
- The root certificate is published next to the dashboard as `local-ca.crt` (e.g. `http://dashboard.local/local-ca.crt`). **Install it as a trusted root on each device** (macOS Keychain → "Always Trust"; iOS: install profile, then Settings → General → About → Certificate Trust Settings; Android: Settings → Security → Install certificate → CA certificate; Windows: "Trusted Root Certification Authorities"; Firefox uses its own store unless `security.enterprise_roots.enabled` is on).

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
| `LOCAL_CA_DIR` | `/data/local-ca` | Where the local CA and issued leaf certificates are stored — mount a persistent volume |
| `LOCAL_CA_NAME` | `Homelab Local CA` | Common name of the local root CA (only used when it's first created) |
| `LOCAL_CA_PERMITTED_DOMAINS` | `local` | Comma-separated DNS name constraints for the root CA (only used when it's first created; empty = unconstrained, not recommended) |
| `RESYNC_INTERVAL_SECONDS` | `86400` | Interval of the periodic full sync (`0` disables it) |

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
      - /opt/docker/disk/npm-dns-updated:/data   # local CA for npm.local_cert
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

### Example: HTTPS-only app with a certificate from the local CA

```yaml
labels:
  - "npm.domain=vaultwarden.local"
  - "npm.port=80"
  - "npm.scheme=http"            # the container itself serves plain HTTP
  - "npm.local_cert=true"        # local-CA cert for vaultwarden.local, HTTPS forced
  - "npm.external_scheme=https"  # dashboard card links to https://
```

## Known limitations

- **Single network per container**: if a container is attached to multiple Docker networks, the script picks whichever one Docker's API returns first — there's no label to pin a specific network.
- **No event-stream reconnect**: the Docker event listener has no retry/backoff; a Docker daemon restart stops the sync loop until the container itself is restarted.
- **Pruning is `.local`-only**: proxy hosts for other domains are never auto-deleted, even if their container disappears.
- **Health checks hit live URLs every cycle**: `check_service_status` does a real GET against each service's external URL (with TLS verification disabled) on every sync — fine for LAN services, potentially noisy against public/rate-limited endpoints.
