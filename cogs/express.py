"""Express entry: register, view, edit, delete and submit to airlines."""
import time

import discord
from discord import app_commands
from discord.ext import commands

import config
from cogs.airlines import SKYTEAM, airline_autocomplete, ensure_channel
from ui import (AMBER, GREEN, NO_PINGS, RED, SafeModal, card, clip, is_staff, log, reply,
                text_field)

PAGE_SIZE = 5


async def employer_autocomplete(interaction, current: str):
    rows = interaction.client.db.all("SELECT name FROM airlines ORDER BY name")
    return [app_commands.Choice(name=r["name"], value=r["name"])
            for r in rows if current.lower() in r["name"].lower()][:25]


def employer_name(db, value: str) -> str:
    """Autocomplete can be bypassed or show a server ID, so normalise to a name."""
    row = db.one("SELECT name FROM airlines WHERE guild_id=?", value) if value.isdigit() else None
    return row["name"] if row else value


def application_text(user_id, data) -> list[str]:
    return [
        f"**Applicant:** <@{user_id}> (`{user_id}`)\n**Roblox:** {clip(data['roblox'], 100)}\n"
        f"**Employed at:** {clip(data['employed'], 100)}",
        f"**What experience backs your entry request?**\n{clip(data['experience'], 1100)}",
        f"**What are your strengths or qualities?**\n{clip(data['strengths'], 1100)}",
        f"**Notes**\n{clip(data['notes'], 500)}",
    ]


class EntryModal(SafeModal):
    def __init__(self, bot, user_id: int, employed: str, target: int | None = None):
        super().__init__(title="Express entry")
        self.bot, self.user_id, self.employed, self.target = bot, user_id, employed, target
        old = bot.db.one("SELECT * FROM entries WHERE user_id=?", user_id)
        old = dict(old) if old else {}
        specs = {
            "roblox": text_field("Roblox username", default=old.get("roblox"), limit=60),
            "experience": text_field("What experience backs your entry request?",
                                     default=old.get("experience"), paragraph=True, limit=1000),
            "strengths": text_field("What are your strengths or qualities?",
                                    default=old.get("strengths"), paragraph=True, limit=1000),
            "notes": text_field("Extra notes", default=old.get("notes"), paragraph=True,
                                required=False, limit=400),
        }
        self.fields = {}
        for key, (label, box) in specs.items():
            self.add_item(label)
            self.fields[key] = box

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True)
        data = {k: v.value.strip() for k, v in self.fields.items()}
        data["employed"] = self.employed
        self.bot.db.save_entry(self.user_id, interaction.user.id, **data)
        if not self.target:
            return await reply(interaction, f"Express entry saved for <@{self.user_id}>.", GREEN)

        airline = self.bot.db.one("SELECT * FROM airlines WHERE guild_id=?", self.target)
        channel = await ensure_channel(self.bot, self.target)
        if not airline or not channel:
            return await reply(interaction, "Entry saved, but that airline can't be reached.", RED)
        if self.bot.db.one("SELECT 1 FROM submissions WHERE user_id=? AND guild_id=? AND status='pending'",
                           self.user_id, self.target):
            return await reply(interaction, "Entry saved. A request to that airline is already pending.", AMBER)
        sid = self.bot.db.insert(
            "submissions", user_id=self.user_id, guild_id=self.target, airline=airline["name"],
            employed=self.employed, submitted_by=interaction.user.id, created_at=int(time.time()))
        view = card(f"## Express entry request #{sid}", *application_text(self.user_id, data),
                    buttons=(EntryButton("accept", sid), EntryButton("deny", sid)))
        try:
            await channel.send(view=view, allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            self.bot.db.run("DELETE FROM submissions WHERE id=?", sid)
            return await reply(interaction, "Entry saved, but I couldn't post to that airline.", RED)
        await reply(interaction, f"Request #{sid} sent to **{clip(airline['name'])}**.", GREEN)


class DenyModal(SafeModal):
    def __init__(self, sid: int, message: discord.Message):
        super().__init__(title="Deny express entry")
        self.sid, self.message = sid, message
        label, self.note = text_field("Reason (optional)", paragraph=True, required=False, limit=400)
        self.add_item(label)

    async def on_submit(self, interaction):
        await decide(interaction, self.sid, "denied", self.note.value, self.message)


async def decide(interaction, sid: int, status: str, note: str, message: discord.Message):
    bot = interaction.client
    cur = bot.db.run("UPDATE submissions SET status=?, decided_by=?, note=? WHERE id=? AND status='pending'",
                     status, interaction.user.id, note, sid)
    if not cur.rowcount:
        return await reply(interaction, "This request was already handled or removed.", AMBER)
    await interaction.response.defer(ephemeral=True)
    sub = bot.db.one("SELECT * FROM submissions WHERE id=?", sid)
    colour = GREEN if status == "accepted" else RED
    result = (f"## Express entry #{sid} {status}\n**Applicant:** <@{sub['user_id']}>\n"
              f"**Airline:** {clip(sub['airline'], 60)}" + (f"\n**Note:** {clip(note, 500)}" if note else ""))
    await message.edit(view=card(result, f"Decided by <@{interaction.user.id}>", colour=colour),
                       allowed_mentions=NO_PINGS)
    for get, target in ((bot.fetch_user, sub["user_id"]), (bot.fetch_channel, config.ENTRY_LOG_CHANNEL_ID)):
        if not target:
            continue
        try:
            await (await get(target)).send(view=card(result, colour=colour), allowed_mentions=NO_PINGS)
        except discord.HTTPException as e:
            log.info("Could not send entry result to %s: %s", target, e)
    await reply(interaction, f"Marked as {status}.", colour)


class EntryButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r"entry:(?P<action>accept|deny):(?P<sid>\d+)"):
    def __init__(self, action: str, sid: int):
        self.action, self.sid = action, sid
        super().__init__(discord.ui.Button(
            label=action.title(), custom_id=f"entry:{action}:{sid}",
            style=discord.ButtonStyle.success if action == "accept" else discord.ButtonStyle.danger))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], int(match["sid"]))

    async def callback(self, interaction):
        sub = interaction.client.db.one("SELECT * FROM submissions WHERE id=?", self.sid)
        if not sub or sub["guild_id"] != interaction.guild_id or not interaction.permissions.administrator:
            return await reply(interaction, "Only this airline's admins can review an open request.", RED)
        if self.action == "deny":
            return await interaction.response.send_modal(DenyModal(self.sid, interaction.message))
        await decide(interaction, self.sid, "accepted", "", interaction.message)


class Pages(discord.ui.LayoutView):
    def __init__(self, rows, owner: int, page: int = 0):
        super().__init__(timeout=600)
        self.rows, self.owner, self.page = rows, owner, page
        self.render()

    def render(self):
        self.clear_items()
        total = max(1, -(-len(self.rows) // PAGE_SIZE))
        chunk = self.rows[self.page * PAGE_SIZE:(self.page + 1) * PAGE_SIZE]
        body = "\n\n".join(
            f"<@{r['user_id']}> (`{r['user_id']}`)\nRoblox: {clip(r['roblox'], 60)} • "
            f"Employed: {clip(r['employed'], 100)} • <t:{r['updated_at']}:R>" for r in chunk)
        prev = discord.ui.Button(label="Previous", disabled=self.page == 0)
        nxt = discord.ui.Button(label="Next", disabled=self.page >= total - 1)
        prev.callback, nxt.callback = self.turn(-1), self.turn(1)
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(f"## Express entries ({len(self.rows)})"),
            discord.ui.TextDisplay(body or "No entries yet."),
            discord.ui.TextDisplay(f"-# Page {self.page + 1}/{total} • /entry info shows full answers"),
            discord.ui.ActionRow(prev, nxt)))

    def turn(self, step: int):
        async def callback(interaction):
            if interaction.user.id != self.owner or not is_staff(interaction):
                return await reply(interaction, "Run /entry view yourself.", RED)
            self.page += step
            self.render()
            await interaction.response.edit_message(view=self, allowed_mentions=NO_PINGS)
        return callback


@app_commands.guild_only()
class Express(commands.GroupCog, group_name="entry", group_description="SkyTeam express entry"):
    def __init__(self, bot):
        self.bot = bot

    async def interaction_check(self, interaction):
        if is_staff(interaction):
            return True
        await reply(interaction, "Only SkyTeam staff can use express entry. Open a helpdesk ticket.", RED)
        return False

    def find(self, user_id):
        return self.bot.db.one("SELECT * FROM entries WHERE user_id=?", user_id)

    @app_commands.command(description="Register someone into express entry")
    @app_commands.autocomplete(employed_airline=employer_autocomplete)
    async def register(self, interaction, user: discord.User, employed_airline: app_commands.Range[str, 1, 60]):
        if self.find(user.id):
            return await reply(interaction, "Already registered. Use /entry edit.", AMBER)
        await interaction.response.send_modal(
            EntryModal(self.bot, user.id, employer_name(self.bot.db, employed_airline)))

    @app_commands.command(description="Submit an express entry to an airline (verify employment first)")
    @app_commands.autocomplete(employed_airline=employer_autocomplete, selected_airline=airline_autocomplete)
    async def submit(self, interaction, user: discord.User,
                     employed_airline: app_commands.Range[str, 1, 60], selected_airline: str):
        row = (self.bot.db.one("SELECT * FROM airlines WHERE guild_id=?", selected_airline)
               if selected_airline.isdigit() else None)
        employed = employer_name(self.bot.db, employed_airline)
        if not row:
            return await reply(interaction, "Pick the selected airline from the list.", RED)
        if row["name"].lower() == employed.lower():
            return await reply(interaction, "They're already employed at that airline.", RED)
        await interaction.response.send_modal(EntryModal(self.bot, user.id, employed, row["guild_id"]))

    @app_commands.command(description="View all express entries")
    async def view(self, interaction):
        rows = self.bot.db.all("SELECT * FROM entries ORDER BY updated_at DESC")
        await interaction.response.send_message(
            view=Pages(rows, interaction.user.id), ephemeral=True, allowed_mentions=NO_PINGS)

    @app_commands.command(description="Show one entry and its request history")
    async def info(self, interaction, user: discord.User):
        entry = self.find(user.id)
        if not entry:
            return await reply(interaction, "No entry for that user.", RED)
        history = self.bot.db.all("SELECT * FROM submissions WHERE user_id=? ORDER BY id DESC LIMIT 5", user.id)
        lines = "\n".join(f"#{s['id']} {clip(s['airline'], 60)}: **{s['status']}**" for s in history)
        await interaction.response.send_message(
            view=card(*application_text(user.id, entry)[:3], f"**Requests**\n{lines or 'None yet.'}"),
            ephemeral=True, allowed_mentions=NO_PINGS)

    @app_commands.command(description="Edit an express entry")
    @app_commands.autocomplete(employed_airline=employer_autocomplete)
    async def edit(self, interaction, user: discord.User,
                   employed_airline: app_commands.Range[str, 1, 60] | None = None):
        entry = self.find(user.id)
        if not entry:
            return await reply(interaction, "No entry for that user.", RED)
        employed = employer_name(self.bot.db, employed_airline) if employed_airline else entry["employed"]
        await interaction.response.send_modal(EntryModal(self.bot, user.id, employed))

    @app_commands.command(description="Delete an express entry and cancel its pending requests")
    async def delete(self, interaction, user: discord.User):
        if not self.find(user.id):
            return await reply(interaction, "No entry for that user.", RED)
        button = discord.ui.Button(label="Confirm delete", style=discord.ButtonStyle.danger)

        async def confirm(i):
            if not is_staff(i):
                return await reply(i, "Only SkyTeam staff can do this.", RED)
            self.bot.db.run("DELETE FROM entries WHERE user_id=?", user.id)
            self.bot.db.run("UPDATE submissions SET status='cancelled' WHERE user_id=? AND status='pending'", user.id)
            await i.response.edit_message(view=card("Entry deleted.", colour=GREEN))

        button.callback = confirm
        await interaction.response.send_message(
            view=card(f"Delete the express entry for <@{user.id}>?", colour=RED, buttons=(button,), timeout=120),
            ephemeral=True, allowed_mentions=NO_PINGS)


async def setup(bot):
    bot.add_dynamic_items(EntryButton)
    await bot.add_cog(Express(bot), guild=SKYTEAM)
