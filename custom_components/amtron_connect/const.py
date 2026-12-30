"""Constants for the AMTRON Connect integration."""

from datetime import timedelta

DOMAIN = "amtron_connect"

CONF_UNIT_ID = "unit_id"

# MAC prefixes from evcc (omcci-mennekes template); keep in sync with "dhcp" in manifest.json.
MAC_PREFIXES = ("e0:ae:b2", "7c:70:bc:8")

DEFAULT_PORT = 502
DEFAULT_UNIT_ID = 1
SCAN_INTERVAL = timedelta(seconds=10)
