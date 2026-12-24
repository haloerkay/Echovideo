"""Service-owned pollers. Do not enable any new work by reading an asset."""

import asyncio
import logging

from .bridge import video
from .notes import poll_notes
from .production import poll_transcripts

log = logging.getLogger(__name__)


async def _poll(v, tick, wake=None):
    while True:
        try:
            if wake:
                wake.clear()
            await tick(v)
        except Exception as exc:
            # Keep transient storage faults from permanently silencing the scheduler.
            log.warning("Video poller %s failed [%s]", tick.__name__, type(exc).__name__)
        if wake:
            try:
                async with asyncio.timeout(2):
                    await wake.wait()
            except TimeoutError:
                pass
        else:
            await asyncio.sleep(2)


async def start_workers(svc):
    v = video(svc)
    if v.pollers:
        return
    if v.notes:
        v.pollers.append(svc.spawn(_poll(v, poll_notes)))
    if v.transcript_worker:
        v.pollers.append(svc.spawn(_poll(v, poll_transcripts, v.wake_transcriber)))


async def stop_workers(svc):
    v = getattr(svc, "_video", None)
    if not v:
        return
    tasks = [*v.pollers, *v.index_tasks.values()]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    v.pollers.clear()
