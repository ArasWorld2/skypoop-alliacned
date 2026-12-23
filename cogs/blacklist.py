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
        send = discord.ui.Button(label="Issue now" if self.direct else "Submit request",
                                 style=discord.ButtonStyle.success)
        cancel = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.danger)
        add.callback, send.callback, cancel.callback = self.add_images, self.submit, self.cancel
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(f"## Almost done\nImages attached: **{len(self.files)}**\n{warning}"
                                   "\n-# This expires in 15 minutes."),
            discord.ui.ActionRow(add, send, cancel)))

    async def add_images(self, interaction):
        await interaction.response.send_modal(ImageModal(self))

    async def cancel(self, interaction):
        self.done = True
        self.stop()
        await interaction.response.edit_message(view=card("Cancelled."))

    async def submit(self, interaction):
        if self.direct and not is_ceo(interaction):
            return await reply(interaction, "Only the CEO can issue blacklists.", RED)
        if not self.data["evidence"] and not self.files:
            self.render("**Add evidence images first**, since the evidence box was empty.")
            return await interaction.response.edit_message(view=self)
        if self.done:
            return await interaction.response.defer()
        self.done = True
        self.stop()
        await interaction.response.edit_message(view=card("Sending…"))
        result = await self.cog.create(self, interaction.user)
        await interaction.edit_original_response(view=card(result))


class ReviewButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"bl:(?P<action>approve|deny):(?P<bid>\d+)"):
    def __init__(self, action: str, bid: int):
        self.action, self.bid = action, bid
        super().__init__(discord.ui.Button(
            label=action.title(), custom_id=f"bl:{action}:{bid}",
            style=discord.ButtonStyle.success if action == "approve" else discord.ButtonStyle.danger))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], int(match["bid"]))

    async def callback(self, interaction):
        if not is_ceo(interaction):
            return await reply(interaction, "Only the Chief Executive Officer can approve or deny.", RED)
        db = interaction.client.db
        status = "approved" if self.action == "approve" else "denied"
        cur = db.run("UPDATE blacklists SET status=?, decided_by=? WHERE id=? AND status='pending'",
                     status, interaction.user.id, self.bid)
        if not cur.rowcount:
            return await reply(interaction, "Already decided.", AMBER)
        row = db.one("SELECT * FROM blacklists WHERE id=?", self.bid)
        await interaction.response.edit_message(view=card(
            f"## Blacklist #{self.bid} {status}\nFrom {clip(row['origin'], 100)} • <@{row['requester_id']}>",
            *details(row), f"Decided by <@{interaction.user.id}>",
            colour=GREEN if status == "approved" else RED), allowed_mentions=NO_PINGS)
        if status == "approved":
            sent, failed = await interaction.client.get_cog("Blacklist").deliver(self.bid)
            text = f"Sent to {sent} airline(s)."
            if failed:
                text += f" Failed: {clip(', '.join(failed))}. Fix permissions, then run /airline sync."
            await reply(interaction, text)


class BanButton(discord.ui.DynamicItem[discord.ui.Button],
                template=r"ban:(?P<action>yes|no):(?P<bid>\d+)"):
    def __init__(self, action: str, bid: int):
        self.action, self.bid = action, bid
        super().__init__(discord.ui.Button(
            label="Ban users" if action == "yes" else "Don't ban", custom_id=f"ban:{action}:{bid}",
            style=discord.ButtonStyle.danger if action == "yes" else discord.ButtonStyle.secondary))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], int(match["bid"]))

    async def callback(self, interaction):
        if not interaction.permissions.ban_members:
            return await reply(interaction, "You need the Ban Members permission.", RED)
        db, guild = interaction.client.db, interaction.guild
        airline = db.one("SELECT * FROM airlines WHERE guild_id=?", guild.id)
        if not airline:
            return await reply(interaction, "This server is no longer a member airline.", RED)
        key = (self.bid, guild.id)
        cur = db.run("UPDATE deliveries SET status='processing', decided_by=? WHERE blacklist_id=? "
                     "AND guild_id=? AND status='pending'", interaction.user.id, *key)
        if not cur.rowcount:
            return await reply(interaction, "This server already made its decision.", AMBER)
        final = "pending"
        rbx_banned, rbx_failed, rbx_missing = 0, [], []
        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
            row = db.one("SELECT * FROM blacklists WHERE id=?", self.bid)
            banned, failed = 0, []
            if self.action == "yes":
                # 1. Discord bans
                for uid in json.loads(row["user_ids"]):
                    try:
                        await guild.ban(discord.Object(uid), delete_message_seconds=0,
                                        reason=f"SkyTeam blacklist #{self.bid} by {interaction.user}")
                        banned += 1
                    except discord.HTTPException:
                        failed.append(uid)

                # 2. Roblox Open Cloud bans (if this airline configured it)
                if airline["roblox_universe_id"] and airline["roblox_api_key"]:
                    resolved, rbx_missing = await roblox_api.resolve_usernames(row["roblox"])
                    for rname, ruid in resolved:
                        ok, err = await roblox_api.ban_user(
                            airline["roblox_universe_id"],
                            airline["roblox_api_key"],
                            ruid,
                            private_reason=f"SkyTeam blacklist #{self.bid} by {interaction.user}",
                            display_reason=f"Blacklisted from SkyTeam member airlines (#{self.bid}).",
                        )
                        if ok:
                            rbx_banned += 1
                        else:
                            rbx_failed.append(f"{rname} ({err[:40]})")

                final = "pending" if failed else "banned"
            else:
                final = "declined"
        finally:
            db.run("UPDATE deliveries SET status=? WHERE blacklist_id=? AND guild_id=?", final, *key)

        name = airline["name"]
        verdict = ("did **not** ban" if self.action == "no" else
                   "**partly banned**" if (failed or rbx_failed) else "**banned**")
        summary = f"**{clip(name, 60)}** {verdict} for blacklist #{self.bid}\nBy <@{interaction.user.id}>"
        if self.action == "yes":
            summary += f"\nDiscord banned: {banned}" + (
                f" • Failed: {', '.join(f'`{u}`' for u in failed)}" if failed else "")
            if airline["roblox_universe_id"] and airline["roblox_api_key"]:
                summary += f"\nRoblox banned: {rbx_banned}"
                if rbx_missing:
                    summary += f" • Not found: {clip(', '.join(rbx_missing), 200)}"
                if rbx_failed:
                    summary += f" • Failed: {clip(', '.join(rbx_failed), 250)}"
        colour = AMBER if (failed or rbx_failed or self.action == "no") else GREEN
        await interaction.client.get_cog("Blacklist").log_decision(summary, colour)

        if final != "pending":
            await interaction.message.edit(view=card(
                f"## SkyTeam blacklist #{self.bid}\n{summary}", *details(row), colour=colour),
                allowed_mentions=NO_PINGS)
        note = summary
        if failed:
            note += "\nMove my role above those Discord users and check Ban Members, then press Ban users again."
        await reply(interaction, note, colour)


class Blacklist(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.lock = asyncio.Lock()  # stops approve and sync sending duplicates

    async def log_decision(self, text: str, colour):
        try:
            channel = await self.bot.fetch_channel(config.BLACKLISTS_CHANNEL_ID)
            await channel.send(view=card(text, colour=colour), allowed_mentions=NO_PINGS)
        except discord.HTTPException as e:
            log.error("Could not write to #skyteam-blacklists: %s", e)

    async def create(self, draft: Draft, user) -> str:
        bid = self.bot.db.insert(
            "blacklists", **draft.data, requester_id=user.id, origin=draft.origin.name,
            status="approved" if draft.direct else "pending",
            decided_by=user.id if draft.direct else None, created_at=int(time.time()))
        try:
            if draft.files:
                evidence_dir(bid).mkdir(parents=True, exist_ok=True)
                for n, (ext, blob) in enumerate(draft.files):
                    (evidence_dir(bid) / f"evidence{bid}_{n}{ext}").write_bytes(blob)
            if draft.direct:
                sent, failed = await self.deliver(bid)
                await self.log_decision(f"Blacklist #{bid} issued directly by <@{user.id}>", RED)
                extra = f" Failed: {clip(', '.join(failed))} (run /airline sync)." if failed else ""
                return f"Blacklist #{bid} issued to {sent} airline(s).{extra}"
            channel = await self.bot.fetch_channel(config.REQUESTS_CHANNEL_ID)
            row = self.bot.db.one("SELECT * FROM blacklists WHERE id=?", bid)
            await send_evidence(channel, bid)
            await channel.send(view=card(
                f"## Blacklist request #{bid}\nFrom {clip(row['origin'], 100)} • <@{user.id}>",
                *details(row), colour=AMBER,
                buttons=(ReviewButton("approve", bid), ReviewButton("deny", bid))), allowed_mentions=NO_PINGS)
            return f"Request #{bid} submitted. The SkyTeam CEO will review it."
        except (discord.HTTPException, OSError):
            log.exception("Blacklist %s failed", bid)
            if not draft.direct:
                self.bot.db.run("DELETE FROM blacklists WHERE id=?", bid)
                shutil.rmtree(evidence_dir(bid), ignore_errors=True)
                return "I couldn't send your request. Please tell SkyTeam staff and try again."
            return f"Blacklist #{bid} was saved but delivery had errors. Run /airline sync."

    async def deliver(self, bid: int) -> tuple[int, list[str]]:
        """Notify every airline that hasn't had this blacklist yet."""
        sent, failed = 0, []
        async with self.lock:
            row = self.bot.db.one("SELECT * FROM blacklists WHERE id=?", bid)
            for airline in self.bot.db.all("SELECT * FROM airlines"):
                gid = airline["guild_id"]
                if self.bot.db.one("SELECT 1 FROM deliveries WHERE blacklist_id=? AND guild_id=?", bid, gid):
                    continue
                channel = await ensure_channel(self.bot, gid)
                if not channel:
                    failed.append(airline["name"])
                    continue
                view = card(
                    f"@everyone\n## A ban has been issued by SkyTeam (#{bid})", *details(row),
                    "-# The buttons ban the Discord IDs above (and Roblox usernames if configured).",
                    colour=RED, buttons=(BanButton("yes", bid), BanButton("no", bid)))
                try:
                    await send_evidence(channel, bid)
                    self.bot.db.insert("deliveries", blacklist_id=bid, guild_id=gid)
                    await channel.send(view=view, allowed_mentions=discord.AllowedMentions(
                        everyone=True, users=False, roles=False))
                    sent += 1
                except discord.HTTPException:
                    self.bot.db.run("DELETE FROM deliveries WHERE blacklist_id=? AND guild_id=?", bid, gid)
                    failed.append(airline["name"])
        return sent, failed

    @app_commands.command(description="Request a shared SkyTeam blacklist")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    async def blacklistrequest(self, interaction):
        member = self.bot.db.one("SELECT 1 FROM airlines WHERE guild_id=?", interaction.guild_id)
        if not (is_staff(interaction) or (member and interaction.permissions.ban_members)):
            return await reply(interaction, "Only member airline moderators and SkyTeam staff can do this.", RED)
        await interaction.response.send_modal(RequestModal(self, direct=False))

    blacklist = app_commands.Group(name="blacklist", description="SkyTeam blacklists",
                                   guild_ids=[config.SKYTEAM_GUILD_ID], guild_only=True)

    @blacklist.command(description="CEO: issue a blacklist with no approval step")
    async def issue(self, interaction):
        if not is_ceo(interaction):
            return await reply(interaction, "Only the Chief Executive Officer can issue blacklists.", RED)
        await interaction.response.send_modal(RequestModal(self, direct=True))

    @blacklist.command(name="status", description="Show a blacklist and each airline's decision")
    async def status_(self, interaction, number: int):
        if not is_staff(interaction):
            return await reply(interaction, "Only SkyTeam staff can do this.", RED)
        row = self.bot.db.one("SELECT * FROM blacklists WHERE id=?", number)
        if not row:
            return await reply(interaction, "No blacklist with that number.", RED)
        decisions = self.bot.db.all(
            "SELECT a.name, d.status FROM deliveries d JOIN airlines a USING(guild_id) "
            "WHERE blacklist_id=?", number)
        lines = "\n".join(f"{d['name']}: {d['status']}" for d in decisions)
        await interaction.response.send_message(view=card(
            f"## Blacklist #{number}: {row['status']}", *details(row)[:2], clip(lines or "Not delivered.", 1500)),
            ephemeral=True, allowed_mentions=NO_PINGS)


async def setup(bot):
    bot.add_dynamic_items(ReviewButton, BanButton)
    await bot.add_cog(Blacklist(bot))
