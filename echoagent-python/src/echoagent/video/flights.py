"""Process-local flights share the first caller's budget, never its authorization."""

import asyncio

from ..contracts import AgentError


class VideoAnalysisFlights:
    def __init__(self, svc, capacity=128):
        self.svc = svc
        self.capacity = capacity
        self.active = {}
        self.readers = {}

    def _remove(self, key, task):
        if self.active.get(key) is task:
            del self.active[key]

    async def run(self, key, compute, *, cancel_orphan=False):
        # No await between lookup, election and registration. Finished or
        # cancelling tasks cannot donate an outcome to a later generation.
        task = self.active.get(key)
        if task is None or task.done() or task.cancelling():
            if task is None and len(self.active) >= self.capacity:
                raise AgentError("CAPACITY_EXCEEDED", 429)
            task = self.svc.spawn(compute())
            self.active[key] = task
            task.add_done_callback(lambda done: self._remove(key, done))
        self.readers[task] = self.readers.get(task, 0) + 1
        try:
            return await asyncio.shield(task)
        finally:
            self.readers[task] -= 1
            if not self.readers[task]:
                del self.readers[task]
                # An index may be explicitly deleted. Stop only unobserved
                # index work. A cancelled chat can still populate the cache.
                if cancel_orphan and not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
