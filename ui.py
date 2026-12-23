"""Components V2 helpers and permission checks shared by all cogs."""
import logging

import discord

import config

log = logging.getLogger("skyteam")

BLUE = discord.Colour(0x0B1F8F)
GREEN = discord.Colour(0x2E9E5B)
RED = discord.Colour(0xD64545)
AMBER = discord.Colour(0xE0A526)
NO_PINGS = discord.AllowedMentions.none()


def clip(text, limit: int = 1000) -> str:
    """Escape user text and keep it inside Components V2 size limits."""
    text = discord.utils.escape_mentions(discord.utils.escape_markdown(str(text or "—")))
    return text if len(text) <= limit else text[: limit - 1] + "…"


def card(*blocks: str, colour=BLUE, buttons=(), timeout=None) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=timeout)
    box = discord.ui.Container(accent_colour=colour)
    for i, block in enumerate(blocks):
        if i:
            box.add_item(discord.ui.Separator())
        box.add_item(discord.ui.TextDisplay(block))
    if buttons:
        box.add_item(discord.ui.ActionRow(*buttons))
    view.add_item(box)
    return view


async def reply(interaction: discord.Interaction, text: str, colour=BLUE):
    view = card(text, colour=colour)
    if interaction.response.is_done():
        await interaction.followup.send(view=view, ephemeral=True, allowed_mentions=NO_PINGS)
    else:
        await interaction.response.send_message(view=view, ephemeral=True, allowed_mentions=NO_PINGS)


def _has_role(interaction: discord.Interaction, *role_ids: int) -> bool:
    if interaction.guild_id != config.SKYTEAM_GUILD_ID:
        return False
    return any(r.id in role_ids for r in getattr(interaction.user, "roles", []))


def is_ceo(interaction) -> bool:
    return _has_role(interaction, config.CEO_ROLE_ID)


def is_staff(interaction) -> bool:
    return _has_role(interaction, config.STAFF_ROLE_ID, config.CEO_ROLE_ID)


class SafeModal(discord.ui.Modal):
    async def on_error(self, interaction, error):
        log.exception("Modal failed", exc_info=error)
        await reply(interaction, "Something went wrong. Please try again.", RED)


def text_field(label: str, *, default=None, paragraph=False, required=True, limit=200, hint=None):
    box = discord.ui.TextInput(
        style=discord.TextStyle.paragraph if paragraph else discord.TextStyle.short,
        default=default or None, required=required, max_length=limit)
    return discord.ui.Label(text=label, component=box, description=hint), box
