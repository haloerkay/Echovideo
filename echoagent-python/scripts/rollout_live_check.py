"""Run Java -> Python -> Java against real local services and an offline-administered HTTP gateway."""

import argparse
import asyncio
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

import httpx
from check_rollout import BASE, RUNS, Run, checked, events
from rollout_live_setup import fixture, serving, staged
from sessioncheck.compare_agents import metric
from sessioncheck.compare_reports_drafts import matches

from echoagent import rollout

HISTORY = "HISTORY_READ_ONLY"
BOUND = "REQUEST_BOUND_TO_PREVIOUS_WRITER"
FROZEN = "ACCOUNT_FROZEN"


def manage(config, who, action, data=None):
    async def offline():
        table = rollout.Routes(config)
        try:
            await table.open()
            return await table.manage(who, action, data)
        finally:
            await table.store.close()

    return asyncio.run(offline())


@contextmanager
def gateway(f):
    # Both upstream processes stay live. Only the single-writer router is
    # stopped between phases, as required for its offline management lease.
    with (
        serving(rollout.build_router(f.config)) as base,
        httpx.Client(base_url=base, headers=f.users.owner, timeout=65, trust_env=False) as client,
    ):
        yield client


def refuse(config, who, manifest):
    before = manage(config, who, "show")
    try:
        manage(config, who, "transfer", manifest)
    except ValueError:
        assert before == manage(config, who, "show")
        return
    raise AssertionError("Unsafe writer transfer")


def deny(response, code):
    assert checked(response, 409).json()["code"] == code


def audit(rows, admitted):
    """Reconcile the exact synthetic run ledger, including owner, key, session and DONE position."""
    expected = {r.resources[0].split("/")[1]: r for r in admitted}
    if len(expected) != len(admitted) or len(rows) != len(admitted):
        raise ValueError("Unexpected ledger cardinality")
    frames = 0
    for row in rows:
        rid, sid, trace, key, state, count, first, last, done, done_at = row
        run = expected.pop(rid, None)
        if (
            not run
            or run.resources[1:] != ["sessions/" + sid, "traces/" + trace]
            or run.key != key
            or state != "SUCCEEDED"
            or int(first) != 1
            or int(last) != int(count)
            or int(count) != len(run.stream)
            or int(done) != 1
            or int(done_at) != int(last)
        ):
            raise ValueError("Missing, duplicate or unsettled run")
        frames += int(count)
    return dict(runs=len(admitted), frames=frames, unique_done=len(rows))


def ledger(f, side, actor):
    # The account fields come from the site's checked principal. Do not
    # interpolate identities into SQL, including those on the demo website.
    if side == "java":
        rows = f.java_sql(f"""
            SELECT r.run_id,r.session_id,r.trace_id,r.idempotency_key,r.status,
                   COUNT(e.event_seq),MIN(e.event_seq),MAX(e.event_seq),SUM(e.event_type='DONE'),
                   MAX(IF(e.event_type='DONE',e.event_seq,0))
            FROM agent_run r LEFT JOIN agent_run_event e ON r.tenant_id=e.tenant_id AND r.run_id=e.run_id
                AND r.owner_user_id=e.owner_user_id AND r.session_id=e.session_id
            WHERE HEX(r.tenant_id)='{actor.tenant.encode().hex().upper()}'
                AND HEX(r.owner_user_id)='{actor.user.encode().hex().upper()}'
            GROUP BY r.run_id,r.session_id,r.trace_id,r.idempotency_key,r.status
        """)
    else:
        assert side == "python"
        rows = f.python_sql(f"""
            SELECT r.run_id,r.session_id,r.body->>'$.snapshot.traceId',r.idempotency_key,r.status,
                   COUNT(e.sequence),MIN(e.sequence),MAX(e.sequence),SUM(e.is_done),
                   MAX(IF(e.is_done,e.sequence,0))
            FROM echo_runs_v2 r LEFT JOIN echo_events_v2 e ON r.run_id=e.run_id AND r.owner=e.owner
            WHERE HEX(r.owner)='{actor.owner.encode().hex().upper()}'
            GROUP BY r.run_id,r.session_id,r.body->>'$.snapshot.traceId',r.idempotency_key,r.status
        """)
    return [row.split("\t") for row in rows.splitlines()]


def manifest(pin, who, admitted, *, active=0, verified=False):
    return dict(
        account=who,
        epoch=pin["epoch"],
        source=pin["writer"],
        mutations=pin["mutations"],
        target={"java": "python", "python": "java"}[pin["writer"]],
        verified=verified,
        active=active,
        uncertain=0,
        history=sorted({ref for run in admitted for ref in run.resources}),
        idempotencyKeys=[run.key for run in admitted],
        resolved=[],
    )


def promote(f, pin, admitted):
    who = f.b.who
    assert pin["frozen"] and manage(f.config, who, "show") == pin
    audit_result = audit(ledger(f, pin["writer"], f.b), admitted)
    record = manifest(pin, who, admitted, verified=True)
    moved = manage(f.config, who, "transfer", record)
    assert moved == dict(frozen=True, writer=record["target"], epoch=pin["epoch"] + 1, mutations=0)
    assert manage(f.config, who, "show") == moved
    assert manage(f.config, who, "thaw") == dict(moved, frozen=False)
    return dict(
        source=pin["writer"],
        target=moved["writer"],
        epoch=moved["epoch"],
        mutations=pin["mutations"],
        pending=0,
        verified=True,
        **audit_result,
    )


def submit(c, key, body):
    response = checked(c.post(RUNS, json=body, headers={"Idempotency-Key": key}), 202)
    row = response.json()
    assert response.headers["location"] == RUNS + "/" + str(UUID(row["runId"]))
    return row


def finish(c, config, writer, key, body, snap, *, expected=None, report=None, frozen=False):
    refs = [
        rollout.resource(kind, snap[field])
        for kind, field in (("runs", "runId"), ("sessions", "sessionId"), ("traces", "traceId"))
    ]
    path = BASE + "/" + refs[0]
    stream = events(c, path)
    assert events(c, path, 1) == stream[1:]
    final = checked(c.get(path)).json()
    assert final["status"] == "SUCCEEDED" and final["runId"] == snap["runId"]
    assert final["sessionId"] == snap["sessionId"]
    if not frozen:
        assert submit(c, key, body)["runId"] == snap["runId"]
    messages = BASE + "/" + refs[1] + "/messages"
    [eid] = final["answer"]["evidenceIds"]
    proof = path + "/evidence/" + eid
    evidence = checked(c.get(proof)).json()
    history = {path: final, messages: checked(c.get(messages)).json(), proof: evidence}
    assert len(history[messages]) == 2 * final["turnSeq"]
    if report is not None:
        assert evidence["feedback"]["demo"] is False
        [url] = [row["data"]["url"] for row in stream if row["type"] == "ARTIFACT_READY"]
        assert url.startswith(path + "/reports/") and checked(c.get(url)).content
        data = checked(c.get(url + "/json")).json()
        assert matches(data["originalSearchPool"], report)
        history[url + "/json"] = data
    else:
        assert metric(evidence, snap["runId"]) == expected
    if writer == "python":
        assert final["totalModelCalls"] == 0
    other = "java" if writer == "python" else "python"
    # Direct probes are GET only. Every submission goes through the gateway.
    assert checked(c.get(getattr(config, writer) + path)).json() == final
    checked(c.get(getattr(config, other) + path), 404)
    return Run(key, body, refs, history, stream)


def query(f, c, writer, key, vid, offset=0, *, session=None, race=False):
    word = ("昨天", "前天", "大前天")[offset]
    body = {"message": f"查询视频{vid}{word}的弹幕数"}
    if session:
        body["sessionId"] = session
    if race:
        with ThreadPoolExecutor(max_workers=2) as pool:
            both = list(pool.map(lambda _: submit(c, key, body), range(2)))
        assert both[0]["runId"] == both[1]["runId"]
        snap = both[0]
    else:
        snap = submit(c, key, body)
    return finish(c, f.config, writer, key, body, snap, expected=[vid, f.days[offset], f.counts[vid][offset]])


def live_row(f, rid):
    return json.loads(f.python_sql(f"SELECT body FROM echo_runs_v2 WHERE run_id='{UUID(rid)}'"))


def delivery(f, rid):
    value = f.python_sql(f"""
        SELECT body FROM echo_documents_v1 WHERE namespace='pending_delivery' AND name='{UUID(rid)}'
    """)
    return hashlib.sha256(value.encode()).digest() if value else None


def renew(f, c):
    body = {"message": f"给视频1001生成{f.days[0]}的观众反馈报告，只看评论"}
    key = "renew"
    with staged(f.svc) as (wait, release):
        snap = submit(c, key, body)
        rid = snap["runId"]
        wait(rid)
        assert live_row(f, rid)["snapshot"]["status"] == "WAITING_OPERATION"
        staged_digest = delivery(f, rid)
        assert staged_digest
        # Disconnect in the middle of the live stream before the authority expires.
        path = RUNS + "/" + rid
        with c.stream("GET", path + "/events") as response:
            checked(response)
            first = next(json.loads(line[5:]) for line in response.iter_lines() if line.startswith("data:"))
            assert first["sequence"] == 1
        f.users.redis.expire_session(43)
        release()
        deadline = time.monotonic() + 15
        while live_row(f, rid)["phase"] != "waiting_auth":
            if time.monotonic() > deadline:
                raise RuntimeError("Expected WAITING_AUTH")
            time.sleep(0.05)
    assert delivery(f, rid) == staged_digest
    resume = path + "/analysis/resume"
    checked(c.post(resume), 401)
    time.sleep(1.1)
    f.users.owner = f.users.login(43)
    c.headers.update(f.users.owner)
    assert checked(c.get(path + "/analysis")).json()["phase"] == "WAITING_AUTH"
    assert checked(c.post(resume)).json() == {"status": "RESUMED", "job_id": rid}
    tail = events(c, path, first["sequence"])
    comments = {k: v for k, v in f.originals.items() if v[0] == "COMMENT"}
    run = finish(c, f.config, "python", key, body, snap, report=comments)
    assert [first, *tail] == run.stream
    assert live_row(f, rid)["authGeneration"] == 1 and not delivery(f, rid)
    assert f.calls["python", "feedback-snapshot"] == 1
    return run, dict(
        phase="WAITING_AUTH",
        expired=401,
        resumed=True,
        auth_generation=1,
        same_pending_digest=True,
        snapshot_exports=1,
        originals=len(comments),
        cursor=1,
        replayed=len(tail),
        done=1,
    )


def blocked(run, c):
    # A previous writer can still answer reads but cannot receive a retry,
    # session extension, cancellation or deletion through the gateway.
    headers = {"Idempotency-Key": run.key}
    # Resource ownership is checked first. A follow-up can hit both guards.
    if "sessionId" in run.body:
        deny(c.post(RUNS, json=run.body, headers=headers), HISTORY)
    deny(c.post(RUNS, json={"message": run.body["message"]}, headers=headers), BOUND)
    sid = run.resources[1].split("/")[1]
    deny(c.post(RUNS, json={"message": "再查询一次", "sessionId": sid}), HISTORY)
    deny(c.post(run.path + "/cancel"), HISTORY)
    deny(c.delete(BASE + "/sessions/" + sid), HISTORY)
    run.verify(c)


def drain(f, admitted, stale):
    who = f.b.who
    key = "inflight"
    body = {"message": f"给视频1001生成{f.days[0]}的观众反馈报告"}
    with staged(f.svc) as (wait, release):
        with gateway(f) as c:
            snap = submit(c, key, body)
            rid = snap["runId"]
            wait(rid)
        pin = manage(f.config, who, "freeze")
        assert pin["writer"] == "python" and pin["epoch"] == 2
        active = sum(row[4] == "WAITING_OPERATION" for row in ledger(f, "python", f.b))
        assert active == 1 and delivery(f, rid)
        refuse(f.config, who, manifest(pin, who, admitted, active=active, verified=True))
        with gateway(f) as c:
            deny(c.post(RUNS, json=body, headers={"Idempotency-Key": "frozen"}), FROZEN)
            deny(c.get(RUNS + "/" + rid + "/events"), FROZEN)
            admitted[0].verify(c)
            start = time.monotonic()
            release()
            while live_row(f, rid)["snapshot"]["status"] != "SUCCEEDED":
                if time.monotonic() - start > 20:
                    raise RuntimeError("Drain did not finish")
                time.sleep(0.05)
            elapsed = round((time.monotonic() - start) * 1000, 3)
            assert not delivery(f, rid)
            deny(c.post(RUNS, json=body, headers={"Idempotency-Key": key}), FROZEN)
            admitted.append(finish(c, f.config, "python", key, body, snap, report=f.originals, frozen=True))
    assert f.calls["python", "feedback-snapshot"] == 2
    assert f.python_sql("SELECT COUNT(*) FROM echo_due_queue_v2 WHERE queue IN ('active','run_ready')") == "0"
    assert stale["mutations"] < pin["mutations"]
    refuse(f.config, who, stale)
    refuse(f.config, who, manifest(pin, who, admitted))
    refuse(f.config, who, {**manifest(pin, who, admitted, verified=True), "uncertain": 1})
    return dict(
        freeze_new=409,
        freeze_live_sse=409,
        frozen_terminal_read=True,
        active_at_freeze=active,
        pending_after=0,
        drain_ms=elapsed,
        active_rejected=True,
        stale_rejected=True,
        unverified_rejected=True,
        uncertain_rejected=True,
        snapshot_exports=1,
        originals=len(f.originals),
    ), promote(f, pin, admitted)


def exercise(f):
    who = f.b.who
    assert who != f.a.who
    with gateway(f) as c:
        legacy = query(f, c, "java", "legacy", 1001, race=True)
    pin = manage(f.config, who, "freeze")
    assert pin["writer"] == "java" and pin["epoch"] == 1
    cutover = promote(f, pin, [legacy])
    print("PASS old Java account drained and transferred", flush=True)
    with gateway(f) as c:
        blocked(legacy, c)
        with httpx.Client(base_url=c.base_url, headers=f.users.other, trust_env=False, timeout=40) as a:
            # Deliberate key collision across owners. Each has exactly one owner-local writer.
            with ThreadPoolExecutor(max_workers=2) as pool:
                on_java = pool.submit(query, f, a, "java", "same", 2001)
                py = query(f, c, "python", "same", 1001, race=True)
                kept = on_java.result()
            checked(c.get(kept.path), 404)
            checked(a.get(py.path), 404)
            checked(a.get(legacy.path), 404)
            conflict = c.post(RUNS, json={"message": "不同的请求"}, headers={"Idempotency-Key": "same"})
            deny(conflict, "IDEMPOTENCY_CONFLICT")
            sid = py.resources[1].split("/")[1]
            second = query(f, c, "python", "follow", 1001, 1, session=sid)
            assert second.resources[1] == py.resources[1] and second.path != py.path
            msgs = BASE + "/" + py.resources[1] + "/messages"
            assert second.history[msgs][:2] == py.history[msgs]
            py.history[msgs] = second.history[msgs]
        resumed, auth = renew(f, c)
    print("PASS two simultaneous writers on disjoint accounts, SSE reconnect and renewal", flush=True)
    admitted = [py, second, resumed]
    a_pin = manage(f.config, f.a.who, "show")
    assert a_pin["epoch"] == 1 and a_pin["writer"] == "java" and not a_pin.get("pending")
    stale = manifest(manage(f.config, who, "show"), who, admitted, verified=True)
    draining, rollback = drain(f, admitted, stale)
    print("PASS blocked blind rollback and drained the original run before transfer", flush=True)
    with gateway(f) as c:
        for run in admitted:
            blocked(run, c)
        assert submit(c, legacy.key, legacy.body)["runId"] == legacy.resources[0].split("/")[1]
        legacy.verify(c)
        returned = query(f, c, "java", "returned", 1002)
    final = manage(f.config, who, "show")
    assert (
        final["epoch"] == 3 and final["writer"] == "java" and not final["frozen"] and not final.get("pending")
    )
    by_owner = dict(
        a_java=audit(ledger(f, "java", f.a), [kept]),
        b_java=audit(ledger(f, "java", f.b), [legacy, returned]),
        a_python=audit(ledger(f, "python", f.a), []),
        b_python=audit(ledger(f, "python", f.b), admitted),
    )
    assert f.java_sql("SELECT COUNT(*) FROM agent_run") == "3"
    assert f.python_sql("SELECT COUNT(*) FROM echo_runs_v2") == "4"
    # Count each terminal run once, even when the same key was submitted repeatedly.
    scripted = int(f.java_sql("SELECT SUM(preparation_calls+model_calls) FROM agent_run"))
    assert scripted == sum(run.history[run.path]["totalModelCalls"] for run in (kept, legacy, returned))
    assert (
        f.python_sql("SELECT SUM(CAST(body->>'$.snapshot.totalModelCalls' AS UNSIGNED)) FROM echo_runs_v2")
        == "0"
    )
    assert f.calls["java", "metrics"] == 3 and f.calls["python", "metrics"] == 2
    assert (
        not f.calls["publish"] and not f.calls["unexpected"] and f.calls["python", "feedback-snapshot"] == 2
    )
    return dict(
        cutover=cutover,
        during=dict(
            a="java",
            b="python",
            a_epoch=1,
            b_epoch=2,
            colliding_key_owner_scoped=True,
            concurrent_same_key_runs=1,
            idempotency_conflict=409,
            same_session_turns=2,
            foreign_account_status=404,
            opposite_service_status=404,
            old_java_readable=True,
            legacy_key=409,
            legacy_mutations=409,
        ),
        renewal=auth,
        drain=draining,
        rollback=rollback,
        after=dict(
            a="java",
            b="java",
            b_epoch=3,
            old_python_readable=len(admitted),
            previous_writer_key=409,
            previous_writer_mutations=409,
            original_java_key_replayed=True,
            new_java_run=True,
            pending=0,
        ),
        sql=by_owner,
        accounting=dict(
            java_scripted_calls=scripted,
            python_calls=0,
            repeated_charges=0,
            unique_receipts_match_sql=True,
            external_calls=0,
        ),
        bridge=dict(
            java_metric_calls=f.calls["java", "metrics"],
            python_metric_calls=f.calls["python", "metrics"],
            snapshots=f.calls["python", "feedback-snapshot"],
            publications=f.calls["publish"],
            unexpected=0,
            metric_values_match_sql=True,
            report_originals_match_sql=True,
        ),
        environment=dict(
            site="Spring MVC",
            sessions="Redis",
            redis=f.redis,
            mysql=f.mysql,
            java_profiles=["demo", "business", "persistent"],
            python="normalized-mysql",
            router="uvicorn-sqlite",
            synthetic_accounts=2,
            external_models=False,
            allow_publish=False,
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("jdk-home", "mysql-home", "redis-server", "jar", "output"):
        parser.add_argument("--" + option, type=lambda x: Path(x).resolve(), required=True)
    parser.add_argument("--classpath-file", type=Path)
    args = parser.parse_args()
    if not __debug__ or args.output.exists() or not args.jar.is_file():
        parser.error("Requires Python assertions, a built local Java Agent JAR and a new output path")
    with fixture(args) as f:
        report = exercise(f)
    report["environment"]["jar_sha256"] = hashlib.sha256(args.jar.read_bytes()).hexdigest()
    report["cleanup"] = dict(
        services_stopped=True, temporary_data_removed=True, website_sessions_after_logout=0
    )
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
        out.write("\n")
    print("PASS independent SQL reconciliation, read-only history and fixture cleanup")


if __name__ == "__main__":
    main()
