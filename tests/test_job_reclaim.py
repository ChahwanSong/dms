"""끝난 잡의 남은 객체를 컨트롤러가 다시 지운다(2026-12-25, job_reclaim).

잡을 끝내며 하는 회수(api.cancel.sweep_after_cancel, stepper._finalize·_fail_closed·_fail_submit)는 한 번뿐이라, 그때 삭제나 라벨 조회가 실패하면
이벤트만 남고 rm·sync 가 취소·실패한 잡 밑에서 끝까지 돌았다. 여기서 고정하는 것: 이벤트·phase_refs 가 아니라 **클러스터에 지금 있는 것**을 라벨로 보고
지운다, 모름(조회 실패)을 없음으로 접지 않는다, 성공 아닌 종단 잡의 아직 돌 수 있는 객체 말고는 손대지 않는다, 안 되는 것이 되는 것을 굶기지 않는다."""
import json

import pytest

import dms.job_reclaim as jr
from dms.job_reclaim import JobReclaimer
from dms.controller import build_loops, run_all_once
from dms.db import iso_plus, utc_now_iso
from dms.domain import DataJobState, RequestState
from dms.execution import ExecStatus, StubExecutionAdapter
from dms.repositories import Repositories
from dms.stepper import JobStepper
from dms.execution_manifests import SPEC_FINGERPRINT_ANNOTATION
from test_submit_adopt import (_events, _scan_job, _Settings, _StrictK8s, _to_execution_lost, _user_cancel, _volcano)

NOW = "2026-12-25T12:00:00Z"


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class _Net:
    """reclaimer 둘(컨트롤러의 순서대로 vcjob, 점검 파드) + 함께 가는 두 시계(벽시계 now_iso, monotonic). at(초) = 그만큼 지난 때의 한 틱."""
    def __init__(self, repos, k8s, start=NOW):
        self.repos, self.k8s, self.start, self.clock = repos, k8s, start, _Clock()
        self.nets = [JobReclaimer(repos, _volcano(repos, k8s), kind, monotonic=self.clock) for kind in ("vcjob", "pod")]

    def at(self, seconds):
        self.clock.t = max(self.clock.t, 1000.0 + seconds)
        return sum(net.run_once(now_iso=iso_plus(self.start, seconds)) for net in self.nets)


def _job(repos, db, *, state=DataJobState.CANCELLED, at=NOW, op="rm"):
    rid = repos.requests.create(operation=op, requester_id="alice", actor="alice", resource_key="k",
                                payload={"storage": "s", "target": "a"}, priority="mid")
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    jid = repos.data_jobs.create_job(rid, repos.data_jobs.create_plan(rid, actor="planner"), operation=op, priority="mid",
                                     storage_name="s", target="a", options={}, tool="drm", worker_pool={}, precondition={},
                                     actor="planner")
    db.execute("UPDATE data_jobs SET state = :s, updated_at = :t WHERE job_id = :j", {"s": state.value, "t": at, "j": jid})
    return rid, jid


def _obj(k8s, jid, *, kind="Job", phase="Running", name=None, step="execution"):
    name = name or (f"dms-rm-{step}-{jid[:12]}" if kind == "Job" else f"dms-preflight-{jid[:12]}")
    k8s.objs[(kind, name)] = {
        "metadata": {"labels": {"dms.io/job-id": jid, "dms.io/phase": step if kind == "Job" else "preflight"}},
        "status": {"state": {"phase": phase}} if kind == "Job" else {"phase": phase}}
    return name


class _ApiError(Exception):
    """kubernetes ApiException 의 모양: 까닭은 본문의 message 에 있고, 글은 헤더로 시작한다."""
    def __init__(self, status, reason, message):
        self.status, self.reason, self.body = status, reason, json.dumps({"kind": "Status", "message": message})

    def __str__(self):
        return f"({self.status})\nReason: {self.reason}\nHTTP response headers: {'x' * 400}\nHTTP response body: {self.body}"


DENIED = _ApiError(403, "Forbidden", 'admission webhook "guard" denied the request')


def _deny(k8s, names, exc=DENIED, hang=None):
    """이 이름들의 삭제만 실패하게 한다. 돌려준 집합에서 빼면 다시 된다. hang = 실패하기까지 시계를 미는 함수. 시도는 k8s.tried 에."""
    denied, real, k8s.tried = set(names), k8s.delete, []

    def delete(kind, name, namespace):
        k8s.tried.append(name)
        if name in denied:
            if hang is not None:
                hang()
            raise exc
        return real(kind, name, namespace)
    k8s.delete = delete
    return denied


def test_a_cancel_whose_delete_failed_is_finished_by_the_controller(db, monkeypatch):
    """BACKLOG 의 재현 그대로: 취소와 겹쳐 제출된 실행 vcjob(ref 없음)의 삭제가 그때 실패했다. 실제 stepper·실제 취소 순서로 만든다."""
    repos = Repositories(db)
    rid, jid = _scan_job(repos)
    k8s = _StrictK8s()
    vcjob = _to_execution_lost(repos, k8s, monkeypatch, rid, jid)
    denied = _deny(k8s, [vcjob])
    assert _user_cancel(repos, _volcano(repos, k8s), jid) == "Cancelled"
    assert ("Job", vcjob) in k8s.objs                                     # 예전엔 여기서 끝이었다 -- 끝까지 돈다
    net = _Net(repos, k8s, start=repos.data_jobs.get_job(jid)["updated_at"])
    k8s.lists.clear()
    assert net.at(5) == 0 and k8s.lists == []                             # 유예 -- 취소 라우트가 아직 지우는 중일 수 있다
    assert net.at(31) == 0 and ("Job", vcjob) in k8s.objs                 # 아직 안 지워진다 -- 포기하지 않는다
    # 취소 라우트가 방금 남긴 같은 종류의 이벤트에는 까닭이 없다 -- 그것이 이쪽의 까닭을 쿨다운으로 가리지 않는다.
    assert [(e["component"], "webhook" in e["message"]) for e in _events(repos, rid, "terminate_failed")] == [("api", False), ("job-reclaim", True)]
    denied.clear()
    assert net.at(62) == 1 and ("Job", vcjob) not in k8s.objs
    [ev] = _events(repos, rid, "job_reclaimed")
    assert ev["severity"] == "warning" and ev["payload"] == {"job_id": jid, "state": "Cancelled", "reclaimed": [f"vcjob/{vcjob}"]}
    # 지운 뒤 한 번 확인하고, 늦게 나타나는 것을 마지막으로 한 번 더 본 다음에는 묻지 않는다.
    k8s.lists.clear()
    for t in range(93, 3600, 30):
        assert net.at(t) == 0
    assert sorted(kind for kind, _ in k8s.lists) == ["Job", "Job", "Pod"]   # 확인 + 마지막, 파드는 남은 것이 없었으니 마지막만
    assert jid not in JobStepper(repos, _volcano(repos, k8s), settings=_Settings()).run_once()


def test_an_object_left_by_a_crash_is_found_without_any_event_or_ref(db):
    # 컨트롤러가 create 와 ref 기록 사이에서 죽었다 -- 이벤트도 ref 도 없다. 근거는 라벨뿐이다.
    repos, k8s = Repositories(db), _StrictK8s()
    rid, jid = _job(repos, db)
    vcjob, pod = _obj(k8s, jid, phase="Pending"), _obj(k8s, jid, kind="Pod")
    assert repos.data_jobs.get_job(jid)["phase_refs"] is None or not repos.data_jobs.get_job(jid)["phase_refs"]
    assert _Net(repos, k8s).at(40) == 2
    assert k8s.deleted == [("Job", vcjob), ("Pod", pod)] and k8s.objs == {}
    assert [(e["component"], e["severity"]) for e in _events(repos, rid, "job_reclaimed")] == [("job-reclaim", "warning"), ("job-reclaim-pods", "info")]


ENDED = {DataJobState.CANCELLED, DataJobState.FAILED, DataJobState.REJECTED, DataJobState.TIMED_OUT, DataJobState.PREVIEW_EXPIRED}


@pytest.mark.parametrize("state", list(DataJobState))
def test_every_end_but_success_is_swept_and_nothing_else(db, state):
    repos, k8s = Repositories(db), _StrictK8s()
    rid, jid = _job(repos, db, state=state)
    vcjob = _obj(k8s, jid)
    assert _Net(repos, k8s).at(3600) == (1 if state in ENDED else 0)
    if state not in ENDED:
        assert k8s.lists == [] and k8s.deleted == []
        return
    [ev] = _events(repos, rid, "job_reclaimed")
    assert k8s.deleted == [("Job", vcjob)] and ev["payload"]["state"] == state.value and f"({state.value})" in ev["message"]


def test_a_failed_job_whose_cleanup_failed_is_finished_by_the_controller(db, monkeypatch):
    """BACKLOG 의 재현: 실행 제출이 실패로 끝나며(지문이 다른 옛 객체) 하던 삭제가 실패했다 -- 화면은 「실패」인데 vcjob 이 돈다."""
    repos = Repositories(db)
    rid, jid = _scan_job(repos)
    k8s = _StrictK8s()
    vcjob = _to_execution_lost(repos, k8s, monkeypatch, rid, jid)
    k8s.objs[("Job", vcjob)]["metadata"]["annotations"][SPEC_FINGERPRINT_ANNOTATION] = "v1:old"
    denied = _deny(k8s, [vcjob])
    assert JobStepper(repos, _volcano(repos, k8s), settings=_Settings()).run_once()[jid] == "Failed"
    assert ("Job", vcjob) in k8s.objs
    net = _Net(repos, k8s, start=repos.data_jobs.get_job(jid)["updated_at"])
    assert net.at(31) == 0
    [ev] = _events(repos, rid, "terminate_failed")
    assert ev["component"] == "job-reclaim" and "webhook" in ev["message"] and f"Failed job {jid}" in ev["message"]
    denied.clear()
    assert net.at(62) == 1 and ("Job", vcjob) not in k8s.objs


@pytest.mark.parametrize("sibling", ["Running", "Pending", "Succeeded"])
def test_the_other_half_of_a_failed_nsync_check_is_not_an_anomaly(db, sibling):
    """nsync 점검 파드 둘 중 한쪽이 실패하면 잡은 그때 끝난다 -- 다른 쪽은 정상적으로도 돌거나 배치를 기다린다(배치 전이면 시한도 없다)."""
    repos, k8s = Repositories(db), _StrictK8s()
    rid, jid = _job(repos, db, state=DataJobState.REJECTED, op="sync")
    dead, other = _obj(k8s, jid, kind="Pod", phase="Failed", name="src"), _obj(k8s, jid, kind="Pod", phase=sibling, name="dst")
    _Net(repos, k8s).at(40)
    assert ("Pod", dead) in k8s.objs                                      # 실패한 쪽의 로그는 남는다
    assert k8s.deleted == ([] if sibling == "Succeeded" else [("Pod", other)])
    assert [e["severity"] for e in _events(repos, rid, "job_reclaimed")] == ([] if sibling == "Succeeded" else ["info"])


def test_poll_and_the_sweep_agree_on_which_vcjobs_have_ended(db):
    """stepper 가 끝났다고 읽는 상태와 그물이 끝났다고 보는 상태가 갈리면, 멀쩡히 도는 vcjob 의 잡이 끝나고 그물이 그것을 지운다. 상태 목록은 Volcano
    CRD(batch/v1alpha1 JobPhase)의 것이고 None 은 Volcano 가 아직 쓰지 않은 것이다."""
    repos, k8s = Repositories(db), _StrictK8s()
    _, jid = _job(repos, db)
    a = _volcano(repos, k8s)
    ended = set()
    for phase in ("Pending", "Aborting", "Aborted", "Running", "Restarting", "Completing", "Completed", "Terminating", "Terminated", "Failed", None):
        name = _obj(k8s, jid, phase=phase)
        done = a.poll(f"vcjob/{name}") in (ExecStatus.SUCCEEDED, ExecStatus.FAILED, ExecStatus.TIMED_OUT)
        assert done == (a.live_refs([jid], "vcjob") == {}), phase
        ended |= {phase} if done else set()
    assert ended == {"Completed", "Failed", "Terminated", "Aborted"}


def test_objects_of_unknown_jobs_and_of_other_jobs_are_left_alone(db):
    """DB 에 없는 잡의 객체를 고아로 단정하지 않는다(복원된 DB 면 도는 잡 전부가 그렇다). 이름 앞 12자가 같은 다른 잡도."""
    repos, k8s = Repositories(db), _StrictK8s()
    _, jid = _job(repos, db)
    mine = _obj(k8s, jid)
    twin = jid[:12] + "f" * 20
    kept = {("Job", _obj(k8s, twin, name="twin")), ("Pod", _obj(k8s, "0" * 32, kind="Pod", name="unknown"))}
    assert _Net(repos, k8s).at(40) == 1
    assert k8s.deleted == [("Job", mine)] and set(k8s.objs) == kept


def test_finished_objects_stay_for_pod_gc_and_raise_no_event(db):
    # 취소가 닿기 전에 단계를 마친 자식(stepper._stop_for_batch)의 끝난 파드는 로그의 유일한 사본이다 -- pod-gc 의 24시간 창 그대로.
    repos, k8s = Repositories(db), _StrictK8s()
    rid, jid = _job(repos, db)
    _obj(k8s, jid, phase="Completed", step="preview"), _obj(k8s, jid, kind="Pod", phase="Succeeded")
    deleting = _obj(k8s, jid, name="going")
    k8s.objs[("Job", deleting)]["metadata"]["deletionTimestamp"] = NOW      # 이미 지워지는 중
    net = _Net(repos, k8s)
    assert net.at(40) == 0 == net.at(1000)
    assert k8s.deleted == [] and len(k8s.objs) == 3 and db.query("SELECT * FROM events") == [] and len(k8s.lists) == 4


def test_a_failed_lookup_is_unknown_not_clean_and_backs_off(db, caplog):
    repos, k8s = Repositories(db), _StrictK8s()
    _, jid = _job(repos, db)
    _obj(k8s, jid)
    real, asked = k8s.list_vcjob_briefs, []

    class _Exhausted(Exception):                       # urllib3 MaxRetryError 의 모양: 앞은 셀렉터가 든 긴 URL, 까닭은 .reason 에
        reason = TimeoutError("Read timed out. (read timeout=10)")

    def broken(ns, sel):
        asked.append(sel)
        raise _Exhausted(f"Max retries exceeded with url: /apis?labelSelector={sel}{'x' * 900}")
    k8s.list_vcjob_briefs = broken
    net, ticks = _Net(repos, k8s), list(range(40, 3640, 30))
    for t in ticks:
        assert net.at(t) == 0
    # 조회가 막힌 동안 매 틱 묻지 않는다: 호출 하나가 수십 초를 쥐면 단일 스레드의 stepper 가 굶는다. 그래도 포기하지 않는다.
    assert 5 <= len(asked) <= 12
    evs = [e for e in db.query("SELECT * FROM events") if e["event_type"] == "job_reclaim_blocked"]
    assert len(evs) == len(asked) and all(e["request_id"] is None for e in evs)
    assert "Read timed out" in evs[0]["message"] and jid not in evs[0]["message"]
    assert "Read timed out" in caplog.text                                # 요청에 안 묶인 이벤트라 포탈에 안 보인다 -- 로그로도 남긴다
    for t in range(3640, 86400, 30):                                      # 긴 장애 -- 쉼에 상한이 있어야 회복 뒤 곧 돌아온다
        net.at(t)
    k8s.list_vcjob_briefs = real
    assert sum(net.at(t) for t in range(86400, 86400 + jr.RETRY_MAX_SECONDS + 60, 30)) == 1 and k8s.objs == {}
    _obj(k8s, _job(repos, db, at=iso_plus(NOW, 90000))[1])                # 회복했으면 다음 실패는 다시 30초부터
    k8s.list_vcjob_briefs = broken
    assert net.at(90040) == 0
    k8s.list_vcjob_briefs = real
    assert net.at(90071) == 1 and k8s.objs == {}


def test_one_refused_delete_does_not_hold_the_others(db):
    repos, k8s = Repositories(db), _StrictK8s()
    rid, stuck = _job(repos, db)
    other_rid, other = _job(repos, db)
    vcjob, pod = _obj(k8s, stuck), _obj(k8s, stuck, kind="Pod")
    _obj(k8s, other)
    _deny(k8s, [vcjob])
    net = _Net(repos, k8s)
    assert net.at(40) == 2                                                # 실패한 vcjob 은 세지 않는다
    assert [e["payload"]["reclaimed"] for e in _events(repos, rid, "job_reclaimed")] == [[f"pod/{pod}"]]
    assert set(k8s.objs) == {("Job", vcjob)} and ("Pod", pod) in k8s.deleted
    [ev] = _events(repos, rid, "terminate_failed")
    assert ev["severity"] == "error" and ev["payload"] == {"job_id": stuck, "state": "Cancelled"}
    assert 'webhook "guard" denied' in ev["message"] and "until 2027-01-01T12:00:00Z" in ev["message"]
    assert _events(repos, other_rid, "terminate_failed") == []


def test_a_job_that_can_never_be_deleted_is_retried_ever_less_often_but_never_dropped(db):
    repos, k8s = Repositories(db), _StrictK8s()
    rid, jid = _job(repos, db)
    _deny(k8s, [_obj(k8s, jid)])
    net = _Net(repos, k8s)
    for t in range(40, 7240, 30):
        net.at(t)
    assert 12 <= len(k8s.tried) <= 20
    before = len(k8s.tried)
    for t in range(7240, 8000, 30):
        net.at(t)
    assert len(k8s.tried) > before


def test_failure_events_are_rare_and_a_success_is_always_recorded(db, monkeypatch):
    """계속 실패하는 잡이 요청의 다른 이벤트를 밀어내지 않고, 쿨다운이 「지웠다」를 삼켜 마지막 이벤트가 「아직 남아 있다」로 끝나지 않는다."""
    repos, k8s = Repositories(db), _StrictK8s()
    rid, jid = _job(repos, db)
    vcjob = _obj(k8s, jid)
    pod = _obj(k8s, jid, kind="Pod")
    denied, net = _deny(k8s, [vcjob]), _Net(repos, k8s)
    real = repos.observability.record_event

    def stamped(**kw):                                                    # 이벤트의 시각도 가짜 시계로
        real(**kw)
        db.execute("UPDATE events SET at = :t WHERE at > :now", {"t": now[0], "now": iso_plus(NOW, 86400 * 30)})
    now = [NOW]
    monkeypatch.setattr("dms.repositories.observability.utc_now_iso", lambda: iso_plus(NOW, 86400 * 60))
    monkeypatch.setattr(repos.observability, "record_event", stamped)
    for t in range(40, 24 * 3600, 30):
        now[0] = iso_plus(NOW, t)
        net.at(t)
    assert len(_events(repos, rid, "terminate_failed")) == 24 * 3600 // jr.FAILURE_EVENT_SECONDS
    denied.clear()
    for t in range(24 * 3600, 25 * 3600, 30):
        now[0] = iso_plus(NOW, t)
        net.at(t)
    assert k8s.objs == {}
    assert [e["payload"]["reclaimed"] for e in _events(repos, rid, "job_reclaimed")] == [[f"pod/{pod}"], [f"vcjob/{vcjob}"]]


@pytest.mark.parametrize("hang", [0, 40])
def test_one_object_that_never_goes_away_does_not_hold_the_others(db, hang):
    """2026-12-25 검토 재현: 삭제가 늘 500 이거나(뒤가 죽은 webhook) 시한을 넘기는 파드 하나. 예전 초안은 그 잡이 매번 맨 앞에서 실패하고 그물
    전체가 같이 쉬어, 다른 잡의 rm 이 며칠이고 남았다."""
    repos, k8s = Repositories(db), _StrictK8s()
    _, stuck = _job(repos, db)                                            # 가장 최근이라 맨 먼저 본다
    other = _obj(k8s, _job(repos, db, at=iso_plus(NOW, -600))[1])
    pod, net = _obj(k8s, stuck, kind="Pod"), _Net(repos, k8s)

    def slow():
        net.clock.t += hang
    _deny(k8s, [pod], exc=_ApiError(500, "Internal Server Error", "failed calling webhook"), hang=slow)
    for t in range(40, 1300, 30):
        net.at(t)
    assert ("Job", other) not in k8s.objs and ("Pod", pod) in k8s.objs
    _, late = _job(repos, db, at=iso_plus(NOW, 3000))                     # 계속 안 되는 동안 새로 취소된 잡도 곧 처리된다
    vcjob = _obj(k8s, late)
    for t in range(3040, 3700, 30):
        net.at(t)
    assert ("Job", vcjob) not in k8s.objs and ("Pod", pod) in k8s.objs


def test_stuck_jobs_do_not_starve_the_rest(db, monkeypatch):
    monkeypatch.setattr(jr, "LIMIT", 3)
    repos, k8s = Repositories(db), _StrictK8s()
    stuck = [_job(repos, db)[1] for _ in range(4)]                        # 묶음보다 많다
    _deny(k8s, [_obj(k8s, j) for j in stuck])
    fine = [_job(repos, db, at=iso_plus(NOW, -600 - i))[1] for i in range(5)]
    for j in fine:
        _obj(k8s, j)
    net = _Net(repos, k8s)
    for t in range(40, 700, 30):
        net.at(t)
    assert {n for _, n in k8s.objs} == {f"dms-rm-execution-{j[:12]}" for j in stuck}


def test_new_cancels_go_before_the_backlog_a_restart_leaves(db, monkeypatch):
    # 재시작하면 창 안의 취소를 모두 다시 본다(기억은 메모리에 있다) -- 방금 취소한 rm 이 그 뒤에 줄 서지 않는다.
    monkeypatch.setattr(jr, "LIMIT", 2)
    repos, k8s = Repositories(db), _StrictK8s()
    for i in range(6):
        _job(repos, db, at=iso_plus(NOW, -86400 - i))
    _, fresh = _job(repos, db)
    _obj(k8s, fresh)
    net = _Net(repos, k8s)
    assert net.at(40) == 1 and k8s.objs == {}
    for t in range(70, 310, 30):
        net.at(t)
    asked = [set(sel.split("(")[1].split(")")[0].split(",")) for kind, sel in k8s.lists if kind == "Job"]
    assert max(map(len, asked)) == 2 and len(set.union(*asked)) == 7       # 셀렉터가 길어지지 않고, 그래도 모두 본다


def test_the_backlog_a_restart_leaves_does_not_delay_a_refused_delete(db, monkeypatch):
    # 2026-12-25 설계 검토 재현: 릴리스 뒤에는 7일 치 실패 잡이 모두 「안 본 잡」이다 -- 첫 삭제를 한 번 거절당한 rm 이 그 뒤에 줄 서면 수천 건에
    # 17분, 5만 건에 83분이었다.
    monkeypatch.setattr(jr, "LIMIT", 4)
    repos, k8s = Repositories(db), _StrictK8s()
    for i in range(60):
        _job(repos, db, at=iso_plus(NOW, -86400 - i), state=DataJobState.FAILED)
    vcjob = _obj(k8s, _job(repos, db)[1])
    denied = _deny(k8s, [vcjob])
    net = _Net(repos, k8s)
    assert net.at(40) == 0 and k8s.tried == [vcjob]
    denied.clear()
    assert net.at(71) == 1 and k8s.objs == {}
    asked = [sel.split("(")[1].split(")")[0].split(",") for kind, sel in k8s.lists if kind == "Job"]
    assert [len(a) for a in asked] == [4, 4]                              # 자리를 남겨도 조회는 LIMIT 를 넘지 않고, 빈자리도 없다


def test_refused_deletes_fill_the_lookup_when_nothing_else_is_due(db, monkeypatch):
    monkeypatch.setattr(jr, "LIMIT", 4)
    repos, k8s = Repositories(db), _StrictK8s()
    denied = _deny(k8s, [_obj(k8s, _job(repos, db)[1]) for _ in range(4)])
    net = _Net(repos, k8s)
    assert net.at(40) == 0
    denied.clear()
    assert net.at(71) == 4 and k8s.objs == {}


@pytest.mark.parametrize("refused_before", [False, True])
def test_check_pods_that_are_slow_to_delete_do_not_hold_a_running_rm(db, monkeypatch, refused_before):
    """2026-12-25 검토 재현 셋: nsync 점검이 계속 실패하는 사이트에서 나머지 점검 파드의 삭제가 멈추면(10초), 그것들이 시간 예산을 다 쓰거나(더
    최근의 것부터 본다) 조회 자리를 다 차지해(수가 LIMIT 를 넘으면) 그 뒤에 취소된 rm 이 몇 시간씩 지워지지 않았다."""
    monkeypatch.setattr(jr, "LIMIT", 4)
    repos, k8s = Repositories(db), _StrictK8s()
    net = _Net(repos, k8s)

    def slow():
        net.clock.t += 10
    denied, vcjob, gone = _deny(k8s, [], hang=slow), None, None
    for t in range(0, 4200, 30):
        if t % 60 == 0:
            denied.add(_obj(k8s, _job(repos, db, at=iso_plus(NOW, t), state=DataJobState.REJECTED, op="sync")[1], kind="Pod",
                            phase="Pending", name=f"check-{t}"))
        if t == 3600:
            vcjob = _obj(k8s, _job(repos, db, at=iso_plus(NOW, t))[1])
            denied |= {vcjob} if refused_before else set()
        net.at(t)
        if vcjob in k8s.tried:
            denied.discard(vcjob)
        if gone is None and ("Job", vcjob) in k8s.deleted:
            gone = t
    assert gone is not None and gone - 3600 <= (180 if refused_before else 60)
    assert len({name for name in k8s.tried if name.startswith("check-")}) > jr.LIMIT


@pytest.mark.parametrize("hang,stuck,kind", [(40, 2, "Job"), (10, 12, "Job"), (40, 2, "Pod")])
def test_objects_that_hang_do_not_hold_a_check_pod_forever(db, hang, stuck, kind):
    # 2026-12-25 재검토 재현: 한 줄로 세우고 vcjob 을 앞에 두면, 답 없는 vcjob 둘이 번갈아 예산을 다 써 점검 파드는 7일 내내 손도 못 댔다.
    repos, k8s = Repositories(db), _StrictK8s()
    net = _Net(repos, k8s)

    def slow():
        net.clock.t += hang
    names = [_obj(k8s, _job(repos, db)[1], kind=kind) for _ in range(stuck)]
    _deny(k8s, names, hang=slow)
    for t in range(40, 1500, 30):                                         # 모두 한 번씩은 실패했다
        net.at(t)
    assert set(k8s.tried) == set(names) or stuck > 2
    pod = _obj(k8s, _job(repos, db, at=iso_plus(NOW, net.clock.t - 1100), state=DataJobState.REJECTED, op="sync")[1], kind="Pod", phase="Pending")
    while ("Pod", pod) not in k8s.deleted and net.clock.t < 1000 + 3 * 3600:
        net.at(net.clock.t - 1000 + 30)
    assert ("Pod", pod) in k8s.deleted and len(set(k8s.tried)) == stuck + 1


def test_unseen_jobs_go_before_final_looks_and_a_delete_is_confirmed_first(db, monkeypatch):
    repos, k8s = Repositories(db), _StrictK8s()
    first = _job(repos, db, at=iso_plus(NOW, -60))[1]
    net = _Net(repos, k8s)
    _obj(k8s, first)
    assert net.at(40) == 1
    monkeypatch.setattr(jr, "LIMIT", 1)
    for i in range(5):
        _job(repos, db, at=iso_plus(NOW, 5 + i))                          # 더 최근의 취소가 줄을 섰다
    k8s.lists.clear()
    net.at(71)
    assert first in k8s.lists[0][1]                                       # 지운 것이 정말 사라졌는지부터
    monkeypatch.setattr(jr, "LIMIT", 10)
    net.at(120)                                                           # 여섯 모두 봤다 -- 15분 뒤 마지막 확인을 기다린다
    monkeypatch.setattr(jr, "LIMIT", 2)
    _obj(k8s, _job(repos, db, at=iso_plus(NOW, -86400))[1])               # 아직 안 본, 더 오래된 취소
    assert net.at(1200) == 1 and k8s.objs == {}


def test_more_failing_jobs_than_one_lookup_holds_do_not_shut_out_the_rest(db, monkeypatch):
    # 2026-12-25 재검토 재현: 실패한 잡을 조회 묶음(LIMIT)에 먼저 담으면, 그 수가 묶음보다 많을 때 새로 취소된 rm 은 조회조차 되지 않는다.
    monkeypatch.setattr(jr, "LIMIT", 3)
    repos, k8s = Repositories(db), _StrictK8s()
    net = _Net(repos, k8s)

    def slow():
        net.clock.t += 6                                                  # 예산을 넘긴다 -- 틱마다 하나씩만 시도된다
    stuck = [_obj(k8s, _job(repos, db)[1]) for _ in range(40)]
    _deny(k8s, stuck, hang=slow)
    for t in range(40, 7200, 30):
        net.at(t)
    assert set(k8s.tried) == set(stuck)
    assert max(len(sel.split("(")[1].split(")")[0].split(",")) for _, sel in k8s.lists) == 3
    vcjob = _obj(k8s, _job(repos, db, at=iso_plus(NOW, 7200))[1])
    for t in range(7240, 7500, 30):
        net.at(t)
    assert ("Job", vcjob) in k8s.deleted


def test_a_submission_that_lands_after_the_check_is_still_caught(db):
    """확인한 뒤에 늦게 들어온 제출. (가) ref 를 남기면 updated_at 이 바뀌어 다시 본다. (나) 아무것도 남기지 못했으면 마지막 확인이 본다."""
    repos, k8s = Repositories(db), _StrictK8s()
    _, a = _job(repos, db)
    _, b = _job(repos, db)
    net = _Net(repos, k8s)
    assert net.at(40) == 0
    _obj(k8s, b)                                                          # (나) 컨트롤러가 기록 전에 죽었다
    assert net.at(70) == 0 and net.at(1000) == 1 and k8s.objs == {}
    assert net.at(1040) == 0
    vcjob = _obj(k8s, a)
    repos.data_jobs.record_phase_ref(a, "execution", f"vcjob/{vcjob}", expect_absent=True)
    db.execute("UPDATE data_jobs SET updated_at = :t WHERE job_id = :j", {"t": iso_plus(NOW, 5000), "j": a})      # 기록이 찍는 시각
    assert net.at(5010) == 0                                              # 새 유예
    assert net.at(5040) == 1 and k8s.objs == {}


def test_a_ref_recorded_during_the_lookup_reopens_the_job(db):
    repos, k8s = Repositories(db), _StrictK8s()
    _, jid = _job(repos, db)
    net, real = _Net(repos, k8s), k8s.list_vcjob_briefs

    def racing(ns, sel):                                                  # 조회가 「없음」으로 답하는 사이 다른 컨트롤러가 제출했다
        found = real(ns, sel)
        if ("Job", "late") not in k8s.objs:
            _obj(k8s, jid, name="late")
            db.execute("UPDATE data_jobs SET updated_at = :t WHERE job_id = :j", {"t": iso_plus(NOW, 2000), "j": jid})
        return found
    k8s.list_vcjob_briefs = racing
    assert net.at(2000) == 0
    k8s.list_vcjob_briefs = real
    assert net.at(2040) == 1 and k8s.objs == {}


def test_the_time_budget_is_checked_before_each_job(db):
    repos, k8s = Repositories(db), _StrictK8s()
    for _ in range(5):
        _obj(k8s, _job(repos, db)[1])
    net, real = _Net(repos, k8s), k8s.delete

    def slow(kind, name, ns):
        net.clock.t += jr.BUDGET_SECONDS * 0.6
        return real(kind, name, ns)
    k8s.delete = slow
    assert net.at(40) == 2 and len(k8s.objs) == 3                         # 손대지 못한 잡은 본 것으로 치지 않는다
    assert net.at(80) == 2 and net.at(120) == 1 and k8s.objs == {}


def test_a_slow_lookup_leaves_time_to_delete(db):
    # 예산은 조회 뒤부터 센다 -- 조회만으로 예산이 끝나면 남은 rm 을 매번 보고도 영영 못 지운다.
    repos, k8s = Repositories(db), _StrictK8s()
    _obj(k8s, _job(repos, db)[1])
    net, real = _Net(repos, k8s), k8s.list_vcjob_briefs

    def slow(ns, sel):
        net.clock.t += jr.BUDGET_SECONDS * 3
        return real(ns, sel)
    k8s.list_vcjob_briefs = slow
    assert net.at(40) == 1 and k8s.objs == {}


def test_a_hanging_object_does_not_hide_the_other_objects_of_its_job(db):
    # 재시도가 늘 같은 순서면 앞 객체가 매번 시간을 다 써 뒤 객체는 창이 끝날 때까지 한 번도 시도되지 않는다(2026-12-25 재검토 재현).
    repos, k8s = Repositories(db), _StrictK8s()
    _, jid = _job(repos, db)
    vcjob, behind, net = _obj(k8s, jid), _obj(k8s, jid, name="zz-execution"), _Net(repos, k8s)

    def slow():
        net.clock.t += 40
    _deny(k8s, [vcjob], exc=TimeoutError("timed out"), hang=slow)
    for t in range(40, 86400, 30):
        net.at(t)
    assert set(k8s.objs) == {("Job", vcjob)} and ("Job", behind) in k8s.deleted


def test_an_object_that_went_away_by_itself_is_noted_once(db):
    # 삭제의 답만 못 받았거나 사람이 지웠다 -- 요청의 마지막 이벤트가 「아직 남아 있다」로 끝나지 않는다.
    repos, k8s = Repositories(db), _StrictK8s()
    rid, jid = _job(repos, db)
    vcjob, net = _obj(k8s, jid), _Net(repos, k8s)
    _deny(k8s, [vcjob], exc=TimeoutError("timed out"))
    net.at(40)
    del k8s.objs[("Job", vcjob)]
    for t in range(70, 2000, 30):
        net.at(t)
    [ev] = _events(repos, rid, "job_reclaimed")
    assert ev["severity"] == "info" and ev["payload"] == {"job_id": jid, "state": "Cancelled", "reclaimed": []}


@pytest.mark.parametrize("what", ["lookup", "delete"])
def test_the_share_of_time_it_holds_the_controller_stays_small(db, what):
    repos, k8s = Repositories(db), _StrictK8s()
    net, held, last = _Net(repos, k8s), 0, 7200
    names = [_obj(k8s, _job(repos, db)[1], kind=kind) for kind in ("Job", "Pod") for _ in range(40)]

    def slow(seconds):
        net.clock.t += seconds
    if what == "delete":
        _deny(k8s, names, hang=lambda: slow(4.9))                         # 하나는 예산 안, 둘이면 넘는다
    else:
        def flaky(real, n):                                               # 하나 걸러 한 번 멈춘다 -- 백오프가 매번 초기화된다
            def call(*a, **kw):
                n[0] += 1
                if n[0] % 2:
                    slow(40)
                    raise TimeoutError("timed out")
                return real(*a, **kw)
            return call
        k8s.list_vcjob_briefs, k8s.list_pod_briefs = flaky(k8s.list_vcjob_briefs, [0]), flaky(k8s.list_pod_briefs, [0])
        for i in range(200):
            _obj(k8s, _job(repos, db, at=iso_plus(NOW, i * 30))[1])
    t = 40
    while net.clock.t < 1000 + last:
        before = net.clock.t = max(net.clock.t, 1000.0 + t)
        net.at(t)
        held += net.clock.t - before
        t = net.clock.t - 1000 + 30
    assert 0.1 < held / last < 0.3                                        # 두 루프를 합쳐서


def test_an_apiserver_that_stops_answering_does_not_take_the_controller(db):
    # 답하지 않는 삭제는 하나가 약 40초다 -- 나머지 잡을 같은 틱에 이어서 시도하지 않고, 쥔 시간보다 훨씬 오래 쉰다(단일 스레드의 stepper).
    repos, k8s = Repositories(db), _StrictK8s()
    names = [_obj(k8s, _job(repos, db)[1]) for _ in range(4)]
    net = _Net(repos, k8s)

    def slow():
        net.clock.t += 40
    twins = [f"{n}-2" for n in names]                                     # 잡마다 객체 둘 -- 한 잡 안에서도 이어서 매달리지 않는다
    for n, twin in zip(names, twins):
        k8s.objs[("Job", twin)] = {"metadata": {"labels": {**k8s.objs[("Job", n)]["metadata"]["labels"]}}, "status": {"state": {"phase": "Running"}}}
    denied = _deny(k8s, names + twins, exc=TimeoutError("timed out"), hang=slow)
    net.at(40)
    assert len(k8s.tried) == 1
    for t in range(70, 3640, 30):
        net.at(t)
    assert len(k8s.tried) <= 10
    counts = [k8s.tried.count(n) + k8s.tried.count(twin) for n, twin in zip(names, twins)]
    assert min(counts) >= 2 and max(counts) - min(counts) <= 1            # 오래 기다린 것부터 돌아가며 -- 하나가 앞을 독차지하지 않는다
    denied.clear()
    for t in range(3640, 5000, 30):
        net.at(t)
    assert k8s.objs == {}


def test_a_clock_step_does_not_postpone_the_retry(db):
    repos, k8s = Repositories(db), _StrictK8s()
    _, jid = _job(repos, db, at=iso_plus(NOW, -7200))
    denied, net = _deny(k8s, [_obj(k8s, jid)]), _Net(repos, k8s)
    net.at(40)
    denied.clear()
    net.clock.t += 31
    assert net.nets[0].run_once(now_iso=iso_plus(NOW, -3600)) == 1        # 벽시계가 한 시간 뒤로 갔다


def test_what_it_remembers_does_not_grow_forever(db):
    repos, k8s = Repositories(db), _StrictK8s()
    jids = [_job(repos, db)[1] for _ in range(3)]
    net = _Net(repos, k8s)
    net.at(40)
    assert [set(n._looked) for n in net.nets] == [set(jids)] * 2
    db.execute("DELETE FROM data_jobs WHERE job_id = :j", {"j": jids[0]})
    net.at(70)
    assert [set(n._looked) for n in net.nets] == [set(jids[1:])] * 2
    vcjob = _obj(k8s, _job(repos, db)[1])                                 # 엿새 뒤에 처음 본 것도 지운다
    assert net.at(6 * 86400) == 1 and ("Job", vcjob) in k8s.deleted
    net.at(jr.WINDOW_SECONDS + 100)
    assert [n._looked for n in net.nets] == [{}, {}]


def test_an_adapter_without_a_cluster_asks_nothing(db, monkeypatch):
    repos = Repositories(db)
    _job(repos, db)
    assert JobReclaimer(repos, StubExecutionAdapter(), "vcjob").run_once(now_iso=iso_plus(NOW, 40)) == 0
    monkeypatch.setattr(repos.data_jobs, "ended_between", lambda *a: pytest.fail("물을 곳이 없는데 DB 를 읽었다"))
    assert JobReclaimer(repos, object(), "vcjob").run_once(now_iso=iso_plus(NOW, 40)) == 0


def test_the_controller_runs_it_with_the_execution_adapter(db, settings):
    repos, k8s = Repositories(db), _StrictK8s()
    _, jid = _job(repos, db, at=iso_plus(utc_now_iso(), -120))
    _obj(k8s, jid)
    _obj(k8s, jid, kind="Pod")
    loops = [l for l in build_loops(settings, repos, execution_adapter=_volcano(repos, k8s)) if l.name.startswith("job-reclaim")]
    assert {l.interval_seconds for l in loops} == {jr.INTERVAL_SECONDS}
    assert run_all_once(loops[:1], repos, holder="h") == {"job-reclaim": "ok"} and [kind for kind, _ in k8s.objs] == ["Pod"]
    assert run_all_once(loops[1:], repos, holder="h") == {"job-reclaim-pods": "ok"} and k8s.objs == {}
    k8s.lists.clear()
    run_all_once(loops, repos, holder="h")
    assert k8s.lists == []                                                # 틱마다 새로 만들면 기억·백오프가 사라진다


def test_live_refs_asks_once_whatever_the_number_of_jobs():
    k8s = _StrictK8s()
    a, b, c, d = (x * 32 for x in "abcd")
    live, queued = _obj(k8s, a), _obj(k8s, b, phase=None)                 # 상태가 없는 vcjob = 아직 시작 전 -- 나중에 돈다
    pod = _obj(k8s, b, kind="Pod", phase="Pending")
    for phase in ("Completed", "Failed", "Terminated", "Aborted"):
        _obj(k8s, c, phase=phase, name=f"done-{phase}")
    _obj(k8s, c, kind="Pod", phase="Failed"), _obj(k8s, d)
    going = _obj(k8s, c, kind="Pod", name="going")
    k8s.objs[("Pod", going)]["metadata"]["deletionTimestamp"] = NOW
    again = _obj(k8s, a, phase="Restarting", name="zz-restarting")
    asked, pods, vcjobs = [], k8s.list_pod_briefs, k8s.list_vcjob_briefs
    k8s.list_pod_briefs = lambda ns, sel, field_selector=None: asked.append((ns, field_selector)) or pods(ns, sel, field_selector)
    k8s.list_vcjob_briefs = lambda ns, sel: asked.append((ns, None)) or vcjobs(ns, sel)
    # vcjob 의 worker 파드(phase 라벨 없음 -- vcjob 을 지우면 함께 간다)
    k8s.objs[("Pod", "w-0")] = {"metadata": {"labels": {"dms.io/job-id": a, "dms.io/task": "worker"}}, "status": {"phase": "Running"}}
    adapter = _volcano(None, k8s)
    assert adapter.live_refs([c, b, a, a], "vcjob") == {a: [f"vcjob/{live}", f"vcjob/{again}"], b: [f"vcjob/{queued}"]}
    assert adapter.live_refs([c, b, a, a], "pod") == {b: [f"pod/{pod}"]}
    assert asked == [("dms", None), ("dms", "status.phase!=Succeeded,status.phase!=Failed")]
    want = f"dms.io/job-id in ({a},{b},{c})"
    assert k8s.lists == [("Job", want), ("Pod", f"{want},dms.io/phase")]
    k8s.lists.clear()
    # 라벨 값이 될 수 없는 id 는 셀렉터를 넓힐 뿐이다(DB 신뢰 경계) -- 그런 라벨의 객체는 있을 수 없으니 묻지 않는다.
    for kind in ("vcjob", "pod"):
        assert adapter.live_refs(["x),dms.io/phase", None, ""], kind) == {} == adapter.live_refs([], kind) and k8s.lists == []


def test_ended_between_is_newest_first_and_bounded(db):
    repos = Repositories(db)
    old, edge, new = (_job(repos, db, at=iso_plus(NOW, s))[1] for s in (-100, -50, -10))
    failed = _job(repos, db, at=iso_plus(NOW, -20), state=DataJobState.FAILED)[1]
    _job(repos, db, at=iso_plus(NOW, -20), state=DataJobState.SUCCEEDED)
    _job(repos, db, at=iso_plus(NOW, -20), state=DataJobState.EXECUTING)
    got = repos.data_jobs.ended_between(iso_plus(NOW, -100), iso_plus(NOW, -9))
    assert [(r["job_id"], r["state"]) for r in got] == [(new, "Cancelled"), (failed, "Failed"), (edge, "Cancelled"), (old, "Cancelled")]
    assert set(got[0]) == {"job_id", "request_id", "state", "updated_at", "exec_unsettled_at"}
    assert [r["job_id"] for r in repos.data_jobs.ended_between(iso_plus(NOW, -99), iso_plus(NOW, -10))] == [failed, edge]


@pytest.mark.parametrize("sent, seen_at", [(NOW, 90), (None, 960)])
def test_a_job_whose_submit_got_no_answer_is_looked_at_again_soon(db, sent, seen_at):
    # 답 없이 끊긴 create 는 회수가 「남은 것 없음」을 본 뒤에 뜰 수 있다. 겹치는 새 작업이 기다리고 있으니 15분 뒤가 아니라 30초 뒤에 다시 본다.
    repos, k8s = Repositories(db), _StrictK8s()
    _, jid = _job(repos, db)
    db.execute("UPDATE data_jobs SET exec_unsettled_at = :t WHERE job_id = :j", {"t": sent, "j": jid})
    net = _Net(repos, k8s)
    net.at(60)
    name = _obj(k8s, jid)
    for t in range(70, 1100, 10):
        net.at(t)
        if ("Job", name) not in k8s.objs:
            break
    assert t == pytest.approx(seen_at, abs=30)


def test_looking_every_30_seconds_ends_when_the_submit_can_no_longer_appear(db):
    repos, k8s = Repositories(db), _StrictK8s()
    _, jid = _job(repos, db)
    db.execute("UPDATE data_jobs SET exec_unsettled_at = :t WHERE job_id = :j", {"t": NOW, "j": jid})
    net = _Net(repos, k8s)
    for t in range(40, 900, 10):
        net.at(t)
    vcjob_looks = [sel for kind, sel in k8s.lists if kind == "Job"]
    assert 5 <= len(vcjob_looks) <= 7
