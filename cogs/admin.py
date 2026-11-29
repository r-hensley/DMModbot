import logging
import os
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

from .modbot import Modbot
from .utils.db_utils import get_thread_id_to_thread_info
from .utils import helper_functions as hf
from cogs.utils.BotUtils import bot_utils as utils

dir_path = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
logger = logging.getLogger(__name__)

INSTRUCTIONS = "\n".join([
    hf.STAFF_REPLY_INSTRUCTIONS,
    "・`/setmodrole` - Choose the moderator role before setting up a report room.",
    "・`/setup` - Set or reset the main report room.",
    "・`/setup room:secondary` - Set a secondary room for general questions.",
    "・`/setup room:voice` - Set a room for voice reports.",
    "・`/clear` - Clear active report mappings for this server.",
    "・`/send` - Send an official message to a user or channel.",
    "・`/not_anonymous` - Toggle whether moderator names are shown in this report.",
    "・`/block` - Block or unblock a user from reporting or appealing.",
    "・`/permanent_non_anonymous` - Change whether your name is shown in all reports in this server.",
])

SP_SERV_ID = 243838819743432704
RY_TEST_SERV_ID = 275146036178059265


async def reinitialize_buttons(admin):
    await admin.bot.wait_until_ready()
    buttons = admin.bot.db.get("buttons", {}).get("report_button", {})
    restored = missing = inaccessible = 0
    for channel_id, message_id in list(buttons.items()):
        try:
            await admin.setup_report_button_view(channel_id, message_id)
        except discord.NotFound:
            missing += 1
            logger.warning("Skipping missing report button message %s in channel %s", message_id, channel_id)
        except discord.Forbidden:
            inaccessible += 1
            logger.warning("Skipping inaccessible report button message %s in channel %s", message_id, channel_id)
        else:
            restored += 1
    logger.info("Report button restoration complete: %s restored, %s missing, %s inaccessible",
                restored, missing, inaccessible)


class Admin(commands.Cog):
    def __init__(self, bot):
        self.bot: commands.Bot = bot
        
    async def cog_load(self):
        utils.asyncio_task(reinitialize_buttons, self)

    async def cog_check(self, ctx):
        return hf.is_admin(ctx)

    # @commands.Cog.listener()
    # async def on_ready(self):
    #     await reinitialize_buttons(self)

    @commands.hybrid_command()
    @app_commands.guild_only()
    async def clear(self, ctx):
        """Clear active report mappings for this server."""
        if ctx.guild.id not in self.bot.db['guilds']:
            await ctx.send("This server has no report configuration.", ephemeral=True)
            return
        for user_id, thread_info in list(self.bot.db['reports'].items()):
            if thread_info['guild_id'] == ctx.guild.id:
                del self.bot.db['reports'][user_id]
        await ctx.send("I've cleared the guild report state.")
        await hf.dump_json()

    @commands.hybrid_command()
    @app_commands.guild_only()
    async def setup(self, ctx, room: Literal["main", "secondary", "voice"] = "main"):
        """Set the current text channel or forum Meta Discussion as a report room."""
        if not isinstance(ctx.channel, discord.TextChannel) and not (
            isinstance(ctx.channel, discord.Thread)
            and ctx.channel.name == hf.FORUM_META_THREAD_NAME
            and isinstance(ctx.channel.parent, discord.ForumChannel)
        ):
            await ctx.send("Run this in a text channel or in the forum's Meta Discussion post.")
            return
        guilds = self.bot.db['guilds']
        if ctx.guild.id not in guilds:
            guilds[ctx.guild.id] = {'mod_role': None}
        guild_config = guilds[ctx.guild.id]
        if not guild_config.get("mod_role"):
            await ctx.send("Please configure the mod role first using `/setmodrole`.")
            return

        if isinstance(ctx.channel, discord.Thread):
            await ctx.defer()
            await self.setup_forum_room(ctx, guild_config, room)
            return

        main_msg = (f"I've set the report channel as this channel. Now if someone messages me I'll deliver "
                    f"their messages here.\n\nIf you'd like to pin the following message, it's some instructions "
                    f"on helpful commands for the bot")

        if room == 'secondary':
            if 'channel' not in guilds.get(ctx.guild.id, {}):
                await ctx.send("Please set up the main report room first by typing just `/setup`.")
                return

            main_msg = main_msg.replace("report channel", "secondary report channel")
            guilds[ctx.guild.id]['secondary_channel'] = ctx.channel.id
            await ctx.send(main_msg)
            await ctx.send(INSTRUCTIONS)
            await hf.dump_json()

        elif room == 'voice':
            if 'channel' not in guilds.get(ctx.guild.id, {}):
                await ctx.send("Please set up the main report room first by typing just `/setup`.")
                return

            main_msg = main_msg.replace("report channel", "voice report channel")
            guilds[ctx.guild.id]['voice_report_channel'] = ctx.channel.id
            await ctx.send(main_msg)
            await ctx.send(INSTRUCTIONS)
            await hf.dump_json()

        else:
            guilds[ctx.guild.id] = {'channel': ctx.channel.id, 'mod_role': guild_config['mod_role']}
            await ctx.send(main_msg)
            await ctx.send(INSTRUCTIONS)
            await hf.dump_json()

    async def setup_forum_room(self, ctx, guild_config: dict, room_type: str):
        if room_type != "main" and not guild_config.get("channel"):
            await ctx.send("Please set up the main report room first with `/setup`.")
            return
        channel = ctx.channel
        forum = channel.parent
        if forum.permissions_for(ctx.guild.me).manage_channels:
            await hf.ensure_forum_tags(forum)
        hf.save_forum_report_config(guild_config, room_type, forum.id, channel.id)
        await ctx.send(f"Set the {room_type} report room to {forum.mention}.")
        await hf.dump_json()

    @commands.hybrid_command(ignore_extra=False)
    @app_commands.guild_only()
    @app_commands.describe(role="Moderator role", clear="Remove the configured moderator role")
    async def setmodrole(self, ctx, role: Optional[discord.Role] = None, clear: bool = False):
        """Set or clear the moderator role."""
        if (role is None and not clear) or (role is not None and clear):
            await ctx.send("Choose a role or set `clear` to true.", ephemeral=True)
            return
        guild_config = self.bot.db['guilds'].setdefault(ctx.guild.id, {})
        guild_config['mod_role'] = role.id if role else None
        await hf.dump_json()
        if role:
            await ctx.send(f"Set the mod role to {role.name} ({role.id}).")
        else:
            await ctx.send("Removed the mod role setting.")

    @commands.hybrid_command(aliases=['not_anon', 'non_anonymous', 'non_anon', 'reveal'], ignore_extra=False)
    @app_commands.guild_only()
    async def not_anonymous(self, ctx):
        """Toggle moderator anonymity for the current report."""
        thread_id_to_thread_info = get_thread_id_to_thread_info(self.bot.db)
        if ctx.channel.id not in thread_id_to_thread_info:
            await ctx.send("This thread has no active report.", ephemeral=True)
            return
        thread_info = thread_id_to_thread_info[ctx.channel.id]
        not_anon = thread_info.setdefault(
            'not_anonymous', False)

        if not not_anon:  # default option, moderators are still anonymous
            thread_info['not_anonymous'] = True
            await ctx.send("In future messages for this report session, your names will be revealed to the reporter. "
                           "Use `/not_anonymous` again to return to anonymity. "
                           "When this report ends, the setting will be reset and "
                           "in the next report you will be anonymous again.")
        else:
            thread_info['not_anonymous'] = False
            await ctx.send("You are now once again anonymous. If you sent any messages since the last time someone "
                           "inputted the command, the reporter will have been shown your username.")
        await hf.dump_json()
    
    async def report_button_callback(self, button_interaction: discord.Interaction):
        # noinspection PyTypeChecker
        cog: Modbot = self.bot.get_cog("Modbot")
        try:
            dm = await button_interaction.user.create_dm()
        except discord.Forbidden:
            await button_interaction.response.send_message("I was unable to send you a DM message", ephemeral=True)
            return
            
        # check if user already has an open report in self.bot.db['reports']
        if button_interaction.user.id in self.bot.db['reports']:
            await button_interaction.response.send_message("You already have an open report. Please finish that one "
                                                           "before starting a new one.", ephemeral=True)
            return
        
        # create a link to bring user to their own DM, it will look like this
        # https://discord.com/channels/@me/713269937556291696/9999999999999999999
        # the '9' * 19 at the end refers to a message ID. Choosing 9999... will bring user to the bottom of the chat
        dm_url_link = f"{dm.jump_url}/{'9' * 19}"
        prompt = ("Use the report form in this DM to choose a server and draft your report."
                  if button_interaction.guild is None else f"Check your private messages from me → {dm_url_link}")
        await button_interaction.response.send_message(prompt, ephemeral=True)
        
        try:
            await cog.start_report_intake(
                button_interaction.user, dm,
                source_guild_id=button_interaction.guild.id if button_interaction.guild is not None else None,
            )
        except discord.Forbidden:
            await button_interaction.followup.send("`❌ ERROR ❌`: I could not send a message to you due to your "
                                                   "privacy settings."
                                                   " Please enable messages from users from this server.",
                                                   ephemeral=True)
            return
        
    async def setup_report_button_view(self,
                                       channel_id: int,
                                       msg_id: int = None) -> Optional[discord.Message]:
        button_text = "Start report or support ticket"
        button = discord.ui.Button(label=button_text, style=discord.ButtonStyle.primary)
        
        button.callback = self.report_button_callback
        view = utils.RaiView(timeout=None)
        view.add_item(button)
        
        channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
        if msg_id:
            to_edit_msg = await channel.fetch_message(msg_id)
            if to_edit_msg:
                msg = await to_edit_msg.edit(view=view)
                return msg
            else:
                return None
        else:
            text = ("Click the button to start a report or support ticket with the staff.\n"
                    "Haz clic en el botón para iniciar un reporte o un ticket de soporte con el staff.")
            embed = discord.Embed(description=text, color=0x7270f8)
            msg = await channel.send(embed=embed, view=view)
            
            # set up button ID for reaction handling
            self.bot.db['buttons'].setdefault("report_button", {})
            self.bot.db['buttons']["report_button"][channel.id] = msg.id
        
        return msg
        
    @app_commands.command()
    @app_commands.default_permissions()
    @app_commands.guilds(SP_SERV_ID, RY_TEST_SERV_ID)
    async def create_report_button(self, interaction: discord.Interaction):
        """Creates a report button in the current channel"""
        await self.setup_report_button_view(interaction.channel.id)
        await interaction.response.send_message("I've created the message", ephemeral=True)

    @app_commands.command()
    async def report(self, interaction: discord.Interaction):
        """Start a report with server staff, including from DMs"""
        if interaction.guild is not None and not self.bot.db.get('guilds', {}).get(interaction.guild.id, {}).get('channel'):
            await interaction.response.send_message(
                "This server has not set up a report room yet. Please ask the server admins to run `/setup`.",
                ephemeral=True)
            return
        await self.report_button_callback(interaction)

    @app_commands.command()
    @app_commands.default_permissions()
    @app_commands.describe(member="A member in this server to block")
    @app_commands.describe(member_id="The member ID of any user, even not in this server")
    async def block(self, interaction: discord.Interaction, member: discord.Member = None, member_id: str = None):
        """Blocks a user from entering the modbot (choose only one argument option)"""
        if not member and not member_id:
            await interaction.response.send_message("Please specify either a member or a member_id!",
                                                    ephemeral=True)
            return

        if member and member_id:
            await interaction.response.send_message("Please specify only ONE of the two member/member_id options!",
                                                    ephemeral=True)
            return

        if member_id:
            try:
                member = await self.bot.fetch_user(int(member_id))
            except ValueError:
                await interaction.response.send_message("Please specify a numerical user ID as the member_id option",
                                                        ephemeral=True)
            except (discord.HTTPException, discord.NotFound) as e:
                await interaction.response.send_message(f"Error: `{e}`\nI couldn't find the user you specified, "
                                                        f"please check the ID you inputted.", ephemeral=True)

        assert member is not None

        blocked_users_list: list[int] = self.bot.db.setdefault('blocked_users', {}).setdefault(interaction.guild.id, [])

        if member.id in blocked_users_list:
            blocked_users_list.remove(member.id)
            await interaction.response.send_message(f"I've unblocked the user {member.mention} ({str(member)})")
        else:
            blocked_users_list.append(member.id)
            await interaction.response.send_message(f"I've blocked the user {member.mention} ({str(member)})")
    
    @app_commands.command()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(enabled="Enable or disable permanent non-anonymous mode for yourself")
    async def permanent_non_anonymous(self, interaction: discord.Interaction, enabled: bool):
        """Enable or disable permanent non-anonymous mode for your messages in report threads."""
        if not interaction.guild:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return

        guild_config = self.bot.db['guilds'].setdefault(interaction.guild.id, {})
        permanent_non_anon_mods: list[int] = guild_config.setdefault('permanent_non_anonymous_mods', [])
        
        if enabled:
            if interaction.user.id not in permanent_non_anon_mods:
                permanent_non_anon_mods.append(interaction.user.id)
            await interaction.response.send_message(
                "Permanent non-anonymous mode is now enabled. "
                "In every report thread, your messages will reveal your identity.",
                ephemeral=True)
        else:
            if interaction.user.id in permanent_non_anon_mods:
                permanent_non_anon_mods.remove(interaction.user.id)
            await interaction.response.send_message(
                "Permanent non-anonymous mode is now disabled. "
                "You will be anonymous by default unless non-anonymous mode is toggled in a report thread.",
                ephemeral=True)
        
        await hf.dump_json()

    @app_commands.command()
    @app_commands.default_permissions()
    async def post_instructions(self, interaction: discord.Interaction):
        """Posts instructions for modbot to be pinned in the current channel"""
        try:
            await interaction.channel.send(INSTRUCTIONS)
        except (discord.Forbidden, discord.HTTPException) as e:
            await interaction.response.send_message(f"I was unable to post the instructions here:\nError: `{e}`\n"
                                                    f"Please fix my permissions or try again.")
            return

        await interaction.response.send_message("I've posted the instructions! Consider pinning them in this channel.")


async def setup(bot):
    await bot.add_cog(Admin(bot))
