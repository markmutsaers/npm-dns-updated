"""Nginx Proxy Manager API client: auth, proxy-host CRUD, and per-container label resolution."""
import requests

from config import (
    NPM_API_URL,
    NPM_USER,
    NPM_PASS,
    NPM_DEFAULT_CERTIFICATE_ID,
    NPM_PRESERVED_FIELDS,
    NPM_MANAGED_FIELDS,
    LOCAL_CERT_NICE_NAME_PREFIX,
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


def wants_local_cert(labels):
    """True when the container asks for a certificate from the local CA (npm.local_cert=true)."""
    return parse_bool_label(labels.get("npm.local_cert"))


def get_certificates(headers):
    """Fetches all certificates configured in NPM (meta.certificate included, private keys never)."""
    try:
        res = requests.get(f"{NPM_API_URL}/nginx/certificates", headers=headers, timeout=5)
        if res.status_code == 200:
            return res.json()
    except Exception as e:
        print(f"Failed to fetch NPM certificates: {e}")
    return []


def ensure_local_certificate(headers, existing_certs, domain, cert_pem, key_pem):
    """Makes sure NPM holds cert_pem for domain as a custom certificate owned by this script.

    Returns (certificate_id, replaced): certificate_id is 0 on failure; replaced is True when an
    existing NPM certificate got new contents. NPM writes uploaded files to disk but does not reload
    nginx, so the caller must then re-save the proxy host to make nginx serve the new certificate.
    """
    nice_name = f"{LOCAL_CERT_NICE_NAME_PREFIX}{domain}"
    match = next((c for c in existing_certs if c.get("provider") == "other" and c.get("nice_name") == nice_name), None)

    if match and (match.get("meta") or {}).get("certificate", "").strip() == cert_pem.strip():
        return match["id"], False

    if match:
        cert_id = match["id"]
    else:
        res = requests.post(
            f"{NPM_API_URL}/nginx/certificates",
            json={"provider": "other", "nice_name": nice_name, "domain_names": [domain]},
            headers=headers, timeout=10,
        )
        if res.status_code not in (200, 201):
            print(f"Failed to create NPM certificate for {domain}: {res.status_code} {res.text}")
            return 0, False
        cert_id = res.json()["id"]
        existing_certs.append(res.json())

    files = {
        "certificate": ("fullchain.pem", cert_pem, "application/x-pem-file"),
        "certificate_key": ("privkey.pem", key_pem, "application/x-pem-file"),
    }
    res = requests.post(f"{NPM_API_URL}/nginx/certificates/{cert_id}/upload", files=files, headers=headers, timeout=15)
    if res.status_code != 200:
        print(f"Failed to upload local certificate for {domain} (NPM cert {cert_id}): {res.status_code} {res.text}")
        return (cert_id if match else 0), False
    print(f"{'Updated' if match else 'Created'} NPM certificate ID {cert_id} for {domain} (local CA)")
    return cert_id, bool(match)


def prune_local_certificates(headers, existing_certs, active_local_cert_domains, existing_proxies):
    """Deletes local-CA certificates this script created for domains no longer requesting one, once no host uses them."""
    in_use = {p.get("certificate_id") for p in existing_proxies}
    for cert in existing_certs:
        name = cert.get("nice_name") or ""
        if cert.get("provider") != "other" or not name.startswith(LOCAL_CERT_NICE_NAME_PREFIX):
            continue
        if name[len(LOCAL_CERT_NICE_NAME_PREFIX):] in active_local_cert_domains or cert["id"] in in_use:
            continue
        res = requests.delete(f"{NPM_API_URL}/nginx/certificates/{cert['id']}", headers=headers, timeout=10)
        if res.status_code == 200:
            print(f"Pruned unused local certificate ID {cert['id']} ({name})")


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


def sync_proxy_host(headers, existing_proxies, domain, container_ip, port, labels, scheme, local_cert_id=0, force_update=False):
    """Creates or updates the NPM proxy host for one container, given its resolved labels.

    local_cert_id, when set, is the NPM certificate issued by the local CA; it implies force-SSL
    and wins over NPM_DEFAULT_CERTIFICATE_ID (an explicit npm.certificate_id label still wins over it).
    force_update re-saves an existing host even if nothing drifted, which makes NPM regenerate its
    config and reload nginx (needed after a certificate's contents were replaced).
    """
    match = next((p for p in existing_proxies if domain in p.get("domain_names", [])), None)

    force_ssl = parse_bool_label(labels.get("npm.force_ssl")) or bool(local_cert_id)
    if (labels.get("npm.certificate_id") or "").strip().isdigit() or not local_cert_id:
        certificate_id = get_certificate_id(labels)
    else:
        certificate_id = local_cert_id
    managed_fields = {
        "forward_host": container_ip,
        "forward_port": int(port),
        "forward_scheme": scheme,
        "block_exploits": 1,
        "allow_websocket_upgrade": 1,
        "ssl_forced": 1 if force_ssl else 0,
        "certificate_id": certificate_id if force_ssl else 0,
        "advanced_config": build_advanced_config(labels, scheme, domain),
    }

    if match:
        # Start from the existing record so fields this script doesn't manage
        # (access lists, caching, HSTS, ...) survive the update untouched.
        payload = {k: match[k] for k in NPM_PRESERVED_FIELDS if k in match}
        if payload.get("locations") is None:
            payload["locations"] = []
        payload["domain_names"] = [domain]
        payload.update(managed_fields)

        if force_update or any(match.get(k) != v for k, v in managed_fields.items()):
            resp = requests.put(f"{NPM_API_URL}/nginx/proxy-hosts/{match['id']}", json=payload, headers=headers, timeout=5)
            try:
                resp.raise_for_status()
                print(f"Updated NPM Proxy Host ID {match['id']} for {domain}")
            except requests.HTTPError:
                print(f"Failed to update {domain}: {resp.status_code} {resp.text}")
    else:
        # Create completely new Proxy Rule
        payload = {"domain_names": [domain], **managed_fields}
        resp = requests.post(f"{NPM_API_URL}/nginx/proxy-hosts", json=payload, headers=headers, timeout=5)
        if resp.status_code in (200, 201):
            print(f"Created brand new NPM Proxy Host entry for {domain}")
            existing_proxies.append(resp.json())
        else:
            print(f"Failed to create {domain}: {resp.status_code} {resp.text}")


def prune_stale_hosts(headers, existing_proxies, active_domains):
    """Deletes NPM proxy hosts for .local domains no longer seen on any running container."""
    for proxy in existing_proxies:
        for domain in proxy.get("domain_names", []):
            # If a proxy host points to a local domain we no longer see tagged, delete it
            if domain.endswith(".local") and domain not in active_domains:
                requests.delete(f"{NPM_API_URL}/nginx/proxy-hosts/{proxy['id']}", headers=headers, timeout=5)
                print(f"Pruned dead NPM Proxy entry ID {proxy['id']} ({domain})")
