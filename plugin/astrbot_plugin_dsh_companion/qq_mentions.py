"""Per-room admission before AstrBot evaluates command and permission filters."""
from astrbot.api.message_components import At, Image
from astrbot.core.star.filter.custom_filter import CustomFilter
from astrbot.core.star.session_plugin_manager import SessionPluginManager
from astrbot.core.star.star_handler import EventType


class _Admission(CustomFilter):
    def __init__(self, policy, *, opens_waiter=False):
        super().__init__()
        self.policy = policy
        self.opens_waiter = opens_waiter

    def filter(self, event, cfg):
        if self.opens_waiter and self.policy.restricted(event):
            # An empty @ must not turn the next unmentioned message into a request.
            return False
        return not self.policy.blocked(event)


class MentionPolicy:
    def __init__(self, config):
        self.config = config
        self.ordinary = _Admission(self)
        self.empty_mention = _Admission(self, opens_waiter=True)

    def restricted(self, event):
        return (event.get_platform_name() == "aiocqhttp" and not event.is_private_chat()
                and str(event.get_group_id()) in self.config.get("qq_mention_only_groups", []))

    def blocked(self, event):
        if not self.restricted(event):
            return False
        cached = event.get_extra("dfy_mention_blocked")
        if cached is not None:
            return cached
        bot = str(event.get_self_id())
        blocked = not any(isinstance(part, At) and str(part.qq) == bot
                          for part in event.get_messages())
        event.set_extra("dfy_mention_blocked", blocked)
        if blocked:
            event.call_llm = True
            event.is_at_or_wake_command = False
        return blocked

    def install(self, handlers):
        for h in handlers:
            if h.event_type != EventType.AdapterMessageEvent or not h.event_filters:
                continue
            module = h.handler_module_path
            builtin = module == "astrbot.builtin_stars.astrbot.main"
            if builtin and h.handler_name == "persist_group_message":
                continue
            if module.endswith(".astrbot_plugin_dsh_companion.main"):
                if h.handler_name in {"accept_once", "observe_restricted_room"}:
                    continue
            if builtin and h.handler_name == "handle_empty_mention":
                admission = self.empty_mention
            else:
                admission = self.ordinary
            if admission not in h.event_filters:
                h.event_filters.insert(0, admission)

    def remove(self, handlers):
        installed = (self.ordinary, self.empty_mention)
        for h in handlers:
            h.event_filters[:] = [f for f in h.event_filters if f not in installed]

    async def observe(self, context, event):
        if not self.blocked(event):
            return
        if not any(isinstance(part, Image) for part in event.get_messages()):
            return
        meme = context.get_registered_star("meme_manager")
        if (meme and meme.activated and (not event.plugins_name or "meme_manager" in event.plugins_name)
                and await SessionPluginManager.is_plugin_enabled_for_session(event.unified_msg_origin, "meme_manager")):
            await meme.star_cls.auto_collect_manager.submit(event)
