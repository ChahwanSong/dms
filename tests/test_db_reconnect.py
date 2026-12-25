"""슬라이스 22: Database 재연결(설계 §2.1/§2.2).

실 PG 하니스가 없는 저장소다(tests/test_migrations.py 의 _FakeDb 선례). 게다가
venv 에 psycopg 자체가 없다(ModuleNotFoundError 실측) -- 죽음 판정의 isinstance
게이트를 통과시키려면 psycopg 예외 계층의 페이크 **모듈**을 sys.modules 에
주입해 db.py 의 lazy `import psycopg` 를 가로채야 한다(선택이 아니라 필수).
커넥션 대역은 "전송 실패 + closed=True"(pgconn status BAD)를 스크립트한다 --
이번 사건 계열(이미 죽은 커넥션에 전송 시도 -> 즉시 실패)의 최소 재현이다.
sqlite 는 실 DB 로 "재연결이 **없는지**"를 고정한다(§2.1: OperationalError 가
문법 오류를 포함해 죽음 신호로 쓸 수 없고, in-process 라 죽음 모드도 없다)."""
import sqlite3
import sys
import types

import pytest

from dms.db import DB_CONNECT_TIMEOUT_SECONDS, Database


# psycopg 3 예외 계층의 최소 대역(3.3.4 실증 §1-3: Operational/Programming 은
# DatabaseError 하위, InterfaceError 는 Error 직속). DiskFull 도 OperationalError
# 하위라는 함정이 "클래스 + closed 이중 게이트"의 존재 이유다.
class FakePsycopgError(Exception):
    pass


class FakeInterfaceError(FakePsycopgError):
    pass


class FakeDatabaseError(FakePsycopgError):
    pass


class FakeOperationalError(FakeDatabaseError):
    pass


class FakeProgrammingError(FakeDatabaseError):
    pass


# psycopg.errors.FeatureNotSupported(SQLSTATE 0A000) -- NotSupportedError 계열이라
# Operational/Interface 게이트 밖이고 커넥션도 closed 가 아니다(2026-09-09 실사고).
class FakeFeatureNotSupported(FakeDatabaseError):
    pass


def _fake_psycopg_module():
    mod = types.ModuleType("psycopg")
    mod.Error = FakePsycopgError
    mod.InterfaceError = FakeInterfaceError
    mod.DatabaseError = FakeDatabaseError
    mod.OperationalError = FakeOperationalError
    mod.ProgrammingError = FakeProgrammingError
    mod.errors = types.SimpleNamespace(FeatureNotSupported=FakeFeatureNotSupported)
    return mod


class _Cursor:
    def __init__(self, rows=()):
        self._rows = list(rows)

    def fetchall(self):
        return self._rows


class _FakePgConn:
    """psycopg Connection 대역. fail_on 의 부분문자열을 담은 SQL 을 만나면 그
    항목을 소진하고 예외를 던진 뒤 closed=True 로 넘어간다(mark_closed=False 면
    DiskFull 처럼 "살아있는 커넥션의 서버 오류"가 된다). executed 가 재시도
    횟수의 증거, raised 가 원 예외 보존(identity) 검증의 증거다."""

    def __init__(self, fail_on=(), exc=None, mark_closed=True, rows=()):
        self.executed = []
        self.raised = []
        self.closed = False
        self.close_calls = 0
        self.fail_on = list(fail_on)
        self._exc = exc or (lambda: FakeOperationalError("connection lost"))
        self._mark_closed = mark_closed
        self._rows = rows

    def execute(self, sql, params=None):
        self.executed.append(sql)
        for i, mark in enumerate(self.fail_on):
            if mark in sql:
                del self.fail_on[i]
                if self._mark_closed:
                    self.closed = True
                error = self._exc()
                self.raised.append(error)
                raise error
        return _Cursor(self._rows)

    def close(self):
        self.close_calls += 1
        self.closed = True


def _pg_db(monkeypatch, conn, next_conns=()):
    """직접 생성 + _url 부여 + _open 을 대역 팩토리로 치환한 postgresql Database.
    재연결이 일어나면 next_conns 에서 차례로 새 커넥션을 꺼내 쓴다."""
    monkeypatch.setitem(sys.modules, "psycopg", _fake_psycopg_module())
    db = Database(conn, "postgresql")
    db._url = "postgresql://test-only"
    pool = iter(next_conns)
    monkeypatch.setattr(Database, "_open",
                        staticmethod(lambda url: (next(pool), "postgresql")))
    return db


# ---- §2.2 단독 문장: 재연결 + 정확히 1회 재시도 ----

def test_connect_stores_the_url_for_reconnection(tmp_path):
    # 현행 connect() 는 URL 을 버려서 재연결 자체가 불가능했다(§1-1) -- 보관이
    # 이 슬라이스 전체의 선행 조건이다.
    url = f"sqlite:///{tmp_path}/t.db"
    assert Database.connect(url)._url == url


def test_dead_connection_standalone_execute_reconnects_and_retries_once(monkeypatch):
    old = _FakePgConn(fail_on=["INSERT"])
    new = _FakePgConn()
    db = _pg_db(monkeypatch, old, [new])
    db.execute("INSERT INTO t (a) VALUES (:a)", {"a": 1})
    assert old.executed == ["INSERT INTO t (a) VALUES (%(a)s)"]   # 원 시도 1회
    assert new.executed == ["INSERT INTO t (a) VALUES (%(a)s)"]   # 같은 문장 재시도 1회
    assert old.close_calls == 1          # 구 커넥션은 close 시도된다
    assert db.reconnect_count == 1
    assert db.last_reconnect_at is not None


def test_query_reconnects_through_the_same_single_helper(monkeypatch):
    # execute/query 가 _run 한 곳으로 모였는지(§2.2) -- 한쪽만 재연결되면 다른
    # 쪽이 사건을 재현한다.
    old = _FakePgConn(fail_on=["SELECT"])
    new = _FakePgConn(rows=[{"x": 1}])
    db = _pg_db(monkeypatch, old, [new])
    assert db.query("SELECT 1 AS x") == [{"x": 1}]
    assert db.reconnect_count == 1


def test_interface_error_with_closed_connection_also_counts_as_death(monkeypatch):
    # InterfaceError 는 Error 직속(§1-3) -- Operational 만 잡으면 이 절반을 놓친다.
    old = _FakePgConn(fail_on=["SELECT"],
                      exc=lambda: FakeInterfaceError("connection is closed"))
    new = _FakePgConn(rows=[{"x": 1}])
    db = _pg_db(monkeypatch, old, [new])
    assert db.query("SELECT 1 AS x") == [{"x": 1}]
    assert db.reconnect_count == 1


def test_retry_failure_propagates_and_stops_at_exactly_two_attempts(monkeypatch):
    # 재시도 1회·백오프 없음(§2.2): RLock 이 전 스레드를 직렬화하므로 락 안
    # 대기는 API 전체 정지다. 지속 장애는 readyz 503 + 자기 종료(§2.4)의 몫이다.
    old = _FakePgConn(fail_on=["SELECT"])
    new = _FakePgConn(fail_on=["SELECT"])   # 재연결 후에도 죽는 지속 장애
    db = _pg_db(monkeypatch, old, [new])
    with pytest.raises(FakeOperationalError):
        db.query("SELECT 1 AS x")
    assert len(old.executed) == 1 and len(new.executed) == 1   # 1+1, 루프 없음
    assert db.reconnect_count == 1   # 재연결은 성공했고, 재시도 실패가 그대로 전파됐다


def test_operational_error_on_a_live_connection_is_not_retried(monkeypatch):
    # DiskFull·ConnectionTimeout·AdminShutdown 은 전부 OperationalError 하위다
    # (§1-3) -- closed 게이트가 없으면 디스크 가득참까지 재시도한다.
    conn = _FakePgConn(fail_on=["INSERT"], mark_closed=False)
    db = _pg_db(monkeypatch, conn, [])
    with pytest.raises(FakeOperationalError):
        db.execute("INSERT INTO t (a) VALUES (1)")
    assert len(conn.executed) == 1
    assert db.reconnect_count == 0


def test_stale_cached_plan_on_a_live_connection_reconnects_and_retries(monkeypatch):
    # 2026-09-09 실사고: 다른 파드의 migrate 가 control_state 에 컬럼을 더한 뒤 옛
    # 파드의 준비된 `SELECT *` 가 "cached plan must not change result type" 으로
    # 영원히 실패했다(커넥션은 살아 있음). 재연결(빈 캐시)이 처방이고, 같은 문장을
    # 새 커넥션에서 1회 재시도해 성공해야 한다.
    old = _FakePgConn(fail_on=["SELECT"], mark_closed=False,
                      exc=lambda: FakeFeatureNotSupported(
                          "cached plan must not change result type"))
    new = _FakePgConn(rows=[{"id": 1}])
    db = _pg_db(monkeypatch, old, [new])
    assert db.query("SELECT * FROM control_state WHERE id = 1") == [{"id": 1}]
    assert db.reconnect_count == 1
    assert old.close_calls == 1 and len(new.executed) == 1


def test_other_feature_not_supported_errors_are_not_retried(monkeypatch):
    # 같은 클래스라도 캐시 플랜 문구가 아니면(진짜 미지원 기능) 재연결하지 않는다.
    conn = _FakePgConn(fail_on=["SELECT"], mark_closed=False,
                       exc=lambda: FakeFeatureNotSupported("not implemented"))
    db = _pg_db(monkeypatch, conn, [])
    with pytest.raises(FakeFeatureNotSupported):
        db.query("SELECT 1")
    assert db.reconnect_count == 0


def test_programming_error_is_not_retried_even_when_closed(monkeypatch):
    # 문법 오류는 ProgrammingError 계열(§1-3) -- 클래스 게이트가 거른다. closed
    # 여도 마찬가지: 죽음 판정은 두 게이트의 교집합이다.
    conn = _FakePgConn(fail_on=["SELEC"],
                       exc=lambda: FakeProgrammingError("syntax error"))
    db = _pg_db(monkeypatch, conn, [])
    with pytest.raises(FakeProgrammingError):
        db.execute("SELEC 1")
    assert db.reconnect_count == 0


def test_directly_constructed_database_never_reconnects(monkeypatch):
    # connect() 를 거치지 않은 인스턴스(_url=None, 테스트 더블 관례)는 재연결
    # 재료가 없다 -- 죽음 처리 없이 원 예외 전파가 계약이다.
    monkeypatch.setitem(sys.modules, "psycopg", _fake_psycopg_module())
    conn = _FakePgConn(fail_on=["SELECT"])
    db = Database(conn, "postgresql")
    with pytest.raises(FakeOperationalError):
        db.query("SELECT 1")
    assert db.reconnect_count == 0


def test_reconnect_failure_propagates_the_original_exception_chained(monkeypatch):
    # §4: DB 가 완전히 죽어 재연결도 안 되면 -- 원 예외가 주인공이고 재연결
    # 실패는 __cause__ 로만 남는다. readyz 는 어느 쪽이든 503 으로 정직하다.
    monkeypatch.setitem(sys.modules, "psycopg", _fake_psycopg_module())
    conn = _FakePgConn(fail_on=["SELECT"])
    db = Database(conn, "postgresql")
    db._url = "postgresql://test-only"

    def down(url):
        raise RuntimeError("pg still down")

    monkeypatch.setattr(Database, "_open", staticmethod(down))
    with pytest.raises(FakeOperationalError) as e:
        db.query("SELECT 1")
    assert e.value is conn.raised[-1]                     # 원 예외 보존
    assert isinstance(e.value.__cause__, RuntimeError)    # 재연결 실패는 chain 으로
    assert db.reconnect_count == 0


def test_reconnect_leaves_a_stderr_line(monkeypatch, capsys):
    # §2.6: 조용한 재연결 금지 -- "DB 가 자주 끊긴다"는 상류 문제가 숨는다.
    # kubectl logs 가 1차 창구다.
    old = _FakePgConn(fail_on=["SELECT"])
    db = _pg_db(monkeypatch, old, [_FakePgConn()])
    db.query("SELECT 1 AS x")
    err = capsys.readouterr().err
    assert "db reconnected dialect=postgresql cause=FakeOperationalError" in err
    assert "count=1" in err


def test_on_reconnect_hook_fires_once_and_hook_errors_are_harmless(monkeypatch):
    # §2.6 훅(Task 3 이 record_event 를 단다). record_event 는 예외를 안 올리는
    # 계약이지만, 훅이 어긴다 해도 재연결 성공을 뒤집으면 안 된다(관측 < 복구).
    old = _FakePgConn(fail_on=["INSERT"])
    db = _pg_db(monkeypatch, old, [_FakePgConn()])
    calls = []

    def hook():
        calls.append(1)
        raise RuntimeError("hook boom")

    db.on_reconnect = hook
    db.execute("INSERT INTO t (a) VALUES (1)")
    assert calls == [1]
    assert db.reconnect_count == 1


# ---- §2.1 sqlite: 재연결 없음(완전 무변경)이 계약 ----

def test_sqlite_closed_connection_error_propagates_without_reconnect(tmp_path):
    # sqlite 죽음 재현 경로: conn.close() 후 사용 -> ProgrammingError("Cannot
    # operate on a closed database", 3.45.1 실증 §1-4). 이는 코드 버그다 --
    # 재연결로 숨기지 않고 전파한다.
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    db._conn.close()
    with pytest.raises(sqlite3.ProgrammingError):
        db.execute("SELECT 1")
    assert db.reconnect_count == 0


def test_sqlite_syntax_error_propagates_without_reconnect(tmp_path):
    # sqlite3.OperationalError 는 문법 오류를 포함한다(§1-4) -- 죽음 신호로 쓸
    # 수 없다. 재시도 없이 그대로 전파가 계약이다.
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    with pytest.raises(sqlite3.OperationalError):
        db.execute("SELEC 1")
    assert db.reconnect_count == 0


# ---- §2.3 트랜잭션 경계: BEGIN 이후는 절대 재시도하지 않는다 ----

def test_death_after_yield_is_never_retried_and_preserves_the_original_exception(monkeypatch):
    old = _FakePgConn(fail_on=["UPDATE"])
    new = _FakePgConn()
    db = _pg_db(monkeypatch, old, [new])
    with pytest.raises(FakeOperationalError) as e:
        with db.transaction():
            db.execute("UPDATE t SET a = 1")
    assert e.value is old.raised[-1]   # 원 예외 "그 객체"가 보존된다
    # 죽은 문장은 구 커넥션에서 1회만 시도됐고 새 커넥션에서 재실행되지 않았다 --
    # 서버는 BEGIN 이후 문장들을 커넥션 소멸과 함께 폐기했으므로, 재실행은
    # 부분 적용을 "만들어내는" 동작이다(§2.3).
    assert old.executed == ["BEGIN", "UPDATE t SET a = 1"]
    assert not any("UPDATE" in sql for sql in new.executed)
    # 죽은 커넥션에 ROLLBACK 을 또 치지 않는다 -- 새 OperationalError 가 원
    # 예외를 가리는 현행 버그(§1-2)의 수정점. 서버는 커넥션 소멸 시점에
    # 트랜잭션을 폐기하므로 생략이 PG 의미론상 안전하다.
    assert not any("ROLLBACK" in sql for sql in old.executed)
    # 재연결은 됐다 -- 달라지는 건 "그 다음" 호출이 성공한다는 것뿐이다.
    assert db.reconnect_count == 1
    db.execute("INSERT INTO t (a) VALUES (1)")
    assert new.executed == ["INSERT INTO t (a) VALUES (1)"]


def test_begin_death_is_retried_once_and_the_transaction_proceeds(monkeypatch):
    # BEGIN(yield 전)은 아직 아무것도 적용하지 않았다 -- 유일한 재시도 허용
    # 지점(§2.3). 컨트롤러 리스 획득이 정확히 여기서 죽는다(§2.5).
    old = _FakePgConn(fail_on=["BEGIN"])
    new = _FakePgConn()
    db = _pg_db(monkeypatch, old, [new])
    with db.transaction():
        db.execute("INSERT INTO t (a) VALUES (1)")
    assert old.executed == ["BEGIN"]
    assert new.executed == ["BEGIN", "INSERT INTO t (a) VALUES (1)", "COMMIT"]
    assert db.reconnect_count == 1


def test_live_connection_error_inside_transaction_still_rolls_back(monkeypatch):
    # 살아있는 커넥션의 업무 예외(제약 위반류)는 현행 유지(§4): ROLLBACK 후 전파.
    conn = _FakePgConn()
    db = _pg_db(monkeypatch, conn, [])
    with pytest.raises(RuntimeError):
        with db.transaction():
            db.execute("INSERT INTO t (a) VALUES (1)")
            raise RuntimeError("business rule")
    assert conn.executed == ["BEGIN", "INSERT INTO t (a) VALUES (1)", "ROLLBACK"]
    assert db.reconnect_count == 0


def test_commit_death_is_not_retried_on_the_new_connection(monkeypatch):
    # COMMIT 재시도는 유실을 성공으로 위장한다: 서버가 트랜잭션을 폐기한 뒤 새
    # 커넥션의 COMMIT 은 빈 트랜잭션의 no-op "성공"이다(§2.3 yield 이후 금지의
    # 극단). 정직하게 던지고, 다음 호출자를 위한 재연결만 한다.
    old = _FakePgConn(fail_on=["COMMIT"])
    new = _FakePgConn()
    db = _pg_db(monkeypatch, old, [new])
    with pytest.raises(FakeOperationalError):
        with db.transaction():
            db.execute("INSERT INTO t (a) VALUES (1)")
    assert old.executed == ["BEGIN", "INSERT INTO t (a) VALUES (1)", "COMMIT"]
    assert new.executed == []            # 새 커넥션엔 아무것도 다시 치지 않았다
    assert db.reconnect_count == 1


def test_txn_depth_is_restored_so_the_next_standalone_statement_can_retry(monkeypatch):
    # 실패한 트랜잭션이 깊이 카운터를 새면(leak) 이후 모든 단독 문장이 "트랜잭션
    # 안"으로 오판돼 재연결이 영구히 꺼진다 -- 복원을 행동으로 고정한다.
    old = _FakePgConn(fail_on=["UPDATE"])
    new = _FakePgConn(fail_on=["INSERT"])
    newer = _FakePgConn()
    db = _pg_db(monkeypatch, old, [new, newer])
    with pytest.raises(FakeOperationalError):
        with db.transaction():
            db.execute("UPDATE t SET a = 1")
    db.execute("INSERT INTO t (a) VALUES (1)")   # 깊이 0 복원 -> 재시도가 산다
    assert newer.executed == ["INSERT INTO t (a) VALUES (1)"]
    assert db.reconnect_count == 2


# ---- §2.6 영속 흔적: events db_reconnected (훅 배선) ----

def test_wire_reconnect_event_writes_a_db_reconnected_event(db):
    # "얼마나 자주 끊기는가"를 SQL 로 셀 수 있는 유일한 영속 흔적(§2.6). 새
    # 테이블·새 사유 코드 없이 기존 events + 기존 retention 을 그대로 쓴다.
    # record_event 는 절대 예외를 올리지 않으므로(observability 계약) 재연결
    # 직후 재실패에도 안전하다.
    from dms.repositories import Repositories
    from dms.wiring import wire_reconnect_event
    wire_reconnect_event(db, Repositories(db))
    db.reconnect_count = 3           # 메시지가 카운터·방언을 나르는지까지 본다
    db.on_reconnect()
    row = db.query_one(
        "SELECT component, severity, event_type, message FROM events")
    assert row == {"component": "db", "severity": "warning",
                   "event_type": "db_reconnected", "message": f"dialect={db.dialect} count=3"}


# ---- 연결 타임아웃: 자기 종료 장치가 실제로 발화하게 만드는 전제 ----

def test_postgres_connect_uses_a_bounded_connect_timeout(monkeypatch):
    # 슬라이스 22 실증이 찾은 결함: connect 에 타임아웃이 없으면 psycopg 가 내부
    # 재시도로 오래 매달리고, 단일 커넥션 RLock 뒤라 readyz 핸들러가 락을 쥔 채
    # 응답을 못 한다 -- 프로브가 503 대신 **타임아웃**하므로 연속 실패 카운터가
    # except 분기에 도달하지 못하고 자기 종료(§2.4)가 영원히 발화하지 않는다.
    # 라이브에서 실제로 관측했다(probe context deadline exceeded x35 over 11m).
    # 유한 타임아웃이 그 사슬의 첫 고리를 끊는다.
    seen = {}
    mod = _fake_psycopg_module()

    def connect(url, **kw):
        seen["url"] = url
        seen["kw"] = kw
        return _FakePgConn()

    mod.connect = connect
    mod.rows = types.SimpleNamespace(dict_row=object())
    monkeypatch.setitem(sys.modules, "psycopg", mod)
    monkeypatch.setitem(sys.modules, "psycopg.rows", mod.rows)
    Database._open("postgresql://u@h/db")
    assert seen["kw"]["connect_timeout"] == DB_CONNECT_TIMEOUT_SECONDS
    assert DB_CONNECT_TIMEOUT_SECONDS > 0


def test_connect_timeout_is_not_overridden_when_the_url_sets_one(monkeypatch):
    # 운영자가 URL 로 명시했으면 그 값이 이긴다 -- 우리 기본값이 조용히 덮으면
    # 튜닝이 안 먹는다.
    seen = {}
    mod = _fake_psycopg_module()
    mod.connect = lambda url, **kw: (seen.update(kw), _FakePgConn())[1]
    mod.rows = types.SimpleNamespace(dict_row=object())
    monkeypatch.setitem(sys.modules, "psycopg", mod)
    monkeypatch.setitem(sys.modules, "psycopg.rows", mod.rows)
    Database._open("postgresql://u@h/db?connect_timeout=30")
    assert "connect_timeout" not in seen


# ---- 세션 JIT 끄기: 추정 비용이 부푼 OLTP 문장이 JIT 컴파일로 수 초를 쓰지 않게 ----

def _open_with(monkeypatch, url, conn=None):
    seen = {"conn": conn or _FakePgConn()}
    mod = _fake_psycopg_module()
    mod.connect = lambda u, **kw: (seen.update(url=u, kw=kw), seen["conn"])[1]
    mod.rows = types.SimpleNamespace(dict_row=object())
    monkeypatch.setitem(sys.modules, "psycopg", mod)
    monkeypatch.setitem(sys.modules, "psycopg.rows", mod.rows)
    Database._open(url)
    return seen


def test_postgres_connect_turns_session_jit_off(monkeypatch):
    # 2026-10-11 검증 지적: PG 기본 jit=on 에서 작업 목록의 배치 요약(배치당 UNION ALL 갈래 하나)이 한 쪽에 큰 배치 50개가
    # 섞이자 추정 비용이 jit_inline/optimize_above_cost(500k)를 넘어 GET 한 번이 5.7초였고(끄면 222ms), 단일 커넥션 RLock
    # 뒤의 /readyz 가 5.5초를 기다려 readinessProbe(1초)가 실패했다. 연결 직후 SET 으로 끈다(autocommit 세션 유지).
    seen = _open_with(monkeypatch, "postgresql://u@h/db")
    assert seen["conn"].executed == ["SET jit = off"]
    # 시작 옵션은 쓰지 않는다 -- PG 10 이하·풀러에서 모든 연결을 FATAL 로 실패시킨다(성능 조정이 제어면을 세우면 안 된다).
    assert "options" not in seen["kw"]
    assert seen["url"] == "postgresql://u@h/db"          # URL 은 건드리지 않는다


def test_session_jit_set_failure_keeps_the_connection(monkeypatch):
    # jit GUC 가 없는 서버(PostgreSQL 10 이하: unrecognized configuration parameter)나 풀러·권한으로 SET 이 실패해도
    # 연결은 그대로 쓴다(best-effort) -- 예외가 _open 밖으로 새지 않는다.
    conn = _FakePgConn(fail_on=["SET jit"], mark_closed=False)
    seen = _open_with(monkeypatch, "postgresql://u@h/db", conn=conn)
    assert seen["conn"] is conn and conn.closed is False and len(conn.raised) == 1


def test_session_jit_off_is_reapplied_on_reconnect(monkeypatch):
    # 재연결은 _open 을 다시 탄다 -- 새 커넥션만 JIT 가 켜진 채로 남지 않는다.
    conns = []

    def connect(u, **kw):
        conns.append(_FakePgConn(fail_on=["boom"] if not conns else []))
        return conns[-1]
    mod = _fake_psycopg_module()
    mod.connect = connect
    mod.rows = types.SimpleNamespace(dict_row=object())
    monkeypatch.setitem(sys.modules, "psycopg", mod)
    monkeypatch.setitem(sys.modules, "psycopg.rows", mod.rows)
    db = Database.connect("postgresql://u@h/db")
    db.execute("SELECT boom")                            # 죽음 → 재연결 → 1회 재시도
    assert db.reconnect_count == 1
    assert [c.executed[0] for c in conns] == ["SET jit = off", "SET jit = off"]


def test_url_jit_setting_wins_and_other_options_are_untouched(monkeypatch):
    # 운영자가 URL options 로 jit 를 직접 정했으면(켜기·튜닝 포함) 그 값이 이긴다 -- SET 으로 덮지 않는다.
    for url in ("postgresql://u@h/db?options=-c%20jit%3Don",
                "postgresql://u@h/db?options=-c%20jit_above_cost%3D1000000"):
        seen = _open_with(monkeypatch, url)
        assert seen["conn"].executed == [] and "options" not in seen["kw"], url
    # 다른 options 는 libpq 가 URL 그대로 쓴다(kwargs 로 덮지 않는다) + JIT 는 SET 으로 끈다.
    for url in ("postgresql://u@h/db?sslmode=require&options=-c%20search_path%3Ddms",
                "postgresql://u@h/db?options=-c%20application_name%3Dmyjit%3D1",
                "postgresql://u@h/db?options="):
        seen = _open_with(monkeypatch, url)
        assert seen["conn"].executed == ["SET jit = off"] and "options" not in seen["kw"], url


def test_sqlite_connect_is_untouched_by_the_session_jit_option(tmp_path):
    db = Database.connect(f"sqlite:///{tmp_path / 'x.db'}")
    assert db.dialect == "sqlite"
    assert db.query_one("SELECT 1 AS one") == {"one": 1}
