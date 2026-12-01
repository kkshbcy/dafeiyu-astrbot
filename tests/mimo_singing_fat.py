"""Run offline with the pinned AstrBot and MiMo plugins on PYTHONPATH."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from astrbot.api.event import MessageEventResult
from astrbot.api.message_components import Plain, Record
from astrbot.core.agent.tool import FunctionTool
from astrbot.core.astr_agent_tool_exec import FunctionToolExecutor
from data.plugins.astrbot_plugin_mimo_tts.main import MiMoTTSPlugin


class SingingRoute(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        config = SimpleNamespace(nl_sing_enabled=True, nl_sing_tool=True,
                                 nl_sing_cooldown=30, adaptive_triggers=[])
        self.plugin = SimpleNamespace(config=config, _nl_sing_last={},
                                      _get_event_settings=lambda e: (e.unified_msg_origin, {}),
                                      _do_tts=AsyncMock(return_value=Path("/tmp/song.wav")))

    def event(self, origin, text):
        results = []
        return SimpleNamespace(get_platform_name=lambda: "aiocqhttp", unified_msg_origin=origin,
                               is_wake=True, message_str=text, stop_event=Mock(),
                               send=AsyncMock(), plain_result=lambda text: MessageEventResult().message(text),
                               chain_result=lambda chain: MessageEventResult(chain=chain),
                               set_result=results.append, clear_result=results.clear,
                               get_result=lambda: results[-1] if results else None)

    async def test_qq_defers_title_and_spoken_request_to_chat(self):
        for origin in ("qq:FriendMessage:1", "qq:GroupMessage:2"):
            for text in ("唱一首《晴天》吧", "你会唱歌吗？", "用语音说晚安"):
                event = self.event(origin, text)
                await MiMoTTSPlugin.on_nl_sing(self.plugin, event)
                await MiMoTTSPlugin.on_nl_voice(self.plugin, event)
                event.stop_event.assert_not_called()
                event.send.assert_not_awaited()
        self.plugin._do_tts.assert_not_awaited()

    async def test_song_returns_one_record_to_the_current_turn(self):
        for origin in ("qq:FriendMessage:1", "qq:GroupMessage:2"):
            event = self.event(origin, "给我哼两句")
            async def sing(event, style, lyrics):
                return await MiMoTTSPlugin.mimo_sing_song(self.plugin, event, style, lyrics)
            tool = FunctionTool(name="mimo_sing_song", description="sing", parameters={}, handler=sing)
            context = SimpleNamespace(context=SimpleNamespace(event=event), tool_call_timeout=5)
            results = [item async for item in FunctionToolExecutor._execute_local(
                tool, context, style="", lyrics="小雨敲窗，晚风轻轻")]
            self.plugin._do_tts.assert_awaited_with("小雨敲窗，晚风轻轻", origin,
                                                    settings_override={"sing": True})
            self.assertEqual(results, [None])  # AstrBot ends the tool loop at direct delivery.
            event.send.assert_awaited_once()
            sent = event.send.await_args.args[0].chain
            self.assertEqual(len(sent), 1)
            self.assertIsInstance(sent[0], Record)
            self.assertIsNone(event.get_result())
            await MiMoTTSPlugin.mimo_sing_song(self.plugin, event, "", "再唱一遍")
        self.assertEqual(self.plugin._do_tts.await_count, 2)

    async def test_synthesis_failure_produces_no_audio_or_second_attempt(self):
        event = self.event("qq:FriendMessage:9", "唱两句")
        self.plugin._do_tts.side_effect = RuntimeError("internal-only detail")
        result = await MiMoTTSPlugin.mimo_sing_song(self.plugin, event, "", "晚风轻轻")
        self.assertIsNone(result)
        sent = event.send.await_args.args[0].chain
        self.assertIsInstance(sent[0], Plain)
        self.assertNotIn("internal-only", sent[0].text)
        self.assertNotIn("正在", sent[0].text)
        self.plugin._do_tts.assert_awaited_once()
        event.send.assert_awaited_once()

    async def test_missing_send_ack_does_not_replay_the_song(self):
        event = self.event("qq:GroupMessage:9", "唱两句")
        event.send.side_effect = TimeoutError()
        event.set_result(MessageEventResult().message("older result"))
        self.assertIsNone(await MiMoTTSPlugin.mimo_sing_song(self.plugin, event, "", "晚风轻轻"))
        self.assertIsNone(event.get_result())
        event.send.assert_awaited_once()
        self.plugin._do_tts.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
