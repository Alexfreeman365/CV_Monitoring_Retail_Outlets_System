import json
from pathlib import Path

# Local settings keep payment details and contact addresses out of Git.
_settings_path = Path(__file__).with_name("contacts.local.json")
_settings = json.loads(_settings_path.read_text(encoding="utf-8")) if _settings_path.is_file() else {}

CONTACT_EMAIL = _settings.get("CONTACT_EMAIL", "")
CONTACT_CARD = _settings.get("CONTACT_CARD", "")
