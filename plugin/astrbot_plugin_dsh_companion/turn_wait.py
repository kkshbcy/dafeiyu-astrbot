"""At most one optional acknowledgement for a foreground chat turn."""

import asyncio
from contextlib import asynccontextmanager
import logging

logger = logging.getLogger(__name__)
WAIT_SECONDS = 12
WAIT_INSTRUCTIONS = (
    "接下需要时间的事，通常等做完再把结果给对方。想先打声招呼时用 df_brief_wait，然后继续做事；"
    "要发图片直接用图片工具自己的等待选项。对方说只要结果，或只是在群里顺路搭话，就安静做完。"
    "等待时用自己的口吻，不把事情推给别人或后台，也不把普通请求当成催促。"
    "最后交付实际拿到的内容；遇到阻碍就讲清卡在哪里。别用稍后补发的许诺结束一轮。"
)


class TurnWait:
    def __init__(self, send, delay=WAIT_SECONDS):
        self.send = send
        self.delay = delay
        self.deadline = None
        self.attempted = False
        self.lock = asyncio.Lock()

    def request(self):
        if self.deadline is None:
            self.deadline = asyncio.get_running_loop().time() + self.delay

    async def say_once(self, send=None):
        async with self.lock:
            if self.attempted:
                return
            self.attempted = True
            try:
                async with asyncio.timeout(5):
                    await (send or self.send)()
            except Exception as exc:
                logger.warning("Wait acknowledgement unconfirmed (%s)", type(exc).__name__)

    def start(self):
        if self.deadline is None or self.attempted:
            return None

        async def while_pending():
            await asyncio.sleep(max(0, self.deadline - asyncio.get_running_loop().time()))
            await self.say_once()

        return asyncio.create_task(while_pending())

    async def finish(self, timer):
        if timer is None:
            return
        if not self.attempted:
            timer.cancel()
        await asyncio.gather(timer, return_exceptions=True)

    @asynccontextmanager
    async def working(self):
        timer = self.start()
        try:
            yield
        finally:
            await self.finish(timer)
