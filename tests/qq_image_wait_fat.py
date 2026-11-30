"""Offline AstrBot 4.29.4 integration with the patched image tool, no QQ or model traffic."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from astrbot.core.agent.hooks import BaseAgentRunHooks
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.agent.tool import ToolSet
from astrbot.core.astr_agent_tool_exec import FunctionToolExecutor
from astrbot.core.provider.entities import LLMResponse, ProviderRequest
from data.plugins.astrbot_plugin_dsh_companion.main import Harness
from data.plugins.astrbot_plugin_image_generation.core.llm import tools as image_tools


class PhotoTurn(unittest.IsolatedAsyncioTestCase):
    async def test_real_tool_and_agent_end_without_followup_or_duplicate_request(self):
        for mode, qq, rejected, expected_turns in (
            ("when_ready", True, False, 1),
            ("brief_wait", True, False, 1),
            ("continue_chat", True, False, 2),
            ("brief_wait", True, True, 2),
            ("brief_wait", False, False, 2),
        ):
            with self.subTest(mode=mode, qq=qq, rejected=rejected):
                event = Mock(unified_msg_origin="fat:GroupMessage:202")
                event.get_platform_name.return_value = "aiocqhttp" if qq else "test"
                event.get_sender_id.return_value = "101"
                event.get_group_id.return_value = "202"
                event.get_self_id.return_value = "999"
                event.get_platform_id.return_value = "fat"
                event.get_extra.return_value = True
                event.get_result.return_value = None
                plugin = Mock()
                plugin.config_manager = SimpleNamespace(default_aspect_ratio="不指定", default_resolution="不指定",
                    default_image_count=1, presets=[], personas=[], match_templates_in_prompt_body=False)
                plugin.usage_manager.check_rate_limit.return_value = None
                plugin.safety_auditor.audit_prompt = AsyncMock(return_value=(True, ""))
                plugin.task_manager.get_generation_queue_rejection.return_value = ("full", "busy") if rejected else None
                plugin.llm_result_handler.format_tool_start_result.return_value = "receipt"
                tool = image_tools.ImageGenerationTool(plugin=plugin)
                self.assertIn("brief_wait", tool.parameters["properties"]["qq_reply"]["enum"])
                available = ToolSet()
                available.add_tool(tool)
                model = Harness({"id":"offline","type":"dsh_companion_acp"}, {})
                model.text_chat = AsyncMock(side_effect=[
                    LLMResponse(role="tool", tools_call_name=["generate_image"], tools_call_ids=["image1"],
                                tools_call_args=[{"prompt":"画像", "qq_reply":mode}]),
                    LLMResponse(role="assistant", completion_text="另一件事的答复"),
                ])
                class LocalExecutor:
                    execute = FunctionToolExecutor._execute_local
                runner = ToolLoopAgentRunner()
                run_context = ContextWrapper(context=SimpleNamespace(event=event))
                with patch.object(image_tools, "collect_tool_reference_images", AsyncMock(return_value=[])):
                    await runner.reset(provider=model, request=ProviderRequest(prompt="图片请求",func_tool=available),
                        run_context=run_context, tool_executor=LocalExecutor, agent_hooks=BaseAgentRunHooks(), streaming=False)
                    async for _ in runner.step_until_done(3):
                        pass
                self.assertEqual(model.text_chat.await_count, expected_turns)
                if rejected:
                    plugin.create_generation_task.assert_not_called()
                else:
                    plugin.create_generation_task.assert_called_once()
                    self.assertEqual(plugin.create_generation_task.call_args.kwargs["qq_reply"],mode if qq else None)
                self.assertEqual(event.clear_result.call_count, int(expected_turns == 1))
                self.assertEqual(plugin.llm_result_handler.format_tool_start_result.call_count, int(not qq))


if __name__ == "__main__":
    unittest.main()
