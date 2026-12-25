"""Schema migrations tests — TDD RED/GREEN."""
import pytest

from dms.db import Database
from dms.migrations import migrate, ALL_TABLES
from dms.repositories import Repositories


def _table_names(db):
    rows = db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {r["name"] for r in rows}


def _declared_type(db, table, column):
    rows = db.query(f"PRAGMA table_info({table})")
    return next(r["type"] for r in rows if r["name"] == column)


def test_count_columns_are_declared_bigint(tmp_path):
    # PostgreSQL의 INTEGER는 int4(최대 2147483647)다 -- 슬라이스 15의 runner가 실
    # 바이트를 채우기 시작한 뒤로 2GiB를 넘는 첫 sync에서 set_artifact UPDATE가
    # 22003(integer out of range)로 터진다. 그 예외는 stepper의 _finalize보다
    # 앞에서 나므로 잡이 Executing에 박힌 채 매 틱 재클레임되고 vcjob도 회수되지
    # 않는다. SQLite는 INTEGER가 동적 64비트라 이 증상이 절대 재현되지 않으므로,
    # 실제로 배포되는 방언을 지키는 유일한 수단으로 **선언형 자체**를 고정한다.
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    assert _declared_type(db, "data_jobs", "files_count") == "BIGINT"
    assert _declared_type(db, "data_jobs", "bytes_count") == "BIGINT"


class _FakeDb:
    """_widen_count_columns의 방언 분기만 보기 위한 최소 대역. 실 PostgreSQL을
    붙이지 않고도 "SQLite엔 ALTER를 안 친다 / int4일 때만 친다"를 고정한다 --
    이 저장소엔 PG 테스트 하니스가 없고, SQLite로는 좁은 컬럼을 만들 수도
    ALTER COLUMN TYPE을 쓸 수도 없어 실 경로를 재현할 방법이 없다."""

    def __init__(self, dialect, data_type):
        self.dialect = dialect
        self._data_type = data_type
        self.executed = []
        # (sql, params) 도 남긴다 -- executed 만으로는 어드바이저리 락 "키"가 무검증이라
        # unlock 키를 MIGRATE_LOCK_KEY+1 로 바꾸는 뮤테이션이 초록으로 통과했다.
        # 키가 어긋나면 상호배제 자체가 깨지므로 파라미터까지 고정해야 한다.
        self.calls = []
        self.fail_on = None      # 이 부분문자열을 담은 SQL 에서 예외를 던진다
        self.queries = []

    def query(self, sql, params=None):
        # (sql, params) 기록: information_schema 조회가 current_schema() 로
        # 한정되는지(슬라이스 30)는 반환값으로 구분할 수 없다 -- 대역은 스키마
        # 개념이 없어서다. 락 키를 params 로 못박은 calls 기록과 같은 타협.
        self.queries.append((sql, params))
        return [{"data_type": self._data_type}]

    def execute(self, sql, params=None):
        # 기록 후 예외 -- "시도는 했고 실패했다"를 호출자가 구분할 수 있어야 한다.
        self.executed.append(sql)
        self.calls.append((sql, params))
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("connection lost")


def test_migrate_pg_wraps_schema_in_advisory_lock(monkeypatch):
    # initContainer 도입으로 api/controller 가 동시에 migrate 를 돌린다 --
    # _ensure_columns 의 "확인 후 ALTER"가 경합하면 뒤쪽이 42701 로 죽는다(설계 §2.2).
    # 실 PG 하니스가 없으므로 "락 SQL 이 스키마 적용을 감싸는 순서" 자체를 고정한다.
    from dms import migrations
    fake = _FakeDb("postgresql", "bigint")
    monkeypatch.setattr(migrations, "_apply_migrations",
                        lambda db: fake.executed.append("SCHEMA"))
    migrations.migrate(fake)
    assert fake.executed == ["SELECT pg_advisory_lock(:k)", "SCHEMA",
                             "SELECT pg_advisory_unlock(:k)"]


def test_migrate_pg_releases_lock_on_exception(monkeypatch):
    # 세션 락은 커넥션이 살아 있는 한 남는다 -- 예외 경로에서 해제를 빼먹으면 같은
    # 커넥션을 재사용하는 다음 migrate 가 영원히 대기한다(설계 §5).
    from dms import migrations
    fake = _FakeDb("postgresql", "bigint")

    def boom(db):
        raise RuntimeError("column already exists")
    monkeypatch.setattr(migrations, "_apply_migrations", boom)
    with pytest.raises(RuntimeError):
        migrations.migrate(fake)
    assert fake.executed == ["SELECT pg_advisory_lock(:k)",
                             "SELECT pg_advisory_unlock(:k)"]


def test_migrate_lock_and_unlock_use_the_same_key(monkeypatch):
    # 락 키는 이 태스크의 핵심 제약이다: 롤링 배포 중 구/신 이미지가 동시에 migrate 를
    # 도는데 둘이 다른 키를 잡으면 서로를 배제하지 못해 락이 있으나 마나 해진다.
    # 순서만 보는 테스트는 키를 놓친다(unlock 키를 +1 로 바꿔도 초록이었다) --
    # lock·unlock 이 같은 MIGRATE_LOCK_KEY 를 쓰는지 파라미터로 못박는다.
    from dms import migrations
    fake = _FakeDb("postgresql", "bigint")
    monkeypatch.setattr(migrations, "_apply_migrations", lambda db: None)
    migrations.migrate(fake)
    assert fake.calls == [
        ("SELECT pg_advisory_lock(:k)", {"k": migrations.MIGRATE_LOCK_KEY}),
        ("SELECT pg_advisory_unlock(:k)", {"k": migrations.MIGRATE_LOCK_KEY}),
    ]
    # psycopg 는 2^63 이상을 numeric OID 로 보내고 numeric->bigint 암시적 캐스트가
    # 없어 pg_advisory_lock(numeric) does not exist 로 죽는다 -- 상한을 고정한다.
    assert 0 < migrations.MIGRATE_LOCK_KEY < 2 ** 63


def test_migrate_does_not_unlock_when_acquire_fails(monkeypatch):
    # 획득 실패는 그대로 올라가야 하고(스키마가 불확실한 채 앱이 뜨는 것보다 파드 실패가
    # 낫다, 설계 §4), 잡지도 않은 락을 해제해선 안 된다. acquire 를 try 안으로 옮기는
    # 리팩터가 들어오면 여기서 잡힌다.
    from dms import migrations
    fake = _FakeDb("postgresql", "bigint")
    fake.fail_on = "pg_advisory_lock"
    monkeypatch.setattr(migrations, "_apply_migrations",
                        lambda db: fake.executed.append("SCHEMA"))
    with pytest.raises(RuntimeError):
        migrations.migrate(fake)
    assert fake.executed == ["SELECT pg_advisory_lock(:k)"]


def test_migrate_sqlite_issues_no_advisory_lock(monkeypatch):
    # SQLite 에 pg_advisory_lock 을 치면 즉사한다 -- 방언 분기 자체를 고정한다.
    from dms import migrations
    fake = _FakeDb("sqlite", "integer")
    monkeypatch.setattr(migrations, "_apply_migrations",
                        lambda db: fake.executed.append("SCHEMA"))
    migrations.migrate(fake)
    assert fake.executed == ["SCHEMA"]


def test_widen_count_columns_skips_sqlite():
    # SQLite는 INTEGER가 동적 64비트라 넓힐 게 없고, ALTER COLUMN TYPE 자체를
    # 지원하지 않는다 -- 여기서 SQL이 나가면 매 마이그레이션이 터진다.
    from dms.migrations import _widen_count_columns
    fake = _FakeDb("sqlite", "integer")
    _widen_count_columns(fake)
    assert fake.executed == []


def test_widen_count_columns_alters_int4_on_postgres():
    # 이미 배포된 d24 DB는 두 컬럼이 int4다 -- _ensure_columns는 "없는 컬럼 추가"만
    # 하므로 이 단계가 없으면 그 DB는 영영 int4에 머문다.
    from dms.migrations import _widen_count_columns
    fake = _FakeDb("postgresql", "integer")
    _widen_count_columns(fake)
    assert fake.executed == [
        "ALTER TABLE data_jobs ALTER COLUMN files_count TYPE BIGINT",
        "ALTER TABLE data_jobs ALTER COLUMN bytes_count TYPE BIGINT",
    ]


def test_widen_count_columns_is_idempotent_when_already_bigint():
    # 멱등성: 두 번째 마이그레이션은 아무것도 치지 않아야 한다. PostgreSQL은 같은
    # 타입으로의 ALTER TYPE도 받아 주지만 그때마다 ACCESS EXCLUSIVE 락을 잡으므로,
    # 컨트롤러가 뜰 때마다 도는 이 경로에선 현재 타입을 보고 건너뛴다.
    from dms.migrations import _widen_count_columns
    fake = _FakeDb("postgresql", "bigint")
    _widen_count_columns(fake)
    assert fake.executed == []


def test_migrate_creates_all_tables(tmp_path):
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    names = _table_names(db)
    for table in ALL_TABLES:
        assert table in names, table
    assert "schema_migrations" in names


def test_migrate_is_idempotent(tmp_path):
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    migrate(db)  # 두 번 돌려도 에러 없음
    # 슬라이스 27: 死物 runs 제거(20 -> 19) -- 이 저장소 최초의 파괴적 마이그레이션.
    assert len(ALL_TABLES) == 19


def test_migrate_adds_columns_to_existing_data_jobs(db):
    # 구형 data_jobs를 흉내: 컬럼을 빼고 재생성
    db.execute("DROP TABLE data_jobs")
    db.execute("""CREATE TABLE data_jobs (job_id TEXT PRIMARY KEY, request_id TEXT NOT NULL,
        operation TEXT NOT NULL, tool TEXT, storage_name TEXT, source_storage TEXT,
        destination_storage TEXT, source TEXT, destination TEXT, target TEXT,
        options TEXT NOT NULL, priority TEXT NOT NULL, state TEXT NOT NULL, reason_code TEXT,
        preview_fingerprint TEXT, preview_expires_at TEXT, volcano_job_ref TEXT,
        artifact_uri TEXT, result_summary TEXT, created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    from dms.migrations import migrate, _column_exists
    migrate(db)
    assert _column_exists(db, "data_jobs", "worker_pool")
    assert _column_exists(db, "data_jobs", "precondition")
    # ALTER로 보강되는 경로도 CREATE TABLE 경로와 같은 선언형이어야 한다 --
    # 두 경로가 다른 타입으로 수렴하면 구형 DB만 int4 천장에 걸린다.
    assert _declared_type(db, "data_jobs", "files_count") == "BIGINT"
    assert _declared_type(db, "data_jobs", "bytes_count") == "BIGINT"


def test_migrate_adds_progress_to_existing_releases(db):
    # 구형 releases를 흉내: I6의 progress 컬럼을 빼고 재생성. 이 컬럼이 없으면
    # DaemonSet 회수 시계가 정체 대신 지속시간을 재던 옛 동작으로 되돌아간다 --
    # 그것도 조용히(SELECT *가 키를 안 주면 head["progress"]가 KeyError로 터진다).
    from dms.migrations import _column_exists, migrate
    db.execute("DROP TABLE releases")
    db.execute("""CREATE TABLE releases (id INTEGER PRIMARY KEY AUTOINCREMENT,
        component TEXT NOT NULL, image TEXT NOT NULL, tag TEXT NOT NULL,
        digest TEXT, state TEXT NOT NULL, reason_code TEXT, seq INTEGER,
        actor TEXT NOT NULL, applied_at TEXT NOT NULL)""")
    db.execute("""INSERT INTO releases (component, image, tag, state, seq, actor,
        applied_at) VALUES ('dms-agent', 'i', 't', 'Applying', 1, 'ops',
        '2026-01-01T00:00:00Z')""")
    migrate(db)
    assert _column_exists(db, "releases", "progress")
    assert _column_exists(db, "releases", "redeploy")

    # 보강된 행의 progress는 NULL이다 -- 회수 판정이 그것을 0으로 읽어야 한다.
    repos = Repositories(db)
    row = repos.releases.active()[0]
    assert row["progress"] is None
    assert row["redeploy"] is None      # 옛 API 가 만든 행 -- 재배포 확인을 요구하지 않는다(2026-12-12)
    repos.releases.note_progress(row["id"], progress=2, now="2030-01-01T00:00:00Z")
    after = repos.releases.get(row["id"])
    assert (after["progress"], after["applied_at"]) == (2, "2030-01-01T00:00:00Z")


def test_migrate_adds_stepper_columns_to_existing_data_jobs(db):
    # 구형 data_jobs를 흉내: stepper 컬럼을 빼고 재생성
    db.execute("DROP TABLE data_jobs")
    db.execute("""CREATE TABLE data_jobs (job_id TEXT PRIMARY KEY, request_id TEXT NOT NULL,
        operation TEXT NOT NULL, tool TEXT, storage_name TEXT, source_storage TEXT,
        destination_storage TEXT, source TEXT, destination TEXT, target TEXT,
        options TEXT NOT NULL, priority TEXT NOT NULL, state TEXT NOT NULL, reason_code TEXT,
        preview_fingerprint TEXT, preview_expires_at TEXT, volcano_job_ref TEXT,
        artifact_uri TEXT, result_summary TEXT, worker_pool TEXT, precondition TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    from dms.migrations import migrate, _column_exists
    migrate(db)
    assert _column_exists(db, "data_jobs", "confirmed_fingerprint")
    assert _column_exists(db, "data_jobs", "phase_refs")


def test_submit_wait_column_and_covering_index_on_fresh_db(tmp_path):
    # CREATE 경로(신규 DB). BIGINT 선언은 files_count 와 같은 규약 --
    # 두 경로(CREATE/ALTER)가 같은 선언형으로 수렴해야 한다.
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    assert _declared_type(db, "data_jobs", "submit_wait_seconds") == "BIGINT"
    rows = db.query("SELECT name FROM sqlite_master WHERE type = 'index'")
    assert "idx_data_jobs_created" in {r["name"] for r in rows}


def test_migrate_backfills_submit_wait_from_transitions(db):
    # ALTER 경로(구형 DB) + one-shot 백필(설계 §2.3). PodGroup 은 잡 종료와 함께
    # 삭제되므로(설계 §1-1) 이력에서 소급할 수 있는 것은 이 DMS 내부 대기뿐이다.
    db.execute("DROP TABLE data_jobs")
    db.execute("""CREATE TABLE data_jobs (job_id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL, operation TEXT NOT NULL, tool TEXT,
        storage_name TEXT, source_storage TEXT, destination_storage TEXT,
        source TEXT, destination TEXT, target TEXT, options TEXT NOT NULL,
        priority TEXT NOT NULL, state TEXT NOT NULL, reason_code TEXT,
        preview_fingerprint TEXT, preview_expires_at TEXT, volcano_job_ref TEXT,
        artifact_uri TEXT, result_summary TEXT, files_count BIGINT,
        bytes_count BIGINT, worker_pool TEXT, precondition TEXT,
        confirmed_fingerprint TEXT, phase_refs TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    for job_id, state in (("j-done", "Succeeded"), ("j-pending", "Pending")):
        db.execute("""INSERT INTO data_jobs (job_id, request_id, operation,
            options, priority, state, created_at, updated_at)
            VALUES (:j, 'r1', 'scan', '{}', 'mid', :st,
                    '2026-08-01T00:00:00Z', '2026-08-01T01:00:00Z')""",
                   {"j": job_id, "st": state})
    for from_s, to_s, at in ((None, "Pending", "2026-08-01T00:00:00Z"),
                             ("Pending", "Preflight", "2026-08-01T00:01:30Z"),
                             ("Preflight", "Succeeded", "2026-08-01T01:00:00Z")):
        db.execute("""INSERT INTO state_transitions (entity_kind, entity_id,
            from_state, to_state, actor, at)
            VALUES ('data_job', 'j-done', :f, :t, 'stepper', :at)""",
                   {"f": from_s, "t": to_s, "at": at})
    from dms.migrations import _column_exists, migrate
    migrate(db)
    assert _column_exists(db, "data_jobs", "submit_wait_seconds")
    waits = {r["job_id"]: r["submit_wait_seconds"]
             for r in db.query("SELECT job_id, submit_wait_seconds FROM data_jobs")}
    assert waits["j-done"] == 90         # 첫 비-Pending 전이(00:01:30) - created_at
    assert waits["j-pending"] is None    # 아직 Pending -- 백필 대상이 아니다(집계 제외)


def test_backfill_only_fills_null_rows(db):
    # migrate 는 파드 기동마다(initContainer) 재실행된다 -- 이미 채워진 값(런타임
    # write-once 포함)을 백필이 재계산해 덮으면 write-once 계약이 마이그레이션
    # 경로로 우회된다. NULL 만 채우는 멱등성이 계약이다.
    db.execute("""INSERT INTO data_jobs (job_id, request_id, operation, options,
        priority, state, submit_wait_seconds, created_at, updated_at)
        VALUES ('j1', 'r1', 'scan', '{}', 'mid', 'Succeeded', 7,
                '2026-08-01T00:00:00Z', '2026-08-01T01:00:00Z')""")
    db.execute("""INSERT INTO state_transitions (entity_kind, entity_id,
        from_state, to_state, actor, at)
        VALUES ('data_job', 'j1', 'Pending', 'Preflight', 'stepper',
                '2026-08-01T00:05:00Z')""")   # 재계산되면 300 이 된다
    migrate(db)
    row = db.query_one("SELECT submit_wait_seconds FROM data_jobs WHERE job_id = 'j1'")
    assert row["submit_wait_seconds"] == 7


def test_backfill_treats_zero_as_a_recorded_value(db):
    # 0 은 "기록됨"이지 "없음"이 아니다 -- 타임스탬프가 1초 해상도라 빠른 픽업은
    # 정당하게 0 을 남긴다. 백필 필터가 IS NULL 이 아니라 falsy 검사(= 0, NOT
    # submit_wait_seconds, COALESCE(...,0)=0)로 쓰이면 0 인 행이 매 재-migrate 마다
    # 재계산되어 write-once 가 깨진다. 위 테스트는 값 7 을 써서 이 버그를 못 잡으므로
    # 0 을 따로 고정한다.
    db.execute("""INSERT INTO data_jobs (job_id, request_id, operation, options,
        priority, state, submit_wait_seconds, created_at, updated_at)
        VALUES ('j0', 'r1', 'scan', '{}', 'mid', 'Succeeded', 0,
                '2026-08-01T00:00:00Z', '2026-08-01T01:00:00Z')""")
    db.execute("""INSERT INTO state_transitions (entity_kind, entity_id,
        from_state, to_state, actor, at)
        VALUES ('data_job', 'j0', 'Pending', 'Preflight', 'stepper',
                '2026-08-01T00:05:00Z')""")   # 재계산되면 300 이 된다
    migrate(db)
    row = db.query_one("SELECT submit_wait_seconds FROM data_jobs WHERE job_id = 'j0'")
    assert row["submit_wait_seconds"] == 0


def test_migrate_adds_artifact_base_columns_to_existing_control_state(db):
    # 구형 control_state 흉내(슬라이스 18): CREATE 경로와 _ensure_columns ALTER
    # 경로가 같은 스키마로 수렴해야 한다 -- 한쪽만 넣으면 기배포 DB 에서만 컬럼이
    # 없다(슬라이스 14 실 500 교훈, migrations.py 의 _ensure_columns 주석).
    db.execute("DROP TABLE control_state")
    db.execute("""CREATE TABLE control_state (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        maintenance INTEGER NOT NULL DEFAULT 0,
        drain INTEGER NOT NULL DEFAULT 0,
        reason TEXT, build_node_name TEXT, changed_by TEXT, changed_at TEXT)""")
    from dms.migrations import _column_exists, migrate
    migrate(db)
    for column in ("artifact_base_uri", "artifact_base_check_uri",
                   "artifact_base_check_ok", "artifact_base_check_reason",
                   "artifact_base_check_at", "artifact_base_check_node"):
        assert _column_exists(db, "control_state", column), column
    # 싱글톤 시드가 살아 있고 새 컬럼은 NULL(미설정 = env 사용, 하위호환)이다
    row = db.query_one("SELECT * FROM control_state WHERE id = 1")
    assert row["artifact_base_uri"] is None


def test_no_migration_statement_smuggles_a_named_placeholder_in_comments():
    """d120 실사고(2026-09-08): CREATE TABLE 안의 SQL 주석에 적은 `user:pass@` 를
    PostgreSQL 어댑터(db._NAMED → %(name)s)가 `:pass` 파라미터로 읽어 migrate 가
    "query parameter missing: pass" 로 죽었다 -- SQLite 는 주석을 그대로 넘겨 테스트가
    전부 초록이었다. 파라미터 없이 실행되는 모든 마이그레이션 문장에 `:name` 토큰이
    없어야 한다(주석 포함)."""
    from dms import migrations
    from dms.db import _NAMED

    class Rec:
        dialect = "postgresql"

        def __init__(self):
            self.calls = []

        def execute(self, sql, params=None):
            self.calls.append((sql, params))

        def query(self, sql, params=None):
            self.calls.append((sql, params))
            # information_schema(컬럼·타입 조회)만 행을 준다 -- 나머지(백필)는 빈 결과.
            if "information_schema" in sql:
                return [{"data_type": "bigint"}]
            return []

        def query_one(self, sql, params=None):
            rows = self.query(sql, params)
            return rows[0] if rows else None

        def transaction(self):
            import contextlib
            return contextlib.nullcontext()

    rec = Rec()
    migrations._apply_migrations(rec)
    assert len(rec.calls) > 30                       # 추출 자기 검증
    # _NAMED 는 문자열 리터럴(1번 그룹 -- 변환에서 건너뛴다)과 자리표시자 이름(2번 그룹)을 함께 잡는다(7171b28) -- 이름만 센다.
    def names(sql):
        return [name for _literal, name in _NAMED.findall(sql) if name]
    offenders = [(sql.strip()[:60], names(sql)) for sql, params in rec.calls
                 if not params and names(sql)]
    assert offenders == []


def test_migrate_adds_build_proxy_columns_to_existing_control_state(db):
    # 빌드 노드 프록시(2026-09-08) -- 같은 이중 경로 규약: 기배포 DB 는 CREATE 를
    # 다시 안 타므로 _ensure_columns 가 세 컬럼을 보태야 한다(NULL = 프록시 없음).
    db.execute("DROP TABLE control_state")
    db.execute("""CREATE TABLE control_state (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        maintenance INTEGER NOT NULL DEFAULT 0,
        drain INTEGER NOT NULL DEFAULT 0,
        reason TEXT, build_node_name TEXT, changed_by TEXT, changed_at TEXT)""")
    from dms.migrations import _column_exists, migrate
    migrate(db)
    for column in ("build_http_proxy", "build_https_proxy", "build_no_proxy",
                   "build_host_network", "build_proxy_ca_path"):
        assert _column_exists(db, "control_state", column), column
    row = db.query_one("SELECT * FROM control_state WHERE id = 1")
    assert (row["build_http_proxy"], row["build_https_proxy"], row["build_no_proxy"]) == (None, None, None)


def test_migrate_adds_auth_method_to_existing_requests(db):
    # 구형 requests 를 흉내: auth_method 컬럼을 빼고 재생성. 한쪽(CREATE)만 넣으면
    # 기배포 DB 는 이 컬럼이 없어 planner 의 req["auth_method"] 조회가 라이브에서만
    # 터진다(슬라이스 14 의 실 500 교훈).
    db.execute("DROP TABLE requests")
    db.execute("""CREATE TABLE requests (request_id TEXT PRIMARY KEY,
        commit_order INTEGER NOT NULL UNIQUE, operation TEXT NOT NULL,
        requester_id TEXT NOT NULL, actor TEXT NOT NULL, resource_key TEXT NOT NULL,
        priority TEXT NOT NULL DEFAULT 'mid', payload TEXT NOT NULL, state TEXT NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, batch_id TEXT)""")
    from dms.migrations import migrate, _column_exists
    migrate(db)
    assert _column_exists(db, "requests", "auth_method")


def test_sched_wait_columns_and_covering_index_on_fresh_db(tmp_path):
    # CREATE 경로(신규 DB). 슬라이스 20: submit_wait_seconds 선례의 이중 경로
    # 규약 그대로 -- 선언형(BIGINT/TEXT)이 CREATE 와 ALTER 두 경로에서 같아야
    # 한다(다르면 기배포 DB 만 다른 타입으로 굳는다). 인덱스는 집계 2쿼리
    # (repositories/metrics.py)의 커버링이다.
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    assert _declared_type(db, "data_jobs", "exec_submitted_at") == "TEXT"
    assert _declared_type(db, "data_jobs", "sched_wait_seconds") == "BIGINT"
    rows = db.query("SELECT name FROM sqlite_master WHERE type = 'index'")
    assert "idx_data_jobs_created_sched" in {r["name"] for r in rows}


def test_migrate_adds_sched_wait_columns_without_backfill(db):
    # ALTER 경로(기배포 DB) + **백필 부재 자체가 계약이다**(설계 §2.5): sched_wait
    # 의 원천(Volcano 가 잡을 Running 으로 올린 시각)은 state_transitions 어디에도
    # 없다 -- 전이 행이 온전히 남아 있어도 과거 잡은 NULL 이어야 한다. 나중에
    # 누군가 _backfill_submit_wait 를 본떠 전이 행에서 값을 "지어내는" 백필을
    # 추가하면 이 테스트가 잡는다(NULL = excluded 로 화면에 표면화되는 것이 정직).
    db.execute("DROP TABLE data_jobs")
    db.execute("""CREATE TABLE data_jobs (job_id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL, operation TEXT NOT NULL, tool TEXT,
        storage_name TEXT, source_storage TEXT, destination_storage TEXT,
        source TEXT, destination TEXT, target TEXT, options TEXT NOT NULL,
        priority TEXT NOT NULL, state TEXT NOT NULL, reason_code TEXT,
        preview_fingerprint TEXT, preview_expires_at TEXT, volcano_job_ref TEXT,
        artifact_uri TEXT, result_summary TEXT, files_count BIGINT,
        bytes_count BIGINT, worker_pool TEXT, precondition TEXT,
        confirmed_fingerprint TEXT, phase_refs TEXT, submit_wait_seconds BIGINT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    db.execute("""INSERT INTO data_jobs (job_id, request_id, operation, options,
        priority, state, created_at, updated_at)
        VALUES ('j-old', 'r1', 'scan', '{}', 'mid', 'Succeeded',
                '2026-08-01T00:00:00Z', '2026-08-01T01:00:00Z')""")
    # 과거 잡의 전이 이력(제출 시점의 Preflight→Running 포함)이 전부 남아 있어도
    # -- Running "전이 시각"은 DMS 상태 기계의 시각이지 Volcano 스케줄 시각이
    # 아니다. 여기서 소급하면 없는 사실을 지어내는 것이다.
    for from_s, to_s, at in ((None, "Pending", "2026-08-01T00:00:00Z"),
                             ("Pending", "Preflight", "2026-08-01T00:01:00Z"),
                             ("Preflight", "Running", "2026-08-01T00:02:00Z"),
                             ("Running", "Succeeded", "2026-08-01T01:00:00Z")):
        db.execute("""INSERT INTO state_transitions (entity_kind, entity_id,
            from_state, to_state, actor, at)
            VALUES ('data_job', 'j-old', :f, :t, 'stepper', :at)""",
                   {"f": from_s, "t": to_s, "at": at})
    from dms.migrations import _column_exists, migrate
    migrate(db)
    assert _column_exists(db, "data_jobs", "exec_submitted_at")
    assert _column_exists(db, "data_jobs", "sched_wait_seconds")
    row = db.query_one("""SELECT exec_submitted_at, sched_wait_seconds
                          FROM data_jobs WHERE job_id = 'j-old'""")
    assert row["exec_submitted_at"] is None    # 앵커도 소급하지 않는다
    assert row["sched_wait_seconds"] is None   # 과거 잡은 전부 NULL(excluded 로 표면화)


def test_migrate_adds_diag_logs_to_existing_data_jobs(db):
    # 슬라이스 25: 기배포 DB 는 CREATE TABLE IF NOT EXISTS 를 다시 안 탄다 --
    # _ensure_columns 쪽을 빼먹으면 라이브에서만 컬럼이 없어, 첫 실패 종단의
    # 박제 UPDATE 가 500 을 낸다(슬라이스 14 files_count 실 사고의 재현 시나리오).
    # 구형 흉내는 슬라이스 20 까지의 전 컬럼을 갖춘 모양이다.
    db.execute("DROP TABLE data_jobs")
    db.execute("""CREATE TABLE data_jobs (job_id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL, operation TEXT NOT NULL, tool TEXT,
        storage_name TEXT, source_storage TEXT, destination_storage TEXT,
        source TEXT, destination TEXT, target TEXT, options TEXT NOT NULL,
        priority TEXT NOT NULL, state TEXT NOT NULL, reason_code TEXT,
        preview_fingerprint TEXT, preview_expires_at TEXT, volcano_job_ref TEXT,
        artifact_uri TEXT, result_summary TEXT, files_count BIGINT,
        bytes_count BIGINT, worker_pool TEXT, precondition TEXT,
        confirmed_fingerprint TEXT, phase_refs TEXT, submit_wait_seconds BIGINT,
        exec_submitted_at TEXT, sched_wait_seconds BIGINT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    from dms.migrations import _column_exists, migrate
    migrate(db)
    assert _column_exists(db, "data_jobs", "diag_logs")
    # 선언형도 CREATE 경로와 같아야 한다 -- 다르면 기배포 DB 만 다른 타입으로 굳는다.
    assert _declared_type(db, "data_jobs", "diag_logs") == "TEXT"


def test_diag_logs_is_declared_in_the_create_table_block():
    # 신규 DB 에선 CREATE 누락도 _ensure_columns 가 흡수해 버려 PRAGMA 로는 두
    # 경로를 구분할 수 없다 -- "양쪽 선언" 규약(files_count 이후 전 컬럼의 관례)의
    # CREATE 쪽은 소스 자체로 고정하는 수밖에 없다. 이 테스트가 없으면 CREATE 쪽
    # 누락은 어떤 테스트로도 안 잡힌다.
    import inspect
    import re
    from dms import migrations
    src = inspect.getsource(migrations._apply_migrations)
    block = re.search(r'CREATE TABLE IF NOT EXISTS data_jobs.*?"""', src, re.S)
    assert block is not None
    # 단순 substring 검사로는 부족하다: 블록 안 주석이 archive_diag_logs 를
    # 언급하므로 선언 줄만 지워도 통과해 버린다(검사하는 척하는 단언). SQL 주석을
    # 걷어낸 뒤 **선언 자체**를 본다 -- 선언형(TEXT)까지 함께 고정해 ALTER 경로와의
    # 패리티도 소스에서 못 박는다.
    sql = re.sub(r"--[^\n]*", "", block.group(0))
    assert re.search(r"^\s*diag_logs\s+TEXT\s*,\s*$", sql, re.M)


def test_migrate_adds_session_epoch_to_existing_accounts(db):
    # 2026-11-03 세션 세대: 기배포 DB 는 CREATE 를 다시 안 탄다 -- _ensure_columns 를 빼먹으면 라이브에서만 열이 없어 모든 세션
    # 검사(current_identity)가 500 이다. 기존 행은 NULL 로 남는다(백필하지 않는다 = 옛 세션 유효).
    db.execute("DROP TABLE accounts")
    db.execute("""CREATE TABLE accounts (username TEXT PRIMARY KEY, password_hash TEXT NOT NULL,
        role TEXT NOT NULL, email TEXT, disabled INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
        root_granted INTEGER)""")
    db.execute("""INSERT INTO accounts (username, password_hash, role, created_at)
                  VALUES ('old.user', 'scrypt$x', 'user', '2026-01-01T00:00:00Z')""")
    from dms.migrations import _column_exists, migrate
    migrate(db)
    assert _column_exists(db, "accounts", "session_epoch")
    if db.dialect == "sqlite":                     # PRAGMA 는 sqlite 전용 -- PG 갈래(DMS_TEST_DB)는 존재·값만 본다
        assert _declared_type(db, "accounts", "session_epoch") == "TEXT"
    row = db.query_one("SELECT session_epoch FROM accounts WHERE username = 'old.user'")
    assert row["session_epoch"] is None


def test_session_epoch_is_declared_in_the_create_table_block():
    # 신규 DB 에선 CREATE 누락도 _ensure_columns 가 흡수한다 -- CREATE 쪽은 소스로 고정한다(diag_logs 와 같은 방식).
    import inspect
    import re
    from dms import migrations
    src = inspect.getsource(migrations._apply_migrations)
    block = re.search(r'CREATE TABLE IF NOT EXISTS accounts \(.*?"""', src, re.S)
    assert block is not None
    sql = re.sub(r"--[^\n]*", "", block.group(0))
    assert re.search(r"^\s*session_epoch\s+TEXT\s*\)", sql, re.M)


def test_migrate_adds_prune_columns_to_existing_batch_schedules(db):
    # 2026-11-16 회차 보존 정리: batch_schedules 는 d28 에 배포된 표라 기배포 DB 는 CREATE 를 다시 안 탄다 -- _ensure_columns 를
    # 빼먹으면 라이브에서만 pruned_at·pruned_total 이 없어 스케줄 목록·정리 청크가 500 이다. 기존 행은 NULL(= 아직 정리 없음).
    db.execute("DROP TABLE batch_schedules")
    db.execute("""CREATE TABLE batch_schedules (schedule_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL, spec TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, next_run_at TEXT,
        armed_by TEXT NOT NULL, ack_fingerprint TEXT, created_by TEXT NOT NULL, created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL, last_run_at TEXT, last_outcome TEXT, last_reason_code TEXT, paused_reason_code TEXT)""")
    db.execute("""INSERT INTO batch_schedules (schedule_id, batch_id, kind, spec, armed_by, created_by, created_at, updated_at)
                  VALUES ('s1', 'b1', 'daily', '{}', 'ops', 'ops', '2026-11-16T00:00:00Z', '2026-11-16T00:00:00Z')""")
    from dms.migrations import _column_exists, migrate
    migrate(db)
    for col, typ in (("pruned_at", "TEXT"), ("pruned_total", "INTEGER")):
        assert _column_exists(db, "batch_schedules", col)
        if db.dialect == "sqlite":
            assert _declared_type(db, "batch_schedules", col) == typ
    row = db.query_one("SELECT pruned_at, pruned_total FROM batch_schedules WHERE schedule_id = 's1'")
    assert row == {"pruned_at": None, "pruned_total": None}


def test_prune_columns_are_declared_in_the_create_table_block():
    import inspect
    import re
    from dms import migrations
    src = inspect.getsource(migrations._apply_migrations)
    block = re.search(r'CREATE TABLE IF NOT EXISTS batch_schedules \(.*?"""', src, re.S)
    assert block is not None
    sql = re.sub(r"--[^\n]*", "", block.group(0))
    assert re.search(r"^\s*pruned_at\s+TEXT\s*,\s*$", sql, re.M)
    assert re.search(r"^\s*pruned_total\s+INTEGER\s*\)", sql, re.M)


def test_migrate_adds_failure_evidence_to_existing_batch_items(db):
    # 2026-12-09 배치 항목 실패 근거: batch_items 는 처음부터 있던 표라 기배포 DB 는 CREATE 를 다시 안 탄다 -- _ensure_columns 를
    # 빼먹으면 라이브에서만 failure_evidence 가 없어 항목 종단 기록(finish_item_if_materialized)과 사유 요약이 500 이다. 기존 행은
    # NULL(= 근거를 남기지 않은 옛 항목 -- 사유 요약이 result_summary 로 읽는다). 백필하지 않는다.
    db.execute("DROP TABLE batch_items")
    db.execute("""CREATE TABLE batch_items (batch_id TEXT NOT NULL, seq INTEGER NOT NULL, payload TEXT NOT NULL,
        status TEXT NOT NULL, request_id TEXT, reason_code TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        PRIMARY KEY (batch_id, seq))""")
    db.execute("""INSERT INTO batch_items (batch_id, seq, payload, status, request_id, reason_code, created_at, updated_at)
                  VALUES ('b1', 0, '{}', 'Failed', 'r1', 'tool_aborted', '2026-12-09T00:00:00Z', '2026-12-09T00:00:00Z')""")
    from dms.migrations import _column_exists, migrate
    migrate(db)
    assert _column_exists(db, "batch_items", "failure_evidence")
    if db.dialect == "sqlite":
        assert _declared_type(db, "batch_items", "failure_evidence") == "TEXT"
    row = db.query_one("SELECT status, failure_evidence FROM batch_items WHERE batch_id = 'b1' AND seq = 0")
    assert row == {"status": "Failed", "failure_evidence": None}


def test_failure_evidence_is_declared_in_the_create_table_block():
    # 신규 DB 에선 CREATE 누락도 _ensure_columns 가 흡수한다 -- CREATE 쪽은 소스로 고정한다(diag_logs 와 같은 방식).
    import inspect
    import re
    from dms import migrations
    src = inspect.getsource(migrations._apply_migrations)
    block = re.search(r'CREATE TABLE IF NOT EXISTS batch_items \(.*?"""', src, re.S)
    assert block is not None
    sql = re.sub(r"--[^\n]*", "", block.group(0))
    assert re.search(r"^\s*failure_evidence\s+TEXT\s*,\s*$", sql, re.M)


def test_migrate_adds_batch_limit_columns_to_existing_policies(db):
    # 2026-12-15 정책 배치 지정 상한: policies 는 처음부터 있던 표라 기배포 DB 는 CREATE 를 다시 안 탄다 -- _ensure_columns 를
    # 빼먹으면 라이브에서만 두 칸이 없어 정책 PUT(쓰기가 두 칸을 쓴다)이 500 이다. 기존 행은 NULL(= 기본값과 같음, 종전
    # 동작). 백필하지 않는다. 시드는 이미 있는 행을 덮지 않는다(운영자 값 보존).
    db.execute("DROP TABLE policies")
    db.execute("""CREATE TABLE policies (tool TEXT PRIMARY KEY, max_nodes INTEGER NOT NULL,
        procs_per_node INTEGER NOT NULL, queue TEXT NOT NULL DEFAULT 'dms-data',
        default_priority TEXT NOT NULL DEFAULT 'mid', max_priority TEXT NOT NULL DEFAULT 'high',
        preview_timeout_seconds INTEGER, execution_timeout_seconds INTEGER NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL, updated_by TEXT NOT NULL)""")
    db.execute("""INSERT INTO policies (tool, max_nodes, procs_per_node, execution_timeout_seconds, updated_at, updated_by)
                  VALUES ('dsync', 2, 16, 86400, '2026-12-01T00:00:00Z', 'ops')""")
    from dms.migrations import _column_exists, migrate
    migrate(db)
    for col in ("override_max_nodes", "override_max_procs_per_node"):
        assert _column_exists(db, "policies", col)
        if db.dialect == "sqlite":
            assert _declared_type(db, "policies", col) == "INTEGER"
    row = db.query_one("SELECT * FROM policies WHERE tool = 'dsync'")
    assert (row["max_nodes"], row["procs_per_node"], row["updated_by"]) == (2, 16, "ops")
    assert (row["override_max_nodes"], row["override_max_procs_per_node"]) == (None, None)
    # 시드가 채운 다른 도구 행도 두 칸은 NULL 이다
    assert db.query_one("SELECT override_max_nodes, override_max_procs_per_node FROM policies WHERE tool = 'scan'") == {
        "override_max_nodes": None, "override_max_procs_per_node": None}


def test_batch_limit_columns_are_declared_in_the_create_table_block():
    # 신규 DB 에선 CREATE 누락도 _ensure_columns 가 흡수한다 -- CREATE 쪽은 소스로 고정한다(diag_logs 와 같은 방식).
    import inspect
    import re
    from dms import migrations
    src = inspect.getsource(migrations._apply_migrations)
    block = re.search(r'CREATE TABLE IF NOT EXISTS policies \(.*?"""', src, re.S)
    assert block is not None
    sql = re.sub(r"--[^\n]*", "", block.group(0))
    assert re.search(r"^\s*override_max_nodes\s+INTEGER\s*,\s*$", sql, re.M)
    assert re.search(r"^\s*override_max_procs_per_node\s+INTEGER\s*\)", sql, re.M)


def test_all_tables_is_nineteen_tables_not_columns():
    # len(ALL_TABLES) 는 **테이블** 수 계약이다(슬라이스 25 가 20 으로 박제,
    # 슬라이스 27 의 runs 제거로 19). 늘든 줄든 명시 결정 없이는 여기가 먼저
    # 빨개진다 -- "새 테이블 0·삭제는 결정된 것만"의 그물.
    assert len(ALL_TABLES) == 19


def test_migrate_drops_runs_from_existing_db(db):
    # 슬라이스 27: 기배포 DB 경로. 빈 DB 는 CREATE 목록에서 빠진 것으로 끝나지만
    # 기존 DB 는 이미 만들어진 runs 를 DROP 이 지워야 한다 -- 두 경로는 다른
    # 코드다(슬라이스 25 diag_logs 의 양쪽 규약과 같은 교훈, 방향만 삭제).
    # IF NOT EXISTS 인 이유: RED 단계(현행 코드)에선 db 픽스처의 migrate 가 이미
    # runs 를 만들어 두었고, GREEN 단계에선 없다 -- 양 단계 모두에서 "구형 DB 에
    # runs 가 있는" 전제를 성립시킨 뒤 재-migrate 로 삭제를 판정한다.
    db.execute("""CREATE TABLE IF NOT EXISTS runs (
        run_id TEXT PRIMARY KEY, plan_id TEXT NOT NULL, request_id TEXT NOT NULL,
        state TEXT NOT NULL, detail TEXT, started_at TEXT NOT NULL,
        finished_at TEXT)""")
    migrate(db)
    assert "runs" not in _table_names(db)


def test_fresh_migrate_never_creates_runs(tmp_path):
    # 신규 DB 경로: CREATE 목록에서 빠졌으니 애초에 안 생긴다(DROP IF EXISTS 는
    # 여기서 no-op -- 멱등). ALL_TABLES 부재도 함께 고정한다 --
    # test_migrate_creates_all_tables 는 부분집합 검사라 "목록에서 빼먹음"은
    # 잡아도 "목록에 남아 있음"은 못 잡는다.
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    assert "runs" not in _table_names(db)
    assert "runs" not in ALL_TABLES


def test_drop_runs_executes_after_the_create_loop():
    # CREATE 문 삭제 후엔 DROP 의 위치가 기능 테스트로는 구분되지 않는다(어디
    # 있든 지금은 runs 가 없다). 순서 계약의 실질은 미래다: 부활 CREATE 가
    # 실수(머지·롤백)로 되돌아와도 "생성 후 삭제"는 '없음'으로 수렴하고, 역순이면
    # 매 migrate 가 부활시킨다 -- 제거 결정이 조용히 뒤집힌다.
    # CREATE 리터럴 위치 비교로는 부족하다: stmts 리스트 **정의**와 실행 **루프**
    # 사이에 DROP 을 끼우면 텍스트로는 CREATE 들보다 뒤인데 실행은 앞이다.
    # 그래서 실행 루프(for stmt in stmts) 대비 위치를 계약으로 건다(소스 계약
    # 테스트는 슬라이스 25 test_diag_logs_is_declared... 와 같은 계열의 타협).
    import inspect

    from dms import migrations
    src = inspect.getsource(migrations._apply_migrations)
    assert "DROP TABLE IF EXISTS runs" in src
    assert src.index("for stmt in stmts") < src.index("DROP TABLE IF EXISTS runs")


def test_migrate_creates_exactly_the_expected_tables(tmp_path):
    # 슬라이스 30(BACKLOG §2.4, 슬라이스 27 발견): ALL_TABLES(19)는 스펙 §4 도메인
    # 모델 한정이라 batches·batch_items·schema_migrations 3개가 목록 밖이다(실 DB
    # 22 테이블). len==19 그물과 부분집합 검사(test_migrate_creates_all_tables)는
    # "목록 안"만 지켜, 그 셋이 실수로 지워져도 못 잡는다. 실제 CREATE 산출물
    # 전체를 기대 집합과 **양방향 등식**으로 대조한다: 왼쪽만 크면 미결정 새
    # 테이블, 오른쪽만 크면 실수 삭제 -- 어느 쪽도 명시 결정 없이는 통과 못 한다
    # (runs 제거가 그랬듯, 파괴적 변경은 결정 + 테스트 갱신이 함께 가야 한다).
    # sqlite_sequence 는 AUTOINCREMENT 가 만드는 sqlite 내부 테이블이라 제외한다
    # (실측: 신규 migrate 직후 sqlite_master 에 이미 있다).
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    actual = {n for n in _table_names(db) if not n.startswith("sqlite_")}
    # verification_codes(2026-08-20): 계정 셀프서비스 인증번호(4자리·5분 TTL) --
    # 스펙 §4 도메인 모델 밖의 인증 보조 테이블이라 batches 류처럼 명시 추가.
    # sync_pairs(2026-09-30): 사용자 sync 허용 스토리지 쌍 -- 스펙 §4 밖의 정책 보조 테이블이라
    # verification_codes 처럼 명시 추가(ALL_TABLES 19 계약은 그대로).
    # mail_settings(2026-10-01): 포탈 메일(Knox 릴레이) 설정 단일 행 -- 같은 이유로 명시 추가.
    # verification_failures(2026-10-01): 인증번호 누적 실패(재발급으로 초기화되지 않는 무차별 대입 상한).
    # scan_report_digests(2026-10-02): 사용량 분석의 scan 리포트 요약 캐시(잡 단위, 불변 리포트의 투영).
    # node_exclusions(2026-10-02): 관리자 노드 배치 제외 목록(행 = 제외 중).
    # request_purges(2026-10-08): 요청 삭제의 정리 아웃박스(행 = k8s·아티팩트 정리 대기).
    # k8s_*(2026-10-25 dms-k8s RBAC·PV 설계 §3): 외부 k8s 클러스터 등록·동기화 이력·스냅숏 4표·SC 매핑 + 호출 노드 설정.
    # batch_schedules·batch_schedule_runs(2026-11-16): 배치 스케줄러(배치당 스케줄 하나 + 회차 이력 -- batches 류처럼 명시 추가).
    # batch_rounds(2026-11-16): 배치 회차 경계(회차 보존 정리 -- _rescan_locked 가 남긴다, batches 류처럼 명시 추가).
    # batch_deletions(2026-11-19): 배치 단위 백그라운드 삭제의 묘비·진행 장부(batches 류처럼 명시 추가).
    # api_base_checks(2026-11-23): API 파드별 artifact base 점검 기록(시작 게이트에 걸린 새 파드도 보이게 -- 명시 추가).
    # nsync_site_limits(2026-12-22): nsync Site 쌍별 추가 한도(소스 Site → 목적지 Site) -- sync_pairs 류의 정책 보조 표.
    # purged_jobs(2026-12-25): 지운 요청의 끝난 잡이 쓰던 경로(재실행 겹침 막기) -- request_purges 의 곁 표.
    assert actual == set(ALL_TABLES) | {"batches", "batch_items",
                                        "schema_migrations",
                                        "verification_codes", "sync_pairs",
                                        "mail_settings", "verification_failures",
                                        "scan_report_digests", "node_exclusions",
                                        "request_purges",
                                        "k8s_sync_settings", "k8s_clusters", "k8s_sync_runs",
                                        "k8s_storage_classes", "k8s_pvs", "k8s_pvcs",
                                        "k8s_role_bindings", "k8s_storage_class_maps",
                                        "batch_schedules", "batch_schedule_runs", "batch_rounds",
                                        "batch_deletions", "api_base_checks",
                                        "nsync_site_limits", "purged_jobs"}


def test_migrate_creates_exactly_the_expected_indexes(tmp_path):
    # 슬라이스 30(BACKLOG §2.5 슬라이스 1~4 부채): idx_requests_batch(지금은 idx_requests_batch_order) 가 CREATE
    # 되는데 어떤 테스트도 단언하지 않았다 -- 인덱스명 단언은 idx_data_jobs_created
    # 계열 2건뿐(전 테스트 실측). 인덱스는 지워져도 기능 테스트가 전부 초록인 채
    # (풀스캔) 성능만 조용히 침몰하는 부류라 존재 단언이 유일한 그물이고, 개별
    # 이름 추가는 두더지잡기라 테이블 전수와 같은 등식으로 전부(슬라이스 30 의 16개, 2026-10-08 19개)를 고정한다.
    # sqlite_autoindex_* 는 PK/UNIQUE 의 내부 산물이라 제외한다.
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    rows = db.query("SELECT name FROM sqlite_master WHERE type = 'index'")
    actual = {r["name"] for r in rows if not r["name"].startswith("sqlite_")}
    assert actual == {
        "idx_requests_resource", "idx_requests_requester", "idx_requests_state",
        # 2026-10-11: idx_requests_batch(batch_id) → (batch_id, commit_order) 복합으로 바꿨다(옛 이름은 DROP --
        # 아래 test_old_single_batch_index_is_replaced_by_the_composite_one).
        "idx_requests_batch_order", "idx_batches_status", "idx_batch_items_status",
        "idx_transitions_entity", "idx_data_jobs_state", "idx_data_jobs_created",
        "idx_data_jobs_created_sched", "idx_agent_reports_node",
        "idx_agent_reports_at", "idx_releases_component", "idx_audit_target",
        "idx_events_request", "idx_events_at",
        # 요청 삭제(2026-10-08): 삭제 트랜잭션이 요청마다 request_id 로 잡·plan 을 잠그고 지우고, 배치 항목 참조를 묻는다.
        "idx_data_jobs_request", "idx_plans_request", "idx_batch_items_request",
        # 2026-10-16 pod-gc 미완료 잡 부분 인덱스(pods_gc_at IS NULL).
        "idx_data_jobs_gc",
        # 2026-10-26 빌드 pod-gc 미완료 빌드 부분 인덱스(builds.pods_gc_at IS NULL).
        "idx_builds_gc",
        # 2026-10-26 결과 파일 자동 만료 미만료 잡 부분 인덱스(artifacts_expired_at IS NULL).
        "idx_data_jobs_expiry",
        # 2026-10-20 사용량 분석 스토리지별 조회(storage_name, state, operation, target, updated_at).
        "idx_data_jobs_scan_target",
        # 2026-10-25 k8s 인벤토리: 동기화 이력(클러스터·상태·노드별)·PVC 의 볼륨 역조회·사용자별 바인딩.
        "idx_k8s_sync_runs_cluster", "idx_k8s_sync_runs_status", "idx_k8s_sync_runs_node",
        "idx_k8s_pvcs_volume", "idx_k8s_role_bindings_user",
        # 2026-11-16 배치 스케줄러: due 질의(enabled, next_run_at)·스케줄별 회차 이력·배치 삭제 캐스케이드의 batch_id.
        "idx_batch_schedules_due", "idx_batch_schedule_runs_schedule", "idx_batch_schedule_runs_batch",
    }


def test_old_single_batch_index_is_replaced_by_the_composite_one(tmp_path):
    # 기배포 DB 경로(2026-10-11): 옛 migrate 가 만든 idx_requests_batch(batch_id) 가 있는 DB 를 다시 migrate 하면 복합
    # 인덱스가 생기고 옛 것은 지워진다(접두라 중복 -- 쓰기마다 두 벌 유지할 이유가 없다). 재실행해도 멱등이다.
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    db.execute("DROP INDEX idx_requests_batch_order")
    db.execute("CREATE INDEX idx_requests_batch ON requests (batch_id)")          # 옛 migrate 가 남긴 모양
    migrate(db)
    migrate(db)
    names = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert "idx_requests_batch_order" in names and "idx_requests_batch" not in names
    cols = [r["name"] for r in db.query("PRAGMA index_info(idx_requests_batch_order)")]
    assert cols == ["batch_id", "commit_order"]


def test_batch_filtered_list_reads_the_composite_index_without_a_sort(tmp_path):
    # 작업 목록의 한 배치 필터(?batch_id=, 3초 폴링)는 (batch_id, commit_order) 인덱스를 순서대로 읽어야 한다 -- PG 에서
    # UNIQUE(commit_order) 역방향 스캔 + batch_id 필터로 풀리면 오래된 배치는 그보다 새로운 요청 전부를 방문했다
    # (2026-10-11 검증 지적, RequestsRepository.list docstring). sqlite 의 계획으로 쿼리 모양을 고정한다: 그 인덱스를
    # 쓰고, 정렬용 임시 B-tree 가 없다(= 인덱스 순서가 곧 결과 순서라 LIMIT 만큼만 읽는다).
    from dms.repositories import Repositories
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    captured = []
    orig = db.query

    def spy(sql, params=None):
        if "FROM requests" in sql and "batch_id >=" in sql:
            captured.append((sql, params))
        return orig(sql, params)

    db.query = spy
    Repositories(db).requests.list(batch_id="b" * 32, before=10, limit=50)
    db.query = orig
    ((sql, params),) = captured
    plan = " | ".join(r["detail"] for r in db.query("EXPLAIN QUERY PLAN " + sql, params))
    assert "idx_requests_batch_order" in plan, plan
    assert "TEMP B-TREE" not in plan, plan


def test_usage_storage_queries_read_the_scan_target_index(tmp_path):
    # 2026-10-20 사용량 분석 스토리지별 조회: 탭 목록(머리)·묶음 최근 잡(storage = :sn AND target IN)·한 타깃 이력이
    # idx_data_jobs_scan_target 을 탄다 -- 빠지면 전부 성공 잡 전체를 훑는다. 열 순서도 고정한다(선두 storage_name 이라
    # 스토리지 하나로 좁히고, target 다음 updated_at 이라 한 타깃 이력이 정렬 없이 나온다). 탭 요약(전 스토리지 GROUP BY)은
    # 계획기 몫이라 단언하지 않는다(덮는 인덱스라 PG 가 고를 수 있을 뿐 -- 통계 없는 sqlite 는 idx_data_jobs_state 를 고른다).
    # PG 의 generic plan 함정(부분 인덱스 + 바인딩 state)은 sqlite 계획으로 못 잡는다 -- 그래서 부분 인덱스가 아니다
    # (migrations 주석; PG16 EXPLAIN (GENERIC_PLAN) 으로 위 세 질의가 이 인덱스를 타는 것을 2026-10-20 에 확인).
    from dms.repositories import Repositories
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    cols = [r["name"] for r in db.query("PRAGMA index_info(idx_data_jobs_scan_target)")]
    assert cols == ["storage_name", "state", "operation", "target", "updated_at"]
    repos = Repositories(db)
    captured = []
    orig = db.query

    def spy(sql, params=None):
        captured.append((sql, params))
        return orig(sql, params)

    db.query = spy
    repos.data_jobs.scan_target_heads(storage="s1", limit=100)
    repos.data_jobs.recent_scans_for_targets("s1", ["a", "b"], per_target=2)
    repos.data_jobs.succeeded_scans_for_target("s1", "a", limit=30)
    db.query = orig
    assert len(captured) == 3
    for sql, params in captured:
        plan = " | ".join(r["detail"] for r in db.query("EXPLAIN QUERY PLAN " + sql, params))
        assert "idx_data_jobs_scan_target" in plan, (sql, plan)


def test_usage_filter_queries_keep_the_scan_target_index(tmp_path):
    # 2026-10-29 사용량 분석 필터(인덱스 집합 무변경): 요청자 필터·맞는 대상 수를 건 머리 질의와 PV 주소 scan 기록 조회도
    # idx_data_jobs_scan_target 으로 스토리지 하나에 내려간다(요청자 서브쿼리는 비상관이라 idx_requests_requester 를 한 번 탄다).
    # PG generic plan 은 리뷰 단계에서 EXPLAIN (GENERIC_PLAN) 으로 잰다(routes_usage._WINDOW_LIMIT 주석).
    from dms.repositories import Repositories
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    repos = Repositories(db)
    captured = []
    orig = db.query

    def spy(sql, params=None):
        captured.append((sql, params))
        return orig(sql, params)

    db.query = spy
    repos.data_jobs.scan_target_heads(storage="s1", requester="alice", limit=101, with_matched=True)
    repos.data_jobs.scan_target_heads(storage="s1", path="team", requester="alice", sort="scans", limit=None)
    repos.data_jobs.recorded_pv_blocks("s1", ["a", "b"])
    # 검색 토큰(2026-10-29 -- lower(target) LIKE 는 인덱스로 거를 수 없지만 storage_name 접두로 스토리지 하나에 내려가는 건 같다)
    repos.data_jobs.scan_target_heads(storage="s1", tokens=["Team", "a_b"], limit=101, with_matched=True)
    db.query = orig
    assert len(captured) == 4
    for sql, params in captured:
        plan = " | ".join(r["detail"] for r in db.query("EXPLAIN QUERY PLAN " + sql, params))
        assert "idx_data_jobs_scan_target" in plan, (sql, plan)
    plan = " | ".join(r["detail"] for r in db.query("EXPLAIN QUERY PLAN " + captured[0][0], captured[0][1]))
    assert "idx_requests_requester" in plan, plan


def _ensure_pairs():
    # _ensure_columns 의 (table, column, type) 목록은 함수 안 리터럴이라 import 로
    # 닿을 수 없다 -- 소스 정규식으로 뽑는다(모듈 상수 승격은 소스 무접촉 원칙
    # 밖: 소스 계약 추출은 슬라이스 25/27 계열의 타협이다).
    import inspect
    import re

    from dms import migrations
    src = inspect.getsource(migrations._ensure_columns)
    return re.findall(r'\("(\w+)", "(\w+)", "(\w+)"\)', src)


# 초기 배포(v1) 스키마의 컬럼 -- **역사적 사실이라 불변이다**(이 파일의 구형 재생성
# 픽스처들과 현재 소스에서 실측·검산). 이후 태어난 모든 컬럼은 CREATE(신규 DB)와
# _ensure_columns(기배포 DB) 양쪽에 있어야 한다는 이중 경로 규약(슬라이스 14 실
# 500 교훈)의 기준선. 여기 컬럼을 추가하는 것은 "그 컬럼은 ensure 없이도 모든
# 배포에 존재한다"는 주장이므로, 새 컬럼을 넣으려고 이 집합을 늘리면 안 된다.
_V1_COLUMNS = {
    "requests": {"request_id", "commit_order", "operation", "requester_id",
                 "actor", "resource_key", "priority", "payload", "state",
                 "created_at", "updated_at"},
    "data_jobs": {"job_id", "request_id", "operation", "tool", "storage_name",
                  "source_storage", "destination_storage", "source",
                  "destination", "target", "options", "priority", "state",
                  "reason_code", "preview_fingerprint", "preview_expires_at",
                  "volcano_job_ref", "artifact_uri", "result_summary",
                  "created_at", "updated_at"},
    "control_state": {"id", "maintenance", "drain", "reason", "changed_by",
                      "changed_at"},
    "builds": {"build_id", "repo_url", "git_ref", "commit_sha", "images",
               "node_name", "state", "reason_code", "log_uri", "created_at",
               "finished_at"},
    "releases": {"id", "component", "image", "tag", "digest", "state", "actor",
                 "applied_at"},
    # 2026-10-25 편입(dms-k8s 설계 §3 -- storages.kind 추가 때): v1 storages 는 user_enabled 이전 모양이다(그 컬럼은
    # 2026-09-30 에 이중 경로로 태어났다 -- ensure 목록에 있다).
    "storages": {"storage_name", "mount_path", "managed_root", "backend_type", "enabled",
                 "status", "status_detail", "created_at", "updated_at", "updated_by"},
    # 2026-12-15 편입(정책 배치 지정 상한 override_max_nodes·override_max_procs_per_node 추가 때): v1 policies 는 첫 스키마
    # 커밋(134e1138)의 CREATE 와 같은 모양이다 -- 그 뒤 칸이 늘지 않았다. 편입 전에는 이 등식이 policies 를 보지 않아, CREATE
    # 에만 칸을 넣고 _ensure_columns 를 빠뜨려도 신규 DB 시험은 전부 초록이었다(기배포 DB 만 정책 PUT 500).
    "policies": {"tool", "max_nodes", "procs_per_node", "queue", "default_priority", "max_priority",
                 "preview_timeout_seconds", "execution_timeout_seconds", "enabled", "updated_at", "updated_by"},
}


def test_every_post_v1_column_rides_both_migration_paths(tmp_path):
    # 일반 그물(BACKLOG §2.5 "ALTER 경로 일반 회귀 커버리지 갭" -- 슬라이스 14 가
    # 파킹했고 그 파킹이 실제 프로덕션 500 을 냈다): 컬럼별 구형 재생성 테스트는
    # 이미 태어난 컬럼만 지킨다 -- CREATE 에만 넣고 _ensure_columns 를 잊는 미래
    # 컬럼은 신규 DB(테스트 전부)에선 멀쩡하고 기배포 DB(라이브)에서만 없다.
    # 등식: 현재 전체 컬럼 = v1 ∪ ensure 목록. 정상 진화(양쪽 추가)는 v1 무수정
    # 으로 통과하고, 규율 위반과 무결정 삭제만 빨개진다.
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    pairs = _ensure_pairs()
    assert len(pairs) == 68      # + data_jobs·purged_jobs.exec_unsettled_at·data_jobs.path_hold_at·path_hold_seconds 4(2026-12-25) 추출 자기 검증 -- 0 매치면 등식이 공허해진다(프록시 3 + 호스트 네트워크 1 + CA 1 + storages.user_enabled 1 + portal_subtitle 1 + batches.preview_round 1 + batches.auto_confirm_by 1 + accounts.root_granted 1 + data_jobs.pods_gc_at 1 + storages.kind 1 + requests.target_label 1 + storages.default_uid·default_gid 2 + builds.pods_gc_at 1 + data_jobs.artifacts_expired_at·request_purges.kind 2 + k8s_clusters.check_requested_at 1 + accounts.session_epoch 1 + batch_schedules.pruned_at·pruned_total 2 + request_purges.purge_group 1 + control_state.artifact_base_check_node 1 + data_jobs.skip_preview_grant·batches.skip_preview_by 2 + batch_items.failure_evidence 1 + releases.redeploy 1 + policies.override_max_nodes·override_max_procs_per_node 2 + storages.site 1)
    for table, v1 in _V1_COLUMNS.items():
        cols = {r["name"] for r in db.query(f"PRAGMA table_info({table})")}
        ensured = {c for t, c, _ in pairs if t == table}
        assert cols == v1 | ensured, table


def test_ensure_columns_types_match_create_declarations(tmp_path):
    # 선언형 패리티의 일반화: files_count 계열(BIGINT/int4 실 사고)과 diag_logs 만
    # 컬럼별 형 단언이 있었다. 신규 DB 의 선언형은 CREATE 산출물이므로 ensure
    # 목록의 형과 전 컬럼 대조하면 두 경로가 같은 형으로 수렴함이 고정된다 --
    # 다르면 기배포 DB 만 다른 형으로 굳는다(int4 천장 사고의 일반형).
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    pairs = _ensure_pairs()
    # 추출 자기 검증을 이 테스트에도 둔다 -- 위 등식 테스트가 지워지거나 홀로
    # 실행될 때 정규식이 0 매치면 아래 루프가 공허하게 통과하기 때문이다.
    assert len(pairs) == 68      # + data_jobs·purged_jobs.exec_unsettled_at·data_jobs.path_hold_at·path_hold_seconds 4(2026-12-25) + releases.redeploy(2026-12-12) + policies 배치 지정 상한 둘(2026-12-15) + storages.site(2026-12-22)
    for table, column, coltype in pairs:
        assert _declared_type(db, table, column) == coltype, (table, column)


def test_column_exists_pg_scopes_to_current_schema():
    # 미필터 쿼리는 DB 의 모든 스키마에서 (table, column)을 찾는다 -- 다른
    # 스키마의 동명 테이블(백업 복원 등)이 "이미 있다"로 오판되면 ALTER 를
    # 건너뛰어 라이브만 컬럼이 없는 슬라이스 14 실 500 이 재현된다(BACKLOG §2.5
    # "단일 스키마 배포에서만 안전"). 비정규화 DDL 이 떨어지는 current_schema()
    # 만 본다 -- 'public' 하드코드는 search_path 를 바꾼 배포에서 또 틀린다.
    from dms.migrations import _column_exists
    fake = _FakeDb("postgresql", "bigint")
    assert _column_exists(fake, "data_jobs", "diag_logs") is True
    sql, params = fake.queries[-1]
    assert "table_schema = current_schema()" in sql
    assert params == {"t": "data_jobs", "c": "diag_logs"}


def test_widen_count_columns_scopes_to_current_schema():
    # _column_exists 와 같은 이유의 쌍둥이: 남의 스키마 int4 를 보면 매 배포
    # 불필요한 ACCESS EXCLUSIVE ALTER, 남의 bigint 를 보면 진짜 int4 가 영영
    # 안 넓혀진다(침묵 실패 -- 더 나쁜 방향).
    from dms.migrations import _widen_count_columns
    fake = _FakeDb("postgresql", "bigint")
    _widen_count_columns(fake)
    assert len(fake.queries) == 2            # files_count·bytes_count 각 1회
    assert all("table_schema = current_schema()" in sql
               for sql, _ in fake.queries)



def test_migrate_adds_preview_summary_to_existing_data_jobs(db):
    # 2026-09-17: 미리보기 요약 사본. 기배포 DB 는 CREATE 를 다시 안 타므로
    # _ensure_columns 쪽이 빠지면 첫 ConfirmPending 전이의 set_preview UPDATE 가
    # 라이브에서만 500 을 낸다(diag_logs·files_count 와 같은 재현 시나리오).
    db.execute("DROP TABLE data_jobs")
    db.execute("""CREATE TABLE data_jobs (job_id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL, operation TEXT NOT NULL, tool TEXT,
        storage_name TEXT, source_storage TEXT, destination_storage TEXT,
        source TEXT, destination TEXT, target TEXT, options TEXT NOT NULL,
        priority TEXT NOT NULL, state TEXT NOT NULL, reason_code TEXT,
        preview_fingerprint TEXT, preview_expires_at TEXT, volcano_job_ref TEXT,
        artifact_uri TEXT, result_summary TEXT, files_count BIGINT,
        bytes_count BIGINT, worker_pool TEXT, precondition TEXT,
        confirmed_fingerprint TEXT, phase_refs TEXT, submit_wait_seconds BIGINT,
        exec_submitted_at TEXT, sched_wait_seconds BIGINT, diag_logs TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    from dms.migrations import _column_exists, migrate
    migrate(db)
    assert _column_exists(db, "data_jobs", "preview_summary")
    assert _declared_type(db, "data_jobs", "preview_summary") == "TEXT"


def test_migrate_adds_artifact_expiry_columns_to_existing_tables(db):
    # 2026-10-26 결과 파일 자동 만료: data_jobs.artifacts_expired_at·request_purges.kind -- 기배포 DB 는 CREATE 를 다시 안
    # 타므로 _ensure_columns 가 보태야 한다(슬라이스 14 의 실 500 교훈). 기존 행은 NULL(= 만료 전 / 요청 삭제 행)로 남고,
    # 미만료 부분 인덱스는 컬럼 보강 뒤에 생긴다.
    db.execute("DROP INDEX IF EXISTS idx_data_jobs_expiry")
    db.execute("ALTER TABLE data_jobs DROP COLUMN artifacts_expired_at")
    db.execute("DROP TABLE request_purges")
    db.execute("""CREATE TABLE request_purges (request_id TEXT PRIMARY KEY, jobs TEXT NOT NULL, artifact_base TEXT,
        stage TEXT NOT NULL, outcomes TEXT, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
        next_attempt_at TEXT NOT NULL, requested_by TEXT NOT NULL, requested_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    db.execute("""INSERT INTO request_purges (request_id, jobs, artifact_base, stage, attempts, next_attempt_at,
        requested_by, requested_at, updated_at) VALUES ('r1', '[]', '/b', 'k8s', 0, 't', 'op', 't', 't')""")
    from dms.migrations import _column_exists, migrate
    assert not _column_exists(db, "data_jobs", "artifacts_expired_at")
    migrate(db)
    assert _column_exists(db, "data_jobs", "artifacts_expired_at")
    assert _column_exists(db, "request_purges", "kind")
    assert _declared_type(db, "data_jobs", "artifacts_expired_at") == "TEXT"
    assert _declared_type(db, "request_purges", "kind") == "TEXT"
    assert db.query_one("SELECT kind FROM request_purges WHERE request_id = 'r1'")["kind"] is None
    assert db.query_one("SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_data_jobs_expiry'")


def test_artifact_expiry_columns_are_declared_in_the_create_table_blocks():
    import inspect
    import re
    from dms import migrations
    src = inspect.getsource(migrations._apply_migrations)
    for table, line in (("data_jobs", r"^\s*artifacts_expired_at\s+TEXT\s*,\s*$"),
                        ("request_purges", r"^\s*kind\s+TEXT\s*,\s*$"),
                        ("request_purges", r"^\s*purge_group\s+TEXT\)\s*\"\"\",?\s*$")):
        block = re.search(rf'CREATE TABLE IF NOT EXISTS {table} .*?"""', src, re.S)
        assert block is not None, table
        assert re.search(line, re.sub(r"--[^\n]*", "", block.group(0)), re.M), table


def test_preview_summary_is_declared_in_the_create_table_block():
    # diag_logs 와 같은 이유: 신규 DB 에선 CREATE 누락을 _ensure_columns 가 흡수해
    # PRAGMA 로는 두 경로를 구분할 수 없다 -- CREATE 쪽 선언은 소스로 고정한다.
    import inspect
    import re
    from dms import migrations
    src = inspect.getsource(migrations._apply_migrations)
    block = re.search(r'CREATE TABLE IF NOT EXISTS data_jobs.*?"""', src, re.S)
    assert block is not None
    sql = re.sub(r"--[^\n]*", "", block.group(0))
    assert re.search(r"^\s*preview_summary\s+TEXT\s*,\s*$", sql, re.M)


def test_migrate_adds_k8s_columns_to_existing_storages_and_requests(db):
    # dms-k8s(2026-10-25 설계 §3): storages.kind(D11)·requests.target_label(D17) -- 기배포 DB 는 CREATE 를 다시 안 타므로
    # _ensure_columns 가 보태야 한다(슬라이스 14 의 실 500 교훈). 기존 행은 NULL(= filesystem / 표기 없음)로 남는다.
    db.execute("DROP TABLE storages")
    db.execute("""CREATE TABLE storages (storage_name TEXT PRIMARY KEY, mount_path TEXT NOT NULL,
        managed_root TEXT NOT NULL, backend_type TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
        user_enabled INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'Unknown', status_detail TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT NOT NULL)""")
    db.execute("""INSERT INTO storages (storage_name, mount_path, managed_root, backend_type, created_at,
        updated_at, updated_by) VALUES ('s1', '/m', '/m/d', 'cephfs', 't', 't', 'x')""")
    db.execute("DROP TABLE requests")
    db.execute("""CREATE TABLE requests (request_id TEXT PRIMARY KEY,
        commit_order INTEGER NOT NULL UNIQUE, operation TEXT NOT NULL,
        requester_id TEXT NOT NULL, actor TEXT NOT NULL, resource_key TEXT NOT NULL,
        priority TEXT NOT NULL DEFAULT 'mid', payload TEXT NOT NULL, state TEXT NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, batch_id TEXT, auth_method TEXT)""")
    from dms.migrations import _column_exists, migrate
    migrate(db)
    migrate(db)                                     # 멱등
    assert _column_exists(db, "storages", "kind") and _column_exists(db, "requests", "target_label")
    assert _declared_type(db, "storages", "kind") == "TEXT"
    assert _declared_type(db, "requests", "target_label") == "TEXT"
    assert db.query_one("SELECT kind FROM storages WHERE storage_name = 's1'")["kind"] is None


def test_k8s_columns_are_declared_in_the_create_table_blocks():
    # 신규 DB 에선 CREATE 누락을 _ensure_columns 가 흡수해 PRAGMA 로는 두 경로를 구분할 수 없다(diag_logs 와 같은 이유) --
    # CREATE 쪽 선언은 소스로 고정한다.
    import inspect
    import re
    from dms import migrations
    src = inspect.getsource(migrations._apply_migrations)
    # storages.kind 뒤에는 2026-10-26 기본 소유 칸이 이어진다 -- 마지막 칸(「)」)이든 중간 칸(「,」)이든 선언만 고정한다.
    # storages.site(2026-12-22)도 같은 그물에 -- 두 경로 중 CREATE 만 빠지면 신규 DB 시험이 전부 초록이다.
    for table, column in (("storages", "kind"), ("storages", "site"), ("requests", "target_label")):
        block = re.search(rf'CREATE TABLE IF NOT EXISTS {table} \(.*?"""', src, re.S)
        assert block is not None, table
        sql = re.sub(r"--[^\n]*", "", block.group(0))
        assert re.search(rf"^\s*{column}\s+TEXT\s*[,)]", sql, re.M), (table, column)


def test_storage_default_owner_columns_are_declared_bigint_in_the_create_table_block():
    # 2026-10-26 스토리지 기본 소유 uid·gid: 신규 DB 의 CREATE 누락은 _ensure_columns 가 흡수해 PRAGMA 로 못 가른다(위와 같은
    # 이유) -- CREATE 쪽 선언을 소스로 고정한다. BIGINT 는 int4 천장(2147483647 < 4294967294) 때문이고, NOT NULL DEFAULT 0 은
    # 「생략 = root:root」(사용자 지정 기본값)를 신규 DB 의 모양으로 둔다.
    import inspect
    import re
    from dms import migrations
    src = inspect.getsource(migrations._apply_migrations)
    block = re.search(r'CREATE TABLE IF NOT EXISTS storages \(.*?"""', src, re.S)
    assert block is not None
    sql = re.sub(r"--[^\n]*", "", block.group(0))
    for column in ("default_uid", "default_gid"):
        assert re.search(rf"^\s*{column}\s+BIGINT\s+NOT NULL\s+DEFAULT 0\s*[,)]", sql, re.M), column


def test_migrate_adds_and_backfills_storage_default_owner_on_an_existing_db(db):
    # 기배포 DB(kind 까지 있는 2026-10-25 모양의 storages)는 CREATE 를 다시 안 탄다 -- _ensure_columns 가 ALTER 로 보태고
    # _backfill_storage_default_owner 가 NULL 을 0(root:root)으로 채운다. 관리자가 정한 값(0 포함)은 두 번째 migrate 가 덮지
    # 않는다(멱등 -- 필터가 IS NULL). 한쪽 칸만 NULL 인 행도 다른 칸을 보존한다.
    db.execute("DROP TABLE storages")
    db.execute("""CREATE TABLE storages (storage_name TEXT PRIMARY KEY, mount_path TEXT NOT NULL,
        managed_root TEXT NOT NULL, backend_type TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
        user_enabled INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'Unknown', status_detail TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT NOT NULL, kind TEXT)""")
    for name in ("old-a", "old-b"):
        db.execute("""INSERT INTO storages (storage_name, mount_path, managed_root, backend_type, created_at,
            updated_at, updated_by, kind) VALUES (:n, '/m', '/m/d', 'nfs', 't', 't', 'x', 'pv')""", {"n": name})
    from dms.migrations import _column_exists, migrate
    from dms.repositories.k8s import storage_default_owner
    migrate(db)
    assert _column_exists(db, "storages", "default_uid") and _column_exists(db, "storages", "default_gid")
    # 형 대조는 방언별로(이 테스트는 DMS_TEST_DB=postgresql 갈래에서도 돈다 -- ALTER 경로의 int4 천장은 PG 에서만 드러난다).
    if db.dialect == "postgresql":
        types = {r["column_name"]: r["data_type"] for r in db.query(
            """SELECT column_name, data_type FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = 'storages'""")}
        assert (types["default_uid"], types["default_gid"]) == ("bigint", "bigint")
    else:
        assert _declared_type(db, "storages", "default_uid") == "BIGINT"
        assert _declared_type(db, "storages", "default_gid") == "BIGINT"
    rows = {r["storage_name"]: r for r in db.query("SELECT * FROM storages")}
    assert {n: (r["default_uid"], r["default_gid"]) for n, r in rows.items()} == {"old-a": (0, 0), "old-b": (0, 0)}
    assert storage_default_owner(rows["old-a"]) == "0:0"
    db.execute("UPDATE storages SET default_uid = 4294967294, default_gid = 0 WHERE storage_name = 'old-a'")
    db.execute("UPDATE storages SET default_uid = 2000, default_gid = NULL WHERE storage_name = 'old-b'")
    migrate(db)                                     # 멱등 -- 정한 값(0 포함)은 그대로, NULL 칸만 채운다
    rows = {r["storage_name"]: (r["default_uid"], r["default_gid"]) for r in db.query("SELECT * FROM storages")}
    assert rows == {"old-a": (4294967294, 0), "old-b": (2000, 0)}


def test_migrate_adds_the_site_column_to_an_existing_storages_table_as_unassigned(db):
    # 2026-12-22 스토리지 Site: 기배포 DB(기본 소유 칸까지 있는 모양)는 CREATE 를 다시 안 탄다 -- _ensure_columns 가 보태고, 기존 행은
    # NULL(= 미지정)로 남는다. 백필하지 않는다(위치를 지어내지 않는다 -- 화면이 「미지정」으로 드러내고 관리자가 채운다). 두 번째 migrate
    # 도 관리자가 채운 값·미지정을 건드리지 않는다. 새 표 nsync_site_limits 는 CREATE IF NOT EXISTS 가 기배포 DB 에도 만든다.
    db.execute("DROP TABLE storages")
    db.execute("DROP TABLE nsync_site_limits")
    db.execute("""CREATE TABLE storages (storage_name TEXT PRIMARY KEY, mount_path TEXT NOT NULL,
        managed_root TEXT NOT NULL, backend_type TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
        user_enabled INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'Unknown', status_detail TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT NOT NULL, kind TEXT,
        default_uid BIGINT NOT NULL DEFAULT 0, default_gid BIGINT NOT NULL DEFAULT 0)""")
    for name in ("old-a", "old-b"):
        db.execute("""INSERT INTO storages (storage_name, mount_path, managed_root, backend_type, created_at,
            updated_at, updated_by) VALUES (:n, '/m', '/m/d', 'nfs', 't', 't', 'x')""", {"n": name})
    from dms.migrations import _column_exists, migrate
    from dms.repositories import Repositories
    migrate(db)
    assert _column_exists(db, "storages", "site")
    if db.dialect != "postgresql":                 # PG 갈래에는 PRAGMA 가 없다
        assert _declared_type(db, "storages", "site") == "TEXT"
    repos = Repositories(db)
    assert [r["site"] for r in repos.storages.list()] == [None, None]
    # 업그레이드한 DB 에서도 수정·한도 저장이 된다(슬라이스 14 의 실 500 교훈 -- 없는 칸을 쓰는 UPDATE)
    repos.storages.update("old-a", mount_path="/m", managed_root="/m/d", backend_type="nfs", enabled=True, actor="ops",
                          site="DC1")
    repos.nsync_site_limits.upsert("DC1", "DC1", max_nodes=1, procs_per_node=None, actor="ops")
    migrate(db)                                     # 멱등
    assert {r["storage_name"]: r["site"] for r in repos.storages.list()} == {"old-a": "DC1", "old-b": None}
    assert len(repos.nsync_site_limits.list()) == 1


def test_migrate_adds_check_requested_at_to_existing_k8s_clusters(db):
    # 2026-10-28 보조 연결 확인: k8s_clusters 는 2026-10-25 에 태어나 기배포 DB 가 있다 -- CREATE 를 다시 안 타므로
    # _ensure_columns 가 보태야 한다(슬라이스 14 의 실 500 교훈). 기존 행은 NULL(= 요청 없음, 종전 동작). CREATE 쪽 선언은
    # 신규 DB 에서 _ensure_columns 가 흡수해 PRAGMA 로 못 가르므로 소스로 고정한다.
    import inspect
    import re
    from dms import migrations
    from dms.migrations import _column_exists
    db.execute("DROP TABLE k8s_clusters")
    db.execute("""CREATE TABLE k8s_clusters (name TEXT PRIMARY KEY, api_server TEXT NOT NULL, tls_server_name TEXT,
        ca_pem TEXT, insecure_skip_tls_verify INTEGER NOT NULL DEFAULT 0, token_enc TEXT,
        enabled INTEGER NOT NULL DEFAULT 1, fingerprint TEXT, sync_requested_at TEXT, last_attempt_at TEXT,
        last_success_at TEXT, last_reason TEXT, last_error TEXT, consecutive_failures INTEGER NOT NULL DEFAULT 0,
        server_version TEXT, failover_after TEXT, config_rev INTEGER NOT NULL DEFAULT 0, applied_run_seq INTEGER,
        created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_by TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    db.execute("""INSERT INTO k8s_clusters (name, api_server, created_by, created_at, updated_by, updated_at)
                  VALUES ('c1', 'https://a:6443', 'x', 't', 'x', 't')""")
    migrate(db)
    migrate(db)                                     # 멱등
    assert _column_exists(db, "k8s_clusters", "check_requested_at")
    if db.dialect != "postgresql":
        assert _declared_type(db, "k8s_clusters", "check_requested_at") == "TEXT"
    assert db.query_one("SELECT check_requested_at FROM k8s_clusters WHERE name = 'c1'")["check_requested_at"] is None
    block = re.search(r'CREATE TABLE IF NOT EXISTS k8s_clusters \(.*?"""', inspect.getsource(migrations._apply_migrations),
                      re.S)
    assert block is not None and re.search(r"^\s*check_requested_at\s+TEXT\s*,", block.group(0), re.M)


def test_k8s_tables_carry_no_request_or_job_reference_columns(tmp_path):
    # 요청 삭제 그물(test_request_delete_covers_every_reference_table)은 request_id·job_id·entity_id 이름의 컬럼만 본다 --
    # k8s 인벤토리는 요청·잡을 가리키지 않으므로 그 이름을 쓰지 않는다(쓰면 삭제 목록 결정이 필요해진다).
    db = Database.connect(f"sqlite:///{tmp_path}/t.db")
    migrate(db)
    for table in ("k8s_sync_settings", "k8s_clusters", "k8s_sync_runs", "k8s_storage_classes", "k8s_pvs",
                  "k8s_pvcs", "k8s_role_bindings", "k8s_storage_class_maps"):
        cols = {r["name"] for r in db.query(f"PRAGMA table_info({table})")}
        assert cols and not cols & {"request_id", "job_id", "entity_id"}, table
