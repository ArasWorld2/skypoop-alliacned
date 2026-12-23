"""Roblox Open Cloud v2 Ban API + username resolution helpers."""
import re

import aiohttp

USERS_URL = "https://users.roblox.com/v1/usernames/users"
BAN_URL = "https://apis.roblox.com/cloud/v2/universes/{universe_id}/user-restrictions/{user_id}?updateMask=gameJoinRestriction"


def parse_usernames(raw: str) -> list[str]:
    """Split comma/space/newline-separated Roblox usernames."""
    parts = [p.strip().lstrip("@") for p in re.split(r"[\s,;]+", raw or "") if p.strip()]
    return list(dict.fromkeys(p for p in parts if 3 <= len(p) <= 20))[:20]


async def resolve_usernames(raw: str) -> tuple[list[tuple[str, int]], list[str]]:
    """Return ([(username, user_id), ...], [unresolved_names])."""
    names = parse_usernames(raw)
    if not names:
        return [], []
    async with aiohttp.ClientSession() as session:
        async with session.post(
            USERS_URL,
            json={"usernames": names, "excludeBannedUsers": False},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status != 200:
                return [], names
            data = await resp.json()
    found = {item["requestedUsername"].lower(): (item["name"], int(item["id"]))
             for item in data.get("data", [])}
    resolved = [found[n.lower()] for n in names if n.lower() in found]
    missing = [n for n in names if n.lower() not in found]
    return resolved, missing


async def ban_user(universe_id: str, api_key: str, user_id: int,
                   private_reason: str, display_reason: str) -> tuple[bool, str]:
    """Issue a permanent universe-level ban with alt-account detection enabled."""
    url = BAN_URL.format(universe_id=universe_id.strip(), user_id=user_id)
    payload = {
        "gameJoinRestriction": {
            "active": True,
            "privateReason": private_reason[:1000],
            "displayReason": display_reason[:400],
            "excludeAltAccounts": False,
        }
    }
    headers = {"x-api-key": api_key.strip(), "Content-Type": "application/json"}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.patch(
                url, json=payload, headers=headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if 200 <= resp.status < 300:
                    return True, ""
                body = (await resp.text())[:150]
                return False, f"HTTP {resp.status}: {body}"
    except aiohttp.ClientError as e:
        return False, str(e)
