"""Offline, read-only Java v36 inventory and migration. Never start workers here.

MIGRATE projects settled assets and their verifiable sources. REBUILD discards
derived rows and builds native read indexes from the projected data. Semantic
indexes require a separate authorized rebuild. EXCLUDE never contributes data.
"""

import argparse
import asyncio
import hashlib
import json
import os
import re
from collections import Counter
from datetime import UTC, datetime

from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from . import java_history as h
from . import java_memory, memory_support
from .contracts import AgentError, Principal
from .java_history import require
from .ledger import fingerprint
from .memory import Content
from .storage_due import published, queue
from .storage_relational import events, messages, runs
from .store import Store, docs

MIGRATE = frozenset(
    {
        "agent_session",
        "agent_run",
        "agent_run_event",
        "agent_message",
        "agent_evidence",
        "agent_artifact",
        "agent_creator_draft",
        "agent_feedback_job",
        "agent_feedback_preparation",
        "agent_feedback_object",
        "agent_memory_account",
        "agent_memory_item",
        "agent_memory_revision",
        "agent_memory_run",
        "agent_memory_dependency",
        "agent_memory_source",
        "agent_memory_topic",
        "agent_memory_tombstone",
        "agent_video_notes_binding",
        "agent_video_notes_document",
        "agent_video_notes_job",
    }
)

REBUILD = frozenset(
    {
        "agent_memory_index",
        "agent_memory_keyword",
        "agent_memory_embedding",
        "agent_memory_projection",
        "agent_memory_projection_member",
        "agent_conversation_focus",
        "agent_memory_recall_manifest",
        "agent_memory_cursor",
        "agent_video_index",
    }
)

EXCLUDE = frozenset(
    {
        "agent_audit_event",
        "agent_clarification",
        "agent_content_request_binding",
        "agent_content_subscription",
        "agent_content_work",
        "agent_feedback_attempt",
        "agent_feedback_cache_flight",
        "agent_feedback_cache_guard",
        "agent_feedback_guard",
        "agent_feedback_rerank_slot",
        "agent_feedback_result_cache",
        "agent_feedback_work",
        "agent_memory_candidate",
        "agent_memory_dream",
        "agent_memory_fact",
        "agent_memory_job",
        "agent_memory_mutation",
        "agent_memory_observation",
        "agent_memory_window",
        "agent_outbox",
        "agent_qa_catalog",
        "agent_report_cache",
        "agent_report_leases",
        "agent_tool_call",
        "agent_video_content_cache",
        "agent_video_notes_call",
        "agent_video_notes_dependency",
        "demo_video_metric",
    }
)
TABLES = MIGRATE | REBUILD | EXCLUDE
MARKER = ("_", "schema", "java_import_v1")
BUSY = {
    "PENDING",
    "RESERVED",
    "PROCESSING",
    "RETRY_WAIT",
    "PREPARED",
    "RESULT_STAGED",
    "QUEUED",
    "RUNNING",
    "WAITING_OPERATION",
    "WAITING_AUTH",
    "DISPATCHING",
    "DISPATCHED",
    "INFLIGHT",
    "IN_FLIGHT",
    "CLAIMED",
    "EXECUTING",
    "RESULT_UNKNOWN",
    "OPERATION_RESULT_UNKNOWN",
    "UNKNOWN",
}
STATES = {
    "agent_run": "status",
    "agent_outbox": "status",
    "agent_tool_call": "state",
    "agent_video_notes_call": "state",
    "agent_video_notes_job": "status",
    "agent_content_work": "status",
    "agent_content_subscription": "status",
    "agent_feedback_job": "phase",
    "agent_feedback_work": "state",
    "agent_feedback_attempt": "state",
    "agent_feedback_preparation": "state",
    "agent_memory_embedding": "state",
    "agent_memory_job": "state",
    "agent_memory_window": "state",
}


async def inventory(db):
    schema = set(
        (
            await db.execute(
                text(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema=DATABASE() AND table_type='BASE TABLE'"
                )
            )
        ).scalars()
    )
    require(schema == TABLES | {"flyway_schema_history"}, h.SCHEMA)
    migration = (
        await db.execute(
            text(
                "SELECT version,success,script FROM flyway_schema_history WHERE version IS NOT NULL ORDER BY installed_rank"
            )
        )
    ).all()
    require(
        len(migration) == 36
        and all(
            str(v) == str(i) and ok and name.startswith(f"V{i}__")
            for i, (v, ok, name) in enumerate(migration, 1)
        ),
        h.SCHEMA,
    )
    tables = {}
    for name in sorted(TABLES):
        tables[name] = await db.scalar(text(f"SELECT COUNT(*) FROM {name}"))
        if tables[name] and name in STATES:
            column = STATES[name]
            states = set((await db.execute(text(f"SELECT DISTINCT {column} FROM {name}"))).scalars())
            require(not (BUSY & states), h.BUSY)
            if name == "agent_run":
                require(states <= h.TERMINAL, h.BUSY)
            if name == "agent_feedback_job":
                require(states <= {"READY", "CANCELLED", "FAILED"}, h.BUSY)
            if name == "agent_video_notes_job":
                require(states <= {"READY", "FAILED", "EXPIRED", "REVOKED", "STALE"}, h.BUSY)
    for table, condition in (
        (
            "agent_session",
            "current_run_id IS NOT NULL OR status<>'OPEN' OR purge_requested_at IS NOT NULL",
        ),
        ("agent_run", "continuation_json IS NOT NULL OR terminal_at IS NULL"),
        ("agent_artifact", "status IN ('PENDING','DELETING')"),
        ("agent_creator_draft", "JSON_UNQUOTE(JSON_EXTRACT(payload,'$.state')) NOT IN ('DRAFT','PUBLISHED')"),
    ):
        if tables[table]:
            require(not await db.scalar(text(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1")), h.BUSY)
    return dict(flyway="36", tables=tables)


def principal(key, owners):
    target = key if owners is None else owners.get(key)
    require(
        target is not None
        and len(target) == 2
        and all(isinstance(v, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", v) for v in target),
        "JAVA_MIGRATION_OWNER_MAPPING",
    )
    return Principal(*target, "")


class LedgerImport:
    """One consistent source snapshot, one target transaction, no cross-account joins."""

    def __init__(self, db, tx, stats, owners, root, site, writing):
        self.db, self.tx, self.stats, self.owners, self.root = db, tx, stats, owners, root
        self.site, self.writing = site, writing
        self.accounts = {}
        self.projection_seals = {}
        self.counts = Counter(
            dict.fromkeys(
                "accounts sessions runs events done messages evidence artifacts reports drafts memories tombstones topics settings feedback_jobs".split(),
                0,
            )
        )
        self.documents = 0
        self.contents = hashlib.sha256()
        self.texts = hashlib.sha256()

    def actor(self, row):
        key = row["tenant_id"], row["owner_user_id"]
        p = principal(key, self.owners)
        require(self.accounts.setdefault(p.owner, key) == key, "JAVA_MIGRATION_OWNER_MAPPING")
        require(
            (self.site == "isolated-demo") == (p.tenant == "demo") == (key[0] == "demo"),
            "JAVA_MIGRATION_OWNER_MAPPING",
        )
        return p

    async def rows(self, query, **params):
        return (await self.db.execute(text(query), params)).mappings().all()

    async def session_pages(self):
        # Keyset pages avoid a table-sized result or an open cursor across a nested query.
        last = None
        while True:
            batch = await self.rows(
                "SELECT tenant_id,owner_user_id,session_id,next_turn_seq,session_epoch,history_version,generation,version,status,expires_at FROM agent_session "
                + ("WHERE tenant_id>:t OR (tenant_id=:t AND session_id>:s) " if last else "")
                + "ORDER BY tenant_id,session_id LIMIT 128",
                **(last or {}),
            )
            if not batch:
                return
            for entry in batch:
                yield entry
            last = dict(t=entry["tenant_id"], s=entry["session_id"])

    async def write_document(self, owner, ns, key, data):
        require(await self.tx.get(owner, ns, key) is None, h.MISMATCH)
        await self.tx.put(owner, ns, key, data)

    async def write_run(self, owner, row):
        await self.tx.add_run(owner, row, fingerprint(row["request"]))

    async def put(self, owner, ns, key, value):
        data = h.public(value)
        if self.writing:
            await self.write_document(owner, ns, key, data)
        stored = await self.tx.get(owner, ns, key)
        require(fingerprint(stored) == fingerprint(data), h.MISMATCH)
        self.contents.update(fingerprint([owner, ns, key, stored]).encode())
        self.documents += 1

    async def session(self, s):
        require(s["status"] == "OPEN", h.BUSY)
        p = self.actor(s)
        sid = h.uid(s["session_id"])
        args = dict(t=s["tenant_id"], o=s["owner_user_id"], s=sid)
        turns = await self.rows(
            """SELECT tenant_id,owner_user_id,session_id,run_id,turn_seq,request_json,
            access_scope_json,snapshot_json,reply_to_run_id,status,trace_id,last_event_seq,
            version,idempotency_key,deadline_at,data_expires_at,events_expires_at
            FROM agent_run WHERE tenant_id=:t AND owner_user_id=:o AND session_id=:s ORDER BY turn_seq""",
            **args,
        )
        require(turns and len(turns) + 1 == s["next_turn_seq"])
        ids = []
        for turn, r in enumerate(turns, 1):
            require(
                r["turn_seq"] == turn
                and (not r["reply_to_run_id"] or ids and r["reply_to_run_id"] == ids[-1])
            )
            await self.turn(s, r, p, ids[-1] if ids else None)
            ids.append(r["run_id"])
        require(await self.tx.get(p.owner, "sessions", sid) == {"runs": ids}, h.MISMATCH)
        self.counts["sessions"] += 1

    async def turn(self, session, r, p, previous):
        rid = h.uid(r["run_id"])
        args = dict(t=r["tenant_id"], r=rid)

        async def children(table, order):
            return await self.rows(
                f"SELECT * FROM agent_{table} WHERE tenant_id=:t AND run_id=:r ORDER BY {order}", **args
            )

        grants = h.access(r)
        facts = await children("evidence", "evidence_id")
        receipts = h.evidence(r, facts, grants, p)
        objects = await children("artifact", "artifact_id")
        assets = h.artifacts(r, objects, facts, self.root)
        log = await children("run_event", "event_seq")
        texts = await children("message", "message_seq")
        row = h.archive_run(r, previous, texts, log, receipts, grants)
        await java_memory.bind_usage(self, r, row, grants, session, p.owner)
        archive = row["javaHistory"]
        archive["session"] = h.project(session, "version generation history_version session_epoch status")
        # A run is an indivisible read unit. Never extend retention of an
        # attached quote, object or a message by giving it the session TTL.
        limits = [session["expires_at"], r["data_expires_at"]]
        limits.extend(child["expires_at"] for child in (*objects, *facts, *texts) if child.get("expires_at"))
        archive["expiresAt"] = h.timestamp(min(limits))
        archive["eventsExpireAt"] = h.timestamp(r["events_expires_at"])
        row["meta"]["javaEventsExpireAt"] = archive["eventsExpireAt"]
        require(datetime.fromisoformat(archive["expiresAt"]) > datetime.now(UTC), "JAVA_MIGRATION_EXPIRED")
        drafts = await self.rows("SELECT run_id,payload FROM agent_creator_draft WHERE run_id=:r", r=rid)
        if drafts:
            archive["draft"] = h.archive_draft(r, drafts[0], p, grants, receipts)
            archive["draftHash"] = fingerprint(archive["draft"])
            self.counts["drafts"] += 1
        await self.reports(p, r, grants, archive, receipts, assets)
        row["meta"]["javaExpiresAt"] = archive["expiresAt"]
        self.counts.update(
            runs=1,
            messages=len(texts),
            events=len(log),
            done=1,
            evidence=len(receipts),
            artifacts=len(assets),
        )
        if self.writing:
            await self.write_run(p.owner, row)
        actual = await self.tx.get(p.owner, "runs", rid)
        require(actual and actual.version == 1 and fingerprint(actual) == fingerprint(row), h.MISMATCH)
        self.texts.update(fingerprint([p.owner, rid, actual["messages"]]).encode())
        self.contents.update(fingerprint([p.owner, rid, actual]).encode())
        await self.put(p.owner, "traces", row["snapshot"]["traceId"], {"id": rid})

    async def reports(self, p, r, grants, archive, receipts, assets):
        rid = r["run_id"]
        jobs = await self.rows(
            """SELECT job_id,run_id,tenant_id,user_id,phase,model_calls,charged_tokens,version,completed_work
                                 FROM agent_feedback_job WHERE run_id=:r""",
            r=rid,
        )
        reports = {}
        if jobs:
            require(len(jobs) == 1)
            job = jobs[0]
            require((job["tenant_id"], job["user_id"]) == (r["tenant_id"], r["owner_user_id"]))
            archive["feedback"] = h.project(
                job, "job_id phase model_calls charged_tokens version completed_work"
            )
            self.counts["feedback_jobs"] += 1

        async def feedback(binding):
            rows = await self.rows(
                """SELECT j.job_id,j.tenant_id,j.user_id,j.run_id,j.phase,j.asset_json,
                r.data_expires_at,s.expires_at FROM agent_feedback_job j
                JOIN agent_run r ON r.run_id=j.run_id AND r.tenant_id=j.tenant_id AND r.owner_user_id=j.user_id
                JOIN agent_session s ON s.session_id=r.session_id AND s.tenant_id=r.tenant_id
                AND s.owner_user_id=r.owner_user_id
                WHERE j.job_id=:j AND s.status='OPEN'""",
                j=binding["jobId"],
            )
            require(len(rows) == 1)
            job = rows[0]
            # A cached feedback job can have a different producer run. Keep its
            # shorter retention even if the consuming run was created later.
            expires = datetime.fromisoformat(h.timestamp(min(job["data_expires_at"], job["expires_at"])))
            require(expires > datetime.now(UTC), "JAVA_MIGRATION_EXPIRED")
            archive["expiresAt"] = min(expires, datetime.fromisoformat(archive["expiresAt"])).isoformat()
            require(
                (job["tenant_id"], job["user_id"], job["phase"])
                == (r["tenant_id"], r["owner_user_id"], "READY")
            )
            registered = {
                e["object_key"]: e["expires_at"]
                for e in await self.rows(
                    "SELECT object_key,expires_at FROM agent_feedback_object WHERE job_id=:j", j=job["job_id"]
                )
            }
            h.bind_feedback(r, job, binding, registered, self.root, archive, grants)
            return job, registered

        basis = archive.get("draft", {}).get("basis") or {}
        if ref := basis.get("feedbackEvidenceId"):
            job, registered = await feedback(receipts[ref]["feedback"])
            # Java topics can be intermediate nodes. Validate against the exact
            # completed work of this job, not just the visible report cards.
            topics = set(basis["itemTopics"].values())
            for work in {t[:36] for t in topics}:
                rows = await self.rows(
                    """SELECT kind,result_json FROM agent_feedback_work
                    WHERE job_id=:j AND work_id=:w AND state='COMPLETE'""",
                    j=job["job_id"],
                    w=work,
                )
                require(len(rows) == 1)
                node = h.feedback_object(h.decoded(rows[0]["result_json"]), registered, self.root, archive)
                require(node["workId"] == work and node["kind"] == rows[0]["kind"])
                names = {item["id"] for item in node["topics"]}
                require(len(names) == len(node["topics"]) and {t for t in topics if t[:36] == work} <= names)

        for asset in assets:
            if asset["mediaType"] != "text/html":
                continue
            self.counts["reports"] += 1
            fact = receipts[asset["evidenceId"]]
            video = next((fact[k] for k in ("analysis", "videoContent", "data") if k in fact), None)
            if video:
                require(not grants[str((video.get("query") or video)["videoId"])]["readable"])
            else:
                require("feedback" in fact)
            if "feedback" in fact:
                binding = fact["feedback"]
                job, registered = await feedback(binding)
                refs = await self.rows(
                    """SELECT step,state,result_json FROM agent_feedback_preparation
                    WHERE job_id=:j AND step IN ('REPORT_JSON','SNAPSHOT')""",
                    j=job["job_id"],
                )
                view = h.report_json(r, job, refs, registered, self.root, binding, archive)
                if view is not None:
                    reports[asset["id"]] = view
        if assets:
            record = dict(items=assets, javaReports=reports)
            archive["artifactHash"] = fingerprint(record)
            await self.put(p.owner, "artifacts", rid, record)

    async def memory(self, account):
        p = self.actor(account)
        owner = p.owner
        args = dict(t=account["tenant_id"], o=account["owner_user_id"])
        scope = "tenant_id=:t AND owner_user_id=:o"
        prefs = {
            "version": account["settings_version"],
            "sequence": account["memory_seq"],
            "mode": account["mode"],
            "autoExtract": bool(account["auto_extract"]),
            "consentEpoch": account["consent_epoch"],
            "eraseEpoch": account["erase_epoch"],
        }
        require(prefs["mode"] in {"ON", "OFF", "READ_ONLY"} and account["auto_extract"] in (0, 1))
        require(all(0 <= prefs[k] < 2**63 for k in ("version", "sequence", "consentEpoch", "eraseEpoch")))
        await self.put(owner, "prefs", "memory", prefs)
        self.counts["settings"] += 1
        topics = {}
        for topic in await self.rows(
            f"SELECT topic_id,name FROM agent_memory_topic WHERE {scope} ORDER BY topic_id", **args
        ):
            tid = h.uid(topic["topic_id"])
            topics[tid] = topic["name"]
            await self.put(owner, "topics", tid, dict(id=tid, name=topic["name"]))
            self.counts["topics"] += 1
        tombs = {
            row["target_id"]: row
            for row in await self.rows(
                f"SELECT target_id,erase_epoch,created_at FROM agent_memory_tombstone WHERE {scope}", **args
            )
        }
        for item in await self.rows(
            f"SELECT memory_id,status,current_version FROM agent_memory_item WHERE {scope} ORDER BY memory_id",
            **args,
        ):
            mid, version = h.uid(item["memory_id"]), item["current_version"]
            require(version >= 1)
            if item["status"] == "DELETED":
                dead = tombs.pop(mid, None)
                require(dead and 0 < dead["erase_epoch"] <= prefs["eraseEpoch"])
                await self.put(
                    owner,
                    "memory_tombstones",
                    mid,
                    dict(
                        id=mid,
                        version=version,
                        eraseEpoch=dead["erase_epoch"],
                        createdAt=h.timestamp(dead["created_at"]),
                    ),
                )
                self.counts["tombstones"] += 1
                continue
            require(item["status"] == "ACTIVE" and mid not in tombs)
            query = dict(**args, m=mid, v=version)
            revs = await self.rows(
                f"""SELECT *
                FROM agent_memory_revision WHERE {scope} AND memory_id=:m AND version=:v AND valid_to_seq IS NULL""",
                **query,
            )
            require(len(revs) == 1)
            rev = revs[0]
            seq = rev["valid_from_seq"]
            require(0 < seq <= prefs["sequence"])
            scope_type, scope_key = rev["scope_type"], rev["scope_key"]
            require(scope_type != "TOPIC" or scope_key in topics)
            require(scope_type != "SESSION", memory_support.UNSUPPORTED)
            if self.stats["tables"]["agent_memory_index"]:
                retired = await self.rows(
                    f"""SELECT retired FROM agent_memory_index WHERE {scope} AND memory_id=:m AND version=:v""",
                    **query,
                )
                require(not any(row["retired"] for row in retired), memory_support.UNSUPPORTED)
            sources = await self.rows(
                """SELECT s.*
                    FROM agent_memory_dependency d LEFT JOIN agent_memory_source s
                    ON s.tenant_id=d.tenant_id AND s.owner_user_id=d.owner_user_id AND s.source_id=d.source_id
                    WHERE d.tenant_id=:t AND d.owner_user_id=:o AND d.memory_id=:m AND d.version=:v
                    ORDER BY d.source_id LIMIT 7""",
                **query,
            )
            require(sources and all(x["status"] == "ACTIVE" for x in sources))
            policy = rev.get("support_policy", "LEGACY_V1")
            if policy == memory_support.POLICY:
                binding, expiry = await memory_support.bind(
                    self.tx, owner, rev, sources, topics.get(scope_key)
                )
                await self.put(owner, "memory_origins", mid, binding)
            else:
                require(policy == "LEGACY_V1" and len(sources) == 1, memory_support.UNSUPPORTED)
                src = sources[0]
                require(not src.get("origin_message_id") and not src.get("origin_message_hash"))
                if src["source_kind"] == "MANUAL":
                    require(src["content_hash"] == h.digest(rev["content"]))
                else:
                    require(src["source_kind"] in {"EXPLICIT_DECLARATION", "AUTO_EXTRACTED", "TASK_DERIVED"})
                    require(src["source_kind"] == "EXPLICIT_DECLARATION" or src["source_expires_at"])
                    origin = await self.tx.get(owner, "runs", src["origin_run_id"])
                    require(origin and origin["snapshot"]["sessionId"] == src["origin_session_id"])
                    await self.put(
                        owner,
                        "memory_origins",
                        mid,
                        dict(
                            session=src["origin_session_id"],
                            run=src["origin_run_id"],
                            version=version,
                            observed=h.timestamp(rev["created_at"]),
                            explicit=src["source_kind"] == "EXPLICIT_DECLARATION",
                        ),
                    )
                expiry = min(
                    (v for v in [src["source_expires_at"], rev["expires_at"]] if v is not None), default=None
                )
            content = Content(
                scope={"type": scope_type, "key": scope_key},
                kind=rev["kind"],
                text=rev["content"],
                expiresAt=h.timestamp(expiry) if expiry else None,
            ).model_dump(mode="json")
            require(content["text"] == rev["content"])
            entry = dict(
                id=mid,
                version=version,
                sequence=seq,
                content=content,
                createdAt=h.timestamp(rev["created_at"]),
            )
            if policy == memory_support.POLICY:
                memory_support.seal(owner, entry, binding)
            await self.put(owner, "memory", mid, entry)
            self.counts["memories"] += 1
        require(not tombs)

    async def process(self):
        from .java_notes import import_notes

        await self.put("_", "schema", "site", dict(site=fingerprint(self.site)))
        async for session in self.session_pages():
            await self.session(session)
        for account in await self.rows("SELECT * FROM agent_memory_account ORDER BY tenant_id,owner_user_id"):
            await self.memory(account)
        await import_notes(self)
        self.counts["accounts"] = len(self.accounts)
        counts = self.counts
        expected = dict(
            session=counts["sessions"],
            run=counts["runs"],
            message=counts["messages"],
            run_event=counts["events"],
            evidence=counts["evidence"],
            artifact=counts["artifacts"],
            creator_draft=counts["drafts"],
            feedback_job=counts["feedback_jobs"],
            memory_account=counts["settings"],
            memory_run=counts["memory_boundaries"],
            memory_item=counts["memories"] + counts["tombstones"],
            memory_topic=counts["topics"],
            memory_tombstone=counts["tombstones"],
        )
        require(
            all(self.stats["tables"]["agent_" + key] == value for key, value in expected.items()), h.MISMATCH
        )
        result = dict(
            **self.stats,
            counts=dict(counts),
            content_hash=self.contents.hexdigest(),
            message_hash=self.texts.hexdigest(),
            mapping_hash=fingerprint(sorted(self.accounts.items())),
        )
        # A re-run can compare a sealed import only, never update it in place.
        seal = {k: v for k, v in result.items() if k != "tables"}
        await self.put(*MARKER, seal)
        for table, n in (
            (docs, self.documents),
            (runs, counts["runs"]),
            (messages, counts["messages"]),
            (events, counts["events"]),
            (queue, 1),
        ):
            require(
                (await self.tx.execute(select(func.count()).select_from(table))).scalar_one() == n, h.MISMATCH
            )
        return result


def check_urls(source, target):
    origin = make_url(source)
    require(origin.drivername == "mysql+asyncmy" and origin.database, h.SCHEMA)
    if target:
        dest = make_url(target)
        require(
            dest.drivername in {"mysql+asyncmy", "sqlite+aiosqlite"}
            and dest.database
            and ":memory:" not in dest.database
            and dest.query.get("mode") != "memory",
            h.SCHEMA,
        )
        if dest.drivername == origin.drivername:
            require(
                (origin.host, origin.port or 3306, origin.database)
                != (dest.host, dest.port or 3306, dest.database),
                h.SCHEMA,
            )


async def preflight(url):
    """Prevent touching a foreign database via an alias or a different account."""
    from sqlalchemy import inspect

    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            tables = set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
            core = {t.name for t in (docs, runs, events, messages, queue)}
            require(not tables or tables == core, h.SCHEMA)
    finally:
        await engine.dispose()


async def run(action, source_url, target_url=None, *, owners=None, object_dir=None, site="isolated-demo"):
    require(action in {"inspect", "verify", "migrate"} and (action == "inspect" or target_url), h.SCHEMA)
    check_urls(source_url, target_url)
    engine = create_async_engine(source_url, poolclass=NullPool, echo=False, hide_parameters=True)
    try:
        async with engine.connect() as db:
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            await db.execute(text("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY"))
            stats = await inventory(db)
            if action == "inspect":
                return stats
            if action == "migrate":
                await preflight(target_url)
            store = Store(target_url, normalized=True)
            try:
                await store.start(existing=action == "verify")
                async with store.transaction() as tx:
                    require(await published(tx), h.MISMATCH)
                    writing = action == "migrate" and not await tx.get(*MARKER)
                    if writing:
                        for table in (docs, runs, events, messages):
                            require(
                                (await tx.execute(select(1).select_from(table).limit(1))).first() is None,
                                "JAVA_MIGRATION_TARGET_NOT_EMPTY",
                            )
                    return await LedgerImport(db, tx, stats, owners, object_dir, site, writing).process()
            finally:
                await store.close()
    finally:
        await engine.dispose()


def mapping(path):
    from pathlib import Path

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    require(isinstance(data, list) and data)
    result = {}
    for pair in data:
        require(isinstance(pair, list) and len(pair) == 4 and all(isinstance(x, str) for x in pair))
        source = tuple(pair[:2])
        target = tuple(pair[2:])
        require(source not in result and target not in result.values(), "JAVA_MIGRATION_OWNER_MAPPING")
        result[source] = target
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("inspect", "migrate", "verify"))
    parser.add_argument("--owners", help="Local JSON list of [fromTenant, fromUser, toTenant, toUser]")
    args = parser.parse_args()
    try:
        result = asyncio.run(
            run(
                args.action,
                os.environ["ECHO_MIGRATION_SOURCE"],
                None if args.action == "inspect" else os.environ["ECHO_MIGRATION_TARGET"],
                owners=mapping(args.owners) if args.owners else None,
                object_dir=os.getenv("ECHO_JAVA_OBJECT_DIR"),
                site=os.getenv("ECHO_BRIDGE_URL") or "isolated-demo",
            )
        )
    except AgentError as exc:
        raise SystemExit(exc.code) from None
    except (
        SQLAlchemyError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OSError,
        OverflowError,
        RecursionError,
    ):
        raise SystemExit("JAVA_MIGRATION_FAILED") from None
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
