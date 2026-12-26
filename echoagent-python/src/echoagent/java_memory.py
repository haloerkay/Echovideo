"""Copy only the typed MemoryLedger boundary of an archived Java answer."""

import json

from . import java_history as h
from . import java_projections
from .contracts import AgentError
from .java_history import require


def _references(raw):
    try:
        refs = json.loads(raw, object_pairs_hook=h._unique)
    except (TypeError, ValueError, RecursionError):
        raise AgentError(h.BAD, 409) from None
    require(isinstance(refs, list) and len(refs) <= 256)
    for ref in refs:
        require(
            isinstance(ref, dict)
            and {"id", "version"} <= ref.keys() <= {"id", "version", "sequence", "initial"}
            and type(ref["version"]) is int
            and ref["version"] > 0
            and type(ref.get("initial", False)) is bool
            and type(ref.get("sequence", 0)) is int
        )
    return refs


async def bind_usage(ledger, run, row, grants, session, owner):
    if not ledger.stats["tables"]["agent_memory_run"]:
        return
    keys = dict(t=run["tenant_id"], o=run["owner_user_id"], r=run["run_id"])
    records = await ledger.rows(
        """SELECT session_id,memory_seq,consent_epoch,erase_epoch,mode,consumed,selected_json,pending_json
           FROM agent_memory_run WHERE tenant_id=:t AND owner_user_id=:o AND run_id=:r""",
        **keys,
    )
    if not records:
        return
    require(len(records) == 1)
    record = records[0]
    require(record["session_id"] == run["session_id"] and record["mode"] in {"ON", "OFF", "READ_ONLY"})
    state = h.decoded(record["pending_json"]) if record["pending_json"] is not None else {}
    projections = state.get("compaction_refs", [])
    initial = state.get("initial_compaction_refs", [])
    require(
        isinstance(projections, list)
        and isinstance(initial, list)
        and len(initial) <= java_projections.MAX_DIRECT
        and all(isinstance(i, str) and i in projections for i in initial)
        and len(set(initial)) == len(initial)
    )
    seq = record["memory_seq"]
    epochs = [record["consent_epoch"], record["erase_epoch"]]
    require(all(type(n) is int and 0 <= n < 2**63 for n in [seq, *epochs]))
    refs = _references(record["selected_json"])
    require(record["consumed"] == int(bool(refs)))
    row.update(memorySequence=seq, memoryEpochs=epochs)
    ledger.counts["memory_boundaries"] += 1
    if not refs and not projections:
        return

    accounts = await ledger.rows(
        """SELECT memory_seq,consent_epoch,erase_epoch FROM agent_memory_account
           WHERE tenant_id=:t AND owner_user_id=:o""",
        **keys,
    )
    require(len(accounts) == 1 and record["mode"] != "OFF")
    require(all(record[k] <= accounts[0][k] for k in ("memory_seq", "consent_epoch", "erase_epoch")))
    if projections:
        current_epochs = [accounts[0]["consent_epoch"], accounts[0]["erase_epoch"]]
        await java_projections.bind(ledger, run, row, grants, session, owner, projections, current_epochs)
    if not refs:
        return
    selected = []
    seen = set()
    for ref in refs:
        mid, version = h.uid(ref["id"]), ref["version"]
        at = ref.get("sequence") or seq
        require(0 < at <= seq)
        if (mid, version, at) in seen:
            continue
        seen.add((mid, version, at))
        rows = await ledger.rows(
            """SELECT i.current_version,i.status,r.scope_type,r.scope_key,r.valid_from_seq,r.valid_to_seq
               FROM agent_memory_item i LEFT JOIN agent_memory_revision r
                 ON i.tenant_id=r.tenant_id AND i.owner_user_id=r.owner_user_id AND i.memory_id=r.memory_id
                 AND r.version=:v
               WHERE i.tenant_id=:t AND i.owner_user_id=:o AND i.memory_id=:m""",
            **keys,
            m=mid,
            v=version,
        )
        require(len(rows) == 1 and version <= rows[0]["current_version"])
        revision = rows[0]
        item = dict(
            id=mid,
            version=version,
            initial=ref.get("initial", False),
            snapshotSequence=seq,
            sourceSequence=at,
            consentEpoch=epochs[0],
        )
        if revision["status"] != "DELETED":
            require(revision["scope_type"] in {"TOPIC", "USER", "VIDEO"})
            require(revision["valid_from_seq"] <= at)
            require(revision["valid_to_seq"] is None or at < revision["valid_to_seq"])
            if revision["scope_type"] == "VIDEO":
                require(revision["scope_key"] in grants)
                item["videoId"] = revision["scope_key"]
        # Erased content stays erased. A tombstone is checked independently
        # during account import; Visibility withholds the dependent message.
        selected.append(item)
    row["meta"]["memoryRefs"] = selected
    ledger.counts["memory_refs"] += len(selected)
