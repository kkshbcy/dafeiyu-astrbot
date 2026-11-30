import asyncio
import unittest
from unittest.mock import AsyncMock

from plugin.astrbot_plugin_dsh_companion.turn_wait import TurnWait


class TurnWaitTest(unittest.IsolatedAsyncioTestCase):
    async def test_fast_and_quiet_tasks_only_finish(self):
        send = AsyncMock()
        wait = TurnWait(send, delay=60)
        async with wait.working():
            await asyncio.sleep(0)
        wait.request()
        async with wait.working():
            pass
        send.assert_not_called()

    async def test_slow_task_and_image_share_one_notice(self):
        send, photo_send = AsyncMock(), AsyncMock()
        wait = TurnWait(send, delay=0)
        wait.request()
        async with wait.working():
            await asyncio.sleep(.01)
        await wait.say_once(photo_send)
        async with wait.working():
            await asyncio.sleep(0)
        send.assert_awaited_once()
        photo_send.assert_not_called()

    async def test_cancelling_work_cancels_the_unsent_notice(self):
        send = AsyncMock()
        wait = TurnWait(send, delay=.02)
        wait.request()
        entered = asyncio.Event()
        async def run():
            async with wait.working():
                entered.set()
                await asyncio.Event().wait()
        task = asyncio.create_task(run())
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await asyncio.sleep(.03)
        send.assert_not_called()

    async def test_two_active_chats_are_independent(self):
        a, b = AsyncMock(), AsyncMock()
        first, second = TurnWait(a, 0), TurnWait(b, 0)
        second.request()
        async with first.working(), second.working():
            await asyncio.sleep(.01)
        a.assert_not_called()
        b.assert_awaited_once()
