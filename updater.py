"""Entrypoint: runs an initial sync, then re-syncs on every Docker container start/die event."""
import time
import docker

from sync import sync_networks

if __name__ == "__main__":
    client = docker.from_env()

    sync_networks(client)
    print("Continuous engine initialized. Listening for Docker daemon network changes...")

    for event in client.events(decode=True):
        if event.get("Type") == "container" and event.get("Action") in ["start", "die"]:
            # Small cooldown sleep allows network interface interfaces to establish IPs
            time.sleep(60)
            sync_networks(client)
