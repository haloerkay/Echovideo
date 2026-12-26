"""Lossless step boundaries for the existing single-answer HTTP contract."""

from dataclasses import asdict

from .contracts import AgentError, Outcome


def _require(ok):
    if not ok:
        raise AgentError("INVALID_EVIDENCE")


def media_version(meta):
    source = meta.get("videoEvidence") or {}
    return source.get("sourceVersion") or source.get("identity", {}).get("asset", {}).get("sourceVersion")


def combine(actions, results):
    out = Outcome()
    descriptors = []
    grants = []
    ids = {}
    for action, item in zip(actions, results, strict=True):
        _require(
            not item.clarification and item.text and item.route == out.route and "compound" not in item.meta
        )
        indices = []
        for fact in item.evidence:
            eid = fact["id"]
            if eid in ids:
                # A preview may cite the exact clip from this run, never
                # another step's number or a second interpretation of the ID.
                _require(action == "draft" and "videoContent" in fact and out.evidence[ids[eid]] == fact)
            else:
                ids[eid] = len(out.evidence)
                out.evidence.append(fact)
            indices.append(ids[eid])
        if out.text:
            out.text += "\n\n"
        out.text += item.text
        descriptors.append(
            dict(
                length=len(item.text),
                tools=len(item.tools),
                indices=indices,
                artifacts=len(item.artifacts),
                meta=item.meta,
            )
        )
        out.tools.extend(item.tools)
        out.artifacts.extend(item.artifacts)
        if action == "catalog":
            _require(
                len(item.meta.get("candidateIds", [])) == 1 and item.meta["catalogPage"]["complete"] is True
            )
            out.meta["videoId"] = item.meta["candidateIds"][0]
        else:
            _require(
                item.meta.get("videoId")
                and item.meta["videoId"] == out.meta.get("videoId", item.meta["videoId"])
            )
        # Keep every ACL and media-version dependency for display-time checks.
        grants.append(
            {
                k: item.meta[k]
                for k in ("videoId", "readable", "videoEvidence", "historyAccess")
                if k in item.meta
            }
        )
        out.meta.update(item.meta)
    _require(len(out.artifacts) <= 1)
    versions = {v for item in results if (v := media_version(item.meta))}
    _require(len(versions) <= 1)
    out.meta.update(
        readable=all(x.meta.get("readable", False) for x in results),
        historyAccess=grants,
        compound=dict(actions=actions, completed=actions, parts=descriptors),
    )
    return out


def split(out):
    """Reconstruct and round-trip each result including shared clip references."""
    try:
        spec = out.meta["compound"]
        actions = spec["actions"]
        parts = spec["parts"]
        _require(2 <= len(actions) == len(parts) <= 3 and len(set(actions)) == len(actions))
        t = a = b = 0
        results = []
        for item in parts:
            text, nt, na = item["length"], item["tools"], item["artifacts"]
            _require(all(type(n) is int and n >= 0 for n in (text, nt, na)))
            _require(all(type(i) is int and 0 <= i < len(out.evidence) for i in item["indices"]))
            results.append(
                Outcome(
                    out.text[t : t + text],
                    meta=item["meta"],
                    tools=out.tools[b : b + nt],
                    artifacts=out.artifacts[a : a + na],
                    evidence=[out.evidence[i] for i in item["indices"]],
                )
            )
            t += text + 2
            a += na
            b += nt
        _require(combine(actions, results) == out)
        return results
    except (ValueError, IndexError, KeyError, TypeError, AttributeError):
        raise AgentError("INVALID_EVIDENCE") from None


async def verify(tx, owner, rid, row, out, calls, tokens):
    from .feedback.stores import verify_handoff
    from .ledger import fingerprint

    progress = row["compound"]
    if out.clarification:
        _require(not out.evidence and not out.artifacts)
        if "operationMeter" in progress:
            pending = await tx.get(owner, "pending_delivery", rid)
            waits = [i for i, k in enumerate(progress["completed"]) if k in {"feedback", "report"}]
            _require(
                pending and len(waits) == 1 and fingerprint(pending["outcome"]) == progress["seals"][waits[0]]
            )
            await verify_handoff(
                tx, owner, rid, row, Outcome(**pending["outcome"]), *progress["operationMeter"]
            )
        elif row.get("feedbackHash") or row.get("deliveryHash"):
            await verify_handoff(tx, owner, rid, row, out, calls, tokens)
        return
    results = split(out)
    actions = out.meta["compound"]["actions"]
    _require(progress["actions"] == progress["completed"] == actions)
    _require([fingerprint(asdict(item)) for item in results] == progress["seals"])
    _require([calls, tokens] == progress["meter"])
    waits = [i for i, k in enumerate(actions) if k in {"feedback", "report"}]
    _require(bool(waits) == bool(row.get("feedbackHash")) and len(waits) <= 1)
    if waits:
        # Verify the original operation's receipt and counters, before later
        # read-only steps. The full run meter is checked separately above.
        c, t = progress["operationMeter"]
        _require(c <= calls and t <= tokens)
        await verify_handoff(tx, owner, rid, row, results[waits[0]], c, t)
