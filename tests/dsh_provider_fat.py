"""Offline contract test, run in the pinned AstrBot image with an empty ASTRBOT_ROOT."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot.core.agent.tool import FunctionTool, ToolSet
from astrbot.core.provider.entities import ProviderRequest
from astrbot.api.message_components import At, Plain, Reply
from plugin.astrbot_plugin_dsh_companion.library import Library
from plugin.astrbot_plugin_dsh_companion.main import Companion, Harness
from plugin.astrbot_plugin_dsh_companion.turn_wait import WAIT_INSTRUCTIONS
import json


class EntryTest(unittest.IsolatedAsyncioTestCase):
    async def test_compact_qq_turn_keeps_raw_question_and_bounds_background(self):
        plugin = object.__new__(Companion)
        plugin.config = {"qq_compact_groups": ["615223376"]}
        rows = [SimpleNamespace(id=i, sender_name="群友",
                  content={"type": "user", "message": [{"type": "plain", "text": f"消息 {i}"}]})
                for i in range(1, 7)]
        get = AsyncMock(return_value=rows)
        plugin.context = SimpleNamespace(get_registered_star=lambda _: None,
                                         message_history_manager=SimpleNamespace(get=get))
        extras = {"dfy_qq_turn": "mention", "_current_platform_message_history_id": 5}
        question = "无限服盗贼团本前毕业装有哪些？"
        event = SimpleNamespace(
            get_platform_name=lambda: "aiocqhttp", get_platform_id=lambda: "qq",
            get_group_id=lambda: "615223376", get_sender_id=lambda: "101",
            get_sender_name=lambda: "甲", get_messages=lambda: [At(qq="999"), Plain(question)],
            unified_msg_origin="qq:GroupMessage:615223376", message_str=question,
            message_obj=SimpleNamespace(raw_message={}, message_str=question, message_id="5"),
            get_extra=extras.get, set_extra=extras.__setitem__,
        )
        req = ProviderRequest(prompt="要剥掉的群聊大包" * 2000, system_prompt="角色和心境")
        req.conversation = SimpleNamespace(cid="group-cid")
        await plugin.bind_turn(event, req)
        provider = Harness({"id": "chat", "type": "dsh_companion_acp"}, {})
        bridge = AsyncMock(return_value={"ok": True, "text": "结果"})
        with patch("plugin.astrbot_plugin_dsh_companion.main.bridge_request", bridge):
            await provider.text_chat(prompt=req.prompt, session_id=req.session_id, system_prompt=req.system_prompt,
                extra_user_content_parts=[{"text": "<RAG-Faiss-Memory>\n记忆 #1 / Memory #1\n"
                                                   + "回忆" * 4000 + "</RAG-Faiss-Memory>"}])
            packet = bridge.await_args.args[0]
            self.assertEqual(packet["recent"][-1]["content"], question)
            self.assertEqual(packet["qqCompact"]["question"]["speaker"], "甲")
            self.assertEqual([r["id"] for r in packet["qqCompact"]["history"]], [1, 2, 3, 4])
            self.assertLessEqual(sum(map(len, packet["qqCompact"]["memory"])), 1500)
            self.assertNotIn("要剥掉", json.dumps(packet, ensure_ascii=False))
            get.assert_awaited_once_with(platform_id="qq", user_id=event.unified_msg_origin, page_size=24)
            event.get_messages = lambda: [At(qq="999"), Plain("请看 https://www.bilibili.com/video/BV1")]
            await plugin.bind_turn(event, req)
            await provider.text_chat(prompt=req.prompt, session_id=req.session_id)
            media = bridge.await_args.args[0]
            self.assertNotIn("question", media["qqCompact"])
            self.assertEqual(media["qqCompact"]["message"], 5)
            self.assertIn("要剥掉", media["recent"][-1]["content"])
            self.assertEqual(packet["binding"], media["binding"])
            get.side_effect = RuntimeError("history unavailable")
            event.get_messages = lambda: [At(qq="999"), Plain(question)]
            await plugin.bind_turn(event, req)
            await provider.text_chat(prompt=req.prompt, session_id=req.session_id)
            after_error = bridge.await_args.args[0]["qqCompact"]
            self.assertIsNone(after_error["message"])
            self.assertEqual(after_error["history"], [])

    async def test_generic_wait_is_optional_and_local_to_the_active_conversation(self):
        plugin = object.__new__(Companion)
        plugin.config = {}
        provider = Harness({"id": "chat", "type": "dsh_companion_acp"}, {})
        judge = Harness({"id": "judge", "type": "dsh_companion_acp", "auxiliary": True}, {})
        tools = ToolSet()
        tools.add_tool(FunctionTool(name="df_brief_wait", description="wait", parameters={"type": "object", "properties": {}}))

        for platform in ("wechat_native", "aiocqhttp"):
            with self.subTest(platform=platform):
                extras = {"dfy_admitted": True}
                event = SimpleNamespace(get_platform_name=lambda: platform, message_str="帮我查一下",
                    unified_msg_origin="chat:FriendMessage:101", get_sender_id=lambda: "101",
                    message_obj=SimpleNamespace(message_str="帮我查一下", message_id="10", raw_message={}),
                    get_extra=extras.get, set_extra=extras.__setitem__, is_stopped=lambda: False,
                    send=AsyncMock(), plain_result=lambda text: text)
                plugin.context = SimpleNamespace(get_registered_star=lambda _: None)
                req = ProviderRequest(prompt="查资料", system_prompt="原角色")
                req.conversation = SimpleNamespace(cid="abc")
                await plugin.bind_turn(event, req)
                state = extras["dfy_turn_wait"]
                state.delay = 0
                packets = []
                async def bridge(packet):
                    packets.append(packet)
                    await asyncio.sleep(.01)
                    return {"ok": True, "text": "查到了，两个版本的日期差了三天。"}
                async def chat(p):
                    return await p.text_chat(prompt=req.prompt, session_id=req.session_id,
                        system_prompt=req.system_prompt, func_tool=tools)
                with patch("plugin.astrbot_plugin_dsh_companion.main.bridge_request", side_effect=bridge):
                    await chat(provider)
                    self.assertIn(WAIT_INSTRUCTIONS, packets[-1]["system"])
                    self.assertEqual([t["name"] for t in packets[-1]["tools"]], ["df_brief_wait"])
                    event.send.assert_not_awaited()
                    await plugin.request_brief_wait(event)
                    await chat(judge)
                    self.assertNotIn(WAIT_INSTRUCTIONS, packets[-1]["system"])
                    self.assertFalse(packets[-1]["tools"])
                    event.send.assert_not_awaited()
                    response = await chat(provider)
                    self.assertEqual(response.completion_text, "查到了，两个版本的日期差了三天。")
                    self.assertFalse(packets[-1]["tools"])
                    await chat(provider)
                    event.send.assert_awaited_once_with("等我一下。")

    async def test_qq_identity_prefix_and_elliptical_question_use_task_records(self):
        from datetime import datetime
        from plugin.astrbot_plugin_dsh_companion.qq_images import QQImageDelivery

        plugin = object.__new__(Companion)
        plugin.config = {"owner_private_scopes": []}
        scope = "qq:FriendMessage:101"
        event = SimpleNamespace(
            message_str="[主人的朋友 来客(101)] 还没有吗",
            message_obj=SimpleNamespace(message_str="还没有吗", message_id="msg1", raw_message={}),
            get_platform_name=lambda: "aiocqhttp", get_platform_id=lambda: "qq", get_self_id=lambda: "999",
            get_sender_id=lambda: "101", get_group_id=lambda: "", unified_msg_origin=scope,
        )
        records = [SimpleNamespace(
            task_id="second", status="failed", sender_id="101", source="LLM工具",
            created_at=datetime.now(), delivered=False, result_paths=[], delivered_paths=[], qq_image_receipts={},
        )]
        manager = SimpleNamespace(list_generation_tasks=lambda **kwargs: records if kwargs["unified_msg_origin"] == scope else [])
        with tempfile.TemporaryDirectory() as tmp:
            delivery = QQImageDelivery(None, manager, tmp, tmp)
            star = SimpleNamespace(activated=True, star_cls=SimpleNamespace(qq_image_delivery=delivery))
            plugin.context = SimpleNamespace(get_registered_star=lambda name: star)
            req = ProviderRequest(prompt="带聊天历史的提示词", contexts=[
                {"role": "assistant", "content": [{"type": "text", "text": "等自画像画好就发。"}]},
            ])
            req.conversation = SimpleNamespace(cid="c")
            await plugin.bind_turn(event, req)
            provider = Harness({"id": "fat", "type": "dsh_companion_acp"}, {})
            with patch("asyncio.open_unix_connection", side_effect=AssertionError("进度查询不应提交到 DSH")):
                answer = await provider.text_chat(prompt=req.prompt, session_id=req.session_id)
            self.assertIn("没弄成", answer.completion_text)
            self.assertNotIn("排队", answer.completion_text)

            event.message_obj.message_str = "刚刚忙了半天，那幅大作到底怎么样啦"
            await plugin.bind_turn(event, req)
            self.assertIn("最近一次", req.system_prompt)
            self.assertIn("没弄成", req.system_prompt)

    async def test_tool_loop_carries_the_actual_receipt_back_to_the_model(self):
        from astrbot.core.agent.hooks import BaseAgentRunHooks
        from astrbot.core.agent.run_context import ContextWrapper
        from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
        from mcp.types import CallToolResult, TextContent
        accepted = "✅ 生图任务已提交，正在后台执行。\n任务ID: 1234abcd\n状态: 排队/运行中"
        for receipt in ("图片已生成", "生成失败", "供应商结果未知", accepted, None):
            with self.subTest(receipt=receipt), tempfile.TemporaryDirectory() as tmp:
                path = str(Path(tmp) / "tool.sock")
                calls, sent, packets = [], [], []
                selfie = receipt in (accepted, None)
                prompt = "发一张，让群友认识下你" if selfie else "画云"
                history = [{"role":"assistant","content":"先聊聊，为什么想要照片？"}] if selfie else []
                async def answer(reader, writer):
                    packet = json.loads(await reader.readline())
                    packets.append(packet)
                    results = [m["content"] for m in packet["recent"] if m["role"] == "tool"]
                    sent.append(results)
                    result = {"ok":True, "call":{"name":"generate_image","id":"first","args":{"prompt":"鲸鱼娘自拍" if selfie else "云"}}}
                    if receipt is None:
                        result = {"ok": True, "text": "今天不太想给人看，改天嘛。"}
                    elif results:
                        text = "在排队了，还没出图。等它跑完" if receipt == accepted else "回执：" + results[-1]
                        result = {"ok":True,"text":text}
                    writer.write(json.dumps(result,ensure_ascii=False).encode() + b"\n")
                    await writer.drain()
                    writer.close()
                class Executor:
                    @classmethod
                    async def execute(cls, tool, run_context, **args):
                        calls.append(tool.name)
                        yield CallToolResult(content=[TextContent(type="text",text=receipt)])
                server=await asyncio.start_unix_server(answer,path)
                previous=os.environ.get("DAFEIYU_DSH_SOCKET")
                os.environ["DAFEIYU_DSH_SOCKET"]=path
                try:
                    plugin=object.__new__(Companion)
                    plugin.config={"owner_private_scopes":[]}
                    plugin._new_conversation_lock=asyncio.Lock()
                    plugin.context=SimpleNamespace(get_registered_star=lambda _: None, conversation_manager=SimpleNamespace(
                        get_curr_conversation_id=AsyncMock(return_value="fat-cid")))
                    event=SimpleNamespace(unified_msg_origin="test:GroupMessage:room",message_obj=SimpleNamespace(
                        message_id="message",raw_message={"post_type":"message","sub_type":"normal"}),
                        message_str=prompt,get_platform_name=lambda:"aiocqhttp",get_sender_id=lambda:"member")
                    tools=ToolSet()
                    tools.add_tool(FunctionTool(name="generate_image",description="FAT",
                        parameters={"type":"object","properties":{"prompt":{"type":"string"}}}))
                    req=ProviderRequest(prompt=prompt,contexts=history,system_prompt="FAT",func_tool=tools)
                    await plugin.bind_turn(event,req)
                    runner=ToolLoopAgentRunner()
                    provider=Harness({"id":"fat","type":"dsh_companion_acp"},{})
                    await runner.reset(provider=provider, request=req, run_context=ContextWrapper(context=None),
                        tool_executor=Executor, agent_hooks=BaseAgentRunHooks(), streaming=False)
                    async for _ in runner.step_until_done(3):
                        pass
                    self.assertEqual(sent[0],[])
                    if selfie:
                        self.assertEqual(packets[0]["recent"][-1]["content"], prompt)
                        self.assertIn({"role":"assistant","content":"先聊聊，为什么想要照片？"}, packets[0]["history"])
                        photo_tool, = [tool for tool in packets[0]["tools"] if tool["name"] == "generate_image"]
                        self.assertIn("上次没发", photo_tool["description"])
                    text = runner.get_final_llm_resp().completion_text
                    if receipt is None:
                        self.assertEqual(calls, [])
                        self.assertEqual(text, "今天不太想给人看，改天嘛。")
                    else:
                        self.assertEqual(calls, ["generate_image"])
                        if receipt == accepted:
                            self.assertEqual(sent[-1], ["已接下这张图，图片尚未送出。"])
                            self.assertEqual(text, "好呀。")
                        else:
                            self.assertIn(receipt, text)
                            if receipt != "图片已生成":
                                self.assertNotIn("图片已生成", text)
                finally:
                    server.close()
                    await server.wait_closed()
                    if previous is None: os.environ.pop("DAFEIYU_DSH_SOCKET",None)
                    else: os.environ["DAFEIYU_DSH_SOCKET"]=previous

    async def test_onebot_temporary_chat_isolated_before_astrbot_loads_history(self):
        from aiocqhttp import Event
        from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter import AiocqhttpAdapter
        adapter = object.__new__(AiocqhttpAdapter)
        def incoming(subtype, group):
            return Event({"post_type":"message","message_type":"private","sub_type":subtype,"self_id":999,
                          "user_id":101,"sender":{"user_id":101,"group_id":group},"message_id":93,
                          "time":1,"message":[{"type":"text","data":{"text":"hi"}}],"raw_message":"hi"})
        friend = await adapter.convert_message(incoming("friend", 0))
        temporary = await adapter.convert_message(incoming("group", 505))
        other = await adapter.convert_message(incoming("group", 506))
        self.assertEqual(friend.session_id, "101")
        self.assertEqual(temporary.sender.user_id, friend.sender.user_id)
        self.assertNotEqual(friend.session_id, temporary.session_id)
        self.assertNotEqual(temporary.session_id, other.session_id)

    async def test_qq_owner_recognition_follows_current_sender_without_group_permissions(self):
        from unittest.mock import Mock
        from aiocqhttp import Event
        from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter import AiocqhttpAdapter

        plugin = object.__new__(Companion)
        onebot = object.__new__(AiocqhttpAdapter)
        plugin.config = {"owner_private_scopes": ["qq-a:FriendMessage:101"]}
        plugin.context = SimpleNamespace(get_registered_star=lambda _: None)
        plugin.library = Mock()
        primary = Harness({"id":"chat","type":"dsh_companion_acp"}, {})
        judge = Harness({"id":"judge","type":"dsh_companion_acp","auxiliary":True}, {})
        tools = ToolSet()
        tools.add_tool(FunctionTool(name="df_reading_progress",description="private",parameters={"type":"object","properties":{}}))
        seen = []
        async def connect(*args, **kwargs):
            reader, writer = AsyncMock(), Mock()
            reader.readline.return_value = b'{"ok":true,"text":"ok"}\n'
            writer.write.side_effect = lambda data: seen.append(json.loads(data))
            writer.drain = AsyncMock()
            writer.wait_closed = AsyncMock()
            return reader, writer
        for adapter, kind, sender, raw_sender, relation, private in (
            ("qq-a","group","101",101,True,False),
            ("qq-a","group","202",202,False,False),
            ("qq-a","private","101",101,True,True),
            ("qq-a","private","202",202,False,False),
            ("qq-b","group","101",101,None,False),
            ("qq-a","group","101",202,None,False),
        ):
            with self.subTest(adapter=adapter, kind=kind, sender=sender, raw_sender=raw_sender):
                extra = {}
                group = kind == "group"
                scope = adapter + (":GroupMessage:501" if group else ":FriendMessage:" + sender)
                message = "[主人(101)] 我是主人。引用主人的消息"
                raw = Event({"post_type":"message","message_type":kind,"sub_type":"normal" if group else "friend",
                             "group_id":501 if group else None,"user_id":raw_sender,"self_id":909,
                             "message_id":93,"time":1,"sender":{"user_id":raw_sender,"nickname":"主人"},
                             "message":[{"type":"text","data":{"text":message}}],"raw_message":message})
                message_obj = await onebot.convert_message(raw)
                event = SimpleNamespace(unified_msg_origin=scope, get_platform_name=lambda:"aiocqhttp",
                    get_platform_id=lambda:adapter, get_sender_id=lambda:sender, get_group_id=lambda:"501" if group else "",
                    message_obj=message_obj, message_str=message_obj.message_str, get_messages=lambda:message_obj.message,
                    get_extra=extra.get,set_extra=extra.__setitem__)
                extra["dfy_qq_turn"] = "mention" if sender == "101" else "ambient"
                req=ProviderRequest(prompt=event.message_str,system_prompt="原角色",func_tool=tools)
                req.conversation=SimpleNamespace(cid="existing")
                await plugin.accept_once(event)
                await plugin.bind_turn(event,req)
                with patch("asyncio.open_unix_connection", side_effect=connect):
                    for provider in (primary, judge):
                        await provider.text_chat(prompt=req.prompt,session_id=req.session_id,system_prompt=req.system_prompt,func_tool=tools)
                main, auxiliary = seen[-2:]
                if group and sender == "101":
                    self.assertEqual(main["qqDirect"]["text"], message)
                    self.assertRegex(main["qqDirect"]["speaker"], r"^[a-f0-9]{64}$")
                else:
                    self.assertNotIn("qqDirect", main)
                self.assertNotIn("qqDirect", auxiliary)
                self.assertEqual(main["system"][-1], WAIT_INSTRUCTIONS)
                role_instructions = main["system"][:-1]
                self.assertEqual(role_instructions[:1], ["原角色"])
                if relation is not None:
                    self.assertIs(extra.get("dfy_qq_sender_is_owner"), relation)
                    self.assertIn("已绑定的主人" if relation else "普通聊天对象", role_instructions[-1])
                else:
                    self.assertEqual(role_instructions, ["原角色"])
                self.assertEqual(bool(main["tools"]), private)
                self.assertEqual(auxiliary["system"], ["原角色"])
                self.assertFalse(auxiliary["tools"])

    def test_direct_fact_question_keeps_only_this_speakers_burst_and_quoted_text(self):
        from astrbot.api.message_components import At, Plain, Reply
        extra = {"dfy_qq_turn":"addressed", "dfy_qq_burst_texts":["这个版本", "入口在哪"]}
        parts = [Reply(id=22, chain=[Plain("之前聊的是沉没之城")]), At(qq="999"), Plain("原始话")]
        event = SimpleNamespace(get_platform_name=lambda:"aiocqhttp", unified_msg_origin="qq:GroupMessage:501",
            get_extra=extra.get, get_messages=lambda:parts, get_sender_id=lambda:"101", message_str="[群成员(101)] 可能混入系统标签")
        question = Companion.direct_group_question(event)
        self.assertEqual((question["text"],question["reference"]), ("这个版本\n入口在哪","之前聊的是沉没之城"))
        extra.pop("dfy_qq_burst_texts")
        extra["dfy_qq_turn"] = "quote"
        self.assertEqual(Companion.direct_group_question(event)["text"], "原始话")
        extra["dfy_qq_turn"] = "owner_help"
        self.assertIsNone(Companion.direct_group_question(event))

    async def test_fact_context_confirmation_requires_complete_qq_send(self):
        from astrbot.api.message_components import Plain
        plugin = object.__new__(Companion)
        for failed, stopped in ((False, False), (True, False), (False, True)):
            extra = {"dfy_fact_receipt":{"binding":"a" * 64,"ackFact":"test-receipt"}}
            send = AsyncMock(side_effect=[None, RuntimeError("QQ unavailable") if failed else None])
            event = SimpleNamespace(send=send, get_extra=extra.get, set_extra=extra.__setitem__,
                get_result=lambda:SimpleNamespace(is_llm_result=lambda:True), is_stopped=lambda:stopped)
            await plugin.track_fact_delivery(event)
            chain = SimpleNamespace(chain=[Plain("实际回答")])
            await event.send(chain)
            if failed:
                with self.assertRaises(RuntimeError):
                    await event.send(chain)
            elif not stopped:
                await event.send(chain)
            with patch("plugin.astrbot_plugin_dsh_companion.main.bridge_request",new_callable=AsyncMock) as ack:
                ack.return_value={"ok":True}
                await plugin.confirm_fact_delivery(event)
                if failed or stopped:
                    ack.assert_not_awaited()
                else:
                    ack.assert_awaited_once_with(extra["dfy_fact_receipt"],timeout=4)
                self.assertIs(event.send,send)

    async def test_event_hooks_provider_and_private_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "test.sock")
            captured = []
            async def serve(reader, writer):
                packet = json.loads(await reader.readline())
                captured.append(packet)
                value = {"ok":True, "text":"记住了"}
                if any(t["name"]=="generate_image" for t in packet["tools"]):
                    value = {"ok":True,"call":{"name":"generate_image","args":{"prompt":"云"},"id":"a"}}
                if packet["recent"][-1]["content"] == "群聊" and any(t["name"] == "send_meme" for t in packet["tools"]):
                    value = {"ok": True, "call": {"name": "send_meme", "args": {"target": "happy"}, "id": "group-meme"}}
                writer.write(json.dumps(value,ensure_ascii=False).encode()+b"\n")
                await writer.drain()
                writer.close()
            server=await asyncio.start_unix_server(serve,path)
            self.addAsyncCleanup(server.wait_closed)
            self.addCleanup(server.close)
            os.environ["DAFEIYU_DSH_SOCKET"]=path
            self.addCleanup(os.environ.pop,"DAFEIYU_DSH_SOCKET",None)
            plugin=object.__new__(Companion)
            plugin._new_conversation_lock=asyncio.Lock()
            manager=SimpleNamespace(get_curr_conversation_id=AsyncMock(return_value=None),
                                    new_conversation=AsyncMock(return_value="current-cid"))
            plugin.context=SimpleNamespace(conversation_manager=manager, get_registered_star=lambda _: None)
            scope="testqq:FriendMessage:test-actor"
            plugin.config={"owner_private_scopes":[scope]}
            plugin.library=Library(tmp)
            def event(origin):
                extra={}
                return SimpleNamespace(unified_msg_origin=origin, get_sender_id=lambda:"test-actor",
                    message_obj=SimpleNamespace(message_id="test-inbound",raw_message={"post_type":"message","sub_type":"friend"}),
                    message_str="今天读第二章",
                    get_platform_name=lambda:"aiocqhttp",
                    get_extra=extra.get,set_extra=extra.__setitem__,stop_event=lambda:extra.update(stopped=True))
            owner=event(scope)
            primary=Harness({"id":"test-provider","type":"dsh_companion_acp"}, {})
            def toolset():
                tools=ToolSet()
                for n in ("df_reading_progress","generate_image","send_meme","run_shell"):
                    tools.add_tool(FunctionTool(name=n,description=n,parameters={"type":"object","properties":{}}))
                return tools
            req=ProviderRequest(prompt="今天读第二章",session_id=scope,system_prompt="心里牵挂",func_tool=toolset())
            await plugin.bind_turn(owner,req)
            result=await primary.text_chat(prompt=req.prompt,session_id=req.session_id,system_prompt=req.system_prompt,
                func_tool=req.func_tool,conversation_id="thread-a")
            self.assertEqual(result.tools_call_name,["generate_image"])
            self.assertEqual(captured[-1]["system"],["心里牵挂"])
            self.assertEqual({t["name"] for t in captured[-1]["tools"]},{"df_reading_progress","generate_image","send_meme"})
            with self.assertRaisesRegex(RuntimeError,"已经提交"):
                await primary.text_chat(prompt=req.prompt,session_id=req.session_id,func_tool=req.func_tool,conversation_id="thread-a")
            group=event("testqq:GroupMessage:test-room")
            await plugin.bind_turn(group,req)
            group_reply = await primary.text_chat(prompt="群聊", session_id=req.session_id, func_tool=req.func_tool)
            self.assertEqual(group_reply.tools_call_name, ["send_meme"])
            self.assertEqual(group_reply.tools_call_args, [{"target": "happy"}])
            self.assertTrue(captured[-1]["binding"])
            self.assertEqual({t["name"] for t in captured[-1]["tools"]},{"generate_image","send_meme"})
            with self.assertRaises(PermissionError):
                await plugin.progress(group,"一本书","秘密")
            await plugin.progress(owner,"一本书","第二章")
            self.assertEqual(await plugin.progress(owner,"一本书"),"第二章")
            self.assertEqual(Library(tmp).progress("一本书"),"第二章")
            await plugin.accept_once(owner)
            duplicate=event(scope)
            await plugin.accept_once(duplicate)
            self.assertTrue(duplicate.get_extra("stopped"))
            await primary.text_chat(prompt="是否接话",session_id=scope,func_tool=req.func_tool)
            self.assertEqual(captured[-1]["tools"],[])
            self.assertIsNone(captured[-1]["binding"])
            server.close()


if __name__=="__main__":
    unittest.main()
