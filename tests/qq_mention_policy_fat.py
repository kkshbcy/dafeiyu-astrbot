"""Run in the pinned AstrBot image without any QQ or provider connection."""
import unittest
from types import SimpleNamespace

from astrbot.api.message_components import At, Plain, Reply
from astrbot.core.star.star_handler import EventType
from plugin.astrbot_plugin_dsh_companion.qq_mentions import MentionPolicy


class MentionPolicyTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.policy = MentionPolicy({"qq_mention_only_groups": ["123"],
                                    "owner_private_scopes": ["qq:FriendMessage:55"]})
        self.record = self.handler("astrbot.builtin_stars.astrbot.main", "persist_group_message")
        self.empty = self.handler("astrbot.builtin_stars.astrbot.main", "handle_empty_mention")
        self.group = self.handler("data.plugins.astrbot_plugin_group_chat_plus.main", "on_group_message")
        self.command = self.handler("data.plugins.other.main", "command")
        self.handlers = [self.record, self.empty, self.group, self.command]
        self.policy.install(self.handlers)

    def handler(self, module, name):
        return SimpleNamespace(event_type=EventType.AdapterMessageEvent, handler_module_path=module,
                               handler_name=name, event_filters=[object()])

    def event(self, *parts, group="123", sender="22", platform="aiocqhttp"):
        extras = {}
        return SimpleNamespace(get_group_id=lambda: group, get_platform_id=lambda: "qq",
            get_platform_name=lambda: platform, get_sender_id=lambda: sender, get_self_id=lambda: "11",
            is_private_chat=lambda: not group, get_messages=lambda: list(parts), message_obj=SimpleNamespace(),
            get_extra=extras.get, set_extra=extras.__setitem__, unified_msg_origin="qq:GroupMessage:"+group,
            is_at_or_wake_command=True, call_llm=False, plugins_name=None)

    def allowed(self, handler, event):
        return all(f.filter(event, {}) for f in handler.event_filters if hasattr(f, "filter"))

    async def test_message_targets_and_isolation(self):
        for event, group, command in [
            (self.event(Plain("鲸鱼娘，帮我")), False, False),
            (self.event(Plain("/sing 两句")), False, False),
            (self.event(Reply(id="2", sender_id=11)), False, False),
            (self.event(At(qq="all")), False, False),
            (self.event(At(qq="88")), False, False),
            (self.event(At(qq="55"), sender="55"), False, False),
            (self.event(At(qq="55")), False, False),
            (self.event(At(qq="55"), Reply(id="1", sender_id=11)), False, False),
            (self.event(At(qq="11"), At(qq="55")), True, True),
            (self.event(Plain("hi"), group="321"), True, True),
            (self.event(Plain("hi"), group=""), True, True),
            (self.event(Plain("hi"), platform="wechat_native"), True, True),
        ]:
            self.assertTrue(self.allowed(self.record, event))
            self.assertEqual(self.allowed(self.group, event), group)
            self.assertEqual(self.allowed(self.command, event), command)

    async def test_owner_mention_disables_the_default_llm_path(self):
        event = self.event(At(qq="55"), Plain("我自己来回"))
        self.assertFalse(self.allowed(self.group, event))
        self.assertTrue(event.call_llm)
        self.assertFalse(event.is_at_or_wake_command)

    async def test_hot_reload_does_not_stack_filters(self):
        self.policy.install(self.handlers)
        self.assertEqual(len(self.command.event_filters), 2)
        self.policy.remove(self.handlers)
        self.assertEqual(len(self.command.event_filters), 1)

    async def test_bare_mention_cannot_enable_a_later_untagged_reply(self):
        self.assertFalse(self.allowed(self.empty, self.event(At(qq="11"))))
        self.assertTrue(self.allowed(self.empty, self.event(At(qq="11"), group="321")))


if __name__ == "__main__":
    unittest.main()
