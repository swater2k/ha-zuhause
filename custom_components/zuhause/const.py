from __future__ import annotations

from typing import Final

DOMAIN: Final = "zuhause"
NAME: Final = "Läuft’s?"

CONF_REFRESH_TOKEN: Final = "refresh_token"
CONF_CODE: Final = "code"
CONF_SCAN_INTERVAL: Final = "scan_interval"

DEFAULT_SCAN_INTERVAL: Final = 30
MIN_SCAN_INTERVAL: Final = 15
MAX_SCAN_INTERVAL: Final = 300

# Die Haus-API gibt diese Rolle einer gekoppelten Integration.
ROLE_INTEGRATION: Final = "integration"

STATES: Final = ["gruen", "gelb", "rot", "unbekannt"]

EVENT_REPORT_CREATED: Final = "zuhause_report_created"
EVENT_REPORT_RESOLVED: Final = "zuhause_report_resolved"
