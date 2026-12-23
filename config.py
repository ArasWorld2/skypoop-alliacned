import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, required: bool = True) -> int:
    value = os.getenv(name, "").strip()
    if not value:
        if required:
            raise SystemExit(f"Missing environment variable: {name}")
        return 0
    if not value.isdigit():
        raise SystemExit(f"{name} must be a numeric Discord ID")
    return int(value)


TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
if not TOKEN:
    raise SystemExit("Missing environment variable: DISCORD_TOKEN")

MONGO_URI = os.getenv("MONGO_URI", "").strip()
if not MONGO_URI:
    raise SystemExit("Missing environment variable: MONGO_URI")

SKYTEAM_GUILD_ID = _int("SKYTEAM_GUILD_ID")
CEO_ROLE_ID = _int("CEO_ROLE_ID")
STAFF_ROLE_ID = _int("STAFF_ROLE_ID")
REQUESTS_CHANNEL_ID = _int("BLACKLIST_REQUESTS_CHANNEL_ID")
BLACKLISTS_CHANNEL_ID = _int("SKYTEAM_BLACKLISTS_CHANNEL_ID")
ENTRY_LOG_CHANNEL_ID = _int("ENTRY_LOG_CHANNEL_ID", required=False)
DATA_DIR = Path(os.getenv("DATA_DIR", "./data"))
AIRLINE_CHANNEL_NAME = "skyteam-bot"
