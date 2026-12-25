"""단일 DB 접근 계층. SQL은 named param(:name)으로 쓰고 방언 차이는 여기서 흡수한다."""
import json
import re
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote, urlsplit

# :name → %(name)s(psycopg). 작은따옴표 문자열 리터럴('…', '' 이스케이프 포함)은 통째로 건너뛴다 -- 리터럴 안의 콜론
# ('v1:sealed', 'sha256:…')을 자리표시자로 바꾸면 PostgreSQL 에서만 「query parameter missing」으로 터진다(2026-10-26 PG
# 실행에서 테스트의 날 SQL 로 드러남; 제품 SQL 엔 아직 없다). `::type` 캐스트는 앞 콜론 덕에 그대로다.
_NAMED = re.compile(r"('(?:[^']|'')*')|(?<!:):([A-Za-z_][A-Za-z0-9_]*)")

_STALE_PLAN_TEXT = "cached plan must not change result type"


def _is_stale_plan_error(psycopg, exc) -> bool:
    """PostgreSQL 0A000: 스키마 변경으로 준비된 문장의 결과 형이 바뀐 경우
    (psycopg.errors.FeatureNotSupported). 대역 모듈에 errors 가 없으면 False."""
    errors = getattr(psycopg, "errors", None)
    cls = getattr(errors, "FeatureNotSupported", None)
    return cls is not None and isinstance(exc, cls) and _STALE_PLAN_TEXT in str(exc)

# PostgreSQL 접속 시도의 상한(초). 슬라이스 22 실증(2026-08-11)이 찾은 결함:
# 타임아웃이 없으면 libpq 가 TCP 재시도로 수 분씩 매달리고, 단일 커넥션 RLock
# 뒤라 /readyz 핸들러가 락을 쥔 채 응답을 못 한다 -- kubelet 프로브가 503 대신
# **타임아웃**하므로 연속 실패 카운터가 except 분기에 닿지 못하고 자기 종료
# (§2.4)가 영원히 발화하지 않는다(실측: probe context deadline exceeded, 11분간
# 35회). 5초는 프로브 주기(10s)보다 짧아 매 프로브가 반드시 503 으로 끝나게
# 만드는 값이다 -- 이 값을 10 이상으로 올리면 그 성질이 깨진다.
DB_CONNECT_TIMEOUT_SECONDS = 5

# PostgreSQL 세션의 JIT 를 끈다(2026-10-11 검증 지적). PG 기본값은 jit=on 이고(테스트베드 PGDG 17), 문장의 추정 비용이
# jit_above_cost(100k)를 넘으면 실행 전에 LLVM 컴파일이, jit_inline/optimize_above_cost(500k)를 넘으면 인라인·최적화까지
# 붙어 **문장 하나에 수 초**가 든다. DMS 쿼리는 전부 OLTP(짧은 인덱스 조회)라 JIT 가 이득인 곳이 없는데, 추정 비용은 실제
# 크기와 무관하게 부푼다 -- 실측: 작업 목록의 배치 요약(BatchesRepository.list_summaries, 배치당 UNION ALL 갈래 하나 ~11k)이
# 한 쪽에 큰 배치 50개가 섞이자 JIT 로 GET 한 번이 5.7초(끄면 222ms), 그동안 단일 커넥션 RLock 뒤의 /readyz 가 5.5초를
# 기다려 readinessProbe(1초)가 실패했다. 연결을 연 **직후 SET** 으로 끈다(autocommit 세션이라 세션 내내 유지): 재연결
# (_open 공용)에도 다시 걸리고, API·컨트롤러가 같은 Database 를 쓰므로 둘 다 적용된다. 시작 옵션(-c jit=off)이 아니라 SET
# 인 이유: 시작 옵션은 jit GUC 가 없는 서버(PostgreSQL 10 이하)나 시작 파라미터를 거부하는 풀러(PgBouncer)에서 **모든
# 연결**을 FATAL 로 실패시킨다 -- 성능 조정 하나가 제어면 전체를 세우면 안 된다. SET 은 실패해도 삼키고 그 연결을 그대로
# 쓴다(best-effort; autocommit 이라 실패한 SET 이 세션을 오염시키지 않는다). URL 의 options 가 jit 를 이미 말하면 건드리지
# 않는다(connect_timeout 과 같은 규칙 -- 운영자 튜닝을 조용히 덮지 않는다).
_SESSION_JIT_OFF_SQL = "SET jit = off"


def _url_sets_jit(url: str) -> bool:
    """URL 의 options 에 jit 관련 설정(jit·jit_*)이 있는가 -- 있으면 운영자 값이 이긴다(SET 하지 않는다)."""
    for pair in urlsplit(url).query.split("&"):
        key, sep, value = pair.partition("=")
        # libpq URI 는 퍼센트 인코딩만 푼다('+' 는 그대로 -- unquote_plus 가 아니다)
        if sep and unquote(key) == "options" and re.search(r"(?:^|[\s-])-?(?:c\s*)?jit(?:_[a-z_]+)?\s*=", unquote(value)):
            return True
    return False


def _disable_jit(conn) -> None:
    """세션 JIT 끄기(위 주석). 실패(PG 10 이하·풀러·권한)는 조용히 넘긴다 -- 연결 자체는 정상이다."""
    try:
        conn.execute(_SESSION_JIT_OFF_SQL)
    except Exception:
        pass


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_plus(ts: str, seconds: int) -> str:
    """ISO-8601 UTC(...Z) 문자열에 초를 더한다(음수 허용)."""
    base = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return (base + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_epoch(ts: str) -> float:
    """ISO-8601 UTC(...Z) 문자열 -> epoch 초. 시각의 차는 SQL 로 이식성 있게 못
    뺀다(julianday 는 SQLite, EXTRACT(EPOCH)는 PG 전용) -- 전부 파이썬에서 뺀다.
    metrics_series/repositories.metrics 의 사본 _epoch 두 벌을 여기로 승격했다."""
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc).timestamp()


class Database:
    def __init__(self, conn, dialect: str):
        self._conn = conn
        self.dialect = dialect
        self._lock = threading.RLock()
        # 재연결(슬라이스 22)의 선행 조건 -- connect() 만 채운다. 직접 생성된
        # 인스턴스(테스트 더블 관례)는 None = 죽음 처리 자체를 하지 않는다.
        self._url: str | None = None
        # 트랜잭션 깊이. > 0 이면 _run 은 재연결도 재시도도 하지 않는다(§2.3):
        # 트랜잭션 중간 재연결은 서버가 커넥션 소멸과 함께 폐기한 앞 문장들 위에
        # 뒷문장만 새 커넥션에 다시 적용하는 것 -- 부분 적용을 "만들어내는" 동작이다.
        self._txn_depth = 0
        # 관측(§2.6): /readyz 200 본문과 stderr 로그가 읽는다.
        self.reconnect_count = 0
        self.last_reconnect_at: str | None = None
        # 재연결 성공 직후 1회 불리는 훅 -- wiring 이 record_event 를 단다(§2.6).
        self.on_reconnect = None
        self._in_reconnect_hook = False

    @classmethod
    def connect(cls, url: str) -> "Database":
        conn, dialect = cls._open(url)
        db = cls(conn, dialect)
        db._url = url  # 재연결의 유일한 재료 -- 기존 코드는 URL 을 버렸다(§1-1)
        return db

    @staticmethod
    def _open(url: str):
        """URL -> (conn, dialect). connect() 와 _reconnect() 가 **같은 분기**를
        쓴다 -- 갈라지면 재연결된 커넥션만 row_factory/PRAGMA 를 잃는다."""
        if url.startswith("sqlite:///"):
            path = url[len("sqlite:///"):]
            conn = sqlite3.connect(path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.isolation_level = None  # 명시적 트랜잭션 제어
            conn.execute("PRAGMA foreign_keys = ON")
            return conn, "sqlite"
        if url.startswith("postgresql://") or url.startswith("postgres://"):
            import psycopg
            from psycopg.rows import dict_row
            kwargs = {"row_factory": dict_row, "autocommit": True}
            # URL 이 이미 지정했으면 그 값이 이긴다 -- 운영자 튜닝을 조용히 덮지
            # 않는다. libpq 는 kwargs 를 URL 파라미터보다 우선하므로 여기서 안
            # 걸러내면 명시값이 무시된다.
            if "connect_timeout=" not in url:
                kwargs["connect_timeout"] = DB_CONNECT_TIMEOUT_SECONDS
            conn = psycopg.connect(url, **kwargs)
            if not _url_sets_jit(url):
                _disable_jit(conn)
            return conn, "postgresql"
        raise ValueError(f"unsupported database url: {url}")

    def _adapt(self, sql: str) -> str:
        if self.dialect == "postgresql":
            return _NAMED.sub(lambda m: m.group(1) if m.group(1) is not None else f"%({m.group(2)})s", sql)
        return sql

    def _connection_is_dead(self, exc) -> bool:
        """죽음 판정(§2.1) -- postgresql 은 예외 클래스 + closed **이중 게이트**.

        클래스만 보면 DiskFull·ConnectionTimeout·AdminShutdown(전부
        OperationalError 하위, psycopg 3.3.4 실증)까지 재시도하고, closed 만
        보면 잡을 예외 범위가 없다 -- 교집합이 정확하다. 문법 오류는
        ProgrammingError 계열이라 첫 게이트에서 걸러진다. sqlite 는
        OperationalError 가 문법 오류·no-such-table 을 포함하고(3.45.1 실증)
        in-process 라 죽음 모드 자체가 없다 -- 항상 False(기존 동작 완전 무변경).
        _url 이 없으면(직접 생성) 재연결 재료가 없다 -- 역시 False."""
        if self.dialect != "postgresql" or self._url is None:
            return False
        import psycopg  # 게이트 통과 시점에만 필요 -- sqlite 경로는 영원히 안 든다
        if _is_stale_plan_error(psycopg, exc):
            # 세 번째 죽음 모드(2026-09-09 실사고): 커넥션은 **살아 있지만** 쓸모없다.
            # 롤링 배포 중 새 파드의 initContainer 가 컬럼을 추가하면, 옛 파드가
            # 준비해 둔 `SELECT *`(psycopg 자동 prepare, 5회 이후)의 결과 형이
            # 바뀌어 PostgreSQL 이 "cached plan must not change result type" 을
            # 낸다 -- 그 문장은 재시도해도 영원히 실패하고, 옛 파드가 종료될
            # 때까지(같은 태그 재적용처럼 롤아웃이 없으면 무기한) control_state 를
            # 읽는 모든 요청이 500 이었다. psycopg 3 은 캐시를 비우는 공개 API 가
            # 없으므로 재연결(새 커넥션 = 빈 캐시)이 정확한 처방이다.
            return True
        if not isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError)):
            return False
        return bool(getattr(self._conn, "closed", False))

    def _run(self, sql: str, params: dict | None):
        """execute/query 의 단일 실행 지점(§2.2). 죽음이면 재연결 후 같은 문장을
        **정확히 1회** 재시도한다(백오프 없음): RLock 이 전 스레드를 직렬화하므로
        락 안 대기는 API 전체 정지다. 지속 장애는 재시도로 이길 문제가 아니라
        readyz 503 과 자기 종료(§2.4)의 몫이다. 트랜잭션 안(_txn_depth > 0)은
        재시도 금지(§2.3)."""
        with self._lock:
            adapted = self._adapt(sql)
            try:
                return self._conn.execute(adapted, params or {})
            except Exception as exc:
                if self._txn_depth > 0 or not self._connection_is_dead(exc):
                    raise
                self._reconnect(cause=exc)
                return self._conn.execute(adapted, params or {})

    def _reconnect(self, cause) -> None:
        """구 커넥션 close(실패 무시) 후 _open 재수행. 실패는 재연결 예외가 아니라
        **원 예외(cause)를** chain 해 전파한다(§4) -- 원 오류가 가려지면 진단이
        흐려지고, readyz 는 어느 쪽이든 503 으로 정직하다."""
        started = time.monotonic()
        try:
            self._conn.close()
        except Exception:
            pass  # 이미 죽은 커넥션 -- close 실패에 정보가 없다
        try:
            self._conn = type(self)._open(self._url)[0]
        except Exception as exc:
            print(f"db reconnect failed dialect={self.dialect} "
                  f"cause={type(cause).__name__}: {exc}", file=sys.stderr)
            raise cause from exc
        self.reconnect_count += 1
        self.last_reconnect_at = utc_now_iso()
        # 조용한 재연결 금지(§2.6): 재연결이 조용하면 "DB 가 자주 끊긴다"는
        # 상류 문제가 숨는다. kubectl logs 가 1차 창구다.
        print(f"db reconnected dialect={self.dialect} "
              f"cause={type(cause).__name__} "
              f"elapsed_ms={int((time.monotonic() - started) * 1000)} "
              f"count={self.reconnect_count}", file=sys.stderr)
        if self.on_reconnect is not None and not self._in_reconnect_hook:
            self._in_reconnect_hook = True  # 훅의 INSERT 중 또 죽어도 연쇄는 1단
            try:
                self.on_reconnect()
            except Exception as exc:  # 훅은 관측이다 -- 재연결 성공을 못 뒤집는다
                print(f"db reconnect hook failed: {exc}", file=sys.stderr)
            finally:
                self._in_reconnect_hook = False

    def execute(self, sql: str, params: dict | None = None) -> None:
        self._run(sql, params)

    def execute_count(self, sql: str, params: dict | None = None) -> int:
        """UPDATE/DELETE 실행 + 영향 행 수 반환. execute 의 반환형을 바꾸지 않고
        별도 메서드인 이유: 영향 행 수는 조건부 갱신의 원자 가드(영향 0 = 경합
        패배 → 409) 소비처만 의미를 갖는다 — execute 전체에 반환값을 주면 모든
        호출처가 그 의미를 갖는 것처럼 읽힌다. rowcount 는 sqlite3·psycopg 양쪽
        커서 공통 계약이다."""
        with self._lock:
            return self._run(sql, params).rowcount

    def query(self, sql: str, params: dict | None = None) -> list[dict]:
        with self._lock:  # fetchall 까지 같은 락 -- 커서는 커넥션과 한 몸이다
            cur = self._run(sql, params)
            return [dict(r) for r in cur.fetchall()]

    def query_one(self, sql: str, params: dict | None = None) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    @contextmanager
    def transaction(self):
        with self._lock:
            # BEGIN(yield 전)은 아직 아무것도 적용하지 않았다 -- 트랜잭션에서
            # 유일하게 재연결 + 1회 재시도가 허용되는 지점이다(§2.3). _run 은
            # 이 시점 _txn_depth == 0 이라 단독 문장과 같은 규칙을 탄다.
            # 컨트롤러 리스 획득이 정확히 여기서 죽으므로(§1-6) 이 허용이
            # 컨트롤러 무크래시 같은-틱 복구(§2.5)의 실체다.
            # SQLite(개발·시험)는 IMMEDIATE 다(2026-12-25): 그냥 BEGIN 은 첫 쓰기에서야 쓰기 잠금을 잡는데, 이미 읽은 트랜잭션이
            # 쓰려는 순간 다른 프로세스가 쓰는 중이면 busy 대기(5초) 없이 바로 「database is locked」 다(서로 기다리는 교착을
            # 피하려는 SQLite 의 규칙 -- WAL 이어도 같다). e2e 하네스에서 api 는 500, 컨트롤러는 리스 획득에서 종료됐다. 처음부터
            # 쓰기 잠금을 잡으면 여기서 기다린다. PostgreSQL 은 읽기가 남의 쓰기를 막지 않아 그런 실패가 없다 -- BEGIN 그대로다.
            self._run("BEGIN IMMEDIATE" if self.dialect == "sqlite" else "BEGIN", None)
            self._txn_depth += 1
            try:
                yield self
            except BaseException as exc:
                self._txn_depth -= 1
                if self._connection_is_dead(exc):
                    # 죽은 커넥션에 ROLLBACK 을 또 치면 새 OperationalError 가
                    # 원 예외를 가린다(§1-2 현행 버그). 서버는 커넥션 소멸
                    # 시점에 트랜잭션을 폐기하므로 생략이 PG 의미론상 안전하다.
                    # 재연결만 해서 다음 호출자가 산 커넥션을 받게 하고, 원
                    # 예외를 그대로 올린다 -- 호출자는 지금과 동일하게 실패를
                    # 보고, 달라지는 건 "그 다음" 호출이 성공한다는 것뿐이다.
                    self._reconnect(cause=exc)
                else:
                    # 살아있는 커넥션의 업무 예외(제약 위반 등): 현행 유지(§4).
                    self._conn.execute("ROLLBACK")
                raise
            else:
                self._txn_depth -= 1
                try:
                    self._conn.execute("COMMIT")
                except Exception as exc:
                    if self._connection_is_dead(exc):
                        # COMMIT 재시도는 금물: 서버가 트랜잭션을 폐기한 뒤 새
                        # 커넥션의 COMMIT 은 빈 트랜잭션의 no-op "성공"이라
                        # 유실을 성공으로 위장한다(§2.3 yield 이후 금지의 극단).
                        # 다음 호출자를 위한 재연결만 하고 정직하게 던진다.
                        self._reconnect(cause=exc)
                    elif self.dialect == "sqlite" and self._conn.in_transaction:
                        # SQLite 는 COMMIT 이 busy 로 실패해도 트랜잭션을 열어 둔다(다른 프로세스의 읽기가 5초 넘게 끝나지 않을
                        # 때). 닫지 않으면 쥔 잠금과 함께 이 연결의 다음 BEGIN 이 재시작 전까지 모두 실패한다.
                        self._conn.execute("ROLLBACK")
                    raise


def dump_json(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def load_json(text):
    return json.loads(text) if text else None
