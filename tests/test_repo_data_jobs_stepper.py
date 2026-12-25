import os
import re

import pytest

from dms.db import iso_plus
from dms.domain import DataJobState
from dms.repositories import Repositories


def _job(repos, state="Pending"):
    rid = repos.requests.create(operation="scan", requester_id="alice", actor="alice",
                                resource_key="k", payload={}, priority="mid")
    plan_id = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan_id, operation="scan", priority="mid",
        storage_name="s1", target="a", options={}, tool="dscan",
        worker_pool={}, precondition={}, actor="planner")
    if state != "Pending":
        repos.data_jobs.set_job_state(jid, DataJobState(state), actor="test")
    return jid


def test_claim_steppable_selects_active_states(db):
    repos = Repositories(db)
    j_pending = _job(repos, "Pending")
    j_preflight = _job(repos, "Preflight")
    j_confirm = _job(repos, "ConfirmPending")   # 제외
    j_done = _job(repos, "Succeeded")            # 제외
    ids = {j["job_id"] for j in repos.data_jobs.claim_steppable()}
    assert j_pending in ids and j_preflight in ids
    assert j_confirm not in ids and j_done not in ids


def test_set_phase_ref_merges(db):
    repos = Repositories(db)
    jid = _job(repos)
    repos.data_jobs.set_phase_ref(jid, "preflight", "ref-pf")
    repos.data_jobs.set_phase_ref(jid, "execution", "ref-ex")
    assert repos.data_jobs.get_job(jid)["phase_refs"] == {
        "preflight": "ref-pf", "execution": "ref-ex"}


def test_set_preview_and_confirmed(db):
    repos = Repositories(db)
    jid = _job(repos)
    repos.data_jobs.set_preview(jid, fingerprint="sha256:abc",
                                expires_at="2026-08-03T10:00:00Z",
                                artifact_uri="file:///art/j",
                                summary={"returncode": 0, "files": 3, "bytes": 12})
    repos.data_jobs.set_confirmed(jid, "sha256:abc")
    job = repos.data_jobs.get_job(jid)
    assert job["preview_fingerprint"] == "sha256:abc"
    assert job["confirmed_fingerprint"] == "sha256:abc"
    assert job["preview_expires_at"] == "2026-08-03T10:00:00Z"
    # 2026-09-17: 미리보기 요약 사본은 JSON 컬럼(_JSON_COLUMNS)이라 dict 로 돌아온다.
    assert job["preview_summary"] == {"returncode": 0, "files": 3, "bytes": 12}
    # summary 생략(구 호출자·읽기 실패)은 NULL = 모름 -- 지어내지 않는다.
    repos.data_jobs.set_preview(jid, fingerprint="sha256:def",
                                expires_at="2026-08-03T11:00:00Z", artifact_uri=None)
    assert repos.data_jobs.get_job(jid)["preview_summary"] is None


def test_set_artifact(db):
    repos = Repositories(db)
    jid = _job(repos)
    repos.data_jobs.set_artifact(jid, artifact_uri="file:///art/j",
                                 result_summary={"files": 3})
    job = repos.data_jobs.get_job(jid)
    assert job["artifact_uri"] == "file:///art/j"
    assert job["result_summary"] == {"files": 3}


def test_expire_previews(db):
    repos = Repositories(db)
    jid = _job(repos, "ConfirmPending")
    repos.data_jobs.set_preview(jid, fingerprint="f", expires_at="2026-08-02T09:00:00Z",
                                artifact_uri=None)
    expired = repos.data_jobs.expire_previews(now_iso="2026-08-02T10:00:00Z")
    assert expired == [jid]
    assert repos.data_jobs.get_job(jid)["state"] == "PreviewExpired"
    # 만료 안 된 것은 그대로
    j2 = _job(repos, "ConfirmPending")
    repos.data_jobs.set_preview(j2, fingerprint="f", expires_at="2026-08-02T11:00:00Z",
                                artifact_uri=None)
    assert repos.data_jobs.expire_previews(now_iso="2026-08-02T10:00:00Z") == []


# ---- 2026-12-07 stepper claim 기아(선두 차단) 수정: 동률 키 · 포화 틱 순환(rotate_claimed) · 행 단위 수화 격리 ----
# dms-ssc 운영 사고(배치 sync 12건이 몇 시간째 Pending -- scan Running 10건이 claim 10자리를 매 틱 점유)를 옮긴 것. 같은 결함이
# 이 라인의 docs/BACKLOG(2026-10-27)에 기록돼 있었다. stepper 수준 재현은 tests/test_stepper_claim_rotation.py, 여기는 저장소
# 계약과 방언별 SQL.

_OLD = "2000-01-01T00:00:00Z"


def _set_updated_at(db, jid, at):
    db.execute("UPDATE data_jobs SET updated_at = :a WHERE job_id = :j", {"a": at, "j": jid})


def _updated_at(db, jid):
    return db.query_one("SELECT updated_at FROM data_jobs WHERE job_id = :j", {"j": jid})["updated_at"]


class _SqlSpy:
    """Database 대리(test_observability 의 _Pg 선례). 문장을 공백 정규화해 기록하고, PG 전용 접미 FOR UPDATE SKIP LOCKED 를
    떼어 sqlite 에서 실제로 돌린다. query·query_one·execute·execute_count 넷 다 가로챈다 -- 하나라도 빠지면 __getattr__
    위임으로 PG 문장이 sqlite 에 그대로 가서 깨진다."""

    def __init__(self, db, dialect):
        self._real = db
        self.dialect = dialect
        self.sql = []

    def __getattr__(self, name):
        return getattr(self._real, name)

    def _run(self, method, stmt, params):
        self.sql.append(" ".join(stmt.split()))
        return getattr(self._real, method)(re.sub(r"\s+FOR UPDATE SKIP LOCKED", " ", stmt), params)

    def query(self, stmt, params=None):
        return self._run("query", stmt, params)

    def query_one(self, stmt, params=None):
        return self._run("query_one", stmt, params)

    def execute(self, stmt, params=None):
        return self._run("execute", stmt, params)

    def execute_count(self, stmt, params=None):
        return self._run("execute_count", stmt, params)


def test_claim_breaks_updated_at_ties_by_job_id(db):
    # 시각 해상도가 1초라 같은 시각이 흔하다(ssc 운영 sync 12건이 전부 00:30:26Z, 순환된 행끼리는 늘 같은 초). 동률 키가 없으면
    # 순서가 정렬기 마음이다(수정 전 sqlite 관측: 삽입 순). 같은 파일의 선례(updated_at, job_id)와 맞춘다. 삽입 순·삽입 역순이
    # 둘 다 job_id 순과 다르게 넣어 어느 쪽 우연으로도 통과하지 않게 한다(명세상 보장이 아니라 관측이다 -- 정본 red 는 아래
    # SQL 모양 시험).
    repos = Repositories(db)
    for name in ("c", "e", "a", "d", "b"):
        jid = _job(repos)
        db.execute("UPDATE data_jobs SET job_id = :n, updated_at = :a WHERE job_id = :j",
                   {"n": f"job-{name}", "a": _OLD, "j": jid})
    assert [j["job_id"] for j in repos.data_jobs.claim_steppable()] == ["job-a", "job-b", "job-c", "job-d", "job-e"]


def test_rotate_claimed_touches_only_steppable_older_rows(db, monkeypatch):
    repos = Repositories(db)
    pending, running = _job(repos, "Pending"), _job(repos, "Running")
    done, confirm = _job(repos, "Succeeded"), _job(repos, "ConfirmPending")
    future = _job(repos, "Preflight")
    for jid in (pending, running, done, confirm):
        _set_updated_at(db, jid, _OLD)
    _set_updated_at(db, future, "2999-01-01T00:00:00Z")
    jobs = (pending, running, done, confirm, future)
    before = {j: (repos.data_jobs.get_job(j)["state"], len(repos.data_jobs.job_transitions(j))) for j in jobs}
    moved = repos.data_jobs.rotate_claimed([pending, running, done, confirm, future, "no-such-job"])
    assert moved == 2                                           # 실제로 민 행 수
    assert _updated_at(db, pending) > _OLD and _updated_at(db, running) > _OLD
    assert _updated_at(db, done) == _OLD                        # claim 과 순환 사이에 종단됨 -- 종단 시각을 바꾸지 않는다
    assert _updated_at(db, confirm) == _OLD                     # 확인 대기는 claim 대상이 아니다(확인 게이트 무관)
    assert _updated_at(db, future) == "2999-01-01T00:00:00Z"    # 시각을 뒤로 돌리지 않는다(시계 스큐)
    after = {j: (repos.data_jobs.get_job(j)["state"], len(repos.data_jobs.job_transitions(j))) for j in jobs}
    assert after == before                                      # 상태 불변 · 일어나지 않은 전이 -- 행 없음
    sql = []
    for name in ("query", "query_one", "execute", "execute_count"):
        real = getattr(db, name)
        monkeypatch.setattr(db, name, lambda stmt, params=None, _real=real: sql.append(stmt) or _real(stmt, params))
    assert repos.data_jobs.rotate_claimed([]) == 0
    assert sql == []                                            # 빈 목록이면 SQL 을 내지 않는다


def test_claim_and_rotate_sql_on_postgres(db):
    # PG: claim 은 그대로 FOR UPDATE SKIP LOCKED 접미. 순환 UPDATE 는 하위 질의가 job_id 순으로 FOR UPDATE SKIP LOCKED 로
    # 자기가 잠근 행만 민다 -- API 취소·배치 도장이 쥔 행을 기다리지 않아 교착의 한쪽이 될 수 없다(prune_events·
    # expire_artifacts 선례).
    from dms.repositories.data_jobs import DataJobsRepository
    repos = Repositories(db)
    a, b = _job(repos, "Pending"), _job(repos, "Running")
    for jid in (a, b):
        _set_updated_at(db, jid, _OLD)
    spy = _SqlSpy(db, "postgresql")
    dj = DataJobsRepository(spy)
    assert {j["job_id"] for j in dj.claim_steppable()} == {a, b}
    claims = [s for s in spy.sql if s.startswith("SELECT") and "FROM data_jobs" in s]
    assert len(claims) == 1
    assert claims[0].endswith("ORDER BY updated_at, job_id LIMIT :n FOR UPDATE SKIP LOCKED")
    spy.sql.clear()
    assert dj.rotate_claimed([a, b]) == 2
    writes = [s for s in spy.sql if s.startswith("UPDATE")]
    assert len(writes) == 1                                     # 한 문장
    assert writes[0].startswith("UPDATE data_jobs SET updated_at")
    assert re.search(r"ORDER BY job_id FOR UPDATE SKIP LOCKED ?\)", writes[0])   # 잠금은 하위 질의 안
    assert _updated_at(db, a) > _OLD and _updated_at(db, b) > _OLD



def test_pg_rotate_claimed_skips_rows_locked_by_another_transaction(db):
    """PG 갈래 전용(DMS_TEST_DB=postgresql): 순환은 남이 쥔 잡 행 잠금을 **기다리지 않는다** -- API 취소(set_job_state FOR
    UPDATE)·record_phase_ref·배치 확인 도장이 행을 쥔 동안 기다리면 컨트롤러 틱이 그 트랜잭션에 묶이고 잠금 순환의 한쪽이 될 수
    있다. lock_timeout 2초 -- 기다리는 구현이면 매달리지 않고 오류로 빨개진다. 잠긴 행은 그대로 두고 다음 포화 틱에 다시 순환된다
    (test_artifact_expiry 의 같은 모양 선례)."""
    if db.dialect != "postgresql":
        pytest.skip("PostgreSQL 갈래 전용(DMS_TEST_DB=postgresql)")
    import psycopg
    repos = Repositories(db)
    locked, free = _job(repos, "Running"), _job(repos, "Pending")
    for jid in (locked, free):
        _set_updated_at(db, jid, _OLD)
    schema = db.query_one("SELECT current_schema() AS s")["s"]
    other = psycopg.connect(os.environ["DMS_TEST_PG_URL"], options=f"-csearch_path={schema}")
    try:
        other.execute("SELECT job_id FROM data_jobs WHERE job_id = %s FOR UPDATE", (locked,))   # 열린 트랜잭션
        db.execute("SET lock_timeout = '2s'")
        assert repos.data_jobs.rotate_claimed([locked, free]) == 1
        assert _updated_at(db, free) > _OLD
        assert _updated_at(db, locked) == _OLD
        # claim 도 잠긴 행을 건너뛴다(기존 FOR UPDATE SKIP LOCKED 접미 -- 두 컨트롤러가 겹친 순간의 모양).
        assert [j["job_id"] for j in repos.data_jobs.claim_steppable()] == [free]
    finally:
        other.rollback()
        other.close()
    assert repos.data_jobs.rotate_claimed([locked]) == 1                     # 잠금이 풀린 다음 순환이 민다
    assert _updated_at(db, locked) > _OLD

def test_claim_and_rotate_sql_on_sqlite_have_no_lock_clause(db):
    # sqlite(시험 방언)는 FOR UPDATE 문법이 없다 -- 단일 커넥션 RLock 이 이미 직렬화한다. 같은 SQL 에서 접미만 빠진다.
    from dms.repositories.data_jobs import DataJobsRepository
    repos = Repositories(db)
    a = _job(repos, "Pending")
    _set_updated_at(db, a, _OLD)
    spy = _SqlSpy(db, "sqlite")
    dj = DataJobsRepository(spy)
    assert [j["job_id"] for j in dj.claim_steppable()] == [a]
    assert dj.rotate_claimed([a]) == 1
    assert spy.sql and not any("FOR UPDATE" in s for s in spy.sql)
    assert _updated_at(db, a) > _OLD


def test_claim_skips_unreadable_rows_and_reports_them(db):
    # DB 가 신뢰 경계다: JSON 이 깨진 한 행이 claim(= stepper 전체: 제출·완료 감지)을 죽이지 않게 그 행만 건너뛴다
    # (active_worker_pools·requests.overlap_gate_jobs 선례). 넘긴 목록에 보고하고, 키워드를 생략한 호출자도 예외 없이 그
    # 행만 빠진다.
    repos = Repositories(db)
    good1, bad, good2 = _job(repos), _job(repos), _job(repos)
    for i, jid in enumerate((good1, bad, good2)):
        _set_updated_at(db, jid, f"2000-01-01T00:00:0{i}Z")
    db.execute("UPDATE data_jobs SET worker_pool = '{broken' WHERE job_id = :j", {"j": bad})
    bad_rid = db.query_one("SELECT request_id FROM data_jobs WHERE job_id = :j", {"j": bad})["request_id"]
    assert [j["job_id"] for j in repos.data_jobs.claim_steppable()] == [good1, good2]   # 운영 호출 모양(키워드 생략)
    unreadable = []
    assert [j["job_id"] for j in repos.data_jobs.claim_steppable(unreadable=unreadable)] == [good1, good2]
    assert [(u["job_id"], u["request_id"], u["error"]) for u in unreadable] == [(bad, bad_rid, "JSONDecodeError")]


def test_touch_held_moves_job_behind_others_and_is_conditional(db):
    # 가드(수정 전에도 통과 -- k8s 에는 이 계약을 저장소 수준에서 고정하는 시험이 없었다): 실행 관문 보류·요약 확정 지연의
    # touch_held 는 상태·전이 없이 updated_at 만 now 로 밀어 claim 큐 뒤로 보낸다. 조건부(state = expected_state) -- 그 사이
    # 바뀐 잡은 no-op. 포화 틱 순환(2026-12-07) 뒤에도 비포화 틱의 다음 틱 처리 순서를 정하는 장치로 남는다.
    repos = Repositories(db)
    a, b = _job(repos), _job(repos)
    _set_updated_at(db, a, "2000-01-01T00:00:00Z")
    _set_updated_at(db, b, "2000-01-01T00:00:01Z")
    assert [j["job_id"] for j in repos.data_jobs.claim_steppable()][:2] == [a, b]
    trans = len(repos.data_jobs.job_transitions(a))
    for at_gate in (False, True):
        assert repos.data_jobs.touch_held(a, expected_state="Preflight", at_gate=at_gate) is False   # 상태가 다르면 no-op
        assert _updated_at(db, a) == "2000-01-01T00:00:00Z" and repos.data_jobs.get_job(a)["path_hold_at"] is None
    assert repos.data_jobs.touch_held(a, expected_state="Pending") is True
    assert [j["job_id"] for j in repos.data_jobs.claim_steppable()][:2] == [b, a]
    assert repos.data_jobs.get_job(a)["state"] == "Pending"
    assert len(repos.data_jobs.job_transitions(a)) == trans                      # 전이가 아니다
    assert repos.data_jobs.get_job(a)["path_hold_at"] is None                    # 관문의 보류가 아니면 기다린 시간이 아니다


def test_the_same_wait_at_the_gate_is_added_once(db):
    # 겹친 컨트롤러 둘이 같은 스냅숏으로 관문을 지나도 기다린 시간은 한 번만 더해진다.
    repos = Repositories(db)
    a = _job(repos)
    assert repos.data_jobs.touch_held(a, expected_state="Pending", at_gate=True)
    since = iso_plus(repos.data_jobs.get_job(a)["path_hold_at"], -300)
    db.execute("UPDATE data_jobs SET path_hold_at = :t WHERE job_id = :j", {"t": since, "j": a})
    job = repos.data_jobs.get_job(a)
    repos.data_jobs.leave_gate(job)
    repos.data_jobs.leave_gate(job)
    row = repos.data_jobs.get_job(a)
    assert row["path_hold_at"] is None and 300 <= row["path_hold_seconds"] <= 330
