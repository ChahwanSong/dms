"""stepper claim 기아(선두 차단) 회귀 -- 2026-12-07 dms-ssc 운영 사고.

증상(운영): 배치 sync 자식들이 몇 시간째 Pending 이었다. 제출 자체가 없었다(vcjob·PodGroup 0, Pending 파드 0). 같은 시각
scan Running 10건이 돌고 있었다(21시간짜리). Pending 잡의 updated_at 은 생성 시각 그대로였고(stepper 가 한 번도 집지 않음),
Pending→ 전이는 0, Running→Succeeded 는 틱당 1건이었다.

뿌리: claim_steppable 은 비종단 다섯 상태를 updated_at 순 10건만 집는다. 그런데 상태가 그대로인 폴링(vcjob·파드 PENDING/
RUNNING)과 step_error 로 끝난 스텝(「다음 틱 재시도」)은 updated_at 을 쓰지 않는다. 그래서 오래 도는 잡이 10건 이상이면 그
10건이 매 틱 앞자리를 다시 차지한다 -- 뒤에 생긴(또는 막 확인된) 잡은 무기한 제출되지 않고(제출 기아), 11번째 이후 폴링 잡의
완료도 감지되지 않는다(완료 감지 지연). 같은 뿌리의 독 행 두 종류(매 틱 step_error 를 내는 행, JSON 이 깨진 행 -- 후자는 claim
자체를 예외로 죽여 stepper 전체를 멈췄다)도 여기서 재현한다. D2 보류 touch·요약 지연 touch 는 증상별 처방이라 일반 폴링은
덮지 못한다.

기대 동작(설계 -- 포화 틱 claim 순환): 집힌 행(수화 불가 행 포함)이 claim 상한(10)과 같은 틱이면 집힌 잡 전부를 **스텝 전에**
큐 뒤로 보낸다(DataJobsRepository.rotate_claimed). 그래서 steppable 잡(ConfirmPending 제외)이 N 건이면 모두 ⌈N/10⌉(+1 동률) 틱
안에 한 번 스텝된다(지연 0 이 아니라 스윕 상한). 집힌 행이 10보다 적은 틱(비포화)은 모든 행이 이미 집혔으니 아무것도 쓰지
않는다(가드). 상태·전이는 남기지 않는다(touch 와 같은 계약). 수화 불가 행은 건너뛰고 보고한다(claim_row_unreadable, 감속).

결정성: 막는 잡(폴링 RUNNING·독 행)과 대상 잡의 시각을 모두 2000년으로 심는다(직접 SQL). 수정 전에는 막는 잡에 쓰기가 없으니
대상 잡은 어떤 틱에서도 상위 10에 들지 못한다. 수정 뒤에는 포화 틱의 순환이 실시각(> 2000년)을 찍으므로 집힌 막는 잡은 심은
대상 뒤로 간다. 같은 초 안의 실시각 순서에는 기대지 않는다(시험 틱은 한 초 안에 돈다 -- 순환된 행끼리는 job_id(uuid) 동률이라
실시각에 기대면 실행마다 흔들린다; dms-k8s 이식 때 7/30 실패 실측).

ssc 하네스: 비 root·보조 gid 키 없는 신원이라 LDAP 를 부르지 않는다(test_stepper_supplementary_groups
.test_absent_key_means_no_groups_no_ldap). LDAP·2패스와 맞물린 「순환이 닿은 틱의 첫 LDAP 사용 = 계수되는 제출 시도」는 그
파일의 하네스(_H)를 재사용한다(맨 아래).
"""
import itertools
import math
import re

import pytest

from dms import stepper as stepper_mod
from dms.db import dump_json, load_json
from dms.domain import DataJobState, RequestState
from dms.execution import ExecStatus, StubExecutionAdapter
from dms.repositories import Repositories
from dms.stepper import JobStepper

from test_stepper_supplementary_groups import _H as _LdapH, _ident as _ldap_ident

# claim 상한. 설계는 이 값을 올리지 않는다(틱 시간 불변식 -- LDAP 예산 + 진행 중 한 단계 < 리스 30s; 데이터 경로 k8s 호출에
# 요청 타임아웃이 없어 노출이 상한에 선형으로 는다).
_LIMIT = 10
_keys = itertools.count()
# 이벤트 감속용 monotonic 의 시험별 기준값. 실행 순서대로 커지므로 앞 시험이 남긴 감속 표식(프로세스 메모리)이 다음 시험의 첫
# 이벤트를 삼키지 않는다(아래 autouse 픽스처와 이중 안전장치).
_mono_bases = itertools.count(1)

_IDENT = {"uid": 10001, "gid": 10000, "username": "alice", "groups": [], "privileged": False}   # 보조 gid 키 없음 = LDAP 0
_BROKEN = "{broken"


@pytest.fixture(autouse=True)
def _fresh_throttle(monkeypatch):
    # 진단 이벤트 감속 표식은 모듈 전역(프로세스 메모리 -- _summary_deferrals 선례)이다 -- 시험 사이에 새지 않게 비운다.
    # 수정 전 코드에는 이 이름이 없다 -- getattr 로 가려 그때는 아무것도 만들지 않는다(수정 전 실패가 픽스처 오류가 아니라
    # 각 시험의 단언 실패로 드러나게).
    if getattr(stepper_mod, "_throttle_marks", None) is not None:
        monkeypatch.setattr(stepper_mod, "_throttle_marks", {})


class _Settings:
    agent_report_stale_seconds = 300
    preview_ttl_seconds = 86400
    artifact_base_uri = "file:///art"
    allow_privileged_requesters = False
    privileged_requesters = frozenset()
    vcjob_ttl_seconds = 86400


class _Mono:
    def __init__(self):
        self.t = 1_000_000.0 * next(_mono_bases)

    def __call__(self):
        return self.t


class _Adapter(StubExecutionAdapter):
    """running 에 든 ref 는 늘 RUNNING(몇 시간~21시간 도는 운영 scan), 나머지는 스텁 기본(SUCCEEDED). poll 을 순서대로 남기고,
    on_poll 이 있으면 폴링마다 부른다(틱 안 시점 관찰·느린 apiserver 흉내)."""

    def __init__(self):
        super().__init__()
        self.running = set()
        self.polled = []
        self.on_poll = None

    def poll(self, ref):
        self.polled.append(ref)
        if self.on_poll is not None:
            self.on_poll(ref)
        if ref in self.running:
            return ExecStatus.RUNNING
        return super().poll(ref)


def _at(i):
    return f"2000-01-01T00:{i // 60:02d}:{i % 60:02d}Z"


class _H:
    def __init__(self, db):
        self.db = db
        self.repos = Repositories(db)
        self.adapter = _Adapter()
        self.mono = _Mono()
        for name in ("s1", "s2"):
            if self.repos.storages.get(name) is None:
                self.repos.storages.create(storage_name=name, mount_path=f"/{name}", managed_root=f"/{name}/dms",
                                           backend_type="cephfs", actor="test")

    def tick(self):
        # 컨트롤러(_stepper_step)처럼 틱마다 새 JobStepper.
        return JobStepper(self.repos, self.adapter, settings=_Settings(), monotonic=self.mono).run_once()

    def job(self, op, at):
        """planner 가 막 계획한 Pending 잡(created_at = updated_at = at)."""
        payload = ({"storage": "s1", "target": "a"} if op == "scan" else
                   {"source_storage": "s1", "source": "a", "destination_storage": "s2", "destination": "b"})
        rid = self.repos.requests.create(operation=op, requester_id="alice", actor="alice",
                                         resource_key=f"k-{next(_keys)}", payload=payload, priority="mid")
        self.repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
        self.repos.requests.set_state(rid, RequestState.RUNNING, actor="planner")
        plan_id = self.repos.data_jobs.create_plan(rid, actor="planner")
        tool = "dscan" if op == "scan" else "dsync"
        wp = {"tool": tool, "identity": dict(_IDENT), "candidates": {"primary": ["n1"]}, "process_count": 1,
              "queue": "dms-data", "priority_class": "dms-mid"}
        if op == "scan":
            jid = self.repos.data_jobs.create_job(rid, plan_id, operation="scan", priority="mid", storage_name="s1",
                                                  target="a", options={}, tool=tool, worker_pool=wp,
                                                  precondition={}, actor="planner")
        else:
            jid = self.repos.data_jobs.create_job(rid, plan_id, operation="sync", priority="mid",
                                                  source_storage="s1", source="a", destination_storage="s2",
                                                  destination="b", options={}, tool=tool, worker_pool=wp,
                                                  precondition={}, actor="planner")
        self.set_updated_at(jid, at, created=True)
        return jid

    def running(self, at, *, keep_running=True):
        """execution vcjob 을 제출해 둔 scan(Running). keep_running 이면 vcjob 이 계속 RUNNING, 아니면 이미 SUCCEEDED
        (끝났지만 stepper 가 아직 감지하지 못한 잡)."""
        jid = self.job("scan", at)
        ref = f"x-exec-{jid}"
        self.db.execute("UPDATE data_jobs SET state = 'Running', phase_refs = :p, updated_at = :a WHERE job_id = :j",
                        {"p": dump_json({"preflight": f"x-pf-{jid}", "execution": ref}), "a": at, "j": jid})
        if keep_running:
            self.adapter.running.add(ref)
        return jid, ref

    def break_row(self, jid):
        """JSON 컬럼이 깨진 행(DB 신뢰 경계 -- 변조·손상). claim 의 수화(_hydrate)가 JSONDecodeError 를 던진다."""
        self.db.execute("UPDATE data_jobs SET worker_pool = :w WHERE job_id = :j", {"w": _BROKEN, "j": jid})

    def set_updated_at(self, jid, at, *, created=False):
        cols = "created_at = :a, updated_at = :a" if created else "updated_at = :a"
        self.db.execute(f"UPDATE data_jobs SET {cols} WHERE job_id = :j", {"a": at, "j": jid})

    def state(self, jid):
        return self.repos.data_jobs.get_job(jid)["state"]

    def raw_state(self, jid):
        return self.db.query_one("SELECT state FROM data_jobs WHERE job_id = :j", {"j": jid})["state"]

    def updated_at(self, jid):
        return self.db.query_one("SELECT updated_at FROM data_jobs WHERE job_id = :j", {"j": jid})["updated_at"]

    def request_id(self, jid):
        return self.db.query_one("SELECT request_id FROM data_jobs WHERE job_id = :j", {"j": jid})["request_id"]

    def transitions(self, jid):
        return self.repos.data_jobs.job_transitions(jid)

    def events(self, event_type):
        rows = self.db.query("SELECT * FROM events WHERE event_type = :t ORDER BY id", {"t": event_type})
        for r in rows:
            r["payload"] = load_json(r["payload"])
        return rows


def _bound(n):
    """설계 상한: steppable N 건이면 ⌈N/10⌉ 틱(+1 동률 -- 대상의 마지막 쓰기와 같은 초에 일어난 순환)."""
    return math.ceil(n / _LIMIT) + 1


def _rotate_or_nothing(repos, monkeypatch, replacement):
    """rotate_claimed 를 바꿔 끼운다. 수정 전에는 메서드가 없다 -- raising=False 로 끼워 두면 수정 전 실패가 setattr 오류가
    아니라 각 시험의 단언(「순환을 시도하지 않았다」)으로 드러난다."""
    real = getattr(repos.data_jobs, "rotate_claimed", None)
    monkeypatch.setattr(repos.data_jobs, "rotate_claimed", replacement, raising=False)
    return real


# ---- (R1) 제출 기아: Running 이 claim 상한을 채워도 뒤의 Pending(scan·sync)·확인된 sync 가 제출된다 ----

@pytest.mark.parametrize("n_running", [10, 25])
def test_pending_jobs_progress_when_running_jobs_fill_the_claim_limit(db, n_running):
    h = _H(db)
    running = [h.running(_at(i))[0] for i in range(n_running)]
    pending = [h.job("scan", f"2000-01-01T01:00:{i:02d}Z") for i in range(3)]
    pending += [h.job("sync", "2000-01-01T02:00:00Z") for _ in range(3)]    # 같은 초(운영: 배치 sync 가 전부 같은 초)
    bound = _bound(n_running + len(pending))
    left_at = {}
    for t in range(1, bound + 1):
        h.tick()
        for jid in pending:
            if jid not in left_at and h.state(jid) != "Pending":
                left_at[jid] = t
    stuck = [jid for jid in pending if jid not in left_at]
    assert stuck == [], (f"{len(stuck)}/{len(pending)} Pending 잡이 {bound}틱 동안 한 번도 집히지 않았다 "
                         f"(Running {n_running}건이 claim {_LIMIT}자리를 점유 -- 제출 기아)")
    preflights = {s.job_id for s in h.adapter.submitted_specs() if s.phase == "preflight"}
    assert set(pending) <= preflights                                       # scan·sync 모두 제출이 실제로 일어났다
    for jid in pending:                                                      # 운영 관측점: Pending→* (actor=stepper)
        assert any(tr["from_state"] == "Pending" and tr["actor"] == "stepper" for tr in h.transitions(jid))
    assert {h.state(jid) for jid in running} == {"Running"}                 # 도는 잡은 그대로(순환은 상태를 안 바꾼다)


def test_confirmed_sync_execution_is_not_starved_by_running_jobs(db):
    # 굶는 것은 Pending 만이 아니다: 확인 직후 Executing(updated_at = 확인 시각)도 장기 폴링 잡 10건 뒤에 선다 -- 사람이
    # 확인한 sync 의 실행(exec_preflight 재검증 제출)이 무기한 미뤄진다. (sync/rm 의 실행 단계는 Executing 에 머문다.)
    h = _H(db)
    jid = h.job("sync", "2000-01-01T00:00:00Z")
    h.tick()                                                                 # Pending → Preflight
    h.tick()                                                                 # Preflight ok → PreviewRunning
    h.tick()                                                                 # Preview ok → ConfirmPending
    assert h.state(jid) == "ConfirmPending"
    # 확인 게이트 최소 재현(라우트 없이 Executing 직접 전이 -- test_stepper_supplementary_groups._H.to_executing 과 같다;
    # ConfirmPending 은 claim 대상이 아니라 확인 전에는 순환과 무관).
    h.repos.data_jobs.set_job_state(jid, DataJobState.EXECUTING, actor="test")
    for i in range(_LIMIT):
        h.running(_at(i))
    # 확인은 도는 잡들의 마지막 쓰기보다 뒤(운영 모양). 실시각 대신 2000년 시각으로 심어 결정적으로 만든다 -- 실시각이면 순환된
    # 행과 같은 초가 되어 job_id 동률 순서(uuid)에 결과가 흔들린다.
    h.set_updated_at(jid, "2000-01-01T01:00:00Z")
    bound = _bound(_LIMIT + 1)
    for _ in range(bound):
        h.tick()
    phases = [s.phase for s in h.adapter.submitted_specs() if s.job_id == jid]
    assert "exec_preflight" in phases, (f"확인된 sync 가 {bound}틱 동안 실행 재검증을 제출하지 못했다 "
                                        f"(Running {_LIMIT}건이 claim 을 점유) -- phases={phases}")


# ---- (R2) 완료 감지 지연: Running 이 상한을 넘으면 뒤쪽 잡의 완료가 앞쪽 때문에 늦어지지 않는다 ----

@pytest.mark.parametrize("n_running, done_idx", [(25, 20), (12, 11)])
def test_late_running_completion_is_detected_within_one_sweep(db, n_running, done_idx):
    h = _H(db)
    jobs = [h.running(_at(i), keep_running=(i != done_idx)) for i in range(n_running)]
    done_jid, done_ref = jobs[done_idx]
    bound = _bound(n_running)
    first_polled, detected = {}, None
    for t in range(1, bound + 1):
        before = len(h.adapter.polled)
        h.tick()
        for ref in h.adapter.polled[before:]:
            first_polled.setdefault(ref, t)
        if detected is None and h.state(done_jid) == "Succeeded":
            detected = t
    assert detected is not None, (f"이미 끝난 #{done_idx}(vcjob SUCCEEDED)가 {bound}틱 안에 감지되지 않았다 -- "
                                  f"한 번이라도 폴링됨={done_ref in first_polled}, "
                                  f"폴링된 서로 다른 ref={len(first_polled)}/{n_running}")
    unpolled = [ref for _jid, ref in jobs if ref not in first_polled]
    assert unpolled == [], f"{len(unpolled)}건의 Running 이 {bound}틱 동안 한 번도 폴링되지 않았다"
    # 계속 도는 잡은 상태 그대로, 감지된 잡만 Succeeded.
    assert [h.state(j) for k, (j, _r) in enumerate(jobs) if k != done_idx] == ["Running"] * (n_running - 1)
    assert any(tr["to_state"] == "Succeeded" and tr["actor"] == "stepper" for tr in h.transitions(done_jid))


# ---- 같은 뿌리의 독 행: 「다음 틱 재시도」(step_error) 행이 자리를 영구히 차지하지 않는다 ----

def test_step_error_row_does_not_pin_a_claim_slot(db):
    # 매 스텝 예외(step_error)를 내는 행은 touch 되지 않아 수정 전에는 한 자리를 영구히 차지했다 -- Running 9 + 독 행 1 이면
    # 10자리가 차서 뒤의 sync 가 영영 집히지 않는다.
    h = _H(db)
    for i in range(9):
        h.running(_at(i))
    poison = h.job("scan", "2000-01-01T00:30:00Z")
    h.db.execute("UPDATE data_jobs SET state = 'Preflight', phase_refs = :p WHERE job_id = :j",
                 {"p": dump_json(["broken"]), "j": poison})            # (phase_refs or {}).get → AttributeError
    poison_rid = h.request_id(poison)
    late = h.job("sync", "2000-01-01T02:00:00Z")
    bound = _bound(11)
    left = None
    for t in range(1, bound + 1):
        h.tick()
        if left is None and h.state(late) != "Pending":
            left = t
    assert left is not None, f"step_error 독 행 + Running 9 가 claim 을 채워 늦은 sync 가 {bound}틱 동안 Pending 이다"
    assert h.state(poison) == "Preflight"                                    # step_error 는 상태를 바꾸지 않는다
    errs = [e for e in h.events("step_error") if e["request_id"] == poison_rid]
    assert errs                                                              # 독 행도 계속 스텝(격리)된다


# ---- 순환의 계약: 포화 틱에만, 스텝 전에, 전이 없이 ----

def test_saturated_tick_rotates_without_recording_transitions(db):
    h = _H(db)
    jobs = [h.running(_at(i))[0] for i in range(12)]
    trans = {j: len(h.transitions(j)) for j in jobs}
    h.tick()
    claimed, rest = jobs[:_LIMIT], jobs[_LIMIT:]                             # 가장 오래된 10건이 집힌다
    assert all(h.updated_at(j) > _at(i) for i, j in enumerate(claimed)), "포화 틱에 집힌 잡이 큐 뒤로 가지 않았다"
    assert [h.updated_at(j) for j in rest] == [_at(_LIMIT), _at(_LIMIT + 1)]   # 안 집힌 잡은 그대로
    assert {h.state(j) for j in jobs} == {"Running"}                          # 상태 불변
    assert {j: len(h.transitions(j)) for j in jobs} == trans                  # 일어나지 않은 전이 -- 행 없음


def test_rotation_happens_before_any_step(db):
    # 순환은 claim 직후·스텝 전에 한 문장으로 끝난다 -- 스텝의 결과·예외·멈춤(k8s 데이터 경로 호출에 요청 타임아웃이 없다)과
    # 무관하게 이미 큐 뒤로 가 있게. 그래서 첫 폴링 시점에 이미 집힌 10건 전부의 updated_at 이 앞으로 가 있어야 한다.
    h = _H(db)
    jobs = [h.running(_at(i)) for i in range(12)]
    by_ref = {ref: jid for jid, ref in jobs}
    seen = {}
    h.adapter.on_poll = lambda ref: seen.setdefault(by_ref[ref], h.updated_at(by_ref[ref]))
    h.tick()
    claimed = [jid for jid, _ref in jobs[:_LIMIT]]
    assert sorted(seen) == sorted(claimed)
    late = [jid for i, jid in enumerate(claimed) if not seen[jid] > _at(i)]
    assert late == [], f"{len(late)}건이 스텝(폴링) 시점에 아직 큐 앞자리였다 -- 순환이 스텝 뒤거나 없다"


def test_unsaturated_tick_writes_nothing(db, monkeypatch):
    # 가드(수정 전에도 통과): N < 10 이면 매 틱 모든 행이 집히므로 순서가 기아를 만들 수 없다 -- 순환 쓰기를 하지 않는다.
    # 무조건 순환(쓰기 증폭·updated_at 의미 변화)으로 회귀하는 것을 막는다. 폴링 자체는 여전히 updated_at 을 쓰지 않는다.
    h = _H(db)
    jobs = [h.running(_at(i))[0] for i in range(5)]
    sql = []
    for name in ("execute", "execute_count"):
        real = getattr(db, name)

        def spy(stmt, params=None, _real=real):
            sql.append(" ".join(stmt.split()))
            return _real(stmt, params)
        monkeypatch.setattr(db, name, spy)
    for _ in range(3):
        h.tick()
    assert [h.updated_at(j) for j in jobs] == [_at(i) for i in range(5)]
    assert [s for s in sql if re.search(r"UPDATE data_jobs SET updated_at\b", s)] == []
    assert len(h.adapter.polled) == 15                                        # 그래도 매 틱 전부 폴링된다


def test_drain_skips_claim_and_rotation(db):
    # 가드(수정 전에도 통과): drain 이면 claim 도 순환도 하지 않는다 -- drain 게이트가 claim·순환보다 먼저다.
    h = _H(db)
    jobs = [h.running(_at(i))[0] for i in range(12)]
    h.repos.control.set_control_state(maintenance=False, drain=True, reason="test", actor="test")
    assert h.tick() == {}
    assert [h.updated_at(j) for j in jobs] == [_at(i) for i in range(12)]
    assert h.adapter.polled == []


# ---- 수화 독 행: JSON 이 깨진 행 하나가 stepper 전체를 멈추지 않는다 ----

def test_unreadable_row_is_skipped_reported_and_rotated(db):
    # JSON 이 깨진 행이 claim 앞 10자리에 있으면 수정 전에는 claim 자체가 JSONDecodeError 를 던져 stepper 전체(제출·완료
    # 감지)가 매 틱 멈췄다. 그 행만 건너뛰고(보고·감속) 나머지는 그대로 스텝해야 한다. 포화 판정·순환에도 든다.
    h = _H(db)
    running = [h.running(_at(i))[0] for i in range(9)]
    bad = h.job("scan", "2000-01-01T00:30:00Z")
    h.break_row(bad)
    bad_trans = len(h.transitions(bad))
    bad_rid = h.request_id(bad)
    late = h.job("sync", "2000-01-01T02:00:00Z")
    results = h.tick()                                                       # 예외 없이 돈다
    assert bad not in results and all(results.get(j) == "Running" for j in running), results
    assert h.updated_at(bad) > "2000-01-01T00:30:00Z"                        # 포화 틱 순환에 포함(앞자리를 영구 점유하지 않음)
    bound = _bound(11)
    left = None
    for t in range(2, bound + 1):
        h.tick()
        if left is None and h.state(late) != "Pending":
            left = t
    assert left is not None, f"깨진 JSON 행 + Running 9 뒤의 sync 가 {bound}틱 동안 진행하지 않았다"
    reported = h.events("claim_row_unreadable")
    assert [e["payload"]["job_id"] for e in reported] == [bad]              # 감속(같은 행은 10분에 1회 -- 다시 집혀도)
    assert reported[0]["payload"]["error"] == "JSONDecodeError"
    assert reported[0]["request_id"] == bad_rid                              # 요청 활동에서 보인다
    assert (reported[0]["component"], reported[0]["severity"]) == ("stepper", "error")
    assert h.raw_state(bad) == "Pending" and len(h.transitions(bad)) == bad_trans   # 스텝·전이하지 않는다(운영자 몫)


def test_unreadable_rows_are_throttled_per_job(db, capsys):
    # 감속 키는 잡마다다(("claim_row_unreadable", job_id)). 키에서 job_id 를 빼면 서로 다른 요청의 깨진 행이 둘 이상일 때 감속
    # 창마다 첫 행만 이벤트·stderr 를 남겨, 나머지 행의 요청 활동에서 원인이 조용히 사라진다(그 잡은 스텝도 되지 않는다).
    # 깨진 행 둘뿐(비포화)이라 매 틱 둘 다 다시 집힌다 -- 순환·job_id 순서와 무관하게 결정적이다.
    h = _H(db)
    bads = [h.job("scan", "2000-01-01T00:30:00Z"), h.job("sync", "2000-01-01T00:31:00Z")]
    for jid in bads:
        h.break_row(jid)
    rids = {jid: h.request_id(jid) for jid in bads}
    assert len(set(rids.values())) == 2                                       # 서로 다른 요청

    def reported():
        return sorted((e["payload"]["job_id"], e["request_id"]) for e in h.events("claim_row_unreadable"))

    assert h.tick() == {}                                                    # 예외 없이 돈다 -- 둘 다 건너뛴다
    assert reported() == sorted((j, rids[j]) for j in bads)                  # 첫 틱에 잡마다 1건(각자의 요청에)
    err = capsys.readouterr().err
    assert all(f"unreadable job row skipped job={j}" in err for j in bads), err
    h.tick()                                                                 # 같은 monotonic -- 둘 다 감속 창 안
    assert len(reported()) == 2
    assert "unreadable job row skipped" not in capsys.readouterr().err
    h.mono.t += 599
    h.tick()
    assert len(reported()) == 2
    h.mono.t += 2                                                            # 첫 기록에서 601s -- 둘 다 다시
    h.tick()
    assert reported() == sorted((j, rids[j]) for j in bads for _ in range(2))
    assert all(h.raw_state(j) == "Pending" for j in bads)


def test_rotation_targets_include_unreadable_rows(db, monkeypatch):
    # 수화 불가 행도 claim 자리를 차지했다 -- 포화 판정(집힌 행 + 수화 불가 행 = 10)과 순환 대상에 넣지 않으면 그 행이 앞자리를
    # 영구 점유한다. 순환은 한 번(한 문장)에 집힌 잡 전부 + 수화 불가 행.
    h = _H(db)
    running = [h.running(_at(i))[0] for i in range(9)]
    bad = h.job("scan", "2000-01-01T00:30:00Z")
    h.break_row(bad)
    h.job("sync", "2000-01-01T02:00:00Z")                                    # 11번째 -- 이번 틱에는 안 집힌다
    calls = []

    def spy(job_ids):
        calls.append(list(job_ids))
        return real(job_ids) if real is not None else 0
    real = _rotate_or_nothing(h.repos, monkeypatch, spy)
    h.tick()
    assert len(calls) == 1, f"포화 틱(Running 9 + 수화 불가 1)에 순환을 {len(calls)}번 했다"
    assert sorted(calls[0]) == sorted(running + [bad])


def test_rotation_failure_is_reported_once_and_steps_continue(db, monkeypatch):
    # 순환 실패는 그 틱의 공정성만 늦출 뿐 정확성과 무관하다 -- 스텝은 계속하고, stderr 만이 아니라 이벤트로 드러낸다(파드
    # 재시작에 사라지지 않게). 같은 실패가 매 틱(5s) 이벤트를 쌓지 않게 10분 감속(JobStepper 에 주입한 monotonic 기준).
    h = _H(db)
    jobs = [h.running(_at(i))[0] for i in range(12)]

    def boom(*_a, **_kw):
        raise RuntimeError("db write failed")
    _rotate_or_nothing(h.repos, monkeypatch, boom)
    results = h.tick()
    assert set(jobs[:_LIMIT]) <= set(results) and all(results[j] == "Running" for j in jobs[:_LIMIT])
    (ev,) = h.events("stepper_rotation_failed")
    assert (ev["component"], ev["severity"], ev["request_id"]) == ("stepper", "error", None)
    assert ev["payload"] == {"claimed": _LIMIT}
    assert "RuntimeError" in ev["message"]
    h.mono.t += 599
    h.tick()
    assert len(h.events("stepper_rotation_failed")) == 1                    # 감속 창 안
    h.mono.t += 2                                                            # 첫 기록에서 601s
    h.tick()
    assert len(h.events("stepper_rotation_failed")) == 2


@pytest.mark.parametrize("event_type", ["claim_row_unreadable", "stepper_rotation_failed"])
def test_diagnostic_event_failure_does_not_block_steps(db, monkeypatch, event_type):
    # 진단 기록(DB 쓰기)이 실패해도 그 틱의 스텝을 막지 않는다: 진단 기록 하나 때문에 run_once 가 죽으면 그 틱의 모든 제출·
    # 완료 감지가 멈춘다(이번 사고의 모양 그대로).
    h = _H(db)
    if event_type == "claim_row_unreadable":
        running = [h.running(_at(i))[0] for i in range(9)]
        h.break_row(h.job("scan", "2000-01-01T00:30:00Z"))
    else:
        running = [h.running(_at(i))[0] for i in range(12)][:_LIMIT]

        def boom(*_a, **_kw):
            raise RuntimeError("db write failed")
        _rotate_or_nothing(h.repos, monkeypatch, boom)
    real = h.repos.observability.record_event
    attempted = []

    def flaky(**kw):
        if kw.get("event_type") == event_type:
            attempted.append(event_type)
            raise RuntimeError("events insert failed")
        return real(**kw)
    monkeypatch.setattr(h.repos.observability, "record_event", flaky)
    results = h.tick()                                                       # 예외 없이 돈다
    assert attempted == [event_type]                                         # 진단 기록을 시도는 했다
    assert all(results.get(j) == "Running" for j in running), results       # 도는 잡은 모두 폴링됐다
    assert set(h.adapter.polled) >= {f"x-exec-{j}" for j in running}


def test_step_error_event_failure_does_not_abort_the_tick(db, monkeypatch):
    # 스텝 예외의 step_error 기록(DB 쓰기)이 실패해도 run_once 밖으로 던지지 않는다 -- 던지면 그 틱의 나머지 집힌 잡이 스텝되지
    # 않고, 포화 틱이면 그 잡들은 이미 순환으로 큐 뒤에 가 있어 한 스윕을 통째로 잃는다(수정 전에는 다음 틱 맨 앞이었다).
    # _note_unreadable·_rotate 의 진단 기록과 같은 원칙(dms-k8s fd187067 리뷰 후속).
    h = _H(db)
    jobs = [h.running(_at(i)) for i in range(12)]
    claimed = [jid for jid, _ref in jobs[:_LIMIT]]
    bad_jid, bad_ref = jobs[0]                                               # claim 맨 앞(가장 오래됨)
    real_poll = h.adapter.poll

    def poll(ref):
        if ref == bad_ref:
            raise RuntimeError("apiserver hiccup")
        return real_poll(ref)
    monkeypatch.setattr(h.adapter, "poll", poll)
    real = h.repos.observability.record_event
    attempted = []

    def flaky(**kw):
        if kw.get("event_type") == "step_error":
            attempted.append(kw.get("request_id"))
            raise RuntimeError("events insert failed")
        return real(**kw)
    monkeypatch.setattr(h.repos.observability, "record_event", flaky)
    results = h.tick()                                                       # 예외 없이 돈다
    assert attempted == [h.request_id(bad_jid)]                              # 기록을 시도는 했다
    assert results[bad_jid] == "error:RuntimeError"
    assert all(results.get(j) == "Running" for j in claimed[1:]), results   # 뒤의 집힌 잡 9건도 그 틱에 폴링됐다
    assert set(h.adapter.polled) >= {f"x-exec-{j}" for j in claimed[1:]}


def test_queued_recheck_step_error_event_failure_does_not_abort_the_pass(db, monkeypatch):
    # 2패스(큐 대기 LDAP 재확인)의 step_error 기록도 같은 원칙: 한 잡의 재확인 예외 + 그 기록 실패가 run_once 밖으로 던지면
    # 그 틱의 남은 재확인이 건너뛰어진다(느린 틱 측정점도 안 남는다).
    h = _H(db)
    a, b = h.job("scan", _at(0)), h.job("scan", _at(1))
    stepper = JobStepper(h.repos, h.adapter, settings=_Settings(), monotonic=h.mono)
    jobs = {j["job_id"]: j for j in h.repos.data_jobs.claim_steppable()}
    stepper._queued_rechecks = [(jobs[a], "execution"), (jobs[b], "execution")]
    seen = []

    def recheck(job, phase):
        seen.append(job["job_id"])
        if job["job_id"] == a:
            raise RuntimeError("ldap client bug")
    monkeypatch.setattr(stepper, "_queued_recheck_one", recheck)
    real = h.repos.observability.record_event

    def flaky(**kw):
        if kw.get("event_type") == "step_error":
            raise RuntimeError("events insert failed")
        return real(**kw)
    monkeypatch.setattr(h.repos.observability, "record_event", flaky)
    results = {}
    stepper._run_queued_rechecks(results)                                    # 예외 없이 돈다
    assert seen == [a, b]                                                    # 뒤 잡의 재확인도 그 틱에 돌았다
    assert results == {a: "error:RuntimeError"}


def _login(client, name):
    client.post("/api/auth/signup", json={"username": name, "password": "p"})
    client.post("/api/auth/login", json={"username": name, "password": "p"})


def test_unreadable_row_repaired_by_sql_resumes_and_becomes_cancellable(db, client):
    # 깨진 행은 고치기 전에는 취소·삭제로 치울 수 없다: 취소 라우트(routes_requests.cancel_request)의 첫 읽기 list_jobs 가
    # 같은 수화로 예외이고, 요청 삭제는 비종단이라 거부된다. 운영자가 할 일은 「JSON 칸을 SQL 로 유효한 JSON 으로 고친다」
    # 하나다 -- 고치면 다음 틱에 이어지고(비포화 틱이라 순환 없이도 집힌다) 취소 라우트도 된다.
    h = _H(db)
    bad = h.job("scan", "2000-01-01T00:30:00Z")
    rid = h.request_id(bad)
    good_wp = h.db.query_one("SELECT worker_pool FROM data_jobs WHERE job_id = :j", {"j": bad})["worker_pool"]
    h.break_row(bad)
    assert bad not in h.tick()                                               # 예외 없이 돈다 -- 그 행은 건너뛴다
    assert h.raw_state(bad) == "Pending" and len(h.events("claim_row_unreadable")) == 1
    with pytest.raises(ValueError):                                          # JSONDecodeError -- 취소 라우트의 첫 읽기
        h.repos.data_jobs.list_jobs(request_id=rid)
    refused = h.repos.request_purges.delete_terminal(rid, actor="admin", artifact_base=None, quiet_seconds=0)
    assert refused["deleted"] is False                                       # 비종단 요청 -- 삭제로도 못 치운다
    h.db.execute("UPDATE data_jobs SET worker_pool = :wp WHERE job_id = :j", {"wp": good_wp, "j": bad})   # 운영자 수리
    assert [j["job_id"] for j in h.repos.data_jobs.list_jobs(request_id=rid)] == [bad]
    assert h.tick()[bad] == "Preflight"                                      # 다음 틱에 이어진다
    assert len(h.events("claim_row_unreadable")) == 1
    _login(client, "alice")
    r = client.post(f"/api/user/requests/{rid}:cancel")
    assert r.status_code == 200 and r.json()["state"] == "Cancelled"
    assert h.raw_state(bad) == "Cancelled"
    assert bad not in h.tick()                                               # 종단 -- 더는 집히지 않는다


# ---- 운영 측정점: 느린 틱 줄에 claimed·saturated ----

@pytest.mark.parametrize("shape, cost, want", [
    ("saturated", 3.0, "claimed=10 saturated=yes"),        # Running 12 -- 10건 폴링 × 3s = 30s > 20s
    ("unsaturated", 5.0, "claimed=5 saturated=no"),         # Running 5 -- 5건 × 5s = 25s
    ("unreadable", 3.0, "claimed=10 saturated=yes"),        # Running 9 + 수화 불가 1 -- 수화 불가 행도 claimed 에 든다
])
def test_slow_tick_line_reports_claimed_and_saturation(db, capsys, shape, cost, want):
    # 틱 시간 불변식의 운영 측정점(느린 틱 stderr 줄)에 claim 순환의 측정점을 덧붙인다 -- 포화가 이어지면 스윕 = ⌈N/10⌉ 틱.
    # 기존 필드(틱 시간·LDAP 예산·서킷)와 기존 발화 조건(틱 > 20s 등)은 그대로. 시간은 주입 monotonic 으로 흉내 낸다(느린
    # apiserver -- 폴링마다 cost 초).
    h = _H(db)
    n = {"saturated": 12, "unsaturated": 5, "unreadable": 9}[shape]
    for i in range(n):
        h.running(_at(i))
    if shape == "unreadable":
        h.break_row(h.job("scan", "2000-01-01T00:30:00Z"))

    def slow(_ref):
        h.mono.t += cost
    h.adapter.on_poll = slow
    capsys.readouterr()
    h.tick()
    lines = [ln for ln in capsys.readouterr().err.splitlines() if ln.startswith("stepper: tick ")]
    assert len(lines) == 1, lines
    assert re.search(r"^stepper: tick \d+\.\ds ldap \d+\.\ds/\d+(\.\d+)?s circuit=closed\b", lines[0]), lines[0]
    assert want in lines[0], lines[0]


# ---- LDAP·2패스(D1·D2)와 맞물림: 순환이 닿은 틱에서도 첫 LDAP 사용은 계수되는 제출 시도 ----

def test_submit_is_first_ldap_use_once_rotation_reaches_it(db):
    # 큐 대기 잡(alice, 보조 gid, vcjob PENDING) 11건이 claim 상한(10)을 넘게 앞에 서 있다. 수정 전에는 그 10건이 매 틱
    # 앞자리를 다시 차지해 제출 잡 bob 이 영원히 집히지 않았다(기아). 순환으로 bob 이 집히는 틱(2틱째)에서도 그 틱의 첫 LDAP
    # 사용은 계수되는 제출 시도여야 한다(2패스 -- 「한 번 불가를 보면 나머지는 보류」가 문언대로). 큐 대기 잡에는 계수
    # 이벤트가 없다(2패스는 서킷이 열려 no-op). 하네스는 test_stepper_supplementary_groups 의 것(_H -- LDAP 리졸버·D2 시계).
    h = _LdapH(db)
    queued = []
    for i in range(11):
        rid, jid = h.job()                                                   # alice, 보조 gid (10010,)
        ref = f"stub-execution-{jid}"
        h.db.execute("UPDATE data_jobs SET state = 'Running', phase_refs = :p, updated_at = :a WHERE job_id = :j",
                     {"p": dump_json({"preflight": f"stub-preflight-{jid}", "execution": ref}),
                      "a": f"2000-01-01T00:00:{i:02d}Z", "j": jid})
        h.adapter.script(ref, [ExecStatus.PENDING] * 50)                     # Volcano 큐 대기
        queued.append((rid, jid))
    rid_b, b = h.job(ident=_ldap_ident("bob", uid=10002))
    h.set_updated_at(b, "2000-01-01T00:01:00Z")                             # 큐 대기 잡 전부보다 늦다
    h.res.down = True
    bob_tick, names = None, None
    for t in range(1, 4):                                                    # ⌈12/10⌉ + 1(동률)
        calls = len(h.res.calls)
        results = h.tick()
        if b in results:
            bob_tick, names = t, h.res.names()[calls:]
            break
    assert bob_tick is not None, "큐 대기 잡 11건이 claim 을 점유해 제출 잡 bob 이 3틱 동안 한 번도 집히지 않았다"
    assert bob_tick == 2                                                     # 1틱째 순환 뒤 alice#10·bob 이 앞에 선다
    assert names[:1] == ["bob"]                                              # 그 틱의 첫 LDAP 사용 = 계수되는 제출 시도
    assert names == ["bob"]                                                  # 서킷이 열려 2패스는 LDAP 를 부르지 않는다
    assert [e["payload"]["attempt"] for e in h.events(rid_b, "identity_recheck_deferred")] == [1]
    assert h.state(b) == "Pending"                                           # D2 보류(상태 불변)
    for rid, jid in queued:                                                  # 2패스 no-op -- 미계수·무이벤트
        assert h.events(rid, "identity_recheck_deferred") == [] and h.events(rid, "identity_recheck_failed") == []
        assert h.state(jid) == "Running"
