"""Constants for the Golmar Local integration."""
from __future__ import annotations

DOMAIN = "golmar_local"

CONF_HOST = "host"
CONF_PORT = "port"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_TOKEN = "token"

DEFAULT_HOST = "homeassistant.local"
DEFAULT_PORT = 8099
DEFAULT_SCAN_INTERVAL = 3  # seconds; the call window is short, so poll fast

# Snapshot fetch tuning (the call event arrives ~0.3 s before the upload ends).
SNAPSHOT_INITIAL_DELAY = 2.0
SNAPSHOT_RETRIES = 6
SNAPSHOT_RETRY_DELAY = 1.0
SNAPSHOT_MIN_BYTES = 2000

MANUFACTURER = "Golmar / Quvii (local cloud)"
MODEL = "ART4HW / G2Call+"

EVENT_RING = "ring"
