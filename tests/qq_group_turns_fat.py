"""Offline QQ handler check for the installed Group Chat Plus in the AstrBot 4.29.4 image."""
import asyncio
import json
import tempfile
import unittest
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot.api.message_components import At, Plain, Reply
from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.platform.astrbot_message import AstrBotMessage, Group, MessageMember, MessageType
from astrbot.core.platform.platform_metadata import PlatformMetadata
from astrbot.core.star.star_handler import EventType, star_handlers_registry
from data.plugins.astrbot_plugin_group_chat_plus import main as gcp
from plugin.astrbot_plugin_dsh_companion.qq_mentions import MentionPolicy


class EntryTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ids = count(1)
        self.history = []
        self.judge = SimpleNamespace(text_chat=AsyncMock(return_value=SimpleNamespace(completion_text='{"turn":"silent"}')))
        self.context = SimpleNamespace(get_config=lambda **kw: {}, get_registered_star=lambda name: None,
                                       get_provider_by_id=lambda name: self.judge, get_llm_tool_manager=lambda: None,
                                       persona_manager=SimpleNamespace(get_default_persona_v3=AsyncMock(
                                           return_value={"name": "小鱼", "prompt": "本群的小鱼"})))
        schema = json.loads(Path(gcp.__file__).with_name("_conf_schema.json").read_text())
        cfg = {k: v.get("default") for k, v in schema.items() if "default" in v}
        cfg.update(qq_addressed_turns=True, qq_turn_names=["小鱼"], initial_probability=0.01,
                   decision_ai_provider_id="judgment", enable_reply_density_limit=False,
                   reply_density_window_seconds=1, reply_density_max_replies=1,
                   enable_group_wait_window=False, enable_frequency_adjuster=False,
                   enable_private_chat=False, enable_proactive_chat=False, enable_idle_cache_flush=False,
                   enable_message_quality_scoring=False, enable_image_processing=False,
                   enable_attention_mechanism=False, enable_debug_log=False, max_context_messages=0,
                   concurrent_mode="legacy", trigger_keywords=[], enable_duplicate_filter=True)
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        with patch.object(gcp.StarTools, "get_data_dir", return_value=Path(scratch.name)):
            self.plugin = gcp.ChatPlus(self.context, cfg)

        # No platform, DSH or history DB connections; exercise the real group handler
        # through the construction and decoration of AstrBot's provider request.
        async def content(event, *args, **kwargs):
            text = event.get_message_str()
            cached = {"content": text, "sender_id": event.get_sender_id(), "sender_name": event.get_sender_name()}
            return True, text, text, text, [], self.history, cached, False, {}
        self.plugin._process_message_content = content
        self.enterContext(patch.object(gcp.ContextManager, "save_user_message", new_callable=AsyncMock))

    def event(self, *parts, group="g"):
        msg = AstrBotMessage()
        msg.type = MessageType.GROUP_MESSAGE
        msg.message_id = str(next(self.ids))
        msg.self_id = "11"
        msg.group = Group(group_id=group)
        msg.sender = MessageMember(user_id="22", nickname="甲")
        msg.message = list(parts)
        msg.message_str = "".join(p.text for p in parts if isinstance(p, Plain))
        msg.raw_message = {}
        event = AstrMessageEvent(msg.message_str, msg, PlatformMetadata("aiocqhttp", "test", "qq"), group)
        event.is_at_or_wake_command = any(isinstance(p, At) and str(p.qq) == "11" for p in parts)
        return event

    async def consume(self, event, sent=True):
        results = []
        async for result in self.plugin.on_group_message(event):
            self.assertIsInstance(result, gcp.ProviderRequest)
            await self.plugin.on_llm_request(event, result)
            results.append(result)
            event._has_send_oper = sent  # the real OneBot adapter sets this after await send succeeds
        return results

    async def test_addressed_evaluation_passes_source_and_analysis_guidance_to_reply(self):
        event = self.event(At(qq="11"), Plain("两条徒步线爬升相同，一条有碎石长下坡。第一次走选哪条？"))
        result, = await self.consume(event)
        instructions = result.system_prompt
        self.assertIn("碎石长下坡", result.prompt)
        self.assertIn("实际掌握的细节和理由", instructions)
        self.assertNotIn("不负责分析", instructions)
        self.assertNotIn("不要把依据、过程或来源说出来", instructions)

    async def test_actual_entry_recognises_direct_followups_and_releases_failed_send(self):
        self.plugin._check_probability_before_processing = AsyncMock(return_value=False)
        self.plugin._check_ai_decision = AsyncMock(return_value=False)
        event = self.event(Plain("那后来呢？"))
        self.judge.text_chat.return_value.completion_text = '{"turn":"addressed"}'
        results = await self.consume(event)
        self.assertEqual(len(results), 1)
        self.assertEqual(event.get_extra("dfy_qq_turn"), "addressed")
        self.assertIn("正事认真回答", results[0].system_prompt)
        self.plugin._check_probability_before_processing.assert_not_awaited()
        self.plugin._check_ai_decision.assert_not_awaited()
        self.judge.text_chat.reset_mock()
        for kind, parts in [
            ("mention", [At(qq="11"), Plain("在吗")]),
            ("quote", [Reply(id="x", sender_id=11), Plain("为什么")]),
        ]:
            event = self.event(*parts)
            self.assertEqual(len(await self.consume(event)), 1)
            self.assertEqual(event.get_extra("dfy_qq_turn"), kind)
        self.judge.text_chat.assert_not_awaited()
        self.judge.text_chat.return_value.completion_text = '{"turn":"reaction","quote":"跑完五公里"}'
        self.plugin.qq_turn_window.draw = lambda: 0.39
        for _ in range(7):
            self.assertEqual(len(await self.consume(self.event(Plain("今天跑完五公里")))), 1)
        self.assertEqual(await self.consume(self.event(Plain("我也跑完五公里啦"))), [])
        self.assertEqual(len(await self.consume(self.event(At(qq="11"), Plain("来看一下")))), 1)
        other = self.event(Plain("刚跑完五公里"), group="other")
        self.assertEqual(len(await self.consume(other, sent=False)), 1)
        self.assertNotIn(("qq", "other"), self.plugin.qq_turn_window.pending)
        self.assertNotIn(("qq", "other"), self.plugin.qq_turn_window.sent)

    async def test_qq_self_mention_while_sender_has_open_window(self):
        self.plugin.enable_group_wait_window = True
        self.plugin._maybe_intercept_for_wait_window = AsyncMock(return_value=True)
        event = self.event(At(qq="11"), Plain("回我一下"))
        self.assertEqual(len(await self.consume(event)), 1)
        self.plugin._maybe_intercept_for_wait_window.assert_not_awaited()

    async def test_unknown_ambient_question_never_enters_default_or_character_reply(self):
        self.plugin.qq_turn_window.draw = lambda: 0
        for verdict in ['{"turn":"silent"}', '{"turn":"history","quote":"这周三抽奖"}', 'no']:
            self.judge.text_chat.return_value.completion_text = verdict
            event = self.event(Plain("咱们群什么时候抽奖？"))
            event.is_at_or_wake_command = True
            self.assertEqual(await self.consume(event), [])
            self.assertEqual(event.get_extra("dfy_qq_turn"), "silent")
            self.assertTrue(event.call_llm)
        self.assertFalse(self.plugin.qq_turn_window.sent)
        self.assertFalse(self.plugin.qq_turn_window.pending)
        self.history.append(SimpleNamespace(sender=MessageMember(user_id="33", nickname="乙"),
                                            message_str="听说本周五，是真的吗？"))
        self.judge.text_chat.return_value.completion_text = '{"turn":"history","quote":"本周五"}'
        self.assertEqual(await self.consume(self.event(Plain("抽奖时间定了吗？"))), [])
        self.history.append(SimpleNamespace(sender=MessageMember(user_id="33", nickname="乙"),
                                            message_str="定好了，本周六晚八点抽奖。"))
        self.judge.text_chat.return_value.completion_text = '{"turn":"history","quote":"本周六晚八点抽奖"}'
        result, = await self.consume(self.event(Plain("咱们群什么时候抽奖？")))
        self.assertIn("本周六晚八点抽奖", result.prompt)
        self.assertEqual(len(self.plugin.qq_turn_window.sent[("qq", "g")]), 1)

    async def test_character_can_decline_an_eligible_ambient_turn_before_sending(self):
        self.plugin.qq_turn_window.draw = lambda: 0
        self.judge.text_chat.return_value.completion_text = '{"turn":"common","quote":"闰年"}'
        event = self.event(Plain("闰年怎么算？"))
        handler = self.plugin.on_group_message(event)
        req = await anext(handler)
        try:
            await self.plugin.on_llm_request(event, req)
            self.assertIn("[NO_REPLY]", req.system_prompt)
            event.set_result(event.plain_result("[NO_REPLY]").set_result_content_type(gcp.ResultContentType.LLM_RESULT))
            await self.plugin.on_decorating_result(event)
            self.assertFalse(event.get_result() and event.get_result().chain)
            self.assertFalse(self.plugin.qq_turn_window.pending)
        finally:
            await handler.aclose()
        self.assertFalse(self.plugin.qq_turn_window.sent)

    async def test_ambient_reply_does_not_answer_an_earlier_cached_question(self):
        self.plugin.max_context_messages = -1
        del self.plugin._process_message_content  # use the real preprocessing and cache merge
        self.enterContext(patch.object(gcp.ContextManager, "get_history_messages_with_fallback",
                                       new=AsyncMock(return_value=[])))
        self.plugin.qq_turn_window.draw = lambda: 0
        previous = "这个群什么时候抽奖？"
        self.judge.text_chat.return_value.completion_text = '{"turn":"silent"}'
        self.assertEqual(await self.consume(self.event(Plain(previous))), [])
        self.judge.text_chat.return_value.completion_text = '{"turn":"reaction","quote":"跑完五公里"}'
        follow = self.event(Plain("我第一次跑完五公里！"))
        follow.message_obj.sender.user_id = "33"
        result, = await self.consume(follow)
        decision_history = json.loads(self.judge.text_chat.await_args.kwargs["prompt"])["history"]
        self.assertTrue(any(previous in row["text"] for row in decision_history))
        self.assertIn("跑完五公里", result.prompt)
        self.assertNotIn(previous, result.prompt)
        self.assertNotIn(previous, str(result.contexts))

    async def test_first_delivered_bubble_starts_window_and_second_counts_once(self):
        event = self.event(At(qq="11"), Plain("听着呢"))
        handler = self.plugin.on_group_message(event)
        await anext(handler)
        try:
            key = ("qq", "g")
            self.assertIn(key, self.plugin.qq_turn_window.pending)
            event._has_send_oper = True
            await self.plugin.after_message_sent(event)
            await self.plugin.after_message_sent(event)
            self.assertNotIn(key, self.plugin.qq_turn_window.pending)
            self.assertEqual(len(self.plugin.qq_turn_window.sent[key]), 1)
        finally:
            await handler.aclose()

    async def test_same_speaker_addition_can_make_the_whole_turn_addressed(self):
        self.plugin.enable_group_wait_window = True
        self.plugin.group_wait_window_timeout_ms = 500
        self.plugin._group_wait_window_max_extra = 1
        self.plugin.pending_cache_max_count = 10
        self.plugin.qq_turn_window.draw = lambda: 0.99
        async def from_burst(**kwargs):
            body = json.loads(kwargs["prompt"])
            kind = "addressed" if "你怎么想的" in body["followups"] else "silent"
            return SimpleNamespace(completion_text=json.dumps({"turn": kind}))
        self.judge.text_chat.side_effect = from_burst
        batches = await asyncio.gather(self.consume(self.event(Plain("我看完了"))),
                                       self.consume(self.event(Plain("你怎么想的"))))
        self.assertEqual([len(batch) for batch in batches], [0, 1])
        self.assertEqual(len(self.plugin.qq_turn_window.sent[("qq", "g")]), 1)
        self.judge.text_chat.assert_awaited_once()

    async def test_mention_takes_over_earlier_waiting_turn_without_double_reply(self):
        self.plugin.enable_group_wait_window = True
        self.plugin.group_wait_window_timeout_ms = 500
        self.plugin._group_wait_window_max_extra = 2
        self.plugin.pending_cache_max_count = 10
        opening = self.event(At(qq="33"), Plain("我看完了"))
        original_lookup = self.plugin._check_mention_others
        async def slow_first_lookup(event):
            if event is opening:
                await asyncio.sleep(0.2)
            return await original_lookup(event)
        self.plugin._check_mention_others = slow_first_lookup
        self.plugin.qq_turn_window.draw = lambda: 0.0
        first, results = await asyncio.gather(self.consume(opening),
                                              self.consume(self.event(At(qq="11"), Plain("你呢"))))
        self.assertEqual(first, [])
        self.assertEqual(len(results), 1)
        self.assertIn("我看完了", results[0].prompt)
        self.assertIn("你呢", results[0].prompt)
        self.assertEqual(len(self.plugin.qq_turn_window.sent[("qq", "g")]), 1)
        self.judge.text_chat.assert_not_awaited()

    async def test_own_at_among_multiple_mentions_and_clear_name_have_priority(self):
        self.plugin.enable_ignore_at_all = True
        self.plugin.enable_ignore_at_others = True
        self.plugin.qq_turn_window.draw = lambda: 0.99
        self.judge.text_chat.return_value.completion_text = '{"turn":"silent"}'
        for parts in [(At(qq="all"), At(qq="11"), Plain("看看")), (Plain("小鱼，在吗"),)]:
            self.assertEqual(len(await self.consume(self.event(*parts))), 1)
        self.judge.text_chat.assert_not_awaited()

    async def test_actual_public_sleep_phase_and_room_cue_reach_dsh_request(self):
        core = SimpleNamespace(activated=True, star_cls=SimpleNamespace(
            cfg=lambda: {"enabled": True, "wake_hour": 8, "sleep_hour": 23}))
        self.context.get_registered_star = lambda name: core if name == "astrbot_plugin_affective_core" else None
        with patch.object(gcp.qq_group_turns, "time", SimpleNamespace(time=lambda: 57600)):
            # 1970-01-02 00:00 Shanghai
            result, = await self.consume(self.event(At(qq="11"), Plain("我今天好难过")))
        self.assertIn("有些困", result.system_prompt)
        self.assertIn("分清是谁遇到了什么", result.system_prompt)

    async def test_other_quote_and_at_all_are_classified_and_private_ignored(self):
        self.plugin.qq_turn_window.draw = lambda: 0.95
        self.judge.text_chat.return_value.completion_text = '{"turn":"common","quote":"闰年"}'
        for part in [Reply(id="x", sender_id=33), At(qq="all")]:
            event = self.event(part, Plain("闰年怎么算？"))
            event.is_at_or_wake_command = True
            self.assertEqual(await self.consume(event), [])
            self.assertEqual(event.get_extra("dfy_qq_turn"), "miss")
            self.assertTrue(event.call_llm)  # prevent AstrBot's separate default wake path
            self.assertTrue(json.loads(self.judge.text_chat.await_args.kwargs["prompt"])["mentions_others"])
        event = self.event(Plain("私聊"))
        event.is_private_chat = lambda: True
        self.assertEqual(await self.consume(event), [])
        self.assertIsNone(event.get_extra("dfy_qq_turn"))

    def enable_owner(self):
        star = SimpleNamespace(activated=True, star_cls=SimpleNamespace(config={
            "owner_private_scopes": ["qq:FriendMessage:555", "wx:FriendMessage:777"]}))
        self.context.get_registered_star = lambda name: star if name == "astrbot_plugin_dsh_companion" else None
        self.plugin.qq_turn_window.draw = lambda: 0.999

    async def test_real_owner_at_sends_only_a_public_draft_or_stays_quiet(self):
        self.enable_owner()
        event = self.event(At(qq="555"), Plain("活动在哪报名？"))
        self.judge.text_chat.return_value.completion_text = '{"reply":"群公告里的报名表就行。"}'
        with patch.object(gcp.ReplyHandler, "generate_reply", new_callable=AsyncMock) as main_model:
            replies = [res async for res in self.plugin.on_group_message(event)]
            self.assertEqual(len(replies), 1)
            self.assertEqual(replies[0].chain[0].text, "群公告里的报名表就行。")
            self.assertTrue(event.call_llm)
            main_model.assert_not_awaited()
        self.assertEqual(event.get_extra("dfy_qq_turn"), "owner_help")
        self.judge.text_chat.return_value.completion_text = '{"reply":null}'
        self.plugin.qq_turn_window.draw = lambda: 0
        event = self.event(At(qq="555"), Plain("你能替我签名确认吗？"))
        self.assertEqual(await self.consume(event), [])
        self.assertEqual(event.get_extra("dfy_qq_turn"), "owner_silent")
        self.assertTrue(event.call_llm)

    async def test_mention_only_room_rejects_owner_mentions_and_accepts_bot_mentions(self):
        self.enable_owner()
        policy = MentionPolicy({"qq_mention_only_groups": ["g"],
                                "owner_private_scopes": ["qq:FriendMessage:555"]})
        handler = next(h for h in star_handlers_registry
                       if h.event_type == EventType.AdapterMessageEvent
                       and h.handler_module_path == gcp.__name__ and h.handler_name == "on_group_message")
        policy.install([handler])
        self.addCleanup(policy.remove, [handler])
        admitted = handler.event_filters[0]
        for event in (self.event(Plain("小鱼，在吗")), self.event(Reply(id="x", sender_id=11)),
                      self.event(At(qq="555"), Plain("报名入口在哪？"))):
            self.assertFalse(admitted.filter(event, {}))
            self.assertTrue(event.call_llm)
        event = self.event(At(qq="11"), Plain("回我一下"))
        self.assertTrue(admitted.filter(event, {}))
        self.assertEqual(len(await self.consume(event)), 1)
        self.assertEqual(event.get_extra("dfy_qq_turn"), "mention")
        self.judge.text_chat.assert_not_awaited()

    async def test_owner_at_carries_through_burst_and_owner_reply_cancels_only_its_group(self):
        self.enable_owner()
        self.plugin.enable_group_wait_window = True
        self.plugin.group_wait_window_timeout_ms = 150
        self.plugin.pending_cache_max_count = 10
        self.plugin._group_wait_window_max_extra = 2
        async def collect(event):
            return [res async for res in self.plugin.on_group_message(event)]
        self.judge.text_chat.return_value.completion_text = '{"reply":"点群公告里的报名表。"}'
        first, second = await asyncio.gather(collect(self.event(At(qq="555"))),
                                             collect(self.event(Plain("报名入口？"))))
        self.assertEqual([len(first),len(second)],[0,1])
        self.assertIn("报名入口", self.judge.text_chat.await_args.kwargs["prompt"])
        async def scenario(owner_group):
            entered, release = asyncio.Event(), asyncio.Event()
            async def draft(**kw):
                if "group_history" in json.loads(kw["prompt"]):
                    entered.set(); await release.wait()
                    return SimpleNamespace(completion_text='{"reply":"周五。"}')
                return SimpleNamespace(completion_text='{"turn":"silent"}')
            self.judge.text_chat.side_effect = draft
            job = asyncio.create_task(collect(self.event(At(qq="555"),Plain("报名截止哪天？"))))
            await asyncio.wait_for(entered.wait(), 2)
            owner = self.event(Plain("我来回"),group=owner_group)
            owner.message_obj.sender.user_id = "555"
            owner._has_send_oper = True  # an earlier handler already handled the owner’s message
            await collect(owner)
            release.set()
            return await job
        self.assertEqual(await scenario("g"), [])
        self.assertEqual(len(await scenario("another")),1)

    async def test_delivered_owner_answer_enters_group_history_exactly_once(self):
        self.enable_owner()
        event = self.event(At(qq="555"), Plain("报名入口在哪？"))
        self.judge.text_chat.return_value.completion_text = '{"reply":"看群公告。"}'
        record = AsyncMock()
        with patch.object(gcp.ContextManager, "save_bot_message", record):
            handler = self.plugin.on_group_message(event)
            result = await anext(handler)
            try:
                event.set_result(result)
                event._has_send_oper = True
                await self.plugin.after_message_sent(event)
                await self.plugin.after_message_sent(event)
                record.assert_awaited_once()
                self.assertIn("看群公告。", str(record.await_args))
            finally:
                await handler.aclose()

    async def test_plain_owner_text_other_at_and_self_at_keep_existing_logic(self):
        self.enable_owner()
        for part in (Plain("@555 你在吗"), At(qq="777"), Reply(id="x",sender_id=555), At(qq="all")):
            self.assertEqual(await self.consume(self.event(part,Plain("群里聊聊"))),[])
            self.assertNotIn("group_history", json.loads(self.judge.text_chat.await_args.kwargs["prompt"]))
        event = self.event(At(qq="555"), At(qq="11"), Plain("小鱼你也说说"))
        self.assertEqual(len(await self.consume(event)),1)
        self.assertEqual(event.get_extra("dfy_qq_turn"),"mention")


if __name__ == "__main__":
    unittest.main()
