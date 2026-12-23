import logging

import discord
from discord import app_commands
from discord.ext import commands

import config
from db import Database
from ui import RED, log, reply


class SkyTeamBot(commands.Bot):
    def __init__(self):
        # No privileged intents are needed.
        super().__init__(command_prefix=commands.when_mentioned, intents=discord.Intents.default(),
                         help_command=None)
        self.db = Database(config.DATA_DIR / "skyteam.db")

    async def setup_hook(self):
        for ext in ("cogs.airlines", "cogs.express", "cogs.blacklist"):
            await self.load_extension(ext)
        self.tree.on_error = self.on_tree_error
        await self.tree.sync()
        await self.tree.sync(guild=discord.Object(config.SKYTEAM_GUILD_ID))

    async def on_tree_error(self, interaction, error: app_commands.AppCommandError):
        log.exception("Command failed", exc_info=error)
        await reply(interaction, "Something went wrong. Check my permissions and try again.", RED)

    async def on_ready(self):
        log.info("Logged in as %s in %d servers", self.user, len(self.guilds))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    SkyTeamBot().run(config.TOKEN, log_handler=None)
