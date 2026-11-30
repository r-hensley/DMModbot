"""Report-specific guidance must survive saving and restarting the bot."""
from datetime import datetime, timedelta, timezone
import importlib
import asyncio
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import discord

# Import the production cog with isolated storage/network collaborators.
test_package = types.ModuleType('_report_guidance_test_cogs')
test_package.__path__ = [str(Path(__file__).resolve().parents[1] / 'cogs')]
utils_package = types.ModuleType('_report_guidance_test_cogs.utils')
utils_package.__path__ = [str(Path(test_package.__path__[0]) / 'utils')]
hf = types.ModuleType('_report_guidance_test_cogs.utils.helper_functions')
hf.EndEarly = type('EndEarly', (Exception,), {})
hf.STAFF_REPLY_INSTRUCTIONS = "Reply to Modbot to send a message to the reporter."
with patch.dict(sys.modules, {
    test_package.__name__: test_package,
    utils_package.__name__: utils_package,
    hf.__name__: hf,
}):
    modbot_module = importlib.import_module('_report_guidance_test_cogs.modbot')
    db_module = importlib.import_module('_report_guidance_test_cogs.utils.db_utils')


class ReportGuidanceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user_id = 234567890123456789
        self.thread_id = 123456789012345678
        self.user = Mock(spec=discord.User)
        self.user.id = self.user_id
        self.user.bot = False
        self.user.dm_channel = Mock(spec=discord.DMChannel)
        self.user.dm_channel.send = AsyncMock()
        self.user.send = self.user.dm_channel.send
        self.user.dm_channel.typing = AsyncMock()
        self.thread = Mock(spec=discord.Thread)
        self.thread.id = self.thread_id
        self.thread.guild.id = 345678901234567890
        self.thread.send = AsyncMock()
        self.guild = self.thread.guild
        self.bot = types.SimpleNamespace(db={'reports': {}, 'guilds': {}})
        self.now = datetime(2026, 11, 22, tzinfo=timezone.utc)
        self.enterContext(patch.object(discord.utils, 'utcnow', side_effect=lambda: self.now))
        self.cog = modbot_module.Modbot(self.bot)
        self.saved_json = None
        async def save():
            self.saved_json = json.dumps(self.bot.db)
        hf.dump_json = AsyncMock(side_effect=save)
        async def add_report(author, thread, room_type, *, report_kind, followup_due_at, **kwargs):
            self.bot.db['reports'][author.id] = {
                'user_id': author.id, 'thread_id': thread.id,
                'guild_id': thread.guild.id, 'report_room_type': room_type,
                'mods': [], 'not_anonymous': False, 'report_kind': report_kind,
                'followup_due_at': followup_due_at, 'followup_answered': False,
            }
            await hf.dump_json()
        hf.add_report_to_db = AsyncMock(side_effect=add_report)
        hf.get_report_variables = AsyncMock(return_value=(Mock(spec=discord.ForumChannel), Mock()))
        hf.check_bot_perms = AsyncMock()
        hf.deny_new_user_role_request = AsyncMock()
        hf.create_report_thread = AsyncMock(return_value=self.thread)
        hf.repost_rai_modlog = AsyncMock()
        hf.deliver_report_draft = AsyncMock()
        hf.forward_report_media = AsyncMock()
        hf.reporter_label = lambda author, _anonymous: author.mention
        hf.try_add_reaction = AsyncMock()
        hf.check_if_valid_msg = AsyncMock(return_value=True)
        hf.get_user_locale = Mock(return_value='en')

    async def open_and_restart(self, report_kind):
        await self.cog.start_report_room(
            self.user, self.guild, [Mock(content='My initial report message')], 'My initial report message', 'main',
            report_kind=report_kind,
        )
        reloaded_db = db_module.str_keys_to_int_keys(json.loads(self.saved_json))
        self.assertEqual(reloaded_db['reports'][self.user_id].get('report_kind'), report_kind)
        self.bot.db = reloaded_db
        self.cog = modbot_module.Modbot(self.bot)
        return modbot_module.OpenReport(
            reloaded_db['reports'][self.user_id], self.user, self.thread,
            self.user.dm_channel, self.thread,
        )

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)

    async def relay(self, report, *, staff=False):
        sender = Mock(id=self.user_id + 1) if staff else self.user
        if staff:
            report = modbot_module.OpenReport(report.thread_info, self.user, self.thread,
                                              self.thread, self.user.dm_channel)
        message = Mock(author=sender, content='Here are more details', embeds=[], attachments=[], stickers=[])
        await self.cog.send_message(message, report)

    async def test_user_report_reminder_requires_a_later_message_and_is_sent_once(self):
        report = await self.open_and_restart('report_user')
        self.advance(30)
        await self.relay(report)
        self.advance(59)
        await self.relay(report)
        self.user.send.assert_not_awaited()

        self.advance(60)
        self.user.send.assert_not_awaited()
        await self.relay(report)
        self.user.send.assert_awaited_once()
        embed = self.user.send.call_args.kwargs['embed']
        self.assertEqual(embed.title, 'Ticket Information')
        self.assertIn('reported user’s username', embed.description)

        self.advance(60)
        await self.relay(report)
        self.user.send.assert_awaited_once()

    async def test_late_account_question_gets_generic_guidance_after_restart(self):
        report = await self.open_and_restart('account_question')
        self.advance(120)
        self.user.send.assert_not_awaited()
        await self.relay(report)
        embed = self.user.send.call_args.kwargs['embed']
        self.assertIn('Please be patient', embed.description)
        self.assertNotIn('reported user’s username', embed.description)

    async def test_unsupported_language_falls_back_to_english_on_late_message(self):
        hf.get_user_locale.return_value = 'unsupported'
        report = await self.open_and_restart(None)
        self.advance(60)
        await self.relay(report)
        embed = self.user.send.call_args.kwargs['embed']
        self.assertIn('Please be patient', embed.description)
        self.assertNotIn('reported user’s username', embed.description)

    async def test_late_reporter_followup_uses_saved_language(self):
        hf.get_user_locale.return_value = 'es'
        report = await self.open_and_restart('report_user')
        self.advance(60)
        await self.relay(report)
        embed = self.user.send.call_args.kwargs['embed']
        self.assertEqual(embed.title, 'Información del reporte')
        self.assertIn('Ten paciencia', embed.description)

    async def test_staff_reply_suppresses_reminder_for_the_rest_of_the_report(self):
        report = await self.open_and_restart('report_user')
        self.advance(30)
        await self.relay(report, staff=True)
        self.user.send.reset_mock()

        self.advance(60)
        await self.relay(report)
        self.advance(60)
        await self.relay(report)
        self.user.send.assert_not_awaited()

    def staff_message(self, report, content="Staff reply"):
        self.bot.user = Mock(id=10)
        self.thread.parent = Mock()
        self.thread.permissions_for.return_value = Mock(view_channel=True, send_messages_in_threads=True)
        staff = Mock(spec=discord.Member, id=20, bot=False, mention="<@20>")
        original = Mock(spec=discord.Message, author=self.bot.user)
        reference = Mock(channel_id=self.thread.id, message_id=71, resolved=original)
        message = Mock(spec=discord.Message, guild=self.guild, channel=self.thread, author=staff,
                       type=discord.MessageType.reply, reference=reference, mentions=[self.bot.user],
                       content=content, embeds=[], attachments=[], stickers=[])
        self.cog.find_current_guild = AsyncMock(
            return_value=modbot_module.OpenReport(report.thread_info, self.user, self.thread,
                                                self.thread, self.user.dm_channel),
        )
        return message

    async def test_only_a_reply_that_mentions_modbot_and_targets_its_message_is_relayed(self):
        report = await self.open_and_restart('report_user')
        message = self.staff_message(report)
        original = message.reference.resolved

        message.mentions = []
        await self.cog.on_message(message)
        self.cog.find_current_guild.assert_not_awaited()
        message.mentions = [self.bot.user]
        original.author = message.author
        await self.cog.on_message(message)
        self.cog.find_current_guild.assert_not_awaited()
        original.author = self.bot.user
        message.content = ""
        await self.cog.on_message(message)
        self.cog.find_current_guild.assert_not_awaited()
        message.content = "Staff reply"
        await self.cog.on_message(message)
        self.user.send.assert_awaited_once_with(">>> **Moderator 1**: Staff reply")
        self.assertTrue(report.thread_info["followup_answered"])
        self.assertEqual([call.args[1] for call in hf.try_add_reaction.await_args_list], ["🔇", "🔇", "🔇", "📨"])

    async def test_staff_notice_is_public_once_per_user_and_survives_restart(self):
        report = await self.open_and_restart('report_user')
        message = self.staff_message(report, content="")
        message.type = discord.MessageType.default
        self.thread.send.reset_mock()

        await asyncio.gather(self.cog.on_message(message), self.cog.on_message(message))
        self.cog.find_current_guild.assert_not_awaited()
        self.user.send.assert_not_awaited()
        self.thread.send.assert_awaited_once()
        self.assertIn("<@20> Replying to reports has changed", self.thread.send.await_args.args[0])
        self.assertEqual(json.loads(self.saved_json)["staff_reply_notice_seen"], [20])
        self.assertEqual([call.args[1] for call in hf.try_add_reaction.await_args_list], ["🔇", "🔇"])

        self.bot.db = db_module.str_keys_to_int_keys(json.loads(self.saved_json))
        self.cog = modbot_module.Modbot(self.bot)
        await self.cog.on_message(message)
        self.thread.send.assert_awaited_once()
        message.author = Mock(spec=discord.Member, id=21, bot=False, mention="<@21>")
        await self.cog.on_message(message)
        self.assertEqual(self.thread.send.await_count, 2)
        self.assertEqual(self.bot.db["staff_reply_notice_seen"], [20, 21])

    async def test_staff_reply_hint_is_posted_after_each_fifteen_consecutive_messages(self):
        report = await self.open_and_restart('report_user')
        message = self.staff_message(report, content="")
        message.type = discord.MessageType.default
        self.bot.db["staff_reply_notice_seen"] = [message.author.id]
        self.thread.send.reset_mock()

        for streak in range(2):
            for _ in range(14):
                await self.cog.on_message(message)
            self.assertEqual(self.thread.send.await_count, streak)
            await self.cog.on_message(message)
            self.assertEqual(self.thread.send.await_count, streak + 1)
            self.assertEqual(self.thread.send.await_args.args, (
                "To send a message to the reporter, use **Reply** on any Modbot message, including this one.",
            ))
        self.user.send.assert_not_awaited()

    async def test_modbot_message_resets_the_staff_reply_hint_count(self):
        report = await self.open_and_restart('report_user')
        message = self.staff_message(report, content="")
        message.type = discord.MessageType.default
        self.bot.db["staff_reply_notice_seen"] = [message.author.id]
        self.thread.send.reset_mock()

        for _ in range(14):
            await self.cog.on_message(message)
        await self.cog.on_message(Mock(author=Mock(id=self.bot.user.id, bot=True), channel=self.thread))
        for _ in range(14):
            await self.cog.on_message(message)
        self.thread.send.assert_not_awaited()
        await self.cog.on_message(message)
        self.thread.send.assert_awaited_once_with(modbot_module.STAFF_REPLY_HINT)

    async def test_native_close_and_finish_require_a_reply_and_are_not_forwarded(self):
        report = await self.open_and_restart('report_user')
        message = self.staff_message(report)
        self.cog.end_report = AsyncMock()
        for keyword, resolved in [("close", False), (" FINISH ", True)]:
            with self.subTest(keyword=keyword):
                self.cog.end_report.reset_mock()
                message.type = discord.MessageType.default
                message.content = keyword
                await self.cog.on_message(message)
                self.cog.end_report.assert_not_awaited()

                message.type = discord.MessageType.reply
                await self.cog.on_message(message)
                self.cog.end_report.assert_awaited_once_with(
                    self.cog.find_current_guild.return_value, error=False, finish=resolved,
                )
        self.user.send.assert_not_awaited()

    async def test_failed_staff_delivery_does_not_mark_ticket_answered(self):
        report = await self.open_and_restart('report_user')
        self.user.send.side_effect = RuntimeError("delivery failed")
        with self.assertRaises(RuntimeError):
            await self.relay(report, staff=True)
        self.assertFalse(report.thread_info["followup_answered"])
        self.assertEqual(report.thread_info["mods"], [])
        self.assertIn("followup_due_at", report.thread_info)

    async def test_no_mutual_guilds_closes_the_report_and_explains_the_failed_reply(self):
        for slash in (False, True):
            with self.subTest(slash=slash):
                report = await self.open_and_restart('report_user')
                message = self.staff_message(report)
                self.bot.db["staff_reply_notice_seen"] = [message.author.id]
                self.bot.db["scheduled_resolutions"] = {self.thread_id: {}}
                self.thread.send.reset_mock()
                self.user.send.reset_mock()
                self.user.send.side_effect = discord.Forbidden(
                    Mock(status=403), {"code": 50278, "message": "Cannot send messages due to having no mutual guilds"},
                )
                notice = (
                    "Discord couldn't deliver the reply because Modbot and the reporter no longer share a server. "
                    "The report was closed."
                )
                with (patch.object(hf, "close_thread", AsyncMock(), create=True) as close_thread,
                      patch.object(hf, "log_record_of_report", AsyncMock(), create=True)):
                    if slash:
                        self.cog.find_staff_report = self.cog.find_current_guild
                        interaction = Mock(channel=self.thread, user=message.author, edit_original_response=AsyncMock())
                        interaction.response.defer = AsyncMock()
                        await modbot_module.Modbot.reply.callback(self.cog, interaction, text=message.content)
                        interaction.edit_original_response.assert_awaited_once_with(content=notice)
                        self.thread.send.assert_not_awaited()
                    else:
                        await self.cog.on_message(message)
                        self.thread.send.assert_awaited_once_with(notice)
                        hf.try_add_reaction.assert_not_awaited()
                    close_thread.assert_awaited_once_with(self.thread, False)

                self.user.send.assert_awaited_once()
                self.assertNotIn(self.user_id, self.bot.db["reports"])
                self.assertNotIn(self.thread_id, self.bot.db["scheduled_resolutions"])
                self.assertFalse(report.thread_info["followup_answered"])

    async def test_staff_slash_reply_also_archives_an_attachment_in_the_thread(self):
        report = await self.open_and_restart('report_user')
        self.cog.can_use_report_thread = Mock(return_value=True)
        self.cog.find_staff_report = AsyncMock(
            return_value=modbot_module.OpenReport(report.thread_info, self.user, self.thread,
                                                self.thread, self.user.dm_channel),
        )
        interaction = Mock(channel=self.thread, user=Mock(id=self.user_id + 1, mention="<@20>"),
                           edit_original_response=AsyncMock())
        interaction.response.defer = AsyncMock()
        file = Mock(spec=discord.File)
        attachment = Mock(spec=discord.Attachment, to_file=AsyncMock(return_value=file))
        with patch.object(hf, "send_report_attachment", AsyncMock(), create=True) as send_attachment:
            await modbot_module.Modbot.reply.callback(self.cog, interaction, attachment=attachment)
            send_attachment.assert_awaited_once_with(self.user.dm_channel, attachment)
        interaction.response.defer.assert_awaited_once_with(thinking=True)
        interaction.edit_original_response.assert_awaited_once()
        record = interaction.edit_original_response.await_args.kwargs
        self.assertEqual(record["content"], "Sent to the reporter.")
        self.assertEqual(record["attachments"], [file])
        self.assertTrue(report.thread_info["followup_answered"])

    async def test_staff_slash_reply_leaves_a_public_record_of_the_text(self):
        report = await self.open_and_restart('report_user')
        self.cog.can_use_report_thread = Mock(return_value=True)
        self.cog.find_staff_report = AsyncMock(
            return_value=modbot_module.OpenReport(report.thread_info, self.user, self.thread,
                                                self.thread, self.user.dm_channel),
        )
        interaction = Mock(channel=self.thread, user=Mock(id=self.user_id + 1, mention="<@20>"),
                           edit_original_response=AsyncMock())
        interaction.response.defer = AsyncMock()
        text = "Here's the reply.\nAnother line with @everyone."

        await modbot_module.Modbot.reply.callback(self.cog, interaction, text=text)

        interaction.response.defer.assert_awaited_once_with(thinking=True)
        self.user.send.assert_awaited_once_with(f">>> **Moderator 1**: {text}")
        record = interaction.edit_original_response.await_args.kwargs
        self.assertEqual(record["embed"].description, text)
        self.assertEqual(record["allowed_mentions"].to_dict(), {"parse": []})

    async def test_closed_report_has_no_reminder(self):
        report = await self.open_and_restart('report_user')
        self.bot.db['reports'].clear()
        self.advance(60)
        await self.relay(report)
        self.user.send.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
