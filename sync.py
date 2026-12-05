"""Orchestrates one full sync cycle: Docker discovery -> NPM proxy sync -> Pi-hole DNS -> dashboard."""
import npm_client
import pihole
from config import NPM_IP
from dashboard import generate_dashboard_html


def sync_networks(docker_client):
    print("\n--- Starting Full Sync Cycle ---")
    token = npm_client.get_token()
    if not token:
        print("Skipping NPM Sync: Unable to authenticate with Nginx Proxy Manager API.")

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    existing_proxies = npm_client.get_current_proxies(token) if token else []

    dns_records = {}
    active_domains = []
    dashboard_services = []

    # 1. Parse Docker Containers for target labels
    for container in docker_client.containers.list():
        labels = container.labels
        domain = labels.get("npm.domain")
        port = labels.get("npm.port")

        if not (domain and port):
            continue

        active_domains.append(domain)

        # Map DNS to Nginx Proxy Manager's landing IP so traffic filters through proxy first
        dns_records[domain] = NPM_IP

        # Determine container internal network IP address
        networks = container.attrs["NetworkSettings"]["Networks"]
        # Fallback to the first network found if multiple exist
        net_name = list(networks.keys())[0]
        container_ip = networks[net_name]["IPAddress"]

        if not container_ip:
            print(f"Skipping {domain}: Container has no valid internal IP (yet).")
            continue

        scheme = npm_client.get_forward_scheme(labels)
        print(f"Active Label Target: {domain} -> Routing to {container_ip}:{port} via {scheme}")

        # Collect metadata for Dashboard
        external_scheme = labels.get("npm.external_scheme") or "http"
        service_name = labels.get("dashboard.name") or labels.get("homepage.name") or container.name.replace("-", " ").replace("_", " ").title()
        service_icon = labels.get("dashboard.icon") or labels.get("homepage.icon") or ""
        service_group = labels.get("dashboard.group") or labels.get("homepage.group") or "General"
        service_desc = labels.get("dashboard.description") or labels.get("homepage.description") or ""

        dashboard_services.append({
            "name": service_name,
            "domain": domain,
            "url": f"{external_scheme}://{domain}",
            "icon": service_icon.lower().strip(),
            "group": service_group,
            "description": service_desc
        })

        # Manage NPM Rule Mapping via API
        if token:
            npm_client.sync_proxy_host(headers, existing_proxies, domain, container_ip, port, labels, scheme)

    # 2. Prune old NPM configuration rules for dead containers
    if token:
        npm_client.prune_stale_hosts(headers, existing_proxies, active_domains)

    # 3. Rewrite Pi-hole Local File Records
    pihole.write_dns_records(docker_client, dns_records)

    # 4. Refresh Dashboard HTML
    try:
        generate_dashboard_html(dashboard_services)
        print("Dashboard has been updated.")
    except Exception as e:
        print(f"Error generating dashboard HTML: {e}")
