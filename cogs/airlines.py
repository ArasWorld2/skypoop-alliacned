"""Member airline registry and the admin-only #skyteam-bot channel."""
import discord
from discord import app_commands
from discord.ext import commands

import config
from ui import GREEN, RED, SafeModal, card, clip, is_staff, log, reply, text_field

SKYTEAM = discord.Object(config.SKYTEAM_GUILD_ID)


async def airline_autocomplete(interaction: discord.Interaction, current: str):
    rows = interaction.client.db.all("SELECT guild_id, name FROM airlines ORDER BY name")
    return [app_commands.Choice(name=r["name"], value=str(r["guild_id"]))
            for r in rows if current.lower() in r["name"].lower()][:25]


async def ensure_channel(bot, guild_id: int) -> discord.TextChannel | None:
    """Return the airline's #skyteam-bot channel, creating it if it is missing."""
    guild = bot.get_guild(guild_id)
    row = bot.db.one("SELECT * FROM airlines WHERE guild_id=?", guild_id)
    if not guild or not row:
        return None
    channel = guild.get_channel(row["channel_id"] or 0)
    if channel:
        return channel
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                              attach_files=True, mention_everyone=True),
    }
    try:
        channel = await guild.create_text_channel(
            config.AIRLINE_CHANNEL_NAME, overwrites=overwrites, reason="SkyTeam member airline")
    except discord.HTTPException as e:
        log.warning("Could not create channel in %s: %s", guild_id, e)
        return None
    bot.db.run("UPDATE airlines SET channel_id=? WHERE guild_id=?", channel.id, guild_id)
    return channel


class RobloxSetupModal(SafeModal):
    def __init__(self, bot, guild_id: int, airline_name: str):
        super().__init__(title=f"Roblox setup: {airline_name[:28]}")
        self.bot, self.guild_id, self.airline_name = bot, guild_id, airline_name
        label_u, self.universe_id = text_field(
            "Universe ID", required=False, limit=30,
            hint="Leave both blank to disable Roblox bans for this airline.")
        label_k, self.api_key = text_field(
            "Open Cloud API Key", paragraph=True, required=False, limit=1500,
            hint="Scope required: universe.user-restriction:write")
        self.add_item(label_u)
        self.add_item(label_k)

    async def on_submit(self, interaction):
        uid = self.universe_id.value.strip()
        key = self.api_key.value.strip()
        if not uid and not key:
            self.bot.db.run(
                "UPDATE airlines SET roblox_universe_id=NULL, roblox_api_key=NULL WHERE guild_id=?",
                self.guild_id)
            return await reply(interaction, f"Roblox auto-ban disabled for **{clip(self.airline_name)}**.", GREEN)
        if not uid.isdigit() or not key:
            return await reply(interaction, "Provide a numeric **Universe ID** and an **API Key** (or leave both blank to disable).", RED)
        self.bot.db.run(
            "UPDATE airlines SET roblox_universe_id=?, roblox_api_key=? WHERE guild_id=?",
            uid, key, self.guild_id)
        await reply(interaction, f"Roblox auto-ban saved for **{clip(self.airline_name)}** (Universe `{uid}`).", GREEN)


class RobloxEditModal(SafeModal):
    def __init__(self, bot, guild_id: int, airline_name: str,
                 current_uid: str | None, current_key: str | None):
        super().__init__(title=f"Edit Roblox: {airline_name[:28]}")
        self.bot = bot
        self.guild_id = guild_id
        self.airline_name = airline_name
        self.current_key = current_key or ""
        label_u, self.universe_id = text_field(
            "Universe ID", required=False, limit=30,
            hint="Leave blank to disable Roblox bans for this airline.")
        self.universe_id.default = current_uid or ""
        label_k, self.api_key = text_field(
            "New Open Cloud API Key", paragraph=True, required=False, limit=1500,
            hint="Leave blank to keep the current API key.")
        self.add_item(label_u)
        self.add_item(label_k)

    async def on_submit(self, interaction):
        uid = self.universe_id.value.strip()
        new_key = self.api_key.value.strip()
        if not uid and not new_key:
            self.bot.db.run(
                "UPDATE airlines SET roblox_universe_id=NULL, roblox_api_key=NULL WHERE guild_id=?",
                self.guild_id)
            return await reply(interaction, f"Roblox auto-ban disabled for **{clip(self.airline_name)}**.", GREEN)
        if not uid.isdigit():
            return await reply(interaction, "Provide a numeric **Universe ID** (or leave blank to disable).", RED)
        final_key = new_key or self.current_key
        if not final_key:
            return await reply(interaction, "No API key is saved yet. Paste an **Open Cloud API Key**.", RED)
        self.bot.db.run(
            "UPDATE airlines SET roblox_universe_id=?, roblox_api_key=? WHERE guild_id=?",
            uid, final_key, self.guild_id)
        key_note = "API key updated" if new_key else "API key kept unchanged"
        await reply(
            interaction,
            f"Updated Roblox settings for **{clip(self.airline_name)}** (Universe `{uid}` • {key_note}).",
            GREEN,
        )


@app_commands.guild_only()
class Airline(commands.GroupCog, group_name="airline", group_description="Manage member airlines"):
    def __init__(self, bot):
        self.bot = bot

    async def interaction_check(self, interaction):
        if is_staff(interaction):
            return True
        await reply(interaction, "Only SkyTeam staff can use this.", RED)
        return False

    @app_commands.command(description="Add a member airline and create its #skyteam-bot channel")
    async def add(self, interaction, server_id: str, name: app_commands.Range[str, 1, 60]):
        guild = self.bot.get_guild(int(server_id)) if server_id.isdigit() else None
        if not guild or guild.id == config.SKYTEAM_GUILD_ID:
            url = discord.utils.oauth_url(self.bot.user.id, permissions=discord.Permissions(
                view_channel=True, send_messages=True, attach_files=True, manage_channels=True,
                manage_roles=True, ban_members=True, mention_everyone=True))
            return await reply(interaction, f"Invite me to that airline's server first:\n{url}", RED)
        await interaction.response.defer(ephemeral=True)
        clash = self.bot.db.one("SELECT 1 FROM airlines WHERE name=? AND guild_id!=?", name, guild.id)
        if clash:
            return await reply(interaction, "Another airline already uses that name.", RED)
        self.bot.db.run("INSERT INTO airlines(guild_id,name) VALUES(?,?) "
                        "ON CONFLICT(guild_id) DO UPDATE SET name=excluded.name", guild.id, name)
        channel = await ensure_channel(self.bot, guild.id)
        if not channel:
            return await reply(interaction, "Added, but I couldn't create the channel. Give me Manage "
                                            "Channels and Manage Roles there, then run /airline sync.", RED)
        await reply(interaction, f"**{clip(name)}** added with {channel.mention}.", GREEN)

    @app_commands.command(description="Configure Roblox Open Cloud ban API for an airline")
    @app_commands.autocomplete(airline=airline_autocomplete)
    async def roblox(self, interaction, airline: str):
        row = self.bot.db.one("SELECT guild_id, name FROM airlines WHERE guild_id=?", airline)
        if not row:
            return await reply(interaction, "Pick an airline from the list.", RED)

        setup_btn = discord.ui.Button(label="Continue to setup", style=discord.ButtonStyle.success)
        cancel_btn = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)

        async def open_modal(i: discord.Interaction):
            if not is_staff(i):
                return await reply(i, "Only SkyTeam staff can use this.", RED)
            await i.response.send_modal(RobloxSetupModal(self.bot, row["guild_id"], row["name"]))

        async def cancel(i: discord.Interaction):
            await i.response.edit_message(view=card("Roblox setup cancelled."))

        setup_btn.callback = open_modal
        cancel_btn.callback = cancel

        guide = card(
            f"## Roblox auto-ban setup: {clip(row['name'])}",
            "**How to get the required info:**\n"
            "1. Go to **Roblox Creator Hub → Open Cloud → API Keys** and create a key.\n"
            "2. Under **Access Permissions**, add **User Restrictions** (`universe.user-restriction:write`) "
            "and select **only** that airline's experience.\n"
            "3. Copy the **Universe ID** (from the experience's Creator Hub page — **not** the Place ID) "
            "and the **API Key**.\n\n"
            "-# Leave both fields blank in the next step to disable Roblox auto-bans for this airline.",
            buttons=(setup_btn, cancel_btn),
            timeout=300,
        )
        await interaction.response.send_message(view=guide, ephemeral=True)

    @app_commands.command(name="roblox-edit", description="Edit an airline's Roblox Universe ID or Open Cloud API key")
    @app_commands.autocomplete(airline=airline_autocomplete)
    async def roblox_edit(self, interaction, airline: str):
        row = self.bot.db.one(
            "SELECT guild_id, name, roblox_universe_id, roblox_api_key FROM airlines WHERE guild_id=?",
            airline,
        )
        if not row:
            return await reply(interaction, "Pick an airline from the list.", RED)
        await interaction.response.send_modal(
            RobloxEditModal(
                self.bot,
                row["guild_id"],
                row["name"],
                row["roblox_universe_id"],
                row["roblox_api_key"],
            )
        )

    @app_commands.command(description="Remove a member airline")
    @app_commands.autocomplete(airline=airline_autocomplete)
    async def remove(self, interaction, airline: str):
        cur = self.bot.db.run("DELETE FROM airlines WHERE guild_id=?", airline)
        await reply(interaction, "Airline removed." if cur.rowcount else "Airline not found.")

    @app_commands.command(name="list", description="List member airlines")
    async def list_(self, interaction):
        rows = self.bot.db.all("SELECT * FROM airlines ORDER BY name")
        lines = "\n".join(
            f"• **{clip(r['name'], 60)}** — {'connected' if self.bot.get_guild(r['guild_id']) else 'bot missing'}"
            f" • Roblox: {'enabled' if r['roblox_universe_id'] and r['roblox_api_key'] else 'off'}"
            for r in rows) or "No airlines yet."
        await interaction.response.send_message(view=card("## Member airlines", lines[:3800]), ephemeral=True)

    @app_commands.command(description="Repair channels and resend any undelivered blacklists")
    async def sync(self, interaction):
        await interaction.response.defer(ephemeral=True)
        blacklist = self.bot.get_cog("Blacklist")
        sent, failed = 0, set()
        for row in self.bot.db.all("SELECT id FROM blacklists WHERE status='approved'"):
            ok, bad = await blacklist.deliver(row["id"])
            sent += ok
            failed.update(bad)
        for row in self.bot.db.all("SELECT guild_id, name FROM airlines"):
            if not await ensure_channel(self.bot, row["guild_id"]):
                failed.add(row["name"])
        text = f"Sync done. Notices sent: {sent}."
        if failed:
            text += f"\nCheck my permissions in: {clip(', '.join(sorted(failed)))}"
        await reply(interaction, text, RED if failed else GREEN)


async def setup(bot):
    await bot.add_cog(Airline(bot), guild=SKYTEAM)
