import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from plugin.astrbot_plugin_dsh_companion import qq_image_wait as wait


class ImageWaitTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.record = SimpleNamespace(task_id="sample", status="running")
        self.target = SimpleNamespace(send=AsyncMock())
        self.jobs = []
        self.callbacks = []

        def spawn(coro, name):
            task = asyncio.create_task(coro, name=name)
            self.jobs.append(task)
            return task

        self.manager = SimpleNamespace(
            create_task=spawn,
            add_generation_task_done_callback=lambda ident, cb: self.callbacks.append(cb),
        )
        self.delivery = SimpleNamespace(context=object(), manager=self.manager, deliver=AsyncMock())

    def start(self, brief, delay=0):
        wait.register_reply(self.delivery, self.record, self.target, brief=brief, delay=delay)

    async def finish(self, state):
        self.record.status = state
        await self.callbacks[0](self.record)
        await asyncio.gather(*self.jobs, return_exceptions=True)

    async def test_fast_success_sends_only_the_image(self):
        self.start(True, delay=60)
        await self.finish("succeeded")
        self.target.send.assert_not_called()
        self.delivery.deliver.assert_awaited_once_with(self.record, self.target)

    async def test_slow_request_sends_one_first_person_notice_before_the_image(self):
        self.start(True)
        await self.jobs[0]
        await self.finish("succeeded")
        self.target.send.assert_awaited_once_with(
            self.delivery.context, [{"type": "text", "data": {"text": "等我一下。"}}]
        )
        self.delivery.deliver.assert_awaited_once_with(self.record, self.target)

    async def test_quiet_mode_does_not_schedule_a_notice(self):
        self.start(False)
        self.assertEqual(self.jobs, [])
        await self.finish("succeeded")
        self.target.send.assert_not_called()
        self.delivery.deliver.assert_awaited_once()

    async def test_failure_returns_a_result_without_a_wait_notice(self):
        self.start(True, delay=60)
        await self.finish("failed")
        self.target.send.assert_awaited_once()
        self.assertIn("没弄好", self.target.send.await_args.args[1][0]["data"]["text"])
        self.delivery.deliver.assert_not_called()

    async def test_failed_notice_does_not_cancel_delivery(self):
        self.target.send.side_effect = TimeoutError
        self.start(True)
        await self.jobs[0]
        await self.finish("succeeded")
        self.delivery.deliver.assert_awaited_once()

    async def test_completion_during_notice_keeps_the_image_last(self):
        sending, release = asyncio.Event(), asyncio.Event()
        async def send(*args):
            sending.set()
            await release.wait()
        self.target.send.side_effect = send
        self.start(True)
        await asyncio.wait_for(sending.wait(), timeout=1)
        self.record.status = "succeeded"
        done = asyncio.create_task(self.callbacks[0](self.record))
        await asyncio.sleep(0)
        self.delivery.deliver.assert_not_awaited()
        release.set()
        await asyncio.wait_for(done, timeout=1)
        self.target.send.assert_awaited_once()
        self.delivery.deliver.assert_awaited_once()
