"""실행 관문이 「끝난 것으로 적혔지만 클러스터에 남은」 앞선 작업을 기다린다(2026-12-25, JobStepper._leftover_hold).

잡의 종단은 k8s 삭제를 기다리지 않는다 -- 삭제가 실패했거나 파드가 종료 유예·죽은 노드에 남아 있으면 옛 도구가 계속 쓴다. 그때 배치를 다시 돌리면
옛 sync 와 새 sync 가 한 목적지에 함께 썼다. 여기서 고정하는 것: 어떤 겹침이 기다릴 이유인가, 사라지면 이어지고 이벤트는 바뀔 때만 남는다, 모름은 없음이
아니다, 오래 남으면 시작하지 않고 끝낸다, 무엇이 「남은 실행」인가(어댑터)."""
import pytest

import dms.stepper as st
from dms.db import iso_plus, utc_now_iso
from dms.domain import DataJobState
from dms.execution import StubExecutionAdapter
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


def test_a_job_cancelled_while_it_submits_is_seen_by_the_next_job_of_the_tick(repos, db, cluster, monkeypatch):
    # 집힌 뒤 취소된 rm 이 제 관문에서 「없음」으로 적히고 바로 실행을 냈다 -- 그 값을 다시 쓰면 뒤의 스캔이 지워지는 트리를 읽는다.
    rid, rm = rm_job(repos, "a", refs=("exec_preflight",))
    _, scan = scan_job(repos, "a/sub")
    db.execute("UPDATE data_jobs SET updated_at = '2000-01-01T00:00:00Z' WHERE job_id = :j", {"j": rm})
    claim, submit = repos.data_jobs.claim_steppable, cluster.submit

    def claim_then_cancel(**kw):
        rows = claim(**kw)
        _end(repos, rid, rm)
        return rows

    def submit_and_stay(spec):
        if spec.job_id == rm:
            cluster.left[rm] = "vcjob rm"
        return submit(spec)
    monkeypatch.setattr(repos.data_jobs, "claim_steppable", claim_then_cancel)
    monkeypatch.setattr(cluster, "submit", submit_and_stay)
    out = _stepper(repos, cluster).run_once()
    assert _phases(cluster, rm) == ["execution"] and cluster.asked[0].keys() == {rm}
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
