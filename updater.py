"""Entrypoint: runs an initial sync, then re-syncs on every Docker container start/die event."""
import threading
import time
import docker

from config import RESYNC_INTERVAL_SECONDS
from sync import sync_networks


def periodic_resync(client):
    """Full sync on a timer, so local certificates get renewed even when no container starts or dies."""
    while True:
        time.sleep(RESYNC_INTERVAL_SECONDS)
        try:
            sync_networks(client)
        except Exception as e:
            print(f"Periodic sync failed: {e}")

if __name__ == "__main__":
    client = docker.from_env()

    sync_networks(client)
    if RESYNC_INTERVAL_SECONDS > 0:
        threading.Thread(target=periodic_resync, args=(client,), daemon=True).start()
    print("Continuous engine initialized. Listening for Docker daemon network changes...")

    for event in client.events(decode=True):
        if event.get("Type") == "container" and event.get("Action") in ["start", "die"]:
            # Small cooldown sleep allows network interface interfaces to establish IPs
            time.sleep(60)
            sync_networks(client)
