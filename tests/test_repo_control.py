import json

import pytest
from dms.domain import DomainValidationError
from dms.repositories.control import ControlRepository


def test_policy_upsert_and_get(db):
    repo = ControlRepository(db)
    db.execute("DELETE FROM policies WHERE tool = 'dsync'")  # 시드된 기본 정책 제거
    assert repo.get_policy("dsync") is None
    repo.upsert_policy("dsync", max_nodes=4, procs_per_node=8, queue="dms-data",
                       default_priority="mid", max_priority="high",
                       preview_timeout_seconds=3600, execution_timeout_seconds=259200,
                       enabled=True, actor="admin")
    assert repo.get_policy("dsync")["max_nodes"] == 4
    with pytest.raises(DomainValidationError):
        repo.upsert_policy("dcp", max_nodes=1, procs_per_node=1, queue="q",
                           default_priority="mid", max_priority="high",
                           preview_timeout_seconds=None, execution_timeout_seconds=60,
                           enabled=True, actor="admin")


_P = dict(queue="dms-data", default_priority="mid", max_priority="high", preview_timeout_seconds=3600,
          execution_timeout_seconds=86400, enabled=True, actor="admin")


def test_policy_upsert_keeps_batch_limits_for_callers_that_do_not_know_them(db):
    # 2026-12-15: 두 칸의 기본 인자는 _KEEP(저장값 유지) -- 두 칸을 모르는 기존 호출(시험 _seed_policy 들)이 저장된 배치 지정
    # 상한을 조용히 지우지 않는다. 행이 없을 때 KEEP = NULL.
    repo = ControlRepository(db)
    db.execute("DELETE FROM policies WHERE tool = 'dsync'")
    repo.upsert_policy("dsync", max_nodes=2, procs_per_node=8, **_P)
    row = repo.get_policy("dsync")
    assert (row["override_max_nodes"], row["override_max_procs_per_node"]) == (None, None)
    repo.upsert_policy("dsync", max_nodes=2, procs_per_node=8, override_max_nodes=4, override_max_procs_per_node=32, **_P)
    repo.upsert_policy("dsync", max_nodes=3, procs_per_node=8, **_P)
    row = repo.get_policy("dsync")
    assert (row["max_nodes"], row["override_max_nodes"], row["override_max_procs_per_node"]) == (3, 4, 32)
    # 기본값을 유지한 상한 이상으로 올리면 그 칸은 NULL 로 접힌다(422 아님)
    repo.upsert_policy("dsync", max_nodes=4, procs_per_node=32, **_P)
    row = repo.get_policy("dsync")
    assert (row["override_max_nodes"], row["override_max_procs_per_node"]) == (None, None)


def test_policy_upsert_rejects_an_explicit_limit_below_the_default(db):
    repo = ControlRepository(db)
    with pytest.raises(DomainValidationError) as e:
        repo.upsert_policy("dsync", max_nodes=4, procs_per_node=8, override_max_nodes=2, **_P)
    assert e.value.reason_code == "policy_override_below_default"


def test_policy_upsert_raise_gate(db):
    from dms.repositories.control import PolicyRaiseForbidden
    repo = ControlRepository(db)
    repo.upsert_policy("dsync", max_nodes=2, procs_per_node=8, override_max_procs_per_node=16, **_P)
    # allow_raise=False: 옛 실효 상한(16)보다 큰 값만 막는다 -- 새로 정하는 칸(노드: 옛 실효 = 기본 2)도
    with pytest.raises(PolicyRaiseForbidden):
        repo.upsert_policy("dsync", max_nodes=2, procs_per_node=8, override_max_procs_per_node=17, allow_raise=False, **_P)
    with pytest.raises(PolicyRaiseForbidden):
        repo.upsert_policy("dsync", max_nodes=2, procs_per_node=8, override_max_nodes=3, allow_raise=False, **_P)
    assert repo.get_policy("dsync")["override_max_procs_per_node"] == 16          # 롤백
    repo.upsert_policy("dsync", max_nodes=2, procs_per_node=8, override_max_procs_per_node=16, allow_raise=False, **_P)
    repo.upsert_policy("dsync", max_nodes=2, procs_per_node=8, override_max_procs_per_node=12, allow_raise=False, **_P)
    assert repo.get_policy("dsync")["override_max_procs_per_node"] == 12
    # 기본값을 옛 실효 상한 위로 올리는 것은 상한 올리기가 아니다(기본값 변경 -- 상한 칸은 NULL 로 접힌다)
    repo.upsert_policy("dsync", max_nodes=2, procs_per_node=32, allow_raise=False, **_P)
    assert repo.get_policy("dsync")["override_max_procs_per_node"] is None


def test_policy_upsert_raise_gate_without_a_row(db):
    # (dms-ssc 2026-12-15 이식 시험) 행이 없으면(밖에서 지운 행 -- 시드는 마이그레이션마다 WHERE NOT EXISTS 로 다시 넣는다) 옛
    # 실효 상한 = 새 기본값이다: 공유 토큰이 상한 칸을 실은 저장으로 행을 새로 만들어 기본값 위 상한을 박지 못한다. 상한 없는 생성은 된다.
    from dms.repositories.control import PolicyRaiseForbidden
    repo = ControlRepository(db)
    db.execute("DELETE FROM policies WHERE tool = 'dsync'")
    with pytest.raises(PolicyRaiseForbidden):
        repo.upsert_policy("dsync", max_nodes=2, procs_per_node=8, override_max_procs_per_node=16, allow_raise=False, **_P)
    with pytest.raises(PolicyRaiseForbidden):
        repo.upsert_policy("dsync", max_nodes=2, procs_per_node=8, override_max_nodes=3, allow_raise=False, **_P)
    assert repo.get_policy("dsync") is None                                         # 롤백 -- 행이 생기지 않았다
    repo.upsert_policy("dsync", max_nodes=2, procs_per_node=8, override_max_procs_per_node=8, allow_raise=False, **_P)
    assert repo.get_policy("dsync")["override_max_procs_per_node"] is None          # = 기본값 -> NULL(올리기 아님)


def test_pg_a_keep_save_waits_for_a_concurrent_raise_and_keeps_it(db):
    """잠근 행 병합의 실 경합(dms-ssc 2026-12-15 이식 시험, PostgreSQL 전용 -- sqlite 는 한 커넥션 RLock 이 트랜잭션을 통째로 줄
    세워 못 본다). 연결 A 가 상한을 32 로 올리는 저장을 하다 행을 잠근 채(감사 쓰기 직전) 멈추고, 연결 B 가 두 칸을 모르는 저장
    (키 부재 = 유지 -- 옛 포탈 탭)을 한다. B 가 A 의 잠금을 **기다렸다가** 커밋된 32 를 읽어 유지해야 한다. FOR UPDATE 가 빠지면 B 는
    잠금 전 NULL 을 읽고 A 뒤에 NULL 로 덮고, DELETE+INSERT 로 돌아가면 B 의 FOR UPDATE 가 「행 없음」을 읽어 INSERT 가 기본키
    충돌로 죽는다(ControlRepository.upsert_policy docstring 1·4). 아래 SQL 모양 시험(가짜 DB)이 못 보는 실제 직렬화를 본다."""
    if db.dialect != "postgresql":
        pytest.skip("PostgreSQL 전용(DMS_TEST_DB=postgresql)")
    import os
    import threading
    import time
    from dms.db import Database
    schema = db.query_one("SELECT current_schema() AS s")["s"]
    url = os.environ["DMS_TEST_PG_URL"]
    dsn = f"{url}{'&' if '?' in url else '?'}options=-csearch_path%3D{schema}"
    a = ControlRepository(db)
    b_db, watch = Database.connect(dsn), Database.connect(dsn)
    holding, release = threading.Event(), threading.Event()
    try:
        b = ControlRepository(b_db)
        a.upsert_policy("dsync", max_nodes=2, procs_per_node=8, override_max_procs_per_node=None, **_P)  # 상한 없음에서 시작
        assert a.get_policy("dsync")["override_max_procs_per_node"] is None
        b_pid = b_db.query_one("SELECT pg_backend_pid() AS p")["p"]
        real_audit = a._audit

        def held_audit(*args, **kwargs):                                             # A: 잠그고 UPDATE 한 뒤, 커밋 전에 멈춘다
            holding.set()
            release.wait(20)
            return real_audit(*args, **kwargs)
        a._audit = held_audit
        out = {}

        def run(name, fn):
            try:
                out[name] = fn()
            except Exception as exc:  # noqa: BLE001 -- 기본키 충돌(옛 DELETE+INSERT)도 결과로 본다
                out[name] = exc
        ta = threading.Thread(target=run, args=("a", lambda: a.upsert_policy(
            "dsync", max_nodes=2, procs_per_node=8, override_max_procs_per_node=32, **_P)))
        ta.start()
        assert holding.wait(20)
        tb = threading.Thread(target=run, args=("b", lambda: b.upsert_policy(
            "dsync", max_nodes=2, procs_per_node=8, **_P)))
        tb.start()
        deadline = time.monotonic() + 20
        while True:
            row = watch.query_one("SELECT wait_event_type AS w FROM pg_stat_activity WHERE pid = :p", {"p": b_pid})
            if row is not None and row["w"] == "Lock":
                break
            assert time.monotonic() < deadline, "B 가 A 의 행 잠금을 기다리지 않았다"
            time.sleep(0.05)
        release.set()
        ta.join(30)
        tb.join(30)
        assert out == {"a": None, "b": None}, out
        assert a.get_policy("dsync")["override_max_procs_per_node"] == 32
    finally:
        release.set()
        b_db._conn.close()
        watch._conn.close()


def test_policy_upsert_locks_the_row_and_updates_it_in_place_on_postgres():
    # 잠근 행 병합(2026-12-15): 키 부재 = 유지를 잠금 밖에서 병합하면 동시 PUT 둘이 서로의 상한을 지운다. PostgreSQL 에서
    # FOR UPDATE 로 읽고, 있던 행은 지우지 않고 UPDATE 한다 -- DELETE 하면 기다리던 쪽이 「행 없음」을 읽어 잠금이 무의미하다.
    # sqlite 시험 DB 로는 두 경로를 못 본다 -- 문장을 기록하는 가짜 DB 로 모양을 고정한다.
    import contextlib

    row = {"tool": "dsync", "max_nodes": 2, "procs_per_node": 8, "override_max_nodes": None,
           "override_max_procs_per_node": 32}

    class Rec:
        dialect = "postgresql"

        def __init__(self):
            self.calls = []

        def execute(self, sql, params=None):
            self.calls.append(sql)

        def query_one(self, sql, params=None):
            self.calls.append(sql)
            return dict(row)

        def transaction(self):
            self.calls.append("BEGIN")
            return contextlib.nullcontext()

    rec = Rec()
    ControlRepository(rec).upsert_policy("dsync", max_nodes=2, procs_per_node=8, **_P)
    assert rec.calls[0] == "BEGIN"
    assert "FROM policies" in rec.calls[1] and rec.calls[1].rstrip().endswith("FOR UPDATE")
    writes = [c for c in rec.calls if "DELETE" in c or "INSERT INTO policies" in c or "UPDATE policies" in c]
    assert len(writes) == 1 and "UPDATE policies SET" in writes[0]


def test_denylist_matching(db):
    repo = ControlRepository(db)
    repo.deny("requester", "Mallory", reason="incident", actor="admin")
    repo.deny("group", "blocked-team", reason=None, actor="admin")
    assert repo.is_denied(requester="mallory", owner="x") == "mallory"
    # group 행은 평가하지 않는다(k8s 신원 모드 -- LDAP 그룹이 없다). 행은 남아 목록·삭제로 정리한다.
    assert repo.is_denied(requester="blocked-team", owner="b") is None
    assert {r["subject_type"] for r in repo.list_denylist()} == {"requester", "group"}
    repo.allow("requester", "Mallory", actor="admin")
    assert repo.is_denied(requester="mallory", owner="x") is None
    repo.deny("owner", "Victim", reason=None, actor="admin")
    assert repo.is_denied(requester="a", owner="victim") == "victim"


def test_control_state_roundtrip(db):
    repo = ControlRepository(db)
    assert repo.control_state()["maintenance"] == 0
    repo.set_control_state(maintenance=True, drain=False, reason="upgrade", actor="admin")
    st = repo.control_state()
    assert st["maintenance"] == 1 and st["reason"] == "upgrade"


def test_lease_semantics(db):
    repo = ControlRepository(db)
    assert repo.try_acquire_lease("planner", "h1", 30, now_iso="2026-08-02T10:00:00Z")
    assert not repo.try_acquire_lease("planner", "h2", 30, now_iso="2026-08-02T10:00:10Z")
    assert repo.try_acquire_lease("planner", "h1", 30, now_iso="2026-08-02T10:00:10Z")
    assert repo.try_acquire_lease("planner", "h2", 30, now_iso="2026-08-02T10:00:41Z")


def test_denylist_case_insensitive_write_paths(db):
    repo = ControlRepository(db)
    repo.deny("requester", "Mallory", reason="incident", actor="admin")
    repo.deny("requester", "MALLORY", reason="dup", actor="admin")  # 케이스 다른 중복 — 1행 유지
    rows = db.query("SELECT subject FROM identity_denylist WHERE subject_type = 'requester'")
    assert rows == [{"subject": "mallory"}]
    repo.allow("requester", "mAlLoRy", actor="admin")  # 케이스 달라도 삭제됨
    assert repo.is_denied(requester="Mallory", owner="x") is None


def test_denylist_legacy_padded_rows_still_match_and_blank_rows_match_nothing(db):
    # 2026-11-11: deny 가 strip 하기 전에 저장된 「alice 」 행은 화면에 보이는 대로 alice 를 막는다. 공백만인 옛 행은 빈 이름과
    # 맞추지 않는다. 해제(allow)는 원문 그대로 지운다 -- 목록이 돌려준 원문으로 지울 수 있어야 한다.
    db.execute("""INSERT INTO identity_denylist (subject_type, subject, reason, created_by, created_at)
                  VALUES ('requester', 'alice ', NULL, 'a', 't'), ('owner', '  ', NULL, 'a', 't')""")
    repo = ControlRepository(db)
    assert repo.is_denied(requester="alice", owner="x") == "alice "
    assert repo.is_denied(requester="bob", owner="") is None
    repo.allow("requester", "alice ", actor="admin")
    assert repo.is_denied(requester="alice", owner="x") is None
    with pytest.raises(DomainValidationError) as e:
        repo.deny("owner", " \t", reason=None, actor="admin")
    assert e.value.reason_code == "denylist_subject_empty"
    assert repo.deny("owner", "  Carol ", reason=None, actor="admin") == "carol"


def test_audit_entries_returns_latest_first(db):
    repo = ControlRepository(db)
    repo.deny("requester", "u1", reason=None, actor="admin")
    repo.set_control_state(maintenance=True, drain=False, reason="r", actor="admin")
    entries = repo.audit_entries(limit=10)
    assert [e["mutation_class"] for e in entries[:2]] == ["control_state", "denylist"]
    assert repo.audit_entries(limit=1)[0]["mutation_class"] == "control_state"


def test_audit_entries_pages_backwards_with_a_keyset_cursor(db):
    # 무한 스크롤(2026-09-30): before = 이전 쪽 마지막 id. 쪽 사이에 새 기록이 끼어도 다음 쪽은
    # 그 커서보다 오래된 것만이라 중복·누락이 없다(offset 이면 한 칸 밀려 중복이 난다).
    repo = ControlRepository(db)
    for i in range(5):
        repo.deny("requester", f"u{i}", reason=None, actor="admin")
    first = repo.audit_entries(limit=2)
    assert [e["target_key"] for e in first] == ["requester:u4", "requester:u3"]
    repo.deny("requester", "late", reason=None, actor="admin")          # 쪽 사이에 새 기록
    second = repo.audit_entries(limit=2, before=first[-1]["id"])
    third = repo.audit_entries(limit=2, before=second[-1]["id"])
    assert [e["target_key"] for e in second + third] == [
        "requester:u2", "requester:u1", "requester:u0"]                # 이어짐, 겹침·누락 없음
    assert repo.audit_entries(limit=2, before=third[-1]["id"]) == []   # 끝


def test_set_artifact_base_touches_only_its_column(db):
    # 설계 §2.1: set_control_state 의 UPDATE 는 build_node_name = :bn 을 무조건
    # 쓴다 -- 인자를 생략한 호출이 기존 값을 조용히 NULL 로 지우는 함정이다(지금은
    # 라우트가 항상 넘겨 잠복). 같은 UPDATE 에 컬럼을 얹으면 그 함정이 복제되므로,
    # 전용 UPDATE 는 자기 컬럼 밖을 만질 수 없어야 한다.
    repo = ControlRepository(db)
    repo.set_control_state(maintenance=True, drain=False, reason="r",
                           build_node_name=None, actor="admin")
    repo.set_artifact_base("file:///new/base", actor="admin")
    st = repo.control_state()
    assert st["artifact_base_uri"] == "file:///new/base"
    assert st["maintenance"] == 1 and st["reason"] == "r"   # 다른 컬럼 무변경
    # 반대 방향: set_control_state 재호출이 artifact_base_uri 를 지우지 않는다
    repo.set_control_state(maintenance=False, drain=False, reason=None, actor="admin")
    assert repo.control_state()["artifact_base_uri"] == "file:///new/base"


def test_set_artifact_base_audits_forced_and_affected_jobs(db):
    # force 통과는 감사에 반드시 남는다(설계 §2.3) -- "이 잡들의 아티팩트·로그
    # 열람이 깨진다"는 사실이 나중에 추적 가능해야 한다.
    repo = ControlRepository(db)
    repo.set_artifact_base("file:///new/base", actor="ops", forced=True,
                           affected_jobs=3)
    entry = repo.audit_entries(limit=1)[0]
    assert entry["mutation_class"] == "artifact_base"
    assert entry["actor"] == "ops"
    after = json.loads(entry["after_state"])
    assert after == {"artifact_base_uri": "file:///new/base", "forced": True,
                     "affected_jobs": 3}


def test_set_artifact_base_check_writes_check_columns_only(db):
    # 컨트롤러 관점 검증(설계 §2.4c)은 주기 기록이다 -- 운영자 변경 표시
    # (changed_by/changed_at)나 감사 로그를 오염시키면 안 된다.
    repo = ControlRepository(db)
    repo.set_artifact_base_check(uri="file:///x", ok=False,
                                 reason="artifact_base_missing",
                                 now_iso="2026-08-10T00:00:00Z")
    st = repo.control_state()
    assert st["artifact_base_check_uri"] == "file:///x"
    assert st["artifact_base_check_ok"] == 0
    assert st["artifact_base_check_reason"] == "artifact_base_missing"
    assert st["artifact_base_check_at"] == "2026-08-10T00:00:00Z"
    assert st["changed_by"] is None
    assert repo.audit_entries(limit=10) == []   # 감사 없음(주기 기록)
