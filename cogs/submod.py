import re

import discord
from discord import app_commands
from discord.ext import commands
from .utils import helper_functions as hf


class Submod(commands.Cog):
    """Commands for submods"""

    def __init__(self, bot):
        self.bot = bot

    async def cog_check(self, ctx):
        if hf.is_submod(ctx):
            return True
        # allow role 591745589054668817 in Spanish server to use _send only
        if ctx.command.name == 'send' and ctx.guild and ctx.guild.id == hf.SP_SERV_ID:
            sp_send_role = ctx.guild.get_role(591745589054668817)
            if sp_send_role and sp_send_role in ctx.author.roles:
                return True
        return False

    @commands.hybrid_command()
    @app_commands.guild_only()
    @commands.check(hf.is_admin)
    @app_commands.describe(roles="Role mentions separated by spaces")
    async def set_submod_role(self, ctx, roles: commands.Greedy[discord.Role]):
        """Sets the submod roles for this server. Submods can use /send."""
        if not roles:
            await ctx.send("Please mention at least one role.")
            return

        unique_roles = []
        seen_role_ids = set()
        for role in roles:
            if role.id not in seen_role_ids:
                unique_roles.append(role)
                seen_role_ids.add(role.id)

        role_ids = [role.id for role in unique_roles]
        self.bot.db.setdefault('submod_role', {})[ctx.guild.id] = {
            'id': role_ids[0],
            'ids': role_ids,
        }
        await hf.dump_json()

        role_mentions = ", ".join(role.mention for role in unique_roles)
        await ctx.send(f"Submod roles set to {role_mentions}", allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_command()
    @app_commands.guild_only()
    @app_commands.describe(user_id="User or channel ID", msg="Text to send")
    async def send(self, ctx: commands.Context, user_id: str, *, msg: str):
        """Send an official message to a user or channel."""
        match = re.fullmatch(r"<?[@#]?(\d{17,22})>?", user_id.strip())
        if not match:
            await ctx.send("Enter a Discord user ID or channel ID.")
            return

        target_id = int(match.group(1))
        await ctx.defer(ephemeral=True)
        target = self.bot.get_channel(target_id)
        if target is None:
            appeal_server = self.bot.get_guild(985963522796183622)
            for guild in (ctx.guild, appeal_server):
                if guild is None:
                    continue
                try:
                    target = await guild.fetch_member(target_id)
                except discord.NotFound:
                    continue
                break
            if target is None:
                await ctx.send("That user isn't in this server or the appeal server.", ephemeral=True)
                return
        elif target.guild != ctx.guild or not isinstance(target, discord.abc.Messageable):
            await ctx.send("Choose a messageable channel in this server.", ephemeral=True)
            return

        try:
            await target.send(f"Message from the mods of {ctx.guild.name}: {msg}")
        except discord.Forbidden:
            await ctx.send("I don't have permission to send to that user or channel.", ephemeral=True)
        else:
            if ctx.interaction:
                await ctx.send("Message sent.", ephemeral=True)
            else:
                await hf.try_add_reaction(ctx.message, "✅")


async def setup(bot):
    await bot.add_cog(Submod(bot))
