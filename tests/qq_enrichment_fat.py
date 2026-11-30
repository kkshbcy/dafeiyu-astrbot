"""Offline QQ integration checks using the deployed AstrBot image and pinned plugins."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from astrbot.core.agent.tool import FunctionTool, ToolSet
from astrbot.core.provider.entities import ProviderRequest
from astrbot_plugin_memewiki.main import MemeWiki
from astrbot_plugin_video_storyboard.main import VideoStoryboardPlugin
from astrbot_plugin_video_storyboard.knowledge import Knowledge
from astrbot_plugin_video_storyboard.bilibili import VideoError
from plugin.astrbot_plugin_dsh_companion.contract import allowed_tools
from plugin.astrbot_plugin_dsh_companion.main import Companion, Harness


def event(room, text="", chain=(), raw=None):
    extras = {}
    return NS(
        unified_msg_origin=f"qq:GroupMessage:{room}", message_str=text,
        get_self_id=lambda: "700", get_sender_id=lambda: "751",
        get_sender_name=lambda: "访客", get_group_id=lambda: room, get_platform_name=lambda: "aiocqhttp",
        message_obj=NS(self_id="700", message_id="fixture", message_str=text, raw_message=raw or {}),
        get_messages=lambda: list(chain), get_message_str=lambda: text,
        get_extra=extras.get, set_extra=extras.__setitem__, is_admin=lambda: True,
        plain_result=lambda value: value, is_stopped=lambda: False,
    )


class EnrichmentTests(unittest.IsolatedAsyncioTestCase):
    async def test_qq_harness_receives_video_evidence_and_meme_tool(self):
        video = object.__new__(VideoStoryboardPlugin)
        video.config = {"chat_trigger_mode": "passive", "long_video_notice_enabled": False}
        video.context = NS(get_config=lambda _: {}, get_registered_star=lambda _: None)
        video.pending_shares = {}
        video.analyzer = NS(understand=AsyncMock(return_value={"title": "片段", "visual": True,
            "understanding": "主角把伞留在了门口"}))
        bridge = object.__new__(Companion)
        bridge.context = video.context
        bridge.config = {"owner_private_scopes":[]}
        e = event("11", "你怎么看", [NS(type="at", qq="700"), NS(type="plain", text="BV1GJ411x7h7")])
        tools = ToolSet()
        tools.add_tool(FunctionTool(name="search_meme_wiki", description="查梗", parameters={"type":"object","properties":{}}))
        req = ProviderRequest(prompt="你怎么看", system_prompt="原来的人设", func_tool=tools)
        req.conversation = NS(cid="current")
        await video.on_message(e)
        await bridge.bind_turn(e, req)
        await video.inject_video_knowledge(e, req)
        harness = Harness({"id":"fat", "type":"dsh_companion_acp"}, {})
        reader, writer = AsyncMock(), Mock()
        reader.readline.return_value = '{"ok":true,"text":"我觉得这个选择很贴合她。"}\n'.encode()
        writer.drain = AsyncMock()
        writer.wait_closed = AsyncMock()
        with patch("asyncio.open_unix_connection", AsyncMock(return_value=(reader,writer))):
            answer = await harness.text_chat(prompt=req.prompt, session_id=req.session_id,
                system_prompt=req.system_prompt, extra_user_content_parts=req.extra_user_content_parts,
                func_tool=req.func_tool)
        packet = json.loads(writer.write.call_args.args[0])
        self.assertIn("原来的人设",packet["system"])
        self.assertEqual(str(packet["recent"]).count("主角把伞留在了门口"),1)
        self.assertEqual([t["name"] for t in packet["tools"]],["search_meme_wiki"])
        self.assertTrue(packet["binding"])
        self.assertEqual(answer.completion_text,"我觉得这个选择很贴合她。")

    def test_tool_only_offered_in_main_qq(self):
        schema = {"type": "function", "function": {"name": "search_meme_wiki"}}
        for qq in (False, True):
            for main in (False, True):
                self.assertEqual(allowed_tools([schema], main, False, qq=qq),
                                 [schema["function"]] if qq and main else [])

    async def test_chat_terms_do_not_escape_through_commands_tools_or_prefetch(self):
        async def command(plugin, room, text):
            return [v async for v in plugin.slang_cmd(event(room, text))]
        with tempfile.TemporaryDirectory() as tmp, patch.object(MemeWiki, "_resolve_data_dir", return_value=Path(tmp)):
            def new():
                p = MemeWiki(Mock(), {"inject_guidance": False, "reply_mode": "text", "gate_mode": "rules"})
                p._search_online = AsyncMock(return_value=None)
                return p
            p = new()
            term = "云朵扳手"
            await asyncio.gather(command(p, "11", f"/黑话 {term} 红门含义"),
                                 command(p, "22", f"/黑话 {term} 蓝门含义"))
            p = new()
            for room, own, other in (("11", "红门含义", "蓝门含义"), ("22", "蓝门含义", "红门含义")):
                e = event(room, term+"是什么梗")
                look = await p.search_meme_wiki(e, term)
                result = [v async for v in p.meme_cmd(e, term)]
                listing = await command(p, room, "/黑话 列表")
                req = NS(extra_user_content_parts=[])
                await p.prefetch_meme(e, req)
                for answer in (look, str(result), str(listing), str(req.extra_user_content_parts)):
                    self.assertIn(own, answer)
                    self.assertNotIn(other, answer)
            await command(p, "11", "/黑话 删除 "+term)
            self.assertNotIn("红门含义", await p.search_meme_wiki(event("11"), term))
            self.assertIn("蓝门含义", await p.search_meme_wiki(event("22"), term))
            self.assertNotIn("蓝门含义", await p.search_meme_wiki(event("33"), term))

    async def test_addressed_video_attaches_evidence_once_to_the_existing_turn(self):
        bv = "BV1GJ411x7h7"
        card = NS(type="json", data=json.dumps({"meta": {"detail_1": {"qqdocurl": "https://www.bilibili.com/video/"+bv+"?p=2"}}}))
        plain = NS(type="plain", text=bv)
        at = NS(type="at", qq="700")
        other = NS(type="at", qq="701")
        for chain, raw, should_read in (
            ([at, card], {}, True), ([at, plain], {}, True), ([card], {}, False),
            ([plain], {}, False), ([other, card], {}, False), ([NS(type="at", qq="all"), plain], {}, False),
            ([NS(type="plain", text="你怎么看？"), card], {}, True),
            ([card], {"message":[{"type":"at","data":{"qq":"700"}}]}, True),
            ([at, NS(type="reply", chain=[card])], {}, True),
        ):
            with self.subTest(chain=chain, raw=raw):
                bot = object.__new__(VideoStoryboardPlugin)
                bot.config = {"chat_trigger_mode":"passive","long_video_notice_enabled":False}
                bot.pending_shares = {}
                bot.context = NS(get_config=lambda _: {}, get_registered_star=lambda _: None)
                bot.analyzer = NS(understand=AsyncMock(return_value={"title":"测试视频","visual":True,
                    "understanding":"镜头切到空椅子"}),knowledge=Mock(retrieve=Mock(return_value=[])))
                e = event("11", chain=chain, raw=raw)
                req = NS(extra_user_content_parts=[], func_tool=None, system_prompt="原角色")
                await bot.on_message(e)
                await bot.inject_video_knowledge(e, req)
                await bot.inject_video_knowledge(e, req)
                self.assertEqual(bot.analyzer.understand.await_count, int(should_read))
                self.assertEqual(str(req.extra_user_content_parts).count("镜头切到空椅子"), int(should_read))
                self.assertEqual(req.system_prompt,"原角色")

    def test_followup_to_just_shared_video_requires_the_same_group_and_sender(self):
        bot = object.__new__(VideoStoryboardPlugin)
        bot.context = NS(get_registered_star=lambda _: None)
        bot.pending_shares = {}
        link = NS(type="plain", text="https://b23.tv/example")
        at = NS(type="at", qq="700")
        request = [at, NS(type="plain", text="你怎么看？")]
        with patch("time.monotonic", return_value=100):
            self.assertTrue(bot.route(event("11", chain=[link]))["passive"])
            self.assertFalse(bot.route(event("22", chain=request))["refs"])
            stranger = event("11", chain=request)
            stranger.get_sender_id = lambda: "752"
            self.assertFalse(bot.route(stranger)["refs"])
            self.assertFalse(bot.route(event("11", chain=[at]))["refs"])
            self.assertFalse(bot.route(event("11", chain=[at, NS(type="plain", text="？")]))["refs"])
            self.assertFalse(bot.route(event("11", chain=[at, NS(type="plain",text="吃了没")]))["refs"])
            self.assertEqual(bot.route(event("11", chain=request))["refs"], [{"short":"https://b23.tv/example"}])
            self.assertFalse(bot.route(event("11", chain=request))["refs"])
            bot.route(event("11", chain=[link]))
        with patch("time.monotonic", return_value=240):
            self.assertFalse(bot.route(event("11", chain=request))["refs"])

    async def test_discussed_video_survives_other_sharers_and_opposing_opinions(self):
        bot = object.__new__(VideoStoryboardPlugin)
        bot.config = {"chat_trigger_mode": "passive", "long_video_notice_enabled": False}
        bot.context = NS(get_config=lambda _: {}, get_registered_star=lambda _: None)
        bot.pending_shares = {}
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        knowledge = Knowledge(Path(tmp) / "video.sqlite")
        knowledge.remember(bot.scope(event("11")), "old", {"title": "别人的旧视频"})
        bot.analyzer = NS(knowledge=knowledge)
        async def understand(ref, *args, **kwargs):
            return {"title": ref["bvid"], "understanding": "铜管突然停住", "visual": True}
        bot.analyzer.understand = AsyncMock(side_effect=understand)
        at = NS(type="at", qq="700")
        def plain(text):
            return NS(type="plain", text=text)
        async def turn(user, text, *chain, room="11"):
            e = event(room, text, [at, *chain, plain(text)])
            e.get_sender_id = lambda: user
            req = NS(extra_user_content_parts=[], func_tool=None)
            await bot.on_message(e)
            await bot.inject_video_knowledge(e, req)
            return str(req.extra_user_content_parts)
        a, b = "BV1GJ411x7h7", "BV11Rsb6sEPy"
        await turn("甲", a)
        await turn("乙", b)
        for opinion in ("你看到了吗", "我很喜欢这个结尾，你呢", "我觉得结尾有点用力过猛，你呢"):
            answer = await turn("甲", opinion)
            self.assertIn(a, answer)
            self.assertNotIn(b, answer)
        self.assertEqual(bot.analyzer.understand.await_count, 2)
        self.assertNotIn(a, await turn("甲", "看到了吗", room="22"))
        self.assertNotIn("别人的旧视频", await turn("丙", "刚才那个视频怎么样"))
        self.assertIn("别人的旧视频", await turn("甲", "之前的《别人的旧视频》怎么样"))
        quoted = NS(type="reply", chain=[plain(b)])
        answer = await turn("甲", "评价下", quoted)
        self.assertIn(b, answer)
        self.assertNotIn(a, answer)
        self.assertNotIn(b, await turn("甲", "这张图怎么样", NS(type="image")))
        self.assertNotIn(b, await turn("甲", "看到了吗"))
        self.assertNotIn("别人的旧视频", await turn("甲", "刚才有人叫我吗"))

    async def test_slow_old_video_cannot_replace_new_one_and_failed_read_can_retry(self):
        bot = object.__new__(VideoStoryboardPlugin)
        bot.config = {"chat_trigger_mode": "passive", "private_chat": True, "long_video_notice_enabled": False}
        bot.context = NS(get_config=lambda _: {}, get_registered_star=lambda _: None)
        bot.pending_shares = {}
        a, b = "BV1GJ411x7h7", "BV11Rsb6sEPy"
        started, resume = asyncio.Event(), asyncio.Event()
        async def read(ref, *args, **kwargs):
            if ref["bvid"] == a:
                started.set()
                await resume.wait()
            return {"title": ref["bvid"], "understanding": "街灯逐盏亮起"}
        bot.analyzer = NS(understand=AsyncMock(side_effect=read))
        async def turn(text):
            e = event("", text, [NS(type="plain", text=text)])
            e.unified_msg_origin = "qq:FriendMessage:751"
            req = NS(extra_user_content_parts=[], func_tool=None)
            await bot.on_message(e)
            await bot.inject_video_knowledge(e, req)
            return str(req.extra_user_content_parts)
        early = asyncio.create_task(turn("评价下 " + a))
        try:
            await asyncio.wait_for(started.wait(), 2)
            self.assertIn(b, await turn("评价下 " + b))
        finally:
            resume.set()
            await early
        self.assertIn(b, await turn("你看到了吗"))
        self.assertEqual(bot.analyzer.understand.await_count, 2)
        with patch("time.monotonic", return_value=10**12):
            self.assertNotIn(b, await turn("你看到了吗"))
        self.assertNotIn(a, await turn(a))
        bot.analyzer.understand.side_effect = VideoError("这次没读到")
        self.assertIn("这次没读到", await turn("看到了吗"))
        bot.analyzer.understand.side_effect = read
        self.assertIn(a, await turn("看到了吗"))

if __name__ == "__main__":
    unittest.main()
