"""Share the first caller's work, never its authorization or credentials."""

import asyncio

from ..contracts import AgentError


class AnalysisDispatch:
    """A durable fence between paid inference and publishing the complete pair.

    A lease alone would let a replacement repeat a request sent by a killed
    worker. Leave a marker until a complete, validated cache entry commits.
    Never serialize media, model inputs, grants or a caller's credentials.
    """

    def __init__(self, svc, lease):
        self.svc = svc
        self.lease = lease
        self.key = lease.owner, "video_dispatch", lease.job_id
        self.marker = None
        self.lock = asyncio.Lock()

    async def preflight(self):
        async with self.svc.store.transaction() as tx:
            await self.svc.leases.assert_fence(tx, self.lease)
            if await tx.get(*self.key) is not None:
                raise AgentError("OPERATION_RESULT_UNKNOWN", 409)

    async def reserve(self, modality):
        # Parallel audio and vision have independent provider requests.
        # Serialize just these short reservations, never the remote work.
        async with self.lock:
            previous = self.marker["modalities"] if self.marker else []
            if modality in previous:
                raise AgentError("OPERATION_RESULT_UNKNOWN", 409)
            marker = dict(
                state="DISPATCHING",
                fenceToken=self.lease.fence_token,
                modalities=[*previous, modality],
            )
            async with self.svc.store.transaction() as tx:
                await self.svc.leases.assert_fence(tx, self.lease)
                if await tx.get(*self.key) != self.marker:
                    raise AgentError("OPERATION_RESULT_UNKNOWN", 409)
                await tx.put(*self.key, marker)
            self.marker = marker

    async def publish(self, prior, entry):
        cache = self.lease.owner, "video_cache", self.lease.job_id
        async with self.svc.store.transaction() as tx:
            await self.svc.leases.assert_fence(tx, self.lease)
            if await tx.get(*self.key) != self.marker:
                raise AgentError("OPERATION_RESULT_UNKNOWN", 409)
            # A newer, explicitly requested refresh always wins.
            if await tx.get(*cache) == prior:
                await tx.put(*cache, entry)
                for claim in self.svc.leases.held.get():
                    if claim.kind == "index":
                        from .index import bind_publication

                        await bind_publication(tx, claim, self.lease.job_id, entry["digest"])
            if self.marker:
                await tx.delete(*self.key)


class VideoAnalysisFlights:
    def __init__(self, svc, capacity=128):
        self.svc = svc
        self.capacity = capacity
        self.active = {}
        self.readers = {}

    @property
    def shared(self):
        return self.svc.store.pooled and self.svc.leases.enabled

    async def coordinate(self, owner, key, valid, compute):
        """One local task per key contends for the cross-process lease."""
        if not self.shared:
            return await compute()
        svc = self.svc
        clock = asyncio.get_running_loop().time
        deadline = clock() + min(180, svc.settings.timeout)
        delay = 0.05
        while True:
            async with svc.leases.hold(owner, "video-analysis", key) as lease:
                if lease:
                    return await compute(AnalysisDispatch(svc, lease))
            # Cache is authoritative even if a publisher dies before release.
            entry = await svc.store.get(owner, "video_cache", key)
            if valid(entry):
                return entry["facts"]
            if clock() + delay >= deadline:
                raise AgentError("CONTENT_QUERY_BUSY", 429)
            await asyncio.sleep(delay)
            if asyncio.current_task() not in self.readers:
                # A cancelled follower must not later initiate a paid takeover.
                raise asyncio.CancelledError
            delay = min(0.5, delay * 2)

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
