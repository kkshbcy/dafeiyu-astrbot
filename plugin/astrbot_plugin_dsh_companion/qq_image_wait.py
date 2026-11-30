"""Deliver a QQ picture when it is ready, with an optional first-person wait notice."""

import asyncio
import logging

from .turn_wait import WAIT_SECONDS

logger = logging.getLogger(__name__)


def register_reply(delivery, record, target, *, brief, shared=None, delay=WAIT_SECONDS):
    """Register one completion callback for this accepted job and original recipient."""
    turn = asyncio.Lock()
    notice = None

    async def say(text):
        try:
            async with asyncio.timeout(5):
                await target.send(delivery.context, [{"type": "text", "data": {"text": text}}])
        except Exception as exc:
            logger.warning("QQ image %s text delivery unconfirmed (%s)", record.task_id, type(exc).__name__)

    async def acknowledge_if_pending():
        await asyncio.sleep(delay)
        async with turn:
            if record.status in {"queued", "running"}:
                if shared is None:
                    await say("等我一下。")
                else:
                    await shared.say_once(lambda: say("等我一下。"))

    async def finished(completed):
        # Serialize the two sends so a notice can never be started after the image.
        async with turn:
            if notice is not None and not notice.done():
                notice.cancel()
            if completed.status == "succeeded":
                await delivery.deliver(completed, target)
            elif completed.status == "failed":
                await say("这张没弄好。")

    if brief:
        notice = delivery.manager.create_task(
            acknowledge_if_pending(), name=f"qq_image_wait:{record.task_id}"
        )
    delivery.manager.add_generation_task_done_callback(record.task_id, finished)
