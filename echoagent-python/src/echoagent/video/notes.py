"""Full-video jobs have a separate authorization, model-call ledger and publication gate."""

import asyncio
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from ..business import java_length
from ..contracts import AgentError
from . import notes_audio
from .analysis import processing_transcript, text_field, visual
from .bridge import changed, check, digest, encode, now, window
from .notes_objects import NotesObjectIO
from .synthesis import draft, synthesize

RESERVATION = 100_000
BUDGET = 100_000_000
ACTIVE = ("video-workers", "notes_active")


def plan(duration):
    for start in range(0, duration, 30000):
        end = min(start + 30000, duration)
        yield {
            "id": f"u-{start}",
            "owned": window(start, end),
            "dependency": window(max(0, start - 1000), min(duration, end + 1000)),
        }


def policy(v):
    return digest(
        [
            "notes-v2",
            30000,
            1000,
            v.demo,
            v.endpoint,
            v.model,
            v.asr,
            v.asr_region,
            getattr(v.svc.model, "name", None),
            getattr(v.svc.model, "url", None),
            getattr(v.svc.model, "limit", None),
        ]
    )


def status(identity, job):
    return {
        "jobId": job["id"] if job else None,
        "status": job["status"] if job else "NOT_STARTED",
        "sourceVersion": identity["asset"]["sourceVersion"],
        "durationMs": identity["durationMs"],
    }


async def find(v, p, identity, jid, creating, key):
    root = digest([p.owner, identity, policy(v)])
    store = v.svc.store
    async with store.transaction() as tx:
        if creating:
            binding = await tx.get(p.owner, "notes_key", key)
            check(not binding or binding["root"] == root, "NOTES_IDEMPOTENCY_CONFLICT")
            await tx.put(p.owner, "notes_key", key, {"root": root})
        if not jid:
            current = await tx.get(p.owner, "notes_root", root)
            jid = current and current["id"]
        if not jid and creating:
            check(len(v.pending_notes) < 18, "CAPACITY_EXCEEDED", 429)
            if v.svc.leases.enabled:
                check(len(await tx.queue_owners(*ACTIVE, 18)) < 18, "CAPACITY_EXCEEDED", 429)
            jid = str(uuid4())
            context = {**identity, "tenantId": p.tenant, "userId": p.user}
            job = {
                "id": jid,
                "identity": identity,
                "context": context,
                "policy": policy(v),
                "localAudioPolicy": notes_audio.POLICY,
                "status": "QUEUED",
                "deadline": (now() + timedelta(hours=12)).isoformat(),
                "generation": 1,
                "calls": {},
                "planDigest": digest(list(plan(identity["durationMs"]))),
                "used": 0,
                "reserved": 0,
            }
            await tx.put(p.owner, "notes_root", root, {"id": jid})
            await tx.put(p.owner, "notes_job", jid, job)
            await tx.put(*ACTIVE, jid, {"owner": p.owner})
            return job
        if not jid:
            return None
        job = await tx.get(p.owner, "notes_job", jid)
        if job is None and tx.normalized and not creating:
            return None
        check(job and job["identity"]["asset"]["videoId"] == identity["asset"]["videoId"], "NOTES_NOT_FOUND")
        changed(identity == job["identity"])
        if job["status"] in ("QUEUED", "RUNNING", "PARTIAL") and now() >= datetime.fromisoformat(
            job["deadline"]
        ):
            job["status"] = "EXPIRED"
            await tx.put(p.owner, "notes_job", jid, job)
        return job


def configured(v):
    v.require_models(audio=True, processing=True)
    check(v.demo or v.svc.model is not None, "VIDEO_MODEL_UNAVAILABLE", 503)


async def handle(v, p, vid, jid, operation, key, version):
    identity = await v.identity(p, vid)
    if operation == "create":
        check(
            key
            and key == key.strip()
            and key.isprintable()
            and java_length(key) <= 128
            and version
            and version == version.strip()
            and version.isprintable()
            and java_length(version) <= 128,
            "INVALID_REQUEST",
        )
        changed(version == identity["asset"]["sourceVersion"])
        # A pre-cutover idempotency key must not trigger new paid work, even
        # when no generator is configured on the read-only destination.
        if v.svc.store.normalized:
            from ..java_notes import historical

            previous = await historical(v, p, identity, jid, operation, key)
            if previous is not None:
                return previous
        configured(v)
    job = await find(v, p, identity, jid, operation == "create", key)
    if not job:
        if v.svc.store.normalized and operation != "create":
            from ..java_notes import historical

            previous = await historical(v, p, identity, jid, operation, key)
            if previous is not None:
                return previous
        check(not jid, "NOTES_NOT_FOUND")
        return status(identity, None)
    if operation == "document":
        check(job["status"] == "READY", "NOTES_NOT_READY")
        row = await v.svc.store.get(p.owner, "notes_document", jid)
        doc = row
        if "documentRef" in job:
            doc = await NotesObjectIO(v.svc, p.owner, job).read(
                "document", doc, job["documentRef"], quality=job.get("quality")
            )
        check(
            isinstance(doc, dict)
            and job.get("documentDigest") == digest(doc)
            and job.get("quality")
            == {
                "documentDigest": digest(doc),
                "passed": True,
                "policyDigest": job["policy"],
                "majorIssues": [],
            },
            "NOTES_SOURCE_CONFLICT",
        )
        verify_document(job, doc)
        changed(await v.identity(p, vid) == identity)
        async with v.svc.store.transaction() as tx:
            check(
                await tx.get(p.owner, "notes_job", jid) == job
                and await tx.get(p.owner, "notes_document", jid) == row,
                "NOTES_SOURCE_CONFLICT",
            )
        return doc
    if operation == "retry":
        configured(v)
        job = await retry(v, p.owner, job)
    schedule(v, p.owner, job)
    return status(identity, job)


async def poll_notes(v):
    store = v.svc.store
    for jid, ref in (await store.due(*ACTIVE, limit=18, rotate=True)).items():
        if jid in v.pending_notes:
            continue
        owner = ref["owner"]
        async with store.transaction() as tx:
            job = await tx.get(owner, "notes_job", jid)
            if not job or job["status"] not in ("RUNNING", "QUEUED"):
                await tx.delete(*ACTIVE, jid)
                continue
            if now() >= datetime.fromisoformat(job["deadline"]):
                await tx.put(owner, "notes_job", jid, {**job, "status": "EXPIRED"})
                await tx.delete(*ACTIVE, jid)
                continue
        if job["policy"] == policy(v):
            schedule(v, owner, job)
        if len(v.pending_notes) >= 18:
            break


def schedule(v, owner, job):
    if v.svc.settings.process_role == "api":
        return
    if job["id"] not in v.pending_notes and (
        job["status"] == "QUEUED"
        and ("nextAttemptAt" not in job or datetime.fromisoformat(job["nextAttemptAt"]) <= now())
        or job["status"] == "RUNNING"
        and (v.svc.leases.enabled or datetime.fromisoformat(job["leaseUntil"]) <= now())
    ):
        configured(v)
        check(len(v.pending_notes) < 18, "CAPACITY_EXCEEDED", 429)
        check(job["policy"] == policy(v), "MODEL_REVISION_UNAVAILABLE", 409)
        v.pending_notes.add(job["id"])
        v.svc.spawn(NotesWorker(v, owner, job).run())


async def retry(v, owner, job):
    failure = "NOTES_RETRY_UNAVAILABLE"
    code = job.get("error")
    failed = [k for k, row in job["calls"].items() if row.get("state") != "COMMITTED"]
    unknown = code in ("NOTES_CALL_UNKNOWN", "OPERATION_RESULT_UNKNOWN")
    check(
        job["status"] == "PARTIAL"
        and len(failed) == 1
        and job["policy"] == policy(v)
        and datetime.fromisoformat(job["deadline"]) > now()
        and type(job["used"]) is int
        and type(job["reserved"]) is int
        and job["reserved"] == (RESERVATION if unknown else 0)
        and 0 <= job["used"] <= BUDGET - 2 * RESERVATION
        and (unknown or code == "NOTES_QUALITY_REJECTED"),
        failure,
    )
    name = failed[0]
    call = job["calls"][name]
    valid = {"summary", "review", "repair", "recheck", "arbitrate"}
    for unit in plan(job["identity"]["durationMs"]):
        valid.update(("audio:" + unit["id"], "visual:" + unit["id"]))
    check(
        type(call.get("attempts")) is int
        and 1 <= call["attempts"] < (3 if unknown else 4)
        and call.get("state") == ("UNKNOWN" if unknown else "REJECTED")
        and (name in valid if unknown else name == "summary")
        and await v.svc.store.get(owner, "notes_job", job["id"]) == job,
        failure,
    )
    await v.require_owner(job["context"])
    grant = await v.grant(job["identity"], context=job["context"])
    check(isinstance(grant, dict), failure)
    changed(grant.get("asset") == job["identity"]["asset"])
    check(grant.get("id") and grant["id"] != call.get("grantId"), failure)
    await v.checkpoint(grant, "ADMISSION")
    await v.require_owner(job["context"])
    # Unknown calls are conservatively charged to this root. No inference about vendor billing.
    entry = {**call, "state": "UNKNOWN_CHARGED" if unknown else "REJECTED_RETRY"}
    charged = job["reserved"]
    calls = {**job["calls"], name: entry}
    # A quality retry must create a new draft and review it. A lost transport call,
    # in contrast, retains every completed synthesis checkpoint in this generation.
    if not unknown:
        entry.pop("digest", None)
        entry.pop("receiptRef", None)
        for step in ("review", "repair", "recheck", "arbitrate"):
            calls.pop(step, None)
    updated = {
        **job,
        "status": "QUEUED",
        "error": None,
        "generation": job["generation"] + 1,
        "calls": calls,
        "used": job["used"] + charged,
        "reserved": job["reserved"] - charged,
        # Preserve the audit after the next DISPATCHING entry replaces this one.
        "retryHistory": [
            *job.get("retryHistory", []),
            dict(
                name=name,
                generation=job["generation"],
                attempts=call["attempts"],
                state=entry["state"],
                charged=charged,
            ),
        ],
        "retryGrant": {"name": name, "grant": grant},
    }
    async with v.svc.store.transaction() as tx:
        check(
            await tx.get(owner, "notes_job", job["id"]) == job
            and now()
            < min(datetime.fromisoformat(job["deadline"]), datetime.fromisoformat(grant["expiresAt"])),
            failure,
        )
        if not unknown:
            # Only rejected draft/review objects are retired. Keep accepted
            # audio/vision material available to the new generation.
            for stage, old in job["calls"].items():
                if (stage == "summary" or stage not in calls) and "receiptRef" in old:
                    ref = old["receiptRef"]
                    row = await tx.get(owner, "notes_receipt", ref)
                    check(row and digest(row) == ref, "CONTENT_RESULT_UNAVAILABLE", 503)
                    await tx.delete(owner, "notes_receipt", ref)
                    await tx.put("_", "object_gc", row["_private"]["key"], {"after": now().isoformat()})
        await tx.put(owner, "notes_job", job["id"], updated)
        await tx.put(*ACTIVE, job["id"], {"owner": owner})
    return updated


class NotesWorker:
    def __init__(self, v, owner, job):
        self.v = v
        self.store = v.svc.store
        self.owner = owner
        self.job = job
        self.model = v.svc.model
        self.key = (owner, "notes_job", job["id"])

    async def save(self, **fields):
        new = {**self.job, **fields}
        check(await self.store.replace(*self.key, self.job, new), "NOTES_SOURCE_CONFLICT")
        self.job = new

    async def run(self):
        try:
            async with self.v.svc.leases.hold(self.owner, "notes", self.job["id"]) as claim:
                if not claim:
                    return
                if self.v.svc.leases.enabled and await self.store.get(*self.key) != self.job:
                    return
                await self._run()
        finally:
            self.v.pending_notes.discard(self.job["id"])

    async def _run(self):
        try:
            async with self.v.note_workers:
                if self.job["status"] not in ("QUEUED", "RUNNING"):
                    return
                if datetime.fromisoformat(self.job["deadline"]) <= now():
                    await self.save(status="EXPIRED")
                    return
                # Do not replay a lost in-flight request automatically.
                if self.job["status"] == "RUNNING":
                    check(
                        self.v.svc.leases.enabled or datetime.fromisoformat(self.job["leaseUntil"]) <= now(),
                        "NOTES_SOURCE_CONFLICT",
                    )
                    if await self.unknown():
                        return
                await self.save(status="RUNNING", leaseUntil=(now() + timedelta(seconds=240)).isoformat())
                async with asyncio.timeout(
                    max(0, (datetime.fromisoformat(self.job["deadline"]) - now()).total_seconds())
                ):
                    await self.process()
        except asyncio.CancelledError:
            raise  # Leave the durable dispatch marker intact for fenced recovery.
        except (AgentError, SQLAlchemyError, ValueError, TimeoutError) as err:
            code = err.code if isinstance(err, AgentError) else "NOTES_FAILED"
            if code == "NOTES_SOURCE_CONFLICT":
                return
            if code not in ("FORBIDDEN", "VIDEO_VERSION_CHANGED", "CONTENT_RESULT_UNAVAILABLE") and any(
                row["state"] in ("DISPATCHING", "RESULT_STAGED") for row in self.job["calls"].values()
            ):
                # The poller reconciles staged receipts after the current lease expires.
                return
            # No outstanding dispatch. A single delayed retry can safely repeat
            # authorization or media preparation. Reuse every committed receipt.
            if code in {
                "VIDEO_CONTENT_UNAVAILABLE",
                "BUSINESS_UNAVAILABLE",
                "CONTENT_AUTHORITY_UNAVAILABLE",
            } and not self.job.get("preparationRetries"):
                await self.store.replace(
                    *self.key,
                    self.job,
                    {
                        **self.job,
                        "status": "QUEUED",
                        "preparationRetries": 1,
                        "nextAttemptAt": (now() + timedelta(seconds=30)).isoformat(),
                    },
                )
                return
            terminal = {
                "FORBIDDEN": "REVOKED",
                "VIDEO_VERSION_CHANGED": "STALE",
                "NOTES_QUALITY_REJECTED": "PARTIAL",
            }.get(code, "FAILED")
            await self.store.replace(*self.key, self.job, {**self.job, "status": terminal, "error": code})

    async def unknown(self):
        for name, call in self.job["calls"].items():
            if call["state"] == "DISPATCHING":
                await self.save(
                    status="PARTIAL",
                    error="OPERATION_RESULT_UNKNOWN" if self.v.svc.leases.enabled else "NOTES_CALL_UNKNOWN",
                    calls={**self.job["calls"], name: {**call, "state": "UNKNOWN"}},
                )
                return True
        return False

    async def call(self, name, prepare, invoke, *, audio_unit=None):
        previous = self.job["calls"].get(name, {})
        if previous.get("state") in ("COMMITTED", "RESULT_STAGED"):
            data = await self.receipt(name, previous)
            if previous["state"] == "RESULT_STAGED":
                await self.v.require_owner(self.job["context"])
                grant = await self.v.grant(self.job["identity"], context=self.job["context"])
                for phase in ("ADMISSION", "CLAIM", "DISPATCH", "COMMIT"):
                    await self.v.checkpoint(grant, phase)
                await self.commit(name, previous)
            return data
        # Only an explicit, committed retry admission can reopen a failed call.
        check(
            not previous or previous.get("state") in ("UNKNOWN_CHARGED", "REJECTED_RETRY"),
            "NOTES_RETRY_UNAVAILABLE",
        )
        retry_grant = self.job.get("retryGrant", {})
        context = self.job["context"]
        identity = self.job["identity"]
        await self.v.require_owner(context)
        grant = retry_grant.get("grant") if retry_grant.get("name") == name else None
        if grant is not None:
            changed(grant["asset"] == identity["asset"])
            expiry = datetime.fromisoformat(grant["expiresAt"])
            if expiry > now():
                await self.v.checkpoint(grant, "ADMISSION")
            if expiry <= now() + timedelta(seconds=30):
                grant = None
        if grant is None:
            grant = await self.v.grant(identity, context=context)
            changed(grant["asset"] == identity["asset"])
            await self.v.checkpoint(grant, "ADMISSION")
        await self.v.require_owner(context)
        await self.v.checkpoint(grant, "CLAIM")
        payload = await prepare(grant) if prepare else None
        await self.v.checkpoint(grant, "DISPATCH")
        # Keep old roots on their original path. New local proofs are never
        # paid dispatches and never enter RESULT_STAGED / UNKNOWN recovery.
        if audio_unit is not None and self.job.get("localAudioPolicy") and not self.v.demo:
            check(self.job["localAudioPolicy"] == notes_audio.POLICY, "MODEL_REVISION_UNAVAILABLE", 409)
            if proof := notes_audio.silence(identity, audio_unit, payload):
                return await self.commit_silence(name, previous, grant, proof)
        check(self.job["used"] + self.job["reserved"] + RESERVATION <= BUDGET, "NOTES_BUDGET_EXCEEDED")
        call = {
            "attempts": previous.get("attempts", 0) + 1,
            "state": "DISPATCHING",
            "prior": previous.get("state"),
            "grantId": grant["id"],
        }
        deadline = min(
            datetime.fromisoformat(self.job["deadline"]),
            datetime.fromisoformat(grant["expiresAt"]),
            now() + timedelta(seconds=240),
        )
        check(deadline > now(), "FORBIDDEN", 403)
        check(now() < datetime.fromisoformat(self.job["leaseUntil"]), "NOTES_SOURCE_CONFLICT")
        await self.save(
            calls={**self.job["calls"], name: call},
            leaseUntil=deadline.isoformat(),
            reserved=self.job["reserved"] + RESERVATION,
        )
        async with asyncio.timeout((deadline - now()).total_seconds()):
            result = await invoke(payload)
        ref = digest(result)
        call = {**call, "state": "RESULT_STAGED", "digest": ref}
        receipt = await NotesObjectIO(self.v.svc, self.owner, self.job).stage(name, result)
        if self.v.svc.vault.backend:
            call["receiptRef"] = digest(receipt)
        staged = {**self.job, "calls": {**self.job["calls"], name: call}}
        async with self.store.transaction() as tx:
            check(await tx.get(*self.key) == self.job and now() < deadline, "NOTES_SOURCE_CONFLICT")
            await tx.put(self.owner, "notes_receipt", call.get("receiptRef", ref), receipt)
            if "receiptRef" in call:
                await NotesObjectIO.pin(tx, receipt)
            await tx.put(*self.key, staged)
        self.job = staged
        await self.v.checkpoint(grant, "COMMIT")
        check(now() < deadline, "NOTES_SOURCE_CONFLICT")
        await self.commit(name, call)
        return result

    async def commit_silence(self, name, previous, grant, proof):
        """Atomically bind the local observation and leave paid accounting untouched."""
        check(name.startswith("audio:") and self.job["reserved"] == 0, "INVALID_EVIDENCE")
        receipt = await NotesObjectIO(self.v.svc, self.owner, self.job).stage(name, proof)
        call = dict(
            state="COMMITTED",
            attempts=previous.get("attempts", 0),
            prior=previous.get("state"),
            grantId=grant["id"],
            digest=digest(proof),
            localEvidence=notes_audio.POLICY,
        )
        if self.v.svc.vault.backend:
            call["receiptRef"] = digest(receipt)
        updated = {**self.job, "calls": {**self.job["calls"], name: call}}
        await self.v.require_owner(self.job["context"])
        await self.v.checkpoint(grant, "COMMIT")
        async with self.store.transaction() as tx:
            check(
                await tx.get(*self.key) == self.job
                and now()
                < min(
                    datetime.fromisoformat(self.job["leaseUntil"]),
                    datetime.fromisoformat(self.job["deadline"]),
                    datetime.fromisoformat(grant["expiresAt"]),
                ),
                "NOTES_SOURCE_CONFLICT",
            )
            await tx.put(self.owner, "notes_receipt", call.get("receiptRef", call["digest"]), receipt)
            await NotesObjectIO.pin(tx, receipt)
            await tx.put(*self.key, updated)
        self.job = updated
        return proof

    async def receipt(self, name, entry):
        ref = entry.get("receiptRef", entry["digest"])
        data = await self.store.get(self.owner, "notes_receipt", ref)
        if "receiptRef" in entry:
            data = await NotesObjectIO(self.v.svc, self.owner, self.job).read(name, data, ref)
        check(data and digest(data) == entry["digest"], "CONTENT_RESULT_UNAVAILABLE", 503)
        return data

    async def commit(self, name, staged):
        ref = staged.get("receiptRef", staged["digest"])
        call = {**staged, "state": "COMMITTED"}
        updated = {
            **self.job,
            "calls": {**self.job["calls"], name: call},
            "reserved": self.job["reserved"] - RESERVATION,
            "used": self.job["used"] + RESERVATION,
        }
        async with self.store.transaction() as tx:
            check(
                await tx.get(*self.key) == self.job
                and now() < datetime.fromisoformat(self.job["leaseUntil"]),
                "NOTES_SOURCE_CONFLICT",
            )
            check(
                digest(await tx.get(self.owner, "notes_receipt", ref)) == ref,
                "CONTENT_RESULT_UNAVAILABLE",
                503,
            )
            await tx.put(*self.key, updated)
        self.job = updated

    async def source(self, unit, audio):
        dep = unit["dependency"]

        async def prepare(grant):
            return await self.v.processing_media(
                grant, self.job["identity"]["durationMs"], dep["startMs"], dep["endMs"], audio
            )

        async def invoke(media):
            return await processing_transcript(self.v, media) if audio else await visual(self.v, media)

        return await self.call(
            ("audio:" if audio else "visual:") + unit["id"],
            prepare,
            invoke,
            audio_unit=unit if audio else None,
        )

    async def process(self):
        identity = self.job["identity"]
        await self.v.require_owner(self.job["context"])
        units = list(plan(identity["durationMs"]))
        check(digest(units) == self.job["planDigest"], "INVALID_EVIDENCE")
        material = []
        for unit in units:
            audio = await self.source(unit, True)
            mode = notes_audio.coverage(self.job, unit)
            check(
                audio["state"] == ("AVAILABLE" if mode == "TRANSCRIBED" else "NO_SPEECH"),
                "CONTENT_AUDIO_UNAVAILABLE",
            )
            picture = await self.source(unit, False)
            material.append((unit, audio, picture))
        doc = build_document(self.job, material)

        self.sources = [
            {"unitId": unit["id"], "audio": audio, "visual": picture} for unit, audio, picture in material
        ]
        try:
            result = await self.summarize(doc)
        except AgentError as error:
            if error.code not in ("NOTES_INVALID_DRAFT", "NOTES_CONTENT_OMITTED"):
                raise
            result = {"passed": False}
        if not result["passed"]:
            calls = self.job["calls"]
            await self.save(
                status="PARTIAL",
                error="NOTES_QUALITY_REJECTED",
                calls={**calls, "summary": {**calls["summary"], "state": "REJECTED"}},
            )
            return
        doc = result["document"]
        check(len(encode(doc)) <= 2_000_000, "NOTES_DOCUMENT_TOO_LARGE")
        verify_document(self.job, doc, failure="INVALID_EVIDENCE")
        await self.v.require_owner(self.job["context"])
        quality = {
            "passed": True,
            "documentDigest": digest(doc),
            "policyDigest": self.job["policy"],
            "majorIssues": [],
        }
        objects = NotesObjectIO(self.v.svc, self.owner, self.job)
        stored = await objects.stage("document", doc, quality=quality)
        published = {**self.job, "status": "READY", "documentDigest": digest(doc), "quality": quality}
        if self.v.svc.vault.backend:
            published["documentRef"] = digest(stored)
            # Reconcile the actual immutable inputs, not just their SQL pointers.
            # All storage I/O and owner checks run outside the publication lock.
            for name, entry in self.job["calls"].items():
                if "receiptRef" in entry:
                    await self.receipt(name, entry)
            uploaded = await objects.read("document", stored, published["documentRef"], quality=quality)
            check(digest(uploaded) == published["documentDigest"], "CONTENT_RESULT_UNAVAILABLE", 503)
            await self.v.require_owner(self.job["context"])
        async with self.store.transaction() as tx:
            check(
                await tx.get(*self.key) == self.job
                and self.job["status"] == "RUNNING"
                and datetime.fromisoformat(self.job["leaseUntil"]) > now()
                and datetime.fromisoformat(self.job["deadline"]) > now(),
                "NOTES_SOURCE_CONFLICT",
            )
            for entry in self.job["calls"].values():
                ref = entry.get("receiptRef", entry["digest"])
                check(
                    entry["state"] == "COMMITTED"
                    and digest(await tx.get(self.owner, "notes_receipt", ref)) == ref,
                    "CONTENT_RESULT_UNAVAILABLE",
                    503,
                )
            await tx.delete(*ACTIVE, self.job["id"])
            if "documentRef" in published:
                await NotesObjectIO.pin(tx, stored)
            await tx.put(self.owner, "notes_document", self.job["id"], stored)
            await tx.put(*self.key, published)

    async def summarize(self, doc):
        if not self.v.demo:
            return await synthesize(self, doc, self.sources)

        async def demo(_):
            return {"overview": "演示笔记。按区间展示采样画面和音频转写，可能遗漏短暂事件。"}

        summary = await self.call("summary", None, demo)
        document = draft({**doc, **summary}, doc["coverage"])

        async def review(_):
            return {"passed": True, "documentDigest": digest(document)}

        checked = await self.call("review", None, review)
        return {
            "passed": checked["passed"] and checked["documentDigest"] == digest(document),
            "document": document,
        }


def verify_document(job, doc, *, failure="NOTES_SOURCE_CONFLICT"):
    """Verify the complete plan, material hashes, frame coverage and citation ranges."""
    identity = job["identity"]
    units = list(plan(identity["durationMs"]))
    try:
        coverage = doc["coverage"]
        actual = coverage["units"]
        check(
            digest(units) == job["planDigest"]
            and coverage == {**identity, "policyDigest": job["policy"], "units": actual}
            and len(units) == len(actual),
            failure,
        )
        for unit, saved in zip(units, actual, strict=True):
            samples = saved["sampledAtMs"]
            own, dep = unit["owned"], unit["dependency"]
            check(
                saved
                == {
                    **unit,
                    "asset": identity["asset"],
                    "audio": notes_audio.coverage(job, unit),
                    "visual": "SAMPLED",
                    "audioDigest": job["calls"]["audio:" + unit["id"]]["digest"],
                    "visualDigest": job["calls"]["visual:" + unit["id"]]["digest"],
                    "sampledAtMs": samples,
                }
                and 0 < len(samples) <= 4
                and samples == sorted(set(samples))
                and all(type(at) is int and dep["startMs"] <= at < dep["endMs"] for at in samples)
                and any(own["startMs"] <= at < own["endMs"] for at in samples),
                failure,
            )
        check(draft(doc, coverage) == doc, failure)
    except (KeyError, TypeError, ValueError, AgentError):
        raise AgentError(failure) from None


def build_document(job, material):
    identity = job["identity"]
    coverage = {**identity, "policyDigest": job["policy"], "units": []}
    sections = []
    check([m[0] for m in material] == list(plan(identity["durationMs"])), "INVALID_EVIDENCE")
    for unit, audio, picture in material:
        dep = unit["dependency"]
        own = unit["owned"]
        samples = picture["sampledAtMs"]
        audio_mode = notes_audio.coverage(job, unit)
        silent = audio_mode == "NO_SPEECH"
        if silent:
            check(audio == notes_audio.proof(identity, unit))
        else:
            check(audio["state"] == "AVAILABLE" and window(audio["clipStartMs"], audio["clipEndMs"]) == dep)
        check(
            0 < len(samples) <= 4
            and samples == sorted(set(samples))
            and all(m["atMs"] in samples for m in picture["moments"])
            and any(own["startMs"] <= at < own["endMs"] for at in samples)
            and all(dep["startMs"] <= at < dep["endMs"] for at in samples)
        )
        coverage["units"].append(
            {
                **unit,
                "asset": identity["asset"],
                "audio": audio_mode,
                "visual": "SAMPLED",
                "audioDigest": digest(audio),
                "visualDigest": digest(picture),
                "sampledAtMs": samples,
            }
        )
        blocks = []
        evidence = [("VISUAL", picture["summary"], picture)]
        if not silent:
            speech = audio["rawText"] or "".join(s["text"] for s in audio["segments"])
            evidence.append(("AUDIO", speech, audio))
        for modality, text, source in evidence:
            citation = {
                "unitId": unit["id"],
                "modality": modality,
                "range": dep,
                "sourceDigest": digest(source),
            }
            blocks.append(
                {
                    "kind": "PARAGRAPH",
                    "text": text_field(text, 16000),
                    "items": [],
                    "rows": [],
                    "citations": [citation],
                }
            )
        sections.append(
            {
                "id": unit["id"],
                "title": f"第 {own['startMs'] // 1000} 秒起",
                "range": dep,
                "blocks": blocks,
                "uncertainties": [
                    "本段音轨静音，仅分析采样画面。"
                    if silent
                    else "仅分析采样画面。相邻音频片段在边界可能重复。"
                ],
            }
        )
    return {
        "schemaVersion": 1,
        "title": "全片笔记",
        "overview": "",
        "keyPoints": [],
        "sections": sections,
        "conclusions": [],
        "coverage": coverage,
    }
