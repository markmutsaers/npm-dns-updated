"""Writes Pi-hole's local DNS records and reloads its resolver."""
from config import CUSTOM_LIST_PATH, PIHOLE_CONTAINER_NAME
from fsutil import atomic_write


def write_dns_records(docker_client, dns_records):
    """Rewrites Pi-hole's custom.list from the given {domain: ip} map and signals a reload."""
    try:
        content = "".join(f"{ip} {domain}\n" for domain, ip in dns_records.items())
        atomic_write(CUSTOM_LIST_PATH, content)
        print("Pi-hole custom.list saved.")

        # Signal Pi-hole to reload
        pihole_container = docker_client.containers.get(PIHOLE_CONTAINER_NAME)
        pihole_container.exec_run("pihole restartdns reload")
        print("Pi-hole DNS cache flushed and reloaded.")
    except Exception as e:
        print(f"Error during Pi-hole local DNS write process: {e}")
