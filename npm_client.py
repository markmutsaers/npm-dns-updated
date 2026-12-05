"""Nginx Proxy Manager API client: auth, proxy-host CRUD, and per-container label resolution."""
import requests

from config import (
    NPM_API_URL,
    NPM_USER,
    NPM_PASS,
    NPM_DEFAULT_CERTIFICATE_ID,
    NPM_PRESERVED_FIELDS,
    NPM_MANAGED_FIELDS,
)


def get_token():
    """Authenticates with NPM API to retrieve a temporary bearer token."""
    try:
        url = f"{NPM_API_URL}/tokens"
        payload = {"identity": NPM_USER, "secret": NPM_PASS}
        res = requests.post(url, json=payload, timeout=5)
        if res.status_code in [200, 201]:
            return res.json().get("token")
    except Exception as e:
        print(f"NPM Token Auth Error: {e}")
    return None


def get_current_proxies(token):
    """Fetches all existing proxy hosts configured in NPM."""
    headers = {"Authorization": f"Bearer {token}"}
    try:
        res = requests.get(f"{NPM_API_URL}/nginx/proxy-hosts", headers=headers, timeout=5)
        if res.status_code == 200:
            return res.json()
    except Exception as e:
        print(f"Failed to fetch NPM proxies: {e}")
    return []


def get_forward_scheme(labels):
    """Returns the desired NPM forward scheme from container labels, defaulting to HTTP."""
    scheme = (labels.get("npm.scheme") or labels.get("npm.protocol") or "http").strip().lower()
    return scheme if scheme in {"http", "https"} else "http"


def parse_bool_label(value, default=False):
    """Interprets a container label value as a boolean flag."""
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def get_certificate_id(labels):
    """Resolves the NPM certificate ID to attach for a force-SSL host: per-container override, else the shared default."""
    override = (labels.get("npm.certificate_id") or "").strip()
    if override.isdigit():
        return int(override)
    try:
        return int(NPM_DEFAULT_CERTIFICATE_ID)
    except (TypeError, ValueError):
        return 0


def build_advanced_config(labels, scheme, domain):
    """Builds NPM's custom Nginx config snippet for this host from label toggles."""
    lines = []
    if parse_bool_label(labels.get("npm.ignore_ssl_verify")):
        if scheme == "https":
            lines.append("proxy_ssl_verify off;")
            lines.append("proxy_set_header Host $host;")
            lines.append("proxy_set_header X-Real-IP $remote_addr;")
            lines.append("proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;")
            lines.append("proxy_set_header X-Forwarded-Proto $scheme;")
            lines.append("proxy_buffering off;")
            lines.append("proxy_read_timeout 90s;")
        else:
            print(f"Warning: {domain} sets npm.ignore_ssl_verify but forward scheme is http; ignoring (no upstream TLS to skip verification on).")
    return "\n".join(lines)


def sync_proxy_host(headers, existing_proxies, domain, container_ip, port, labels, scheme):
    """Creates or updates the NPM proxy host for one container, given its resolved labels."""
    match = next((p for p in existing_proxies if domain in p.get("domain_names", [])), None)

    force_ssl = parse_bool_label(labels.get("npm.force_ssl"))
    managed_fields = {
        "forward_host": container_ip,
        "forward_port": int(port),
        "forward_scheme": scheme,
        "block_exploits": 1,
        "allow_websocket_upgrade": 1,
        "ssl_forced": 1 if force_ssl else 0,
        "certificate_id": get_certificate_id(labels) if force_ssl else 0,
        "advanced_config": build_advanced_config(labels, scheme, domain),
    }

    if match:
        # Start from the existing record so fields this script doesn't manage
        # (access lists, caching, HSTS, ...) survive the update untouched.
        payload = {k: match[k] for k in NPM_PRESERVED_FIELDS if k in match}
        payload["domain_names"] = [domain]
        payload.update(managed_fields)

        if any(match.get(k) != v for k, v in managed_fields.items()):
            requests.put(f"{NPM_API_URL}/nginx/proxy-hosts/{match['id']}", json=payload, headers=headers, timeout=5)
            print(f"Updated NPM Proxy Host ID {match['id']} for {domain}")
    else:
        # Create completely new Proxy Rule
        payload = {"domain_names": [domain], **managed_fields}
        requests.post(f"{NPM_API_URL}/nginx/proxy-hosts", json=payload, headers=headers, timeout=5)
        print(f"Created brand new NPM Proxy Host entry for {domain}")


def prune_stale_hosts(headers, existing_proxies, active_domains):
    """Deletes NPM proxy hosts for .local domains no longer seen on any running container."""
    for proxy in existing_proxies:
        for domain in proxy.get("domain_names", []):
            # If a proxy host points to a local domain we no longer see tagged, delete it
            if domain.endswith(".local") and domain not in active_domains:
                requests.delete(f"{NPM_API_URL}/nginx/proxy-hosts/{proxy['id']}", headers=headers, timeout=5)
                print(f"Pruned dead NPM Proxy entry ID {proxy['id']} ({domain})")
        if payload.get("locations") is None:
            payload["locations"] = []
