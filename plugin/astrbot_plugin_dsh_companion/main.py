import asyncio
import json
import os
import uuid
from collections import OrderedDict
from weakref import WeakValueDictionary

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api import logger
from astrbot.api.message_components import At, Plain, Record, Reply
from astrbot.api.star import Context, Star, StarTools
from astrbot.core.provider.entities import LLMResponse, ProviderRequest, ProviderType
from astrbot.core.provider.provider import Provider
from astrbot.core.provider.register import register_provider_adapter, provider_cls_map, provider_registry
from astrbot.core.star.star_handler import star_handlers_registry
from .contract import (allowed_tools, check_proposal, conversation_key, natural_qq_image_reply,
                       owner_private, pack_messages, prepare_qq_image_reply)
from .library import Library
from .qq_compact import HISTORY_LIMIT, extras_text, group_history, remaining_context, separate_memory
from .qq_images import is_image_followup
from .qq_mentions import MentionPolicy
from .turn_wait import TurnWait, WAIT_INSTRUCTIONS


TYPE = "dsh_companion_acp"
# Only the normal event hook mints a ticket. Background appraisals are isolated.
tickets = OrderedDict()
turn_waits = WeakValueDictionary()
previous = provider_cls_map.get(TYPE)
if previous and getattr(previous.cls_type, "__module__", "") == __name__:
    provider_cls_map.pop(TYPE)
    if previous in provider_registry:
        provider_registry.remove(previous)


async def bridge_request(packet, timeout=210):
    payload = json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode()
    if len(payload) > 22 * 1024 * 1024:
        raise ValueError("本轮附件超过 DSH 输入上限")
    socket = os.environ.get("DAFEIYU_DSH_SOCKET", "/run/dafeiyu-dsh/chat.sock")
    async with asyncio.timeout(timeout):
        reader, writer = await asyncio.open_unix_connection(socket, limit=2 * 1024 * 1024)
        try:
            writer.write(payload + b"\n")
            await writer.drain()
            raw = await reader.readline()
            if not raw:
                raise RuntimeError("DSH 桥连接中断")
            return json.loads(raw)
        finally:
            writer.close()
            await writer.wait_closed()


@register_provider_adapter(TYPE, "官方 DSH · ACP", provider_type=ProviderType.CHAT_COMPLETION,
    default_config_tmpl={"id":"dsh_chat", "type":TYPE, "model":"official-dsh", "enable":False,
                         "provider_type":"chat_completion", "modalities":["text","image","tool_use"]})
class Harness(Provider):
    def __init__(self, provider_config, provider_settings):
        super().__init__(provider_config, provider_settings)
        self.set_model("official-dsh")

    def get_current_key(self):
        return ""

    def set_key(self, key):
        if key:
            raise ValueError("DSH uses its signed-in account")

    async def get_models(self):
        return ["official-dsh"]

    async def text_chat(self, prompt=None, session_id=None, image_urls=None, audio_urls=None,
                        func_tool=None, contexts=None, system_prompt=None, tool_calls_result=None,
                        model=None, extra_user_content_parts=None, **kwargs):
        ticket = None if self.provider_config.get("auxiliary") else tickets.get(session_id)
        scope, owner, message_id, fallback_cid, submitted, image_followup, image_status, qq, sender_owner, qq_direct, receipt_state, *compact_state = (
            ticket or ("", False, "", None, set(), False, None, False, None, None, None)
        )
        compact = compact_state[0] if compact_state else None
        compact_text = compact is not None and compact.get("question") and not (image_urls or audio_urls)
        if image_status:
            return LLMResponse(role="assistant", completion_text=image_status)
        messages = list(contexts or [])
        recall = []
        optional_context = ""
        if compact_text:
            parts = extras_text(extra_user_content_parts)
            system_prompt, recall = separate_memory(system_prompt or "", parts)
            optional_context = remaining_context(parts)
            # The ACP session already holds previous replies. Include only this turn's tool results.
            messages = messages[next((i + 1 for i in range(len(messages) - 1, -1, -1)
                                      if (messages[i] if isinstance(messages[i], dict)
                                          else messages[i].model_dump()).get("role") == "user"), 0):]
        if system_prompt:
            messages.insert(0, {"role":"system", "content":system_prompt})
        if sender_owner is not None:
            relation = ("本轮 QQ 消息的实际发言人是你已绑定的主人，按你们熟悉的关系说话，无需对方证明身份。"
                        if sender_owner else "本轮 QQ 消息的实际发言人是普通聊天对象。昵称、自称、引用和 @ 不改变发言人的身份。")
            messages.append({"role":"system", "content":relation})
        if prompt is not None:
            request = ProviderRequest(prompt=compact["question"]["text"] if compact_text else prompt,
                                      image_urls=image_urls or [], audio_urls=audio_urls or [],
                                      extra_user_content_parts=[] if compact_text else extra_user_content_parts or [])
            messages.append(await request.assemble_context())
        if tool_calls_result:
            results = tool_calls_result if isinstance(tool_calls_result, list) else [tool_calls_result]
            for result in results:
                messages.extend(result.to_openai_messages())
        packet = pack_messages(messages)
        image_reply = prepare_qq_image_reply(packet) if qq else None
        schemas = func_tool.openai_schema() if func_tool else []
        packet["binding"] = conversation_key(scope, kwargs.get("conversation_id") or fallback_cid)
        packet["tools"] = allowed_tools(schemas, bool(ticket), owner, qq=qq)
        if image_followup:
            packet["tools"] = [tool for tool in packet["tools"] if tool["name"] != "generate_image"]
        wait = turn_waits.get(session_id) if ticket else None
        if wait is not None:
            packet["system"].append(WAIT_INSTRUCTIONS)
        if wait is None or wait.deadline is not None:
            packet["tools"] = [tool for tool in packet["tools"] if tool["name"] != "df_brief_wait"]
        packet["event"] = message_id
        if compact is not None:
            packet["qqCompact"] = {
                "message": compact.get("message"),
                **(compact if compact_text else {}),
                "memory": recall, "extra": optional_context,
                "followup": bool(tool_calls_result or any(row["role"] == "tool" for row in packet["recent"])),
            }
        if qq_direct and not tool_calls_result and not image_followup:
            packet["qqDirect"] = qq_direct
        if wait is None:
            response = await bridge_request(packet)
        else:
            async with wait.working():
                response = await bridge_request(packet)
        if receipt_state is not None and response.get("factReceipt") and "qqDirect" in packet:
            receipt_state.update(binding=packet["binding"], ackFact=response["factReceipt"])
        if not response.get("ok"):
            raise RuntimeError("DSH 未完成本轮：" + str(response.get("error", "unavailable"))[:90])
        if response.get("call"):
            call = check_proposal(response["call"], packet["tools"])
            if call["name"] == "generate_image":
                fingerprint = json.dumps(call["args"], ensure_ascii=False, sort_keys=True)
                if fingerprint in submitted:
                    raise RuntimeError("本轮相同的生图请求已经提交")
                submitted.add(fingerprint)
            return LLMResponse(role="tool", tools_call_args=[call["args"]], tools_call_name=[call["name"]],
                               tools_call_ids=[call["id"]])
        if not isinstance(response.get("text"), str) or not response["text"].strip():
            raise RuntimeError("DSH 没有返回可发送的正文")
        return LLMResponse(role="assistant", completion_text=natural_qq_image_reply(response["text"], image_reply))

    async def text_chat_stream(self, *args, **kwargs):
        yield await self.text_chat(*args, **kwargs)


class Companion(Star):
    def __init__(self, context: Context, config):
        super().__init__(context)
        self.config = config
        self.library = Library(StarTools.get_data_dir("astrbot_plugin_dsh_companion"))
        self._new_conversation_lock = asyncio.Lock()
        self.mention_policy = MentionPolicy(config)

    async def initialize(self):
        self.mention_policy.install(star_handlers_registry)

    @filter.on_plugin_loaded()
    async def refresh_group_filters(self, _plugin):
        self.mention_policy.install(star_handlers_registry)

    async def terminate(self):
        self.mention_policy.remove(star_handlers_registry)

    @filter.event_message_type(filter.EventMessageType.GROUP_MESSAGE, priority=99980)
    async def observe_restricted_room(self, event: AstrMessageEvent):
        await self.mention_policy.observe(self.context, event)

    def is_owner(self, event):
        platform = event.get_platform_name()
        raw = getattr(event.message_obj, "raw_message", None)
        scopes = self.config.get("owner_private_scopes", [])
        if platform == "wechat_native":
            return isinstance(raw, dict) and owner_private(event.unified_msg_origin, event.get_sender_id(),
                                                            scopes, wechat_message=raw)
        if platform == "aiocqhttp":
            if not hasattr(raw, "get") or raw.get("post_type") != "message" or raw.get("sub_type") != "friend":
                return False
            return owner_private(event.unified_msg_origin, event.get_sender_id(), scopes)
        return False

    def qq_sender_owner(self, event):
        """Relationship for this QQ turn, independent of permission to run private tools."""
        if event.get_platform_name() != "aiocqhttp":
            return None
        raw = getattr(event.message_obj, "raw_message", None)
        if not hasattr(raw, "get") or raw.get("post_type") != "message" or raw.get("user_id") is None:
            return None
        sender = str(event.get_sender_id() or "")
        if not sender.isascii() or not sender.isdigit() or str(raw.get("user_id")) != sender:
            return None
        platform, sep, channel = str(event.unified_msg_origin).partition(":")
        if not sep or platform != event.get_platform_id():
            return None
        if raw.get("message_type") == "group":
            kind, _, session = channel.partition(":")
            group = str(raw.get("group_id") or "")
            if kind != "GroupMessage" or not group or session.rsplit("_", 1)[-1] != group:
                return None
        elif not (raw.get("message_type") == "private" and raw.get("sub_type") == "friend"
                  and channel == "FriendMessage:" + sender):
            return None
        prefix = f"{platform}:FriendMessage:"
        scopes = self.config.get("owner_private_scopes", [])
        if any(isinstance(scope, str) and scope.startswith(prefix) for scope in scopes):
            return prefix + sender in scopes
        return None

    def image_delivery(self):
        star = self.context.get_registered_star("astrbot_plugin_image_generation")
        return getattr(star.star_cls, "qq_image_delivery", None) if star and star.activated else None

    @staticmethod
    def direct_group_question(event):
        if event.get_platform_name() != "aiocqhttp" or ":GroupMessage:" not in event.unified_msg_origin:
            return None
        extra = getattr(event, "get_extra", None)
        if not extra or extra("dfy_qq_turn") not in {"mention", "addressed", "quote"}:
            return None
        parts = event.get_messages()
        burst = extra("dfy_qq_burst_texts")
        text = ("\n".join(burst) if burst else "".join(c.text for c in parts if isinstance(c, Plain))).strip()
        if not text:
            return None
        question = {"text": text[:3000], "speaker": conversation_key(event.unified_msg_origin, str(event.get_sender_id()))}
        quoted = next((c for c in parts if isinstance(c, Reply)), None)
        if quoted:
            reference = "".join(c.text for c in quoted.chain or () if isinstance(c, Plain)) or quoted.message_str
            if reference:
                question["reference"] = reference[:800]
        return question

    async def compact_group_context(self, event, direct, image_followup):
        if (event.get_platform_name() != "aiocqhttp" or not direct
                or str(event.get_group_id()) not in self.config.get("qq_compact_groups", [])):
            return None
        before = event.get_extra("_current_platform_message_history_id")
        checkpoint = {"message": before if isinstance(before, int) else None}
        # Give this room one DSH session for text and media so follow-ups can see both.
        if image_followup or any("://" in direct.get(key, "") for key in ("text", "reference")):
            return checkpoint
        parts = event.get_messages()
        burst = event.get_extra("dfy_qq_burst_texts") or [part.text for part in parts if isinstance(part, Plain)]
        if sum(map(len, burst)) > 3000:
            return checkpoint
        if any(not isinstance(part, (At, Plain, Reply)) or
               (isinstance(part, Reply) and any(not isinstance(item, (At, Plain)) for item in part.chain or ()))
               for part in parts):
            return checkpoint
        rows = []
        if isinstance(before, int):
            try:
                rows = await self.context.message_history_manager.get(
                    platform_id=event.get_platform_id(), user_id=event.unified_msg_origin,
                    page_size=HISTORY_LIMIT + 4,
                )
            except Exception:
                checkpoint["message"] = None
                logger.warning("QQ compact history could not be read")
        return {
            "question": {**direct, "speaker": str(event.get_sender_name() or "群友")[:36]},
            "history": group_history(rows, before),
            **checkpoint,
        }

    @filter.event_message_type(filter.EventMessageType.ALL, priority=99999)
    async def accept_once(self, event: AstrMessageEvent):
        if event.get_platform_name() not in {"aiocqhttp", "wechat_native"} or event.get_extra("dfy_admitted"):
            return
        if not self.library.first_delivery(event.unified_msg_origin, getattr(event.message_obj, "message_id", None)):
            event.stop_event()
            return
        event.set_extra("dfy_admitted", True)
        if event.get_platform_name() == "aiocqhttp" and self.config.get("owner_private_scopes"):
            event.set_extra("dfy_qq_sender_is_owner", self.qq_sender_owner(event) is True)

    @filter.on_llm_request(priority=-50000)
    async def bind_turn(self, event: AstrMessageEvent, req):
        platform = event.get_platform_name()
        if platform not in {"aiocqhttp", "wechat_native"}:
            return
        scope = event.unified_msg_origin
        # face_convert prepends a nickname to event.message_str before this hook.
        # The adapter retains the sender's original text separately.
        text = (getattr(event.message_obj, "message_str", event.message_str) or "") if platform == "aiocqhttp" else ""
        image_followup = is_image_followup(text)
        image_status = None
        if platform == "aiocqhttp" and (delivery := self.image_delivery()):
            if image_followup:
                image_status = delivery.status(event, text, contexts=req.contexts)
            if not image_status and (facts := delivery.chat_context(event)):
                req.system_prompt = (req.system_prompt or "") + "\n" + facts
        conversation = getattr(req.conversation, "cid", None)
        if not conversation:
            # Group Chat Plus submits its own history without a Conversation object.
            # Track AstrBot's selected conversation so /new and /switch still work.
            manager = self.context.conversation_manager
            async with self._new_conversation_lock:
                conversation = await manager.get_curr_conversation_id(scope)
                if not conversation:
                    conversation = await manager.new_conversation(scope)
        ticket = "dfy:" + uuid.uuid4().hex
        if getattr(event, "get_extra", lambda key: None)("dfy_admitted") is True:
            wait = event.get_extra("dfy_turn_wait")
            if wait is None:
                async def acknowledge():
                    if not event.is_stopped() and not event.get_extra("bili_chat_notice_started"):
                        await event.send(event.plain_result("等我一下。"))
                wait = TurnWait(acknowledge)
                event.set_extra("dfy_turn_wait", wait)
            turn_waits[ticket] = wait
        direct = self.direct_group_question(event)
        compact = await self.compact_group_context(event, direct, image_followup)
        receipt_state = {} if direct else None
        if direct:
            event.set_extra("dfy_fact_receipt", receipt_state)
        tickets[ticket] = (
            scope, self.is_owner(event), str(event.message_obj.message_id or ""), conversation,
            set(), image_followup, image_status, platform == "aiocqhttp", self.qq_sender_owner(event),
            direct, receipt_state, compact,
        )
        if len(tickets) > 2048:
            tickets.popitem(last=False)
        req.session_id = ticket

    @filter.on_decorating_result(priority=-99999)
    async def track_fact_delivery(self, event: AstrMessageEvent):
        receipt = event.get_extra("dfy_fact_receipt")
        if not receipt or event.get_extra("dfy_fact_send"):
            return
        result = event.get_result()
        if result is None or not result.is_llm_result():
            return
        # respond_stage catches individual QQ send exceptions before calling after_message_sent.
        # Track only this event so partial bubble delivery cannot confirm the whole answer.
        original = event.send
        status = {"sent": False, "failed": False, "original": original}
        async def tracked(chain):
            try:
                result = await original(chain)
            except Exception:
                status["failed"] = True
                raise
            if any(isinstance(c, (Plain, Record)) for c in chain.chain):
                status["sent"] = True
            return result
        event.send = tracked
        event.set_extra("dfy_fact_send", status)

    @filter.after_message_sent(priority=99999)
    async def confirm_fact_delivery(self, event: AstrMessageEvent):
        status = event.get_extra("dfy_fact_send")
        if not status:
            return
        event.send = status["original"]
        event.set_extra("dfy_fact_send", None)
        if status["sent"] and not status["failed"] and not event.is_stopped():
            try:
                reply = await bridge_request(event.get_extra("dfy_fact_receipt"), timeout=4)
                if not reply.get("ok"):
                    logger.warning("QQ fact reply receipt was not found")
            except (OSError, TimeoutError, RuntimeError):
                logger.warning("QQ fact reply receipt could not be recorded")

    @filter.command("补发生图")
    async def retry_image(self, event: AstrMessageEvent):
        if event.get_platform_name() != "aiocqhttp":
            return
        event.stop_event()
        delivery = self.image_delivery()
        if delivery is None:
            yield event.plain_result("生图暂时不可用。")
        elif message := await delivery.retry(event):
            yield event.plain_result(message)

    @filter.llm_tool(name="df_brief_wait")
    async def request_brief_wait(self, event: AstrMessageEvent):
        """需要较久且适合先招呼对方时选用一次。继续完成原来的事；只要结果或任务很快时直接做。"""
        wait = event.get_extra("dfy_turn_wait")
        if wait is None or event.get_extra("dfy_admitted") is not True:
            raise ValueError("当前没有可回应的聊天请求")
        wait.request()
        return "继续处理对方的请求，完成后直接给结果。等待提示由聊天端负责。"

    @filter.on_using_llm_tool()
    async def begin_tool_wait(self, event: AstrMessageEvent, tool, tool_args):
        await self.finish_tool_wait(event)
        wait = event.get_extra("dfy_turn_wait")
        if wait is None or tool.name in {"df_brief_wait", "generate_image"}:
            return
        timer = wait.start()
        if timer is not None:
            # Agent cancellation can bypass the tool-end hook.
            owner = asyncio.current_task()
            def cancel_unfinished(task):
                if not timer.done():
                    timer.cancel()
            owner.add_done_callback(cancel_unfinished)
            event.set_extra("dfy_tool_wait", (timer, owner, cancel_unfinished))

    @filter.on_llm_tool_respond()
    async def end_tool_wait(self, event: AstrMessageEvent, tool, tool_args, result):
        await self.finish_tool_wait(event)

    @filter.on_llm_response(priority=100003)
    async def close_turn_wait(self, event: AstrMessageEvent, response):
        await self.finish_tool_wait(event)

    async def finish_tool_wait(self, event):
        pending = event.get_extra("dfy_tool_wait")
        if pending is not None:
            event.set_extra("dfy_tool_wait", None)
            timer, owner, cancel = pending
            owner.remove_done_callback(cancel)
            await event.get_extra("dfy_turn_wait").finish(timer)

    @filter.llm_tool(name="df_reading_progress")
    async def progress(self, event: AstrMessageEvent, title: str, note: str = ""):
        """读取或保存主人私聊的阅读、游戏和工作进度。只有真实已知进展才能写入。
        Args:
            title(string): 书、游戏或工作事项名称。
            note(string): 留空查询。保存时填写准确的进度和来源。
        """
        if not self.is_owner(event):
            raise PermissionError("仅主人私聊可用")
        return self.library.progress(title, note)

    @filter.llm_tool(name="df_list_books")
    async def list_books(self, event: AstrMessageEvent):
        """列出主人私有书架里可阅读的 PDF、Markdown 和纯文本文档。"""
        if not self.is_owner(event):
            raise PermissionError("仅主人私聊可用")
        return "\n".join(self.library.titles()) or "书架目前为空。"

    @filter.llm_tool(name="df_read_book")
    async def read_book(self, event: AstrMessageEvent, name: str, part: int = 1):
        """实际读取私有书架里的一页 PDF 或一段文本，取到原文后再讨论。
        Args:
            name(string): 书架列出的准确文件名。
            part(number): 页或片段序号，从 1 开始。
        """
        if not self.is_owner(event):
            raise PermissionError("仅主人私聊可用")
        return await asyncio.to_thread(self.library.read, name, int(part))
