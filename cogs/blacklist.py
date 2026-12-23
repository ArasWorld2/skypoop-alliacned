"""Shared blacklists: request, CEO review, airline ban decisions."""
import asyncio
import json
import re
import shutil
import time

import discord
from discord import app_commands
from discord.ext import commands

import config
import roblox_api
from cogs.airlines import SKYTEAM, ensure_channel
from ui import (AMBER, GREEN, NO_PINGS, RED, SafeModal, card, clip, is_ceo, is_staff, log, reply,
                text_field)

MAX_FILES = 10
MAX_BYTES = 10 * 1024 * 1024
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def evidence_dir(bid: int):
    return config.DATA_DIR / "evidence" / str(bid)


def details(row) -> list[str]:
    ids = "\n".join(f"<@{i}> (`{i}`)" for i in json.loads(row["user_ids"]))
    return [
        f"**User ID(s):**\n{ids}\n**Roblox Username(s):** {clip(row['roblox'], 400)}",
        f"**Reason:**\n{clip(row['reason'], 900)}",
        f"**Evidence:**\n{clip(row['evidence'] or 'See attached images', 700)}",
        f"**Why it involves SkyTeam:**\n{clip(row['why'], 600)}",
    ]


async def send_evidence(channel, bid: int):
    """Post stored images, split so no single upload is over the size limit."""
    folder = evidence_dir(bid)
    batches, size = [[]], 0
    for path in sorted(folder.glob("*")) if folder.exists() else []:
        if batches[-1] and size + path.stat().st_size > MAX_BYTES:
            batches.append([])
            size = 0
        batches[-1].append(path)
        size += path.stat().st_size
    for batch in filter(None, batches):
        view = discord.ui.LayoutView(timeout=None)
        view.add_item(discord.ui.TextDisplay(f"**Evidence for blacklist #{bid}**"))
        view.add_item(discord.ui.MediaGallery(
            *(discord.MediaGalleryItem(f"attachment://{p.name}") for p in batch)))
        await channel.send(view=view, files=[discord.File(p, filename=p.name) for p in batch])


class RequestModal(SafeModal):
    def __init__(self, cog, direct: bool):
        super().__init__(title="Issue blacklist" if direct else "Blacklist request")
        self.cog, self.direct = cog, direct
        self.fields = {}
        for key, spec in {
            "user_ids": text_field("User ID(s)", limit=420, hint="Discord IDs, separated by spaces or commas"),
            "roblox": text_field("Roblox Username(s)", limit=300),
            "reason": text_field("Reason", paragraph=True, limit=800),
            "evidence": text_field("Evidence", paragraph=True, required=False, limit=600,
                                   hint="Links or description. You can attach images after this form."),
            "why": text_field("Why do you think this involves SkyTeam?", paragraph=True,
                              required=not direct, limit=500),
        }.items():
            self.add_item(spec[0])
            self.fields[key] = spec[1]

    async def on_submit(self, interaction):
        data = {k: v.value.strip() for k, v in self.fields.items()}
        ids = list(dict.fromkeys(re.findall(r"(?<!\d)\d{17,20}(?!\d)", data["user_ids"])))
        if not ids or len(ids) > 20:
            return await reply(interaction, "Enter between 1 and 20 valid Discord user IDs, then run "
                                            "the command again.", RED)
        data["user_ids"] = json.dumps([int(i) for i in ids])
        draft = Draft(self.cog, data, self.direct, interaction)
        await interaction.response.send_message(view=draft, ephemeral=True)


class ImageModal(SafeModal):
    def __init__(self, draft):
        super().__init__(title="Attach evidence images")
        self.draft = draft
        self.upload = discord.ui.FileUpload(min_values=1, max_values=MAX_FILES)
        self.add_item(discord.ui.Label(text="Images (max 10 MB each)", component=self.upload))

    async def on_submit(self, interaction):
        await interaction.response.defer()
        skipped = 0
        for file in self.upload.values:
            ok = file.filename.lower().endswith(IMAGE_TYPES) and file.size <= MAX_BYTES
            if not ok or len(self.draft.files) >= MAX_FILES:
                skipped += 1
                continue
            ext = "." + file.filename.rsplit(".", 1)[1].lower()
            self.draft.files.append((ext, await file.read()))  # upload links expire, so keep the bytes
        self.draft.render(f"Skipped {skipped} file(s)." if skipped else "")
        await interaction.edit_original_response(view=self.draft)


class Draft(discord.ui.LayoutView):
    """Private step after the form: attach images, then send."""

    def __init__(self, cog, data, direct, interaction):
        super().__init__(timeout=900)
        self.cog, self.data, self.direct = cog, data, direct
        self.files, self.done = [], False
        self.origin = interaction.guild
        self.render()

    def render(self, warning: str = ""):
        self.clear_items()
        add = discord.ui.Button(label="Add images", disabled=len(self.files) >= MAX_FILES)
