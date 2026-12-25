"""실행 관문이 「끝난 것으로 적혔지만 클러스터에 남은」 앞선 작업을 기다린다(2026-12-25, JobStepper._leftover_hold).

잡의 종단은 k8s 삭제를 기다리지 않는다 -- 삭제가 실패했거나 파드가 종료 유예·죽은 노드에 남아 있으면 옛 도구가 계속 쓴다. 그때 배치를 다시 돌리면
옛 sync 와 새 sync 가 한 목적지에 함께 썼다. 여기서 고정하는 것: 어떤 겹침이 기다릴 이유인가, 사라지면 이어지고 이벤트는 바뀔 때만 남는다, 모름은 없음이
아니다, 오래 남으면 시작하지 않고 끝낸다, 무엇이 「남은 실행」인가(어댑터)."""
import contextlib

import pytest

import dms.stepper as st
from dms.db import iso_plus, utc_now_iso
from dms.domain import DataJobState
from dms.execution import SUBMIT_SETTLE_SECONDS, ExecStatus, StubExecutionAdapter, SubmitUndecided, submit_unsettled
from dms.execution_volcano import K8sAlreadyExists, K8sTransient
from dms.repositories import Repositories
from test_stepper_overlap_hold import _events, _phases, _stepper, rm_job, scan_job, sync_job
from test_submit_adopt import _StrictK8s, _volcano


class _Cluster(StubExecutionAdapter):
    """left = 클러스터에 남아 있는 {job_id: 객체}. error 를 두면 조회가 실패한다."""
    def __init__(self):
        super().__init__()
        self.left, self.error, self.asked = {}, None, []

    def unfinished_executions(self, jobs):
        self.asked.append(dict(jobs))
        if self.error is not None:
            raise self.error
        return {j: self.left[j] for j in jobs if j in self.left}


@pytest.fixture
def repos(db):
    return Repositories(db)


@pytest.fixture
def cluster():
    return _Cluster()


def _end(repos, rid, jid, state=DataJobState.CANCELLED):
    repos.data_jobs.set_job_state(jid, state, actor="test")
    repos.requests.finalize_from_job(rid, state, actor="test")
    return rid, jid


def _delete(repos, *rids, by="request"):
    """끝난 요청의 기록을 지운다 -- 사람이 요청을(request)·배치를(batch, big batch), 스케줄 배치의 회차 정리가(round)."""
    purges, how = repos.request_purges, {"actor": "admin", "artifact_base": "/b", "quiet_seconds": 0}
    if by == "request":
        for r in rids:
            assert purges.delete_terminal(r, **how)["deleted"]
    else:
        for r in rids:
            repos.db.execute("UPDATE requests SET batch_id = 'b1' WHERE request_id = :r", {"r": r})
        if by == "batch":
            purges.delete_batch("b1", expected_request_count=len(rids), max_children=10, **how)
        elif by == "big batch":                                                     # 큰 배치는 묘비를 세우고 컨트롤러가 나눠 지운다
            purges.delete_batch_auto("b1", expected_request_count=len(rids), cap=10, sync_max=0, allow_sync=False, **how)
            purges.delete_batch_chunk("b1", artifact_base="/b", quiet_seconds=0)
        else:
            repos.db.execute("""INSERT INTO batch_schedules (schedule_id, batch_id, kind, spec, armed_by, created_by, created_at, updated_at)
                                VALUES ('s', 'b1', 'daily', '{}', 'ops', 'ops', '-', '-')""")
            purges.prune_round_children("b1", upto_order=10**9, limit=100, **how)
    assert repos.db.query("SELECT 1 FROM data_jobs WHERE request_id = :r", {"r": rids[-1]}) == []


def _marker(repos, jid):
    return repos.data_jobs.get_job(jid)["worker_pool"].get("leftover_hold")


def _mark(repos, jid, *, waited=None, seen_ago=0):
    """표식을 「waited 초를 확인했고, seen_ago 초 전에 마지막으로 봤다」로 고친다."""
    wp = repos.data_jobs.get_job(jid)["worker_pool"]
    wp["leftover_hold"].update({"seen": iso_plus(utc_now_iso(), -seen_ago), **({} if waited is None else {"waited": waited})})
    assert repos.data_jobs.set_worker_pool(jid, wp, expected_state="Executing")


# ---- 보류·해제 -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("state", [DataJobState.CANCELLED, DataJobState.FAILED, DataJobState.TIMED_OUT, DataJobState.REJECTED])
def test_rerun_waits_until_the_previous_execution_is_gone(repos, db, cluster, state):
    old_rid, old = _end(repos, *sync_job(repos, "data", "backup"), state)
    rid, jid = sync_job(repos, "data", "backup")
    db.execute("UPDATE data_jobs SET updated_at = '2000-01-01T00:00:00Z' WHERE job_id = :j", {"j": jid})
    cluster.left[old] = "파드 old-worker-0(노드 n1)"
    for _ in range(20):
        assert _stepper(repos, cluster).run_once()[jid] == "held"
    assert _phases(cluster, jid) == []
    assert repos.data_jobs.get_job(jid)["updated_at"] > "2000-01-01T00:00:00Z"      # 클레임 앞자리를 붙들지 않는다
    (hold,) = _events(repos, rid, "previous_work_hold")                             # 20틱에 한 번
    assert "지운" not in hold["message"]
    assert (hold["payload"]["previous_request_id"], hold["payload"]["previous_job_id"]) == (old_rid, old)
    assert old_rid[:8] in hold["message"] and "old-worker-0(노드 n1)" in hold["message"]
    cluster.left.clear()
    assert _stepper(repos, cluster).run_once()[jid] == "Executing"
    assert _phases(cluster, jid) == ["exec_preflight"]
    assert _marker(repos, jid) is None and len(_events(repos, rid, "previous_work_released")) == 1


def test_the_second_gate_and_scan_wait_too(repos, cluster):
    _, old_rm = _end(repos, *rm_job(repos, "a"))
    _, s_jid = sync_job(repos, "a/src", "x", refs=("exec_preflight",))              # 재점검을 지난 뒤 옛 작업이 끝난 것으로 적혔다
    _, c_jid = scan_job(repos, "a/sub")
    cluster.left[old_rm] = "vcjob old"
    out = _stepper(repos, cluster).run_once()
    assert (out[s_jid], out[c_jid]) == ("held", "held")
    assert _phases(cluster, s_jid) == _phases(cluster, c_jid) == []
    cluster.left.clear()
    _stepper(repos, cluster).run_once()
    assert _phases(cluster, s_jid) == _phases(cluster, c_jid) == ["execution"]


@pytest.mark.parametrize("old, new, waits", [
    # 두 sync 는 목적지가 겹칠 때만
    (("sync", "a", "d"), ("sync", "b", "d"), True),
    (("sync", "a", "d"), ("sync", "a", "d/sub"), True),
    (("sync", "a", "d/sub"), ("sync", "a", "d"), True),
    (("sync", "a", "d"), ("sync", "a", "d2"), False),                                # 같은 소스를 함께 읽는 것은 된다
    # 한쪽이 rm 이면 소스 쪽도 -- 남은 sync(--delete)의 소스를 지우면 목적지까지 지워진다
    (("sync", "a", "d"), ("rm", "a", None), True),
    (("rm", "a/x", None), ("sync", "a", "d"), True),
    (("rm", "a/x", None), ("rm", "a", None), True),
    (("rm", "a_x", None), ("rm", "a", None), False),
    (("rm", "a%", None), ("rm", "abc", None), False),
    (("rm", "abc/d", None), ("rm", "a%", None), False),                              # LIKE 기호가 든 이름은 글자 그대로
    (("rm", "a\\b/c", None), ("rm", "a\\b", None), True),
    (("rm", "", None), ("rm", "a", None), True),                                     # 스토리지 전체(변조 행)
    (("rm", ".", None), ("rm", "a", None), True),
    (("rm", "a", None), ("rm", "", None), True),
    (("scan", "a", None), ("rm", "a", None), True),
    (("rm", "a", None), ("scan", "a/b", None), True),
    # 읽기만 하는 것은 기다리지 않는다
    (("sync", "a", "d"), ("scan", "a", None), False),
])
@pytest.mark.parametrize("deleted", [False, True], ids=["row kept", "row deleted"])
def test_which_overlaps_wait(repos, cluster, old, new, waits, deleted):
    def make(kind, a, b):
        return sync_job(repos, a, b) if kind == "sync" else rm_job(repos, a) if kind == "rm" else scan_job(repos, a)
    old_rid, old_jid = _end(repos, *make(*old))
    if deleted:
        _delete(repos, old_rid)
    _, jid = make(*new)
    cluster.left[old_jid] = "vcjob old"
    assert (_stepper(repos, cluster).run_once()[jid] == "held") is waits


@pytest.mark.parametrize("deleted", [False, True], ids=["row kept", "row deleted"])
def test_a_succeeded_or_long_gone_job_is_not_asked_about(repos, db, cluster, deleted):
    done, _ = _end(repos, *rm_job(repos, "a"), DataJobState.SUCCEEDED)
    old, ancient = _end(repos, *rm_job(repos, "a"))
    db.execute("UPDATE data_jobs SET updated_at = :t WHERE job_id = :j", {"t": iso_plus(utc_now_iso(), -8 * 86400), "j": ancient})
    if deleted:
        _delete(repos, done, old)
    _, jid = rm_job(repos, "a")
    assert _stepper(repos, cluster).run_once()[jid] == "Executing"
    assert cluster.asked == []                                                      # 후보가 없으면 클러스터에 묻지 않는다


def test_preflight_and_preview_do_not_wait(repos, cluster):
    # 점검·미리보기는 쓰지 않는다 -- 여기서 막으면 배치 전체가 확인 단계에 못 간다.
    _, old = _end(repos, *sync_job(repos, "a", "d"))
    cluster.left[old] = "vcjob old"
    _, jid = sync_job(repos, "a", "d", state="Pending")
    for _ in range(3):
        _stepper(repos, cluster).run_once()
    assert repos.data_jobs.get_job(jid)["state"] == "ConfirmPending" and cluster.asked == []


@pytest.mark.parametrize("how", ["row deleted", "window passed"])
def test_the_awaited_job_is_watched_until_it_leaves_the_cluster(repos, db, cluster, how):
    # 기다리던 상대가 DB 후보에서 빠져도(요청 삭제, 7일 창) 「사라졌다」가 아니다.
    _, old = _end(repos, *rm_job(repos, "a"))
    rid, jid = rm_job(repos, "a")
    cluster.left[old] = "vcjob old"
    assert _stepper(repos, cluster).run_once()[jid] == "held"
    _, other = _end(repos, *rm_job(repos, "a/b"))                                   # 다른 남은 것이 있어도 기다리던 상대가 먼저다(시계를 다시 재지 않는다)
    cluster.left[other] = "vcjob other"
    _mark(repos, jid, waited=600)
    if how == "row deleted":
        db.execute("DELETE FROM data_jobs WHERE job_id = :j", {"j": old})
    else:
        db.execute("UPDATE data_jobs SET updated_at = '2000-01-01T00:00:00Z' WHERE job_id = :j", {"j": old})
    assert _stepper(repos, cluster).run_once()[jid] == "held"
    assert _events(repos, rid, "previous_work_released") == []
    assert _marker(repos, jid)["job_id"] == old and _marker(repos, jid)["waited"] >= 600
    cluster.left.clear()
    assert _stepper(repos, cluster).run_once()[jid] == "Executing"


# ---- 기록이 지워진 앞선 작업 -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("by, state", [("request", DataJobState.CANCELLED), ("request", DataJobState.REJECTED),
                                       ("batch", DataJobState.FAILED), ("round", DataJobState.TIMED_OUT)])
def test_a_job_whose_record_was_deleted_before_the_rerun_still_holds_it(repos, cluster, by, state):
    # 새 작업이 관문에 오기 전에 옛 요청을 지우면(사람의 삭제, 스케줄 배치의 회차 정리) 잡 행이 없다 -- 그래도 실행은 클러스터에 있다.
    old_rid, old = _end(repos, *sync_job(repos, "data", "backup"), state)
    _delete(repos, old_rid, by=by)
    rid, jid = sync_job(repos, "data", "backup")
    cluster.left[old] = "파드 old-worker-0(노드 n1)"
    for _ in range(3):
        assert _stepper(repos, cluster).run_once()[jid] == "held"
    assert _phases(cluster, jid) == []
    (hold,) = _events(repos, rid, "previous_work_hold")
    assert hold["payload"]["previous_job_id"] == old and f"지운 요청 {old_rid[:8]}" in hold["message"]     # 찾아도 없는 요청이라고 알린다
    cluster.left.clear()
    assert _stepper(repos, cluster).run_once()[jid] == "Executing"


@pytest.mark.parametrize("by", ["batch", "big batch"])
def test_every_child_of_a_deleted_batch_holds(repos, cluster, by):
    old = [_end(repos, *rm_job(repos, p)) for p in ("a", "b", "c")]
    _delete(repos, *(rid for rid, _ in old), by=by)
    new = [rm_job(repos, p)[1] for p in ("a", "b", "c")]
    cluster.left = {j: "vcjob old" for _, j in old}
    out = _stepper(repos, cluster).run_once()
    assert [out[j] for j in new] == ["held"] * 3
    assert all(r["next_attempt_at"] < "2" for r in repos.request_purges.in_stage("k8s"))      # 셋 다 줄의 앞으로


def test_finishing_one_deletion_keeps_the_others(repos, cluster):
    (r1, j1), (r2, j2) = (_end(repos, *rm_job(repos, p)) for p in ("a", "b"))
    _delete(repos, r1, r2)
    assert repos.request_purges.finish(r1, [j1])
    _, jid = rm_job(repos, "b")
    cluster.left[j2] = "vcjob old"
    assert _stepper(repos, cluster).run_once()[jid] == "held"


def test_a_job_restored_from_a_dump_can_be_deleted_again(repos, db):
    rid, jid = _end(repos, *rm_job(repos, "a"))
    saved = {t: db.query(f"SELECT * FROM {t} WHERE request_id = :r", {"r": rid}) for t in ("requests", "data_jobs")}
    _delete(repos, rid)
    for table, (row,) in saved.items():
        db.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join(':' + c for c in row)})", row)
    _delete(repos, rid)
    assert [r["job_id"] for r in db.query("SELECT job_id FROM purged_jobs")] == [jid]


def test_migrate_sweeps_only_the_rows_an_old_controller_left_behind(repos, db):
    from dms.migrations import migrate
    (gone, _), (kept, kept_jid) = (_end(repos, *rm_job(repos, p)) for p in ("a", "b"))
    _delete(repos, gone, kept)
    db.execute("DELETE FROM request_purges WHERE request_id = :r", {"r": gone})     # d75 이하의 finish 는 purged_jobs 를 모른다
    migrate(db)
    assert [r["job_id"] for r in db.query("SELECT job_id FROM purged_jobs")] == [kept_jid]


def test_a_deleted_job_is_forgotten_once_its_cleanup_saw_the_cluster_empty(repos, db, cluster):
    old_rid, old = _end(repos, *rm_job(repos, "a"))
    _delete(repos, old_rid)
    purges = repos.request_purges
    purges.advance(old_rid, "files")                                                # k8s 단계를 떠난다 = 객체 0 을 확인했다
    _, jid = rm_job(repos, "a")
    assert _stepper(repos, cluster).run_once()[jid] == "Executing" and cluster.asked == []
    purges.advance(old_rid, "k8s")                                                  # 결과 폴더가 다시 생겨 처음부터(artifact_reappeared) -- 다시 본다
    _, again = rm_job(repos, "a/b")
    cluster.left[old] = "vcjob old"
    repos.data_jobs.set_job_state(jid, DataJobState.SUCCEEDED, actor="test")
    assert _stepper(repos, cluster).run_once()[again] == "held"
    assert purges.finish(old_rid, [old])
    assert db.query("SELECT * FROM purged_jobs") == []


def test_waiting_for_a_deleted_job_moves_its_cleanup_to_the_front(repos, cluster):
    # 정리는 한 틱에 20건이다. 큰 배치를 지운 뒤면 이 작업의 차례가 몇 시간 뒤라, 아무도 지우지 않은 채 30분 시한에 닿는다.
    rids = [_end(repos, *rm_job(repos, f"x{i}"))[0] for i in range(5)]
    old_rid, old = _end(repos, *rm_job(repos, "a"))
    _delete(repos, *rids, old_rid)
    purges, now = repos.request_purges, utc_now_iso()
    later = iso_plus(now, 60)
    purges.fail(old_rid, reason_code="purge_k8s_failed", interval=15)               # 한 번 실패한 정리는 때가 되어도 줄의 맨 뒤다
    _, jid = rm_job(repos, "a")
    cluster.left[old] = "vcjob old"
    _stepper(repos, cluster).run_once()
    assert purges.due(later, limit=6)[-1]["request_id"] == old_rid                  # 재시도 간격은 지킨다(아직 때가 아니다)
    repos.db.execute("UPDATE request_purges SET next_attempt_at = :t, requested_at = CASE WHEN request_id = :r THEN :late ELSE requested_at END",
                     {"t": now, "r": old_rid, "late": iso_plus(now, 1)})
    assert purges.due(later, limit=6)[-1]["request_id"] == old_rid                  # 옮기지 않으면 맨 뒤다
    _stepper(repos, cluster).run_once()
    (first,) = purges.due(later, limit=1)
    assert (first["request_id"], first["attempts"], first["last_error"]) == (old_rid, 1, "purge_k8s_failed")


def test_cleanups_moved_to_the_front_still_take_turns(repos):
    # 모두 같은 시각으로 옮기면 방금 다녀간 행이 늘 맨 앞이라, 죽은 노드의 파드 수십 건이 지울 수 있는 행을 시한까지 막는다.
    rids = [_end(repos, *rm_job(repos, f"x{i}"))[0] for i in range(3)]
    _delete(repos, *rids)
    purges, now, seen = repos.request_purges, utc_now_iso(), []
    for _ in range(3):
        for rid in rids:
            purges.expedite(rid, now=now)
        (row,) = purges.due(now, limit=1)
        seen.append(row["request_id"])
        purges.defer(row["request_id"], seconds=15, now=now)
        now = iso_plus(now, 15)
    assert sorted(seen) == sorted(rids)


# ---- 모름·시한 -----------------------------------------------------------------------------------------------------

class _Denied(Exception):
    """kubernetes ApiException 의 모양: 글은 응답 헤더로 시작하고 까닭은 본문에 있다."""
    status, reason, body = 403, "Forbidden", '{"message": "pods is forbidden: cannot list resource pods"}'

    def __str__(self):
        return "(403)\nReason: Forbidden\nHTTP response headers: " + "x" * 600


def test_unknown_waits_and_asks_once_a_tick(repos, db, cluster):
    for path in ("a", "b", "c"):
        _end(repos, *rm_job(repos, path))
    jobs = [rm_job(repos, path) for path in ("a", "b", "c")]
    db.execute("UPDATE data_jobs SET updated_at = '2000-01-01T00:00:00Z' WHERE state = 'Executing'")
    cluster.error = _Denied()
    for _ in range(3):
        assert set(_stepper(repos, cluster).run_once().values()) == {"held"}
    assert len(cluster.asked) == 3 and not cluster.submitted_specs()                # 한 틱에 한 번만 두드린다
    for rid, jid in jobs:
        (event,) = _events(repos, rid, "previous_work_unknown")
        assert "cannot list resource pods" in event["message"] and _marker(repos, jid) is None
        assert repos.data_jobs.get_job(jid)["updated_at"] > "2000-01-01T00:00:00Z"
    cluster.error = None
    assert set(_stepper(repos, cluster).run_once().values()) == {"Executing"}


@pytest.mark.parametrize("outage", ["lookup fails", "controller down"])
def test_an_outage_does_not_run_out_the_clock(repos, cluster, outage):
    # 아무도 지우지 못한 시간이다 -- 벽시계로 재면 복구한 첫 틱에, job_reclaim 이 지우기도 전에 끝내 버린다.
    _, old = _end(repos, *rm_job(repos, "a"))
    _, jid = rm_job(repos, "a")
    cluster.left[old] = "vcjob old"
    _stepper(repos, cluster).run_once()
    _mark(repos, jid, waited=60, seen_ago=2 * st.LEFTOVER_HOLD_SECONDS)
    if outage == "lookup fails":
        cluster.error = RuntimeError("down")
        assert _stepper(repos, cluster).run_once()[jid] == "held"
        assert _marker(repos, jid)["waited"] == 60
        cluster.error = None
    assert _stepper(repos, cluster).run_once()[jid] == "held"
    assert _marker(repos, jid)["waited"] <= 60 + st.LEFTOVER_GAP_SECONDS
    cluster.left.clear()
    assert _stepper(repos, cluster).run_once()[jid] == "Executing"


def test_only_confirmed_time_counts_and_it_adds_up(repos, cluster):
    # 가끔 조회가 실패해도 시계가 처음으로 돌아가지 않는다 -- 돌아가면 죽은 노드 앞에서 끝없이 기다린다.
    _, old = _end(repos, *rm_job(repos, "a"))
    _, jid = rm_job(repos, "a")
    cluster.left[old] = "vcjob old"
    _stepper(repos, cluster).run_once()
    for i in range(6):
        _mark(repos, jid, seen_ago=100)
        cluster.error = RuntimeError("blip") if i % 3 == 2 else None
        assert _stepper(repos, cluster).run_once()[jid] == "held"
    assert 400 <= _marker(repos, jid)["waited"] <= 410


def test_one_lookup_serves_every_job_of_the_tick(repos, cluster):
    # 잡마다 따로 물으면 느린 클러스터에서 한 틱이 리스를 넘기고, 시간으로 끊으면 포화 틱에서 뒤의 잡이 한 번도 묻지 못한 채 굶었다.
    old, new = {}, {}
    for i in range(10):
        old[i] = _end(repos, *rm_job(repos, f"d{i}"))[1]
        new[i] = rm_job(repos, f"d{i}")[1]
    cluster.left = {old[i]: "vcjob old" for i in range(6)}
    out = _stepper(repos, cluster).run_once()
    assert len(cluster.asked) == 1 and set(cluster.asked[0]) == set(old.values())
    assert out == {new[i]: "held" if i < 6 else "Executing" for i in range(10)}
    # 기다리는 동안은 그 상대만 묻는다(후보가 수천인 상위 폴더 rm 이 매 틱 전부를 묻지 않게). 모두 한꺼번에 사라진 틱도 두 번이면 된다.
    more = {_end(repos, *rm_job(repos, f"d{i}/x"))[1] for i in range(3)}
    cluster.asked = []
    _stepper(repos, cluster).run_once()
    assert len(cluster.asked) == 1 and not more & set(cluster.asked[0])
    cluster.left, cluster.asked = {}, []
    out = _stepper(repos, cluster).run_once()
    assert {out[new[i]] for i in range(6)} == {"Executing"}
    assert [set(a) for a in cluster.asked] == [{old[i] for i in range(6)}, more]


@pytest.mark.parametrize("cancelled", ["after the claim", "while it submits"])
def test_a_job_cancelled_in_the_middle_of_the_tick(repos, db, cluster, monkeypatch, cancelled):
    # 집힌 뒤 취소된 rm 은 실행을 내지 않는다. 내는 도중에 취소됐으면 같은 틱의 뒤 잡이 그것을 본다 -- 아니면 스캔이 지워지는 트리를 읽는다.
    rid, rm = rm_job(repos, "a", refs=("exec_preflight",))
    _, scan = scan_job(repos, "a/sub")
    db.execute("UPDATE data_jobs SET updated_at = '2000-01-01T00:00:00Z' WHERE job_id = :j", {"j": rm})
    claim, submit = repos.data_jobs.claim_steppable, cluster.submit

    def claim_then_cancel(**kw):
        rows = claim(**kw)
        if cancelled == "after the claim":
            _end(repos, rid, rm)
        return rows

    def submit_and_stay(spec):
        if spec.job_id == rm:
            cluster.left[rm] = "vcjob rm"
            _end(repos, rid, rm)
        return submit(spec)
    monkeypatch.setattr(repos.data_jobs, "claim_steppable", claim_then_cancel)
    monkeypatch.setattr(cluster, "submit", submit_and_stay)
    out = _stepper(repos, cluster).run_once()
    if cancelled == "after the claim":
        assert (out[rm], _phases(cluster, rm)) == ("Cancelled", [])
    else:
        assert _phases(cluster, rm) == ["execution"]
        assert out[scan] == "held" and _phases(cluster, scan) == []


@pytest.mark.parametrize("column, value", [("worker_pool", "[]"), ("phase_refs", "3")])
def test_a_broken_row_does_not_stop_the_shared_lookup_of_the_others(repos, db, cluster, column, value):
    _end(repos, *rm_job(repos, "a"))
    _, jid = rm_job(repos, "a")
    _, broken = rm_job(repos, "b")
    db.execute(f"UPDATE data_jobs SET {column} = :v WHERE job_id = :j", {"v": value, "j": broken})
    assert _stepper(repos, cluster).run_once()[jid] == "Executing"


def test_a_job_that_ends_after_the_shared_lookup_is_asked_about(repos, db, cluster):
    _end(repos, *rm_job(repos, "a"))
    _, first = rm_job(repos, "a")
    _, second = rm_job(repos, "b")
    db.execute("UPDATE data_jobs SET updated_at = '2000-01-01T00:00:00Z' WHERE job_id = :j", {"j": first})
    real = cluster.unfinished_executions

    def ends_meanwhile(asked):
        out = real(asked)
        if not cluster.left:                                                        # 첫 잡의 조회 직후 둘째 잡의 상대가 막 취소됐다
            cluster.left[_end(repos, *rm_job(repos, "b/x"))[1]] = "vcjob late"
        return out
    cluster.unfinished_executions = ends_meanwhile
    out = _stepper(repos, cluster).run_once()
    assert (out[first], out[second]) == ("Executing", "held") and _marker(repos, second)["job_id"] in cluster.left


@pytest.mark.parametrize("deleted", [False, True], ids=["row kept", "row deleted"])
def test_a_leftover_that_never_goes_away_ends_the_new_job_without_starting_it(repos, cluster, deleted):
    old_rid, old = _end(repos, *rm_job(repos, "a"))
    if deleted:
        _delete(repos, old_rid)
        repos.request_purges.defer(old_rid, seconds=60, reason_code="purge_waiting_pods")
    rid, jid = rm_job(repos, "a")
    cluster.left[old] = "파드 old-worker-0(노드 n1)"
    _stepper(repos, cluster).run_once()
    _mark(repos, jid, waited=st.LEFTOVER_HOLD_SECONDS - 60, seen_ago=30)
    assert _stepper(repos, cluster).run_once()[jid] == "held"
    _mark(repos, jid, waited=st.LEFTOVER_HOLD_SECONDS - 60, seen_ago=60)
    assert _stepper(repos, cluster).run_once()[jid] == "Failed"
    job = repos.data_jobs.get_job(jid)
    assert (job["state"], job["reason_code"]) == ("Failed", "previous_work_still_running")
    assert repos.requests.get(rid)["state"] == "Failed"
    assert _phases(cluster, jid) == []
    (event,) = _events(repos, rid, "previous_work_still_running")
    assert "old-worker-0(노드 n1)" in event["message"] and "꺼진 것을" in event["message"]
    # 노드 탓이라고 단정하지 않는다. 지운 요청은 그 화면이 없으니 정리 루프가 겪은 사유를 직접 싣는다
    assert ("지연 사유 purge_waiting_pods" if deleted else "terminate_failed") in event["message"]
    assert event["payload"].get("purge_error") == ("purge_waiting_pods" if deleted else None)


def test_a_new_leftover_restarts_the_clock(repos, cluster):
    _, first = _end(repos, *rm_job(repos, "a/1"))
    _, second = _end(repos, *rm_job(repos, "a/2"))
    rid, jid = rm_job(repos, "a")
    cluster.left.update({first: "vcjob 1", second: "vcjob 2"})
    _stepper(repos, cluster).run_once()
    awaited = _marker(repos, jid)["job_id"]
    _mark(repos, jid, waited=st.LEFTOVER_HOLD_SECONDS - 1, seen_ago=60)
    del cluster.left[awaited]
    assert _stepper(repos, cluster).run_once()[jid] == "held"
    assert _marker(repos, jid)["job_id"] == ({first, second} - {awaited}).pop() and _marker(repos, jid)["waited"] == 0
    assert len(_events(repos, rid, "previous_work_hold")) == 2 and _events(repos, rid, "previous_work_released") == []


@pytest.mark.parametrize("left", [False, True])
def test_a_tampered_marker_is_ignored(repos, cluster, left):
    _, jid = rm_job(repos, "a")
    _, old = _end(repos, *rm_job(repos, "a/b"))
    if left:
        cluster.left[old] = "vcjob old"
    wp = repos.data_jobs.get_job(jid)["worker_pool"]
    good = {"request_id": "r", "job_id": old, "operation": "rm", "seen": utc_now_iso(), "waited": 0}
    for bad in ("x", {}, [], {**good, "job_id": 3}, {**good, "seen": "어제"}, {**good, "seen": None}, {**good, "waited": "9"},
                {**good, "waited": True}):
        repos.data_jobs.set_worker_pool(jid, {**wp, "leftover_hold": bad}, expected_state="Executing")
        assert st.JobStepper._leftover_hold(_stepper(repos, cluster), repos.data_jobs.get_job(jid), "exec_preflight") == ("held" if left else None)
        assert not left or (_marker(repos, jid)["job_id"], _marker(repos, jid)["waited"]) == (old, 0)


# ---- 무엇이 남은 실행인가(어댑터) --------------------------------------------------------------------------------------

JOB = "0123456789abcdef0123456789abcdef"


def _put(k8s, kind, name, *, phase, job=None, deleting=False, step="execution"):
    labels = {"volcano.sh/job-name": job} if kind == "Pod" else {"dms.io/job-id": JOB, "dms.io/phase": step}
    k8s.objs[(kind, name)] = {
        "metadata": {"labels": labels, **({"deletionTimestamp": "2026-12-25T00:00:00Z"} if deleting else {})},
        "status": {"phase": phase} if kind == "Pod" else {"state": {"phase": phase}} if phase else {}}


@pytest.fixture(params=[1, 40, 320], ids=["by name", "by label", "by list"])
def ask(request, repos):
    k8s = _StrictK8s()
    jobs = {JOB: "sync", **{f"{i:012x}{'0' * 20}": "rm" for i in range(1, request.param)}}
    return k8s, lambda: _volcano(repos, k8s).unfinished_executions(jobs)


VCJOB = f"dms-sync-execution-{JOB[:12]}"


@pytest.mark.parametrize("phase, deleting, left", [
    ("Running", False, True), ("Pending", False, True), ("Terminating", False, True), (None, False, True),
    ("Failed", False, False), ("Completed", False, False), ("Aborted", False, False), ("Terminated", False, False),
    ("Running", True, False),                      # 삭제 중인 vcjob 은 파드를 더 만들지 않는다 -- 남은 것은 파드로 센다
])
def test_vcjob_alone(ask, phase, deleting, left):
    k8s, run = ask
    _put(k8s, "Job", VCJOB, phase=phase, deleting=deleting)
    assert run() == ({JOB: f"vcjob {VCJOB}"} if left else {})


def test_pods_of_the_execution_count_even_when_the_vcjob_is_gone_or_finished(ask):
    k8s, run = ask
    _put(k8s, "Job", VCJOB, phase="Aborted")
    _put(k8s, "Pod", f"{VCJOB}-launcher-0", job=VCJOB, phase="Failed")
    assert run() == {}
    _put(k8s, "Pod", f"{VCJOB}-worker-0", job=VCJOB, phase="Running", deleting=True)
    assert run() == {JOB: f"파드 {VCJOB}-worker-0"}
    del k8s.objs[("Job", VCJOB)]
    assert run() == {JOB: f"파드 {VCJOB}-worker-0"}


def test_checks_and_previews_are_not_executions(ask):
    k8s, run = ask
    preview = f"dms-sync-preview-{JOB[:12]}"
    _put(k8s, "Job", preview, phase="Running", step="preview")
    _put(k8s, "Pod", f"{preview}-worker-0", job=preview, phase="Running")
    assert run() == {}


def test_vcjobs_are_read_before_pods(ask):
    # 거꾸로면 그 사이에 파드를 띄우고 지워진 vcjob 을 「없음」으로 읽는다.
    k8s, run = ask
    _put(k8s, "Job", VCJOB, phase="Running")
    real = k8s.list_pod_briefs

    def pods(*args, **kwargs):
        k8s.objs.pop(("Job", VCJOB), None)
        return real(*args, **kwargs)
    k8s.list_pod_briefs = pods
    assert run() == {JOB: f"vcjob {VCJOB}"}


def test_lookup_failure_is_raised_not_read_as_nothing(ask):
    k8s, run = ask

    def boom(*args, **kwargs):
        raise RuntimeError("down")
    k8s.list_pod_briefs = boom
    with pytest.raises(RuntimeError):
        run()


# ---- 이어 붙인 흐름: 삭제가 실패한 취소 → 재실행 → 다시 지움 → 시작 -----------------------------------------------------------

def test_rerun_after_a_failed_delete_starts_only_when_the_reclaimer_got_through(repos):
    from dms.job_reclaim import JobReclaimer
    k8s = _StrictK8s()
    _, old = _end(repos, *sync_job(repos, "data", "backup"))
    name = f"dms-sync-execution-{old[:12]}"
    k8s.objs[("Job", name)] = {"metadata": {"labels": {"dms.io/job-id": old, "dms.io/phase": "execution"}},
                               "status": {"state": {"phase": "Running"}}}
    _, jid = sync_job(repos, "data", "backup")
    k8s.fail_delete = RuntimeError("denied")
    later = iso_plus(utc_now_iso(), 60)

    def tick():
        JobReclaimer(repos, _volcano(repos, k8s), "vcjob").run_once(now_iso=later)
        return _stepper(repos, _volcano(repos, k8s)).run_once()[jid]
    assert (tick(), tick(), k8s.created) == ("held", "held", [])
    k8s.fail_delete = None
    assert tick() == "Executing"
    assert ("Job", name) not in k8s.objs and [n for n in k8s.created if jid[:12] in n]


def test_rerun_after_the_old_record_was_deleted_starts_only_when_the_cleanup_got_through(repos, settings):
    # 지운 작업은 job_reclaim 이 보지 않는다(잡 행이 없다) -- 요청 삭제의 정리 루프가 지운다.
    from dms.purge_runner import PurgeRunner
    from dms.request_purger import RequestPurger
    k8s = _StrictK8s()
    old_rid, old = _end(repos, *sync_job(repos, "data", "backup"))
    name = f"dms-sync-execution-{old[:12]}"
    k8s.objs[("Job", name)] = {"metadata": {"labels": {"dms.io/job-id": old, "dms.io/phase": "execution"}},
                               "status": {"state": {"phase": "Running"}}}
    _delete(repos, old_rid)
    _, jid = sync_job(repos, "data", "backup")
    k8s.fail_delete = RuntimeError("denied")
    clock = {"now": utc_now_iso()}

    def tick():
        clock["now"] = iso_plus(clock["now"], 1000)                                 # 실패 뒤의 재시도 간격(최대 900초)을 지난다
        RequestPurger(repos, PurgeRunner(k8s, namespace="dms", job_image="reg/job:1"), settings=settings, clock=lambda: clock["now"]).run_once()
        return _stepper(repos, _volcano(repos, k8s)).run_once()[jid]
    assert (tick(), tick(), k8s.created) == ("held", "held", [])
    k8s.fail_delete = None
    assert tick() == "Executing"
    assert ("Job", name) not in k8s.objs and [n for n in k8s.created if jid[:12] in n]


# ---- 답 없이 끊긴 create: 잡이 끝난 뒤에 뜰 수 있다 ------------------------------------------------------------------------

class _Late(_StrictK8s):
    """hang 이면 vcjob 의 create 가 답 없이 끊긴다. 그 요청은 apiserver 안에 남아 있다가 arrive() 할 때 반영된다."""
    def __init__(self, error=K8sTransient("read timed out")):
        super().__init__()
        self.hang, self.error, self.in_flight = True, error, []

    def create(self, manifest):
        if self.hang and manifest["kind"] == "Job":
            self.in_flight.append(manifest)
            raise self.error
        super().create(manifest)

    def arrive(self):
        self._store(self.in_flight[-1])
        return ("Job", self.in_flight[-1]["metadata"]["name"])

    def read_pod_log(self, name, namespace):
        return "DMS_PV_OWNER 0:0"


def _tick(repos, k8s, jid):
    return _stepper(repos, _volcano(repos, k8s)).run_once().get(jid)


def _pass_the_recheck(repos, k8s, jid):
    assert _tick(repos, k8s, jid) == "Executing"
    k8s.set_status("Pod", next(n for n in k8s.created if jid[:12] in n), {"phase": "Succeeded"})


def _sent_without_an_answer(repos, k8s, make=lambda repos: sync_job(repos, "data", "backup")):
    """실행 create 가 답 없이 끊긴 채 취소된 작업."""
    rid, jid = make(repos)
    _pass_the_recheck(repos, k8s, jid)
    with pytest.raises(BaseException) if not isinstance(k8s.error, Exception) else contextlib.nullcontext():
        assert _tick(repos, k8s, jid) == "error:SubmitUndecided"
    k8s.hang = False
    return _end(repos, rid, jid)


def _mark_of(repos, jid):
    return repos.data_jobs.get_job(jid)["exec_unsettled_at"]


def _age(repos, seconds):
    """보낸 지 seconds 초가 지났다 -- 잡 행, 지운 기록, 기다리는 잡의 표식."""
    for table in ("data_jobs", "purged_jobs"):
        for r in repos.db.query(f"SELECT job_id, exec_unsettled_at AS t FROM {table} WHERE exec_unsettled_at IS NOT NULL"):
            repos.db.execute(f"UPDATE {table} SET exec_unsettled_at = :t WHERE job_id = :j", {"t": iso_plus(r["t"], -seconds), "j": r["job_id"]})
    for r in repos.db.query("SELECT job_id FROM data_jobs WHERE state = 'Executing'"):
        wp = repos.data_jobs.get_job(r["job_id"])["worker_pool"]
        if (wp.get("leftover_hold") or {}).get("exec_unsettled_at"):
            wp["leftover_hold"]["exec_unsettled_at"] = iso_plus(wp["leftover_hold"]["exec_unsettled_at"], -seconds)
            repos.data_jobs.set_worker_pool(r["job_id"], wp, expected_state="Executing")


@pytest.mark.parametrize("deleted", ["no", "before the rerun", "while the rerun waits"])
def test_a_submit_without_an_answer_holds_the_rerun_until_it_can_no_longer_appear(repos, settings, deleted):
    # 취소한 작업의 vcjob 이 지금은 없어 새 작업이 시작했는데, 그 create 가 그 뒤에 반영되면 두 sync 가 한 목적지에 함께 쓴다.
    from dms.job_reclaim import JobReclaimer
    from dms.purge_runner import PurgeRunner
    from dms.request_purger import RequestPurger
    k8s = _Late()
    old_rid, old = _sent_without_an_answer(repos, k8s)
    if deleted == "before the rerun":
        _delete(repos, old_rid)
    rid, jid = sync_job(repos, "data", "backup")
    clock = {"now": iso_plus(utc_now_iso(), 60)}

    def clean():
        clock["now"] = iso_plus(clock["now"], 20)
        RequestPurger(repos, PurgeRunner(k8s, namespace="dms", job_image="reg/job:1"), settings=settings, clock=lambda: clock["now"]).run_once()
        JobReclaimer(repos, _volcano(repos, k8s), "vcjob").run_once(now_iso=clock["now"])
    clean()
    assert _tick(repos, k8s, jid) == "held"
    if deleted == "while the rerun waits":
        _delete(repos, old_rid)
    clean()
    assert _tick(repos, k8s, jid) == "held"
    (hold,) = _events(repos, rid, "previous_work_hold")
    assert "응답 없이 끊겨" in hold["message"] and "3분 안에" in hold["message"] and hold["payload"]["object"] is None
    late = k8s.arrive()                                                             # 이제야 뜬다
    assert _tick(repos, k8s, jid) == "held"
    told = _events(repos, rid, "previous_work_hold")[-1]["message"]                 # 이제는 「남아 있다」고 알린다
    assert late[1] in told and ("지운 요청" in told) == (deleted != "no")
    clean()
    assert late not in k8s.objs                                                     # 지울 사람이 아직 보고 있다
    assert _tick(repos, k8s, jid) == "held"
    _age(repos, SUBMIT_SETTLE_SECONDS)
    assert _tick(repos, k8s, jid) == "Executing"
    assert len(_events(repos, rid, "previous_work_hold")) == 2 and len(_events(repos, rid, "previous_work_released")) == 1


def test_an_answer_from_inside_the_window_is_not_reused_after_it(repos, monkeypatch):
    # 한 틱에 집힌 잡들은 조회 하나를 나눠 쓴다. 앞 잡의 제출이 멈춘 사이 옛 실행이 뜨고 창이 지나도, 앞서 본 「없음」으로 시작하지 않는다.
    k8s, offset = _Late(), [0]
    _end(repos, *rm_job(repos, "x"))
    _sent_without_an_answer(repos, k8s)
    _, first = rm_job(repos, "x")
    _, second = sync_job(repos, "data", "backup")
    monkeypatch.setattr("dms.stepper.utc_now_iso", lambda: iso_plus(utc_now_iso(), offset[0]))
    create = k8s.create

    def slow(manifest):
        create(manifest)
        offset[0] += SUBMIT_SETTLE_SECONDS
        k8s.arrive()
    monkeypatch.setattr(k8s, "create", slow)
    out = _stepper(repos, _volcano(repos, k8s)).run_once()
    assert (out[first], out[second]) == ("Executing", "held") and offset[0] == SUBMIT_SETTLE_SECONDS


def test_a_look_that_outlasts_the_window_counts_from_its_start(repos, monkeypatch):
    k8s, offset = _Late(), [0]
    _sent_without_an_answer(repos, k8s)
    _, jid = sync_job(repos, "data", "backup")
    monkeypatch.setattr("dms.stepper.utc_now_iso", lambda: iso_plus(utc_now_iso(), offset[0]))
    briefs = k8s.list_pod_briefs

    def slow(*args, **kw):
        offset[0] += SUBMIT_SETTLE_SECONDS
        return briefs(*args, **kw)
    monkeypatch.setattr(k8s, "list_pod_briefs", slow)
    assert _tick(repos, k8s, jid) == "held" and offset[0]
    assert _tick(repos, k8s, jid) == "Executing"


def test_an_answer_another_controller_got_after_the_look_does_not_hide_its_vcjob(repos, monkeypatch):
    # 겹친 컨트롤러: 조회가 「없음」을 본 뒤 상대의 create 가 답을 받아 표시가 지워진다 -- 새 표시와 옛 조회를 섞어 읽으면 둘 다 「없다」고 한다.
    k8s = _Late()
    _end(repos, *rm_job(repos, "x"))
    _, old = _sent_without_an_answer(repos, k8s)
    _, first = rm_job(repos, "x")
    _, second = sync_job(repos, "data", "backup")
    create = k8s.create

    def meanwhile(manifest):
        create(manifest)
        k8s.arrive()
        repos.db.execute("UPDATE data_jobs SET exec_unsettled_at = NULL WHERE job_id = :j", {"j": old})
    monkeypatch.setattr(k8s, "create", meanwhile)
    out = _stepper(repos, _volcano(repos, k8s)).run_once()
    assert (out[first], out[second]) == ("Executing", "held")


def test_the_wait_is_only_for_the_unanswered_one(repos):
    # 답을 받은 제출(만들었다·이미 있다·거절)이면 취소 뒤 바로 다시 돌 수 있다.
    for i, (hang, error) in enumerate([(False, None), (True, K8sAlreadyExists("x")), (True, RuntimeError("(403) forbidden"))]):
        k8s = _Late(error)
        k8s.hang = hang
        rid, jid = rm_job(repos, f"d{i}")
        _pass_the_recheck(repos, k8s, jid)
        _tick(repos, k8s, jid)
        assert k8s.in_flight or any("execution" in n for n in k8s.created)
        assert _mark_of(repos, jid) is None, error


def test_an_answered_retry_does_not_forget_the_one_before_it(repos):
    k8s = _Late()
    _, jid = rm_job(repos, "a")
    _pass_the_recheck(repos, k8s, jid)
    _tick(repos, k8s, jid)
    _age(repos, 100)
    first = _mark_of(repos, jid)
    _tick(repos, k8s, jid)
    second = _mark_of(repos, jid)
    assert second > first                                                           # 마지막으로 보낸 때부터 잰다
    _age(repos, 100)
    k8s.hang = False
    assert _tick(repos, k8s, jid) == "Executing"                                    # 이번엔 만들었다 -- 앞의 것이 아직 떠돌 수 있다
    assert _mark_of(repos, jid) == iso_plus(second, -100)


def test_a_deleted_success_can_come_back_too(repos, settings):
    # 다시 낸 create 가 답을 받아 성공했어도, 끝난 vcjob 을 지우면 앞서 끊긴 create 가 그 이름으로 다시 뜰 수 있다. 지우지 않았으면 409 로 막힌다.
    from dms.purge_runner import PurgeRunner
    from dms.request_purger import RequestPurger
    k8s = _Late()
    old_rid, old = rm_job(repos, "a")
    _pass_the_recheck(repos, k8s, old)
    _tick(repos, k8s, old)
    k8s.hang = False
    assert _tick(repos, k8s, old) == "Executing"
    _end(repos, old_rid, old, DataJobState.SUCCEEDED)
    rid, jid = sync_job(repos, "a", "b")
    _delete(repos, old_rid)
    clock = {"now": utc_now_iso()}

    def clean():
        clock["now"] = iso_plus(clock["now"], 30)
        RequestPurger(repos, PurgeRunner(k8s, namespace="dms", job_image="reg/job:1"), settings=settings, clock=lambda: clock["now"]).run_once()
    clean()
    clean()
    assert not any("execution" in name for _, name in k8s.objs)
    late = k8s.arrive()
    assert _tick(repos, k8s, jid) == "held" and late[1] in _events(repos, rid, "previous_work_hold")[-1]["message"]
    clean()
    assert late not in k8s.objs


def test_a_controller_killed_in_the_middle_of_the_create_leaves_the_mark(repos):
    k8s = _Late(SystemExit())
    _, old = _sent_without_an_answer(repos, k8s)
    assert _mark_of(repos, old) is not None
    _, jid = sync_job(repos, "data", "backup")
    assert _tick(repos, k8s, jid) == "held"


def test_two_submits_of_one_second_do_not_clear_each_other(repos):
    jobs = repos.data_jobs
    _, jid = rm_job(repos, "a")
    lost = jobs.begin_exec_submit(jid, expected_state="Executing")
    answered = jobs.begin_exec_submit(jid, expected_state="Executing")
    jobs.settle_exec_submit(jid, answered)
    assert _mark_of(repos, jid) == lost[0]
    _, other = rm_job(repos, "b")
    answered = jobs.begin_exec_submit(other, expected_state="Executing")
    lost = jobs.begin_exec_submit(other, expected_state="Executing")
    jobs.settle_exec_submit(other, answered)
    assert _mark_of(repos, other) == lost[0]


def test_checks_and_previews_leave_no_mark(repos):
    k8s = _Late()
    _, jid = sync_job(repos, "a", "b", state="Preflight", refs=("preflight",))
    adapter = _volcano(repos, k8s)
    job = repos.data_jobs.get_job(jid)
    with pytest.raises(SubmitUndecided):
        _stepper(repos, adapter)._submit_phase(job, "preview", dryrun=True)
    assert adapter.unanswered and _mark_of(repos, jid) is None


def test_a_submit_that_sent_nothing_does_not_inherit_the_last_one(repos, monkeypatch):
    # 앞 제출의 「답 없음」이 남아 있으면, 보내지도 않은 실행 때문에 다음 작업이 3분을 기다린다.
    k8s = _Late()
    _, jid = rm_job(repos, "z")
    _pass_the_recheck(repos, k8s, jid)
    adapter = _volcano(repos, k8s)
    adapter.unanswered = True
    monkeypatch.setattr("dms.execution_volcano.build_volcano_job", lambda *a, **kw: (_ for _ in ()).throw(ValueError("bad manifest")))
    assert _stepper(repos, adapter).run_once()[jid] == "Failed"
    assert (repos.data_jobs.get_job(jid)["reason_code"], _mark_of(repos, jid)) == ("execution_submit_failed:submit_failed", None)


def test_a_job_deleted_after_the_claim_is_not_sent(repos, monkeypatch):
    k8s = _Late()
    _, jid = rm_job(repos, "z")
    _pass_the_recheck(repos, k8s, jid)
    st = _stepper(repos, _volcano(repos, k8s))
    build = st._build_spec

    def deleted_meanwhile(job, phase, **kw):
        spec = build(job, phase, **kw)
        if phase == "execution":
            repos.db.execute("DELETE FROM data_jobs WHERE job_id = :j", {"j": jid})
        return spec
    monkeypatch.setattr(st, "_build_spec", deleted_meanwhile)
    assert st.run_once()[jid] == "gone" and not k8s.in_flight


@pytest.mark.parametrize("sent, unsettled", [
    (None, False), ("2026-12-25T00:00:00Z", True), ("2026-12-24T23:57:01Z", True), ("2026-12-24T23:57:00Z", False),
    ("2026-12-25T00:00:01Z", True), ("2099-01-01T00:00:00Z", False), ("어제", False), (3, False)])
def test_submit_unsettled(sent, unsettled):
    assert submit_unsettled(sent, "2026-12-25T00:00:00Z") is unsettled


# ---- 기다린 시간: 배치 소요 시간이 작업 시간과 가른다(batch_timing 「앞선 작업 대기」) --------------------------------------------

@pytest.fixture
def clock(monkeypatch):
    now = ["2026-12-25T10:00:00Z"]
    for mod in ("dms.stepper", "dms.repositories.data_jobs"):
        monkeypatch.setattr(f"{mod}.utc_now_iso", lambda: now[0])

    def forward(seconds):
        now[0] = iso_plus(now[0], seconds)
    return forward


def _waited(repos, jid):
    job = repos.data_jobs.get_job(jid)
    return job["path_hold_at"], job["path_hold_seconds"]


def test_the_time_at_the_gate_is_kept_apart_from_the_work(repos, cluster, clock):
    live_rid, live = rm_job(repos, "data", state="Executing", refs=("exec_preflight", "execution"))
    ref = repos.data_jobs.get_job(live)["phase_refs"]["execution"]
    cluster.script(ref, [ExecStatus.RUNNING] * 10)
    _, jid = sync_job(repos, "data", "backup")
    tick = lambda: _stepper(repos, cluster).run_once()[jid]  # noqa: E731
    assert _waited(repos, jid) == (None, None)
    for _ in range(3):                                                              # 살아 있는 앞선 작업
        assert tick() == "held"
        assert _waited(repos, jid) == ("2026-12-25T10:00:00Z", None)
        clock(10)
    _end(repos, live_rid, live)
    cluster.left[live] = "파드 old"                                                 # 끝났지만 남아 있다 -- 이어서 센다
    assert tick() == "held" and _waited(repos, jid) == ("2026-12-25T10:00:00Z", None)
    clock(5)
    cluster.error = TimeoutError("read timed out")                                  # 모름도 기다림이다
    assert tick() == "held" and _waited(repos, jid) == ("2026-12-25T10:00:00Z", None)
    clock(5)
    cluster.error, cluster.left = None, {}
    assert tick() == "Executing" and _phases(cluster, jid) == ["exec_preflight"]
    assert _waited(repos, jid) == (None, 40)


def test_not_knowing_is_waiting_too(repos, cluster, clock):
    _end(repos, *rm_job(repos, "a"))
    _, jid = sync_job(repos, "a", "b")
    cluster.error = TimeoutError("read timed out")
    assert _stepper(repos, cluster).run_once()[jid] == "held"
    assert _waited(repos, jid) == ("2026-12-25T10:00:00Z", None)


def test_both_gates_add_up_and_a_job_that_never_waited_has_nothing(repos, cluster, clock):
    old_rid, old = _end(repos, *rm_job(repos, "a"))
    _, jid = sync_job(repos, "a", "b")
    _, free = sync_job(repos, "c", "d")
    cluster.left[old] = "파드 old"
    _stepper(repos, cluster).run_once()
    clock(7)
    cluster.left = {}
    _stepper(repos, cluster).run_once()                                             # 첫 관문을 지나 재점검을 냈다
    assert _waited(repos, jid) == (None, 7) and "exec_preflight" in repos.data_jobs.get_job(jid)["phase_refs"]
    cluster.left[old] = "파드 old"
    assert _stepper(repos, cluster).run_once()[jid] == "held"
    clock(5)
    cluster.left = {}
    _stepper(repos, cluster).run_once()
    assert _waited(repos, jid) == (None, 12)
    assert _phases(cluster, jid) == ["exec_preflight", "execution"]
    assert _waited(repos, free) == (None, None)


def test_a_job_that_ends_while_waiting_keeps_the_start(repos, cluster, clock):
    _, old = _end(repos, *rm_job(repos, "a"))
    rid, jid = sync_job(repos, "a", "b")
    cluster.left[old] = "파드 old"
    _stepper(repos, cluster).run_once()
    clock(30)
    _end(repos, rid, jid)
    assert _waited(repos, jid) == ("2026-12-25T10:00:00Z", None)                    # 끝난 때까지로 센다


def test_an_unreadable_start_adds_nothing_and_does_not_stop_the_job(repos, cluster, clock):
    _, jid = rm_job(repos, "a")
    repos.db.execute("UPDATE data_jobs SET path_hold_at = '어제', path_hold_seconds = 3 WHERE job_id = :j", {"j": jid})
    assert _stepper(repos, cluster).run_once()[jid] == "Executing"
    assert _waited(repos, jid) == (None, 3)
