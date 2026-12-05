"""Environment-driven configuration shared across the updater's modules."""
import os

# Configurations
CUSTOM_LIST_PATH = "/etc/pihole/hosts/npm-dns-updated"
PIHOLE_CONTAINER_NAME = os.getenv("PIHOLE_CONTAINER", "pihole")
DASHBOARD_HTML_PATH = os.getenv("DASHBOARD_HTML_PATH", "/www/dashboard/index.html")

# Network Setup Configuration
NPM_API_URL = os.getenv("NPM_API_URL", "http://nginx-proxy-manager:81/api")
NPM_USER = os.getenv("NPM_USER", "admin@example.com")
NPM_PASS = os.getenv("NPM_PASS", "changeme")
NPM_IP = os.getenv("NPM_IP", "192.168.50.5")  # Host LAN IP where NPM listens on ports 80/443
NPM_DEFAULT_CERTIFICATE_ID = os.getenv("NPM_DEFAULT_CERTIFICATE_ID", "0")  # Cert (e.g. wildcard) applied to npm.force_ssl hosts unless overridden per-container

# Proxy host fields this script does not manage; preserved across updates so
# manual edits made in the NPM UI (access lists, caching, HSTS, ...) survive.
NPM_PRESERVED_FIELDS = ["access_list_id", "caching_enabled", "hsts_enabled", "hsts_subdomains", "http2_support", "meta", "locations"]
# Fields this script does manage; an update is triggered whenever any of these drift from NPM's current record.
NPM_MANAGED_FIELDS = ["forward_host", "forward_port", "forward_scheme", "ssl_forced", "certificate_id", "advanced_config", "block_exploits", "allow_websocket_upgrade"]

# Local CA for `npm.local_cert=true` containers (see local_ca.py)
LOCAL_CA_DIR = os.getenv("LOCAL_CA_DIR", "/data/local-ca")  # Persist this! Losing it means re-trusting a new root on every device
LOCAL_CA_NAME = os.getenv("LOCAL_CA_NAME", "Homelab Local CA")
LOCAL_CA_PERMITTED_DOMAINS = os.getenv("LOCAL_CA_PERMITTED_DOMAINS", "local")  # Comma-separated name constraints; empty = unconstrained
LOCAL_CERT_NICE_NAME_PREFIX = "local-ca: "  # NPM certificates with this prefix are owned (created/updated/pruned) by this script
RESYNC_INTERVAL_SECONDS = int(os.getenv("RESYNC_INTERVAL_SECONDS", "86400"))  # Periodic full sync, so local certs renew even without container events
