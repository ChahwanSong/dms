"""stepper claim 기아(선두 차단) 회귀 -- 2026-12-07 dms-ssc 운영 사고를 dms-k8s 로 옮긴 재현.

증상(ssc 운영): 배치 sync 12건이 몇 시간째 Pending 이었다. 제출 자체가 없었다(vcjob·PodGroup 0, Pending 파드 0). 같은 시각
scan Running 10건이 돌고 있었다(21시간짜리). Pending 잡의 updated_at 은 생성 시각 그대로였고(stepper 가 한 번도 집지 않음),
Pending→ 전이는 0, Running→Succeeded 는 틱당 1건이었다. dms-k8s 의 claim_steppable 은 같은 SQL 이라 같은 결함이 있다 -- 이
라인의 docs/BACKLOG(2026-10-27)에 「claim_steppable 의 클레임 굶주림」·「깨진 JSON 행 하나가 stepper 틱 전체를 멈춘다」로 이미
기록돼 있었다.

뿌리: claim_steppable 은 비종단 다섯 상태를 updated_at 순 10건만 집는다. 그런데 상태가 그대로인 폴링(vcjob RUNNING 등)과
step_error 로 끝난 스텝(B3 SubmitUndecided 「결과 모름 -- 다음 틱 재시도」 포함)은 updated_at 을 쓰지 않는다. 그래서 오래 도는
잡이 10건 이상이면 그 10건이 매 틱 앞자리를 다시 차지한다 -- 뒤에 생긴(또는 막 확인된) 잡은 무기한 제출되지 않고(제출 기아),
11번째 이후 폴링 잡의 완료도 감지되지 않는다(완료 감지 지연). 같은 뿌리의 독 행 두 종류(매 틱 step_error 를 내는 행, JSON 이
깨진 행)도 여기서 재현한다. 실행 관문 보류·요약 확정 지연의 touch_held 는 증상별 처방이라 일반 폴링은 덮지 못한다.

기대 동작(설계 -- 포화 틱 claim 순환): 집힌 행이 claim 상한(10)과 같은 틱이면 집힌 잡 전부를 스텝 전에 큐 뒤로 보낸다. 그래서
steppable 잡(ConfirmPending 제외)이 N 건이면 모두 ⌈N/10⌉(+1 동률) 틱 안에 한 번 스텝된다(지연 0 이 아니라 스윕 상한). 집힌 행이 10보다 적은 틱(비포화)은 모든 행이 이미 집혔으니
아무것도 쓰지 않는다(가드). 상태·전이는 남기지 않는다(touch_held 와 같은 계약).

결정성: 막는 잡(폴링 RUNNING·독 행)의 시각을 2000년으로 심는다. 수정 전에는 그 잡들에 쓰기가 없으니 대상 잡은 어떤 틱에서도
상위 10에 들지 못한다. 수정 뒤에는 포화 틱의 순환이 실시각(> 2000년)을 찍으므로 집힌 막는 잡은 대상 뒤로 간다.

dms-k8s 하네스: 모든 잡이 root 다(k8s 신원 모드 -- 비 privileged 신원은 identity_missing_at_step 으로 끊긴다). 그래서 신원은
uid 0 + privileged 이고, 요청 payload 에 run_as_root: true 를 싣고 세션 인증으로 만든다(stepper 는 privilege_policy 만 본다).
LDAP·2패스가 없으므로 ssc 의 「LDAP 첫 사용 제출」 시험은 없다.
"""
import itertools
import math
import re

import pytest

from dms import stepper as stepper_mod
from dms.db import dump_json, load_json
from dms.domain import DataJobState, RequestState
from dms.execution import ExecStatus, StubExecutionAdapter, SubmitUndecided
from dms.repositories import Repositories
from dms.stepper import JobStepper

# claim 상한. 설계는 이 값을 올리지 않는다(틱 시간 불변식 -- 한 틱 < 컴포넌트 리스 30s; 데이터 경로 k8s 호출에 요청 타임아웃이
# 없어 노출이 상한에 선형으로 는다).
_LIMIT = 10
_keys = itertools.count()
# 이벤트 감속용 monotonic 의 시험별 기준값. 실행 순서대로 커지므로 앞 시험이 남긴 감속 표식(프로세스 메모리)이 다음 시험의 첫
# 이벤트를 삼키지 않는다(아래 autouse 픽스처와 이중 안전장치).
_mono_bases = itertools.count(1)

_IDENT = {"uid": 0, "gid": 0, "username": "ops", "groups": [], "privileged": True}   # k8s: 모든 잡 root, 보조 gid 키 없음


@pytest.fixture(autouse=True)
def _fresh_throttle(monkeypatch):
    # 진단 이벤트 감속 표식은 모듈 전역(프로세스 메모리 -- _summary_deferrals 선례)이다 -- 시험 사이에 새지 않게 비운다. 수정
    # 전 코드에는 이 이름이 없으므로 raising=False(없으면 만든다 -- 수정 전 실패가 픽스처 오류가 아니라 단언 실패로 드러나게).
    monkeypatch.setattr(stepper_mod, "_throttle_marks", {}, raising=False)


class _Settings:
    agent_report_stale_seconds = 300
    preview_ttl_seconds = 86400
    artifact_base_uri = "file:///art"
    allow_privileged_requesters = True
    privileged_requesters = frozenset()
    vcjob_ttl_seconds = 86400


class _Mono:
    def __init__(self):
        self.t = 1_000_000.0 * next(_mono_bases)

    def __call__(self):
        return self.t


class _Adapter(StubExecutionAdapter):
    """running 에 든 ref 는 늘 RUNNING(몇 시간~21시간 도는 운영 scan), 나머지는 스텁 기본(SUCCEEDED). poll 을 순서대로 남긴다.
    undecided 에 든 잡의 제출은 늘 SubmitUndecided(B3 2026-11-03 -- create 결과 모름, 「다음 틱에 같은 제출을 다시 한다」)."""

    def __init__(self):
        super().__init__()
        self.running = set()
        self.undecided = set()
        self.polled = []

    def poll(self, ref):
        self.polled.append(ref)
        if ref in self.running:
            return ExecStatus.RUNNING
        return super().poll(ref)

    def submit(self, spec):
        if spec.job_id in self.undecided:
            raise SubmitUndecided("create 결과 모름(재현)")
        return super().submit(spec)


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

    def stepper(self):
        # 컨트롤러(_stepper_step)처럼 틱마다 새 JobStepper.
        return JobStepper(self.repos, self.adapter, settings=_Settings(), monotonic=self.mono)

    def tick(self):
        return self.stepper().run_once()

    def job(self, op, at):
        """planner 가 막 계획한 Pending 잡(created_at = updated_at = at). 요청은 세션 인증 + run_as_root(dms-k8s 실 경로 모양)."""
        payload = ({"run_as_root": True, "storage": "s1", "target": "a"} if op == "scan" else
                   {"run_as_root": True, "source_storage": "s1", "source": "a", "destination_storage": "s2",
                    "destination": "b"})
        rid = self.repos.requests.create(operation=op, requester_id="ops", actor="ops",
                                         resource_key=f"k-{next(_keys)}", payload=payload, priority="mid",
                                         auth_method="session")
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
        self.db.execute("UPDATE data_jobs SET created_at = :a, updated_at = :a WHERE job_id = :j",
                        {"a": at, "j": jid})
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


# ---- (R1) 제출 기아: Running 이 claim 상한을 채워도 뒤의 Pending(scan·sync)·확인된 sync 가 제출된다 ----

@pytest.mark.parametrize("n_running", [10, 25])
def test_pending_jobs_progress_when_running_jobs_fill_the_claim_limit(db, n_running):
    h = _H(db)
    running = [h.running(_at(i))[0] for i in range(n_running)]
    pending = [h.job("scan", f"2000-01-01T01:00:{i:02d}Z") for i in range(3)]
    pending += [h.job("sync", "2000-01-01T02:00:00Z") for _ in range(3)]    # 같은 초(ssc 운영: sync 12건이 전부 00:30:26Z)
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
    assert set(pending) <= preflights                                       # 제출이 실제로 일어났다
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
    # 확인 게이트 최소 재현(라우트 없이 Executing 직접 전이 -- ConfirmPending 은 claim 대상이 아니라 확인 전에는 순환과 무관).
    h.repos.data_jobs.set_job_state(jid, DataJobState.EXECUTING, actor="test")
    for i in range(_LIMIT):
        h.running(_at(i))
    # 확인은 도는 잡들의 마지막 쓰기보다 뒤(운영 모양). 실시각 대신 2000년 시각으로 심어 결정적으로 만든다 -- 실시각이면 순환된
    # 행과 같은 초가 되어 job_id 동률 순서(uuid)에 결과가 흔들린다(시험 틱은 같은 초 안에 돈다).
    h.db.execute("UPDATE data_jobs SET updated_at = '2000-01-01T01:00:00Z' WHERE job_id = :j", {"j": jid})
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

@pytest.mark.parametrize("poison_kind", ["step_error", "submit_undecided"])
def test_retry_row_does_not_pin_a_claim_slot(db, poison_kind):
    # 매 스텝 예외(step_error)를 내는 행은 touch 되지 않아 수정 전에는 한 자리를 영구히 차지했다 -- Running 9 + 독 행 1 이면
    # 10자리가 차서 뒤의 sync 가 영영 집히지 않는다. dms-k8s 에는 이것이 정상 설계 경로인 갈래가 있다: B3 미결 제출
    # (SubmitUndecided -- create 결과 모름·다시 읽기 실패는 상한 없이 「다음 틱 재시도」)은 run_once 의 step_error 로 끝나
    # 이전 상태(Pending)에 머문다.
    h = _H(db)
    for i in range(9):
        h.running(_at(i))
    poison = h.job("scan", "2000-01-01T00:30:00Z")
    if poison_kind == "step_error":
        h.db.execute("UPDATE data_jobs SET state = 'Preflight', phase_refs = :p WHERE job_id = :j",
                     {"p": dump_json(["broken"]), "j": poison})        # (phase_refs or {}).get → AttributeError
        poison_state = "Preflight"
    else:
        h.adapter.undecided.add(poison)
        poison_state = "Pending"
    poison_rid = h.request_id(poison)
    late = h.job("sync", "2000-01-01T02:00:00Z")
    bound = _bound(11)
    left = None
    for t in range(1, bound + 1):
        h.tick()
        if left is None and h.state(late) != "Pending":
            left = t
    assert left is not None, (f"{poison_kind} 독 행 + Running 9 가 claim 을 채워 늦은 sync 가 {bound}틱 동안 "
                              f"Pending 이다")
    assert h.state(poison) == poison_state                                   # step_error 는 상태를 바꾸지 않는다
    errs = [e for e in h.events("step_error") if e["request_id"] == poison_rid]
    assert errs                                                              # 독 행도 계속 스텝(격리)된다


# ---- 순환의 계약: 포화 틱에만, 전이 없이 ----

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
    for i in range(9):
        h.running(_at(i))
    bad = h.job("scan", "2000-01-01T00:30:00Z")
    h.db.execute("UPDATE data_jobs SET worker_pool = '{broken' WHERE job_id = :j", {"j": bad})
    bad_trans = len(h.transitions(bad))
    bad_rid = h.request_id(bad)
    late = h.job("sync", "2000-01-01T02:00:00Z")
    h.tick()                                                                 # 예외 없이 돈다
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
    assert h.raw_state(bad) == "Pending" and len(h.transitions(bad)) == bad_trans   # 스텝·전이하지 않는다(운영자 몫)


def test_rotation_failure_is_reported_once_and_steps_continue(db, monkeypatch):
    # 순환 실패는 그 틱의 공정성만 늦출 뿐 정확성과 무관하다 -- 스텝은 계속하고, stderr 만이 아니라 이벤트로 드러낸다(파드
    # 재시작에 사라지지 않게). 같은 실패가 매 틱(5s) 이벤트를 쌓지 않게 10분 감속.
    h = _H(db)
    jobs = [h.running(_at(i))[0] for i in range(12)]

    def boom(*_a, **_kw):
        raise RuntimeError("db write failed")
    monkeypatch.setattr(h.repos.data_jobs, "rotate_claimed", boom)
    results = h.tick()
    assert set(jobs[:_LIMIT]) <= set(results) and all(results[j] == "Running" for j in jobs[:_LIMIT])
    assert len(h.events("stepper_rotation_failed")) == 1
    h.mono.t += 599
    h.tick()
    assert len(h.events("stepper_rotation_failed")) == 1                    # 감속 창 안
    h.mono.t += 2                                                            # 첫 기록에서 601s
    h.tick()
    assert len(h.events("stepper_rotation_failed")) == 2


@pytest.mark.parametrize("event_type", ["claim_row_unreadable", "stepper_rotation_failed"])
def test_diagnostic_event_failure_does_not_block_steps(db, monkeypatch, event_type):
    # (k8s 보강 -- _note_adopted 선례) 진단 기록(DB 쓰기)이 실패해도 그 틱의 스텝을 막지 않는다: 진단 기록 하나 때문에 run_once
    # 가 죽으면 그 틱의 모든 제출·완료 감지가 멈춘다(이번 사고의 모양 그대로).
    h = _H(db)
    if event_type == "claim_row_unreadable":
        running = [h.running(_at(i))[0] for i in range(9)]
        bad = h.job("scan", "2000-01-01T00:30:00Z")
        h.db.execute("UPDATE data_jobs SET worker_pool = '{broken' WHERE job_id = :j", {"j": bad})
    else:
        running = [h.running(_at(i))[0] for i in range(12)][:_LIMIT]

        def boom(*_a, **_kw):
            raise RuntimeError("db write failed")
        monkeypatch.setattr(h.repos.data_jobs, "rotate_claimed", boom)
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
    # (2026-12-07 리뷰) 스텝 예외의 step_error 기록(DB 쓰기)이 실패해도 run_once 밖으로 던지지 않는다 -- 던지면 그 틱의 나머지
    # 집힌 잡이 스텝되지 않고, 포화 틱이면 그 잡들은 이미 순환으로 큐 뒤에 가 있어 한 스윕을 통째로 잃는다(수정 전에는 다음 틱
    # 맨 앞이었다). _note_unreadable·_rotate 의 진단 기록과 같은 원칙.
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


def test_unreadable_row_repaired_by_sql_resumes_and_becomes_cancellable(db):
    # (2026-12-07 리뷰 -- deploy/README.md §12f 「claim_row_unreadable」의 「할 일」 고정) 깨진 행은 고치기 전에는 취소·삭제로
    # 치울 수 없다: 취소 라우트(routes_requests.cancel_request)의 첫 읽기 list_jobs 가 같은 수화로 예외(→ 500)이고, 요청 삭제는
    # 비종단이라 거부된다. 런북이 말하는 길은 「JSON 칸을 SQL 로 유효한 JSON 으로 고친다」 하나다 -- 고치면 다음 틱에 이어지고
    # 취소 경로의 읽기도 된다.
    h = _H(db)
    bad = h.job("scan", "2000-01-01T00:30:00Z")
    rid = h.request_id(bad)
    good_wp = h.db.query_one("SELECT worker_pool FROM data_jobs WHERE job_id = :j", {"j": bad})["worker_pool"]
    h.db.execute("UPDATE data_jobs SET worker_pool = '{broken' WHERE job_id = :j", {"j": bad})
    h.tick()
    assert h.raw_state(bad) == "Pending" and len(h.events("claim_row_unreadable")) == 1
    with pytest.raises(ValueError):                                          # JSONDecodeError -- 취소 라우트는 500
        h.repos.data_jobs.list_jobs(request_id=rid)
    refused = h.repos.request_purges.delete_terminal(rid, actor="admin", artifact_base=None, quiet_seconds=0)
    assert refused == {"deleted": False, "reason": "request_not_deletable"}
    h.db.execute("UPDATE data_jobs SET worker_pool = :wp WHERE job_id = :j", {"wp": good_wp, "j": bad})   # 운영자 수리
    assert [j["job_id"] for j in h.repos.data_jobs.list_jobs(request_id=rid)] == [bad]   # 취소 경로의 읽기가 된다
    h.tick()
    assert h.raw_state(bad) != "Pending"                                     # 다음 틱에 이어진다
    assert len(h.events("claim_row_unreadable")) == 1
