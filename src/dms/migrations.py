"""전체 스키마. CREATE TABLE IF NOT EXISTS 선언 스크립트 — 스펙 §4 도메인 모델의 테이블 19개(슬라이스 27 에서 死物 runs 제거)."""
from .db import Database, iso_epoch, utc_now_iso

ALL_TABLES = (
    "requests", "plans", "results", "state_transitions",
    "data_jobs", "storages", "policies",
    "identity_denylist", "identity_probe_targets",
    "agent_reports", "agent_nodes",
    "accounts", "user_scan_paths",
    "builds", "releases",
    "component_leases", "control_state", "audit_log", "events",
)


# PostgreSQL 어드바이저리 락 키(임의 32비트 상수 "DMS\x10" = 1145918224). migrate()
# 전체를 직렬화하는 전역 락이라 값 자체에 의미는 없다 -- 이 저장소의 유일한 어드바이저리
# 락 사용처라 충돌도 없다. 바꾸면 구/신 이미지가 서로 다른 락을 잡아 경합이 부활한다.
#
# 반드시 2**63 미만을 유지할 것. pg_advisory_lock의 인자는 bigint인데, psycopg는
# 2**63 이상의 파이썬 int를 numeric OID로 보낸다. numeric -> bigint는 암시적 캐스트가
# 없어 "더 큰 값이니 더 안전하겠지"라며 64비트로 넓히는 순간 런타임에
# `function pg_advisory_lock(numeric) does not exist`로 죽는다 -- 그 시점이 하필
# initContainer라 모든 파드가 기동에 실패한다. 32비트로 충분하다(중복이 없으므로).
MIGRATE_LOCK_KEY = 0x444D5310


def migrate(db: Database) -> None:
    """스키마 적용 진입점(시그니처 불변 -- cli.py 와 테스트 conftest 가 그대로 쓴다).

    initContainer 도입(슬라이스 16 설계 §2.2)으로 api·controller 두 파드가 동시에
    이걸 돌린다. _ensure_columns 가 "존재 확인 후 ALTER"(비 IF NOT EXISTS)라 동시
    실행이면 뒤쪽이 42701(column already exists)로 죽는다 -- pg_advisory_lock 으로
    전 구간을 직렬화한다. psycopg 연결은 autocommit(db.py)이라 락이 트랜잭션 경계와
    무관하게 세션에 붙는다. SQLite 는 로컬 단일 파일(개발·테스트 전용)이라 no-op.
    락 획득 실패(연결 단절 등)는 그대로 예외로 올라가 initContainer 를 실패시킨다 --
    스키마가 불확실한 채 앱이 뜨는 것보다 낫다(설계 §4). one-shot Job
    (30-migrate-job.yaml)도 같은 경로를 지나므로 함께 안전해진다."""
    locked = db.dialect == "postgresql"
    if locked:
        db.execute("SELECT pg_advisory_lock(:k)", {"k": MIGRATE_LOCK_KEY})
    try:
        _apply_migrations(db)
    finally:
        if locked:
            # 예외 경로에서도 반드시 해제(설계 §5) -- 세션 락은 커넥션이 살아 있는 한
            # 남아, 같은 커넥션의 다음 migrate 를 영원히 기다리게 한다.
            db.execute("SELECT pg_advisory_unlock(:k)", {"k": MIGRATE_LOCK_KEY})


def _apply_migrations(db: Database) -> None:
    auto_pk = ("INTEGER PRIMARY KEY AUTOINCREMENT" if db.dialect == "sqlite"
               else "BIGSERIAL PRIMARY KEY")
    stmts = [
        "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)",
        """CREATE TABLE IF NOT EXISTS requests (
            request_id TEXT PRIMARY KEY,
            commit_order INTEGER NOT NULL UNIQUE,
            operation TEXT NOT NULL,
            requester_id TEXT NOT NULL,
            actor TEXT NOT NULL,
            resource_key TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'mid',
            payload TEXT NOT NULL,
            state TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            batch_id TEXT,
            -- 슬라이스 19: 요청을 만든 인증 방식(session/token). planner 가 특권 승격을
            -- session 요청에만 허용하는 심층 방어에 쓴다(설계 §2.2-2). 기존 행/기본은
            -- token(비특권) -- 승격은 명시적으로 session 일 때만.
            auth_method TEXT,
            -- 사람이 읽는 대상 표기(2026-10-25 dms-k8s D17). PV 주소로 낸 요청이면 「PV 이름 — ns (sc) / 하위경로」,
            -- 직접 경로(raw)면 NULL -- 표시·작업 목록 경로 검색용일 뿐 실행 경로(resource_key·payload)와 무관하다.
            target_label TEXT)""",
        "CREATE INDEX IF NOT EXISTS idx_requests_resource ON requests (resource_key, commit_order)",
        "CREATE INDEX IF NOT EXISTS idx_requests_requester ON requests (requester_id, commit_order)",
        "CREATE INDEX IF NOT EXISTS idx_requests_state ON requests (state, commit_order)",
        """CREATE TABLE IF NOT EXISTS batches (
            batch_id TEXT PRIMARY KEY,
            operation TEXT NOT NULL,
            requester_id TEXT NOT NULL,
            actor TEXT NOT NULL,
            status TEXT NOT NULL,
            max_concurrency INTEGER NOT NULL,
            options TEXT NOT NULL,
            note TEXT,
            item_count INTEGER NOT NULL DEFAULT 0,
            succeeded_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            -- 슬라이스 32 배치 실행 제어: NULL = 미지정(정책 기본값) — null≠0.
            -- orchestrator 가 batch 행을 읽어 자식 request 에 전달한다.
            priority TEXT,
            node_count INTEGER,
            -- 노드당 프로세스 수 override: node_count 와 같은 규칙의 미러 —
            -- NULL = 미지정(정책 기본값), planner 가 정책 배치 지정 상한(nsync 는 Site 쌍 한도까지)으로 캡.
            procs_per_node INTEGER,
            -- 배치 특권 실행: 단건 제출의 owner_username 경로 이식. NULL = 비특권
            -- 현행(자식 payload 에 키 자체가 실리지 않는다 — null≠0).
            owner_username TEXT,
            -- 배치 이름(운영자 식별용 자유 텍스트, 선택). NULL = 이름 없음 —
            -- 빈 문자열을 저장하지 않는다(라우트가 trim 후 빈값을 NULL 로 접는다).
            name TEXT,
            -- 배치 생성 시점의 인증 방식(session/token) 박제 — 자식 request 의
            -- auth_method 가 이 값을 물려받는다(requests.auth_method 선례와 같은
            -- 「왜」: planner 가 특권 승격을 session 에만 허용하는 심층 방어의
            -- 재료다. 기계 고정 "token" 시절엔 LDAP 밖 로컬 admin 의 배치 자식이
            -- 전부 ldap_identity_not_found 로 즉시 거부됐다). NULL(구형 행)은
            -- orchestrator 가 token 으로 접는다 — 모름은 특권 쪽으로 읽지 않는다.
            auth_method TEXT,
            -- 확인 회차(2026-10-07): Previewing → PreviewReady 전이(mark_preview_ready)마다 +1. 운영자의
            -- 「배치 확인」은 대화상자를 연 회차를 실어 보내고 확인 CAS 가 같은 회차일 때만 통과한다 --
            -- 확인 대기 → 다시 미리보기 → 확인 대기(ABA) 사이에 생긴, 운영자가 보지 않은 항목까지 확인되지
            -- 않게. NULL(구형 행·한 번도 확인 대기가 안 된 배치) = 0회차(repo 가 읽을 때 0 으로 접는다).
            preview_round INTEGER,
            -- 배치 자동 확인(sync 2026-10-11, rm 2026-10-21 -- domain.auto_confirmable): 켠 특권 세션 관리자 이름.
            -- NULL = 꺼짐(기본, 사람이 「배치 확인」).
            -- 켜져 있으면 PreviewReady 에서 orchestrator 가 사람 대신 같은 확인(회차 CAS + 도장 + 감사)을 한다 --
            -- 그 직전에 이 사람의 자격을 다시 본다(batch_orchestrator.auto_confirm_hold).
            auto_confirm_by TEXT,
            -- 미리보기 생략(2026-12-08 -- domain.skip_previewable, skip_preview 모듈): 켠 특권 세션 관리자 이름. NULL = 꺼짐
            -- (기본·구형 행). 자동 확인의 상위 단계라 NULL 이 아니면 auto_confirm_by 와 같은 사람이어야 한다(불변식 --
            -- 어긋난 행은 skip_preview_hold 가 skip_preview_without_auto_confirm 으로 보류한다). 켜져 있으면 sync·rm 자식이
            -- 사전 점검(Preflight) 뒤 미리보기·확인 없이 실행 단계로 간다(stepper 의 원자 승인 -- data_jobs.skip_preview_grant).
            skip_preview_by TEXT)""",
        "CREATE INDEX IF NOT EXISTS idx_batches_status ON batches (status, created_at)",
        """CREATE TABLE IF NOT EXISTS batch_items (
            batch_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            payload TEXT NOT NULL,
            status TEXT NOT NULL,
            request_id TEXT,
            reason_code TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            -- 실패 근거(2026-12-09 -- batch_reasons 「항목 근거」): 항목이 Failed 로 종단할 때 자식 최신 잡에서 뽑은 작은 정규 JSON
            -- (finish_item_if_materialized 의 같은 CAS UPDATE). Failed 가 아니면 NULL(Queued 로 되돌리는 모든 경로가 지운다), 잡 없는
            -- Failed 는 잡 없음 표지. NULL 인 Failed = 이 칸 이전(또는 롤링 배포 중 옛 파드)에 끝난 항목 -- 사유 요약이 result_summary 로
            -- 읽는다(상한 FAILED_DETAIL_CAP).
            failure_evidence TEXT,
            PRIMARY KEY (batch_id, seq))""",
        "CREATE INDEX IF NOT EXISTS idx_batch_items_status ON batch_items (batch_id, status)",
        # 요청 삭제 게이트(2026-10-09, request_purges.delete_terminal)가 요청마다 「이 요청을 가리키는 배치 항목이
        # 있나」를 requests 행 잠금을 쥔 채 묻는다 -- 위 두 인덱스는 batch_id 가 앞이라 쓸 수 없어 200건 일괄 삭제가
        # 전체 스캔 200회가 된다(idx_data_jobs_request·idx_plans_request 와 같은 이유). batch_items.request_id 는
        # 테이블 첫 판부터 있던 컬럼이라 CREATE 목록에 바로 둔다.
        "CREATE INDEX IF NOT EXISTS idx_batch_items_request ON batch_items (request_id)",
        # 배치 스케줄러(2026-11-16, repositories/batch_schedules.py · batch_scheduler.py): 배치당 스케줄 하나(UNIQUE batch_id --
        # 두 스케줄이 서로의 회차를 건너뛰게 만드는 혼란을 막는다). 정해진 KST 시각에 컨트롤러 batch-scheduler 루프가 그
        # 배치의 「전체 재실행」을 한다. 시각은 UTC …Z 문자열(db.utc_now_iso 형식 -- 문자열 비교 = 시간 비교).
        #   kind/spec           daily|weekly|monthly|interval + JSON(batch_scheduler.validate_schedule 가 정규화한 모양)
        #   enabled/next_run_at 꺼지면(사람 끄기·자동 일시정지) next_run_at NULL. due 질의 = (enabled, next_run_at) 인덱스
        #   armed_by            마지막으로 특권 3중 게이트를 통과해 생성·수정·켜기 한 사람 -- 회차마다 자격을 다시 본다
        #   ack_fingerprint     파괴적 스케줄(rm, delete 켠 sync)의 동의 시점 배치 지문(그 밖 NULL) -- 다르면(NULL 포함, 무장 뒤
        #                       파괴적이 된 배치) 회차가 멈춘다
        #   last_outcome        fired|skipped|missed|paused, last_reason_code 와 함께 마지막 판정
        #   paused_reason_code  자동 일시정지 사유(사람이 끄면 NULL)
        #   pruned_at           회차 보존 정리(2026-11-16, batch_round_prune.py)가 마지막으로 1건 이상 지운 시각(NULL = 아직 없음)
        #   pruned_total        회차 보존 정리가 누적으로 지운 요청 수(NULL = 아직 없음 -- 0 과 다르다). 정리는 updated_at 을
        #                       밀지 않는다(발사·기록 CAS 의 「사람이 그 사이 고쳤나」 표지)
        # request_id·job_id 이름의 컬럼을 두지 않는다(요청 삭제 그물 밖이 정상) -- batch_id 로 배치 삭제 두 경로가 함께 지운다
        # (repositories/batches.BATCH_DELETE_TABLES). pruned_at·pruned_total 은 d28 배포 뒤에 더한 칸이라 _ensure_columns 에도.
        """CREATE TABLE IF NOT EXISTS batch_schedules (
            schedule_id TEXT PRIMARY KEY,
            batch_id TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            spec TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            next_run_at TEXT,
            armed_by TEXT NOT NULL,
            ack_fingerprint TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_run_at TEXT,
            last_outcome TEXT,
            last_reason_code TEXT,
            paused_reason_code TEXT,
            pruned_at TEXT,
            pruned_total INTEGER)""",
        "CREATE INDEX IF NOT EXISTS idx_batch_schedules_due ON batch_schedules (enabled, next_run_at)",
        # 배치 회차 경계(2026-11-16 회차 보존 정리 -- batch_round_prune.py). 회차 = BatchesRepository._rescan_locked 한 번
        # (사람 :rescan · 스케줄 회차). 첫 실행과 기록 이전의 실행은 행이 없다(가장 오래된 회차 하나로 본다).
        #   round_seq    이 배치에서 기록된 N번째 회차 시작(1부터, 배치 안에서 단조 -- 보존 상한으로 앞 행이 지워져도 MAX+1)
        #   floor_order  시작 순간 이 배치 자식의 MAX(commit_order). 이 회차와 그 뒤 회차의 자식은 모두 이보다 크다.
        #                NULL = 그때 자식이 없었다(이보다 오래된 자식이 없다)
        #   via/actor    'rescan'(사람 -- audit_actor) | 'schedule'(system:batch-scheduler)
        #   requeued     되돌린 항목 수(0 은 정상값)
        # request_id·job_id 칸이 없다(요청 삭제 그물 밖이 정상). batch_id 로 배치 삭제 두 경로가 함께 지운다(BATCH_DELETE_TABLES).
        # PK (batch_id, round_seq) 가 모든 조회를 받는다(별도 인덱스 없음). 새 테이블이라 _ensure_columns 불필요.
        """CREATE TABLE IF NOT EXISTS batch_rounds (
            batch_id TEXT NOT NULL,
            round_seq INTEGER NOT NULL,
            started_at TEXT NOT NULL,
            floor_order INTEGER,
            via TEXT NOT NULL,
            actor TEXT NOT NULL,
            requeued INTEGER,
            PRIMARY KEY (batch_id, round_seq))""",
        # 회차 이력(스케줄당 최근 200건 -- INSERT 와 같은 트랜잭션에서 정리). fired 행은 리셋이 0 으로 만드는 직전 회차 결과
        # (prev_*)와 되돌린 항목 수(requeued)를 남긴다. NULL = 그 판정에 해당 없음(건너뜀엔 리셋이 없다 -- 0 이 아니다).
        f"""CREATE TABLE IF NOT EXISTS batch_schedule_runs (
            run_id {auto_pk},
            schedule_id TEXT NOT NULL,
            batch_id TEXT NOT NULL,
            scheduled_for TEXT NOT NULL,
            at TEXT NOT NULL,
            outcome TEXT NOT NULL,
            reason_code TEXT,
            batch_status TEXT,
            requeued INTEGER,
            prev_status TEXT,
            prev_item_count INTEGER,
            prev_succeeded INTEGER,
            prev_failed INTEGER)""",
        "CREATE INDEX IF NOT EXISTS idx_batch_schedule_runs_schedule ON batch_schedule_runs (schedule_id, run_id)",
        # 배치 삭제 두 경로(BatchesRepository.delete·RequestPurgesRepository.delete_batch)의 DELETE … WHERE batch_id 가 항목·배치
        # 행을 잠근 채 돈다 -- 위 인덱스는 schedule_id 가 앞이라 쓸 수 없어 PG 가 회차 이력 전체(스케줄당 최대 200행)를 훑었다.
        "CREATE INDEX IF NOT EXISTS idx_batch_schedule_runs_batch ON batch_schedule_runs (batch_id)",
        """CREATE TABLE IF NOT EXISTS plans (
            plan_id TEXT PRIMARY KEY,
            request_id TEXT NOT NULL,
            job_id TEXT,
            state TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL)""",
        # 요청 삭제(2026-10-08, repositories/request_purges.py)가 요청마다 request_id 로 plans 를 지운다 -- job_id 가
        # NULL 인 plan 도 있어 job_id 로는 못 찾는다. plans.request_id 는 v1 컬럼이라 CREATE 목록에 바로 둔다.
        "CREATE INDEX IF NOT EXISTS idx_plans_request ON plans (request_id)",
        """CREATE TABLE IF NOT EXISTS results (
            request_id TEXT PRIMARY KEY,
            terminal_state TEXT NOT NULL,
            reason_code TEXT,
            message TEXT,
            summary TEXT,
            completed_at TEXT NOT NULL)""",
        f"""CREATE TABLE IF NOT EXISTS state_transitions (
            id {auto_pk},
            entity_kind TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            from_state TEXT,
            to_state TEXT NOT NULL,
            reason_code TEXT,
            actor TEXT NOT NULL,
            at TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_transitions_entity ON state_transitions (entity_kind, entity_id, id)",
        """CREATE TABLE IF NOT EXISTS data_jobs (
            job_id TEXT PRIMARY KEY,
            request_id TEXT NOT NULL,
            operation TEXT NOT NULL,
            tool TEXT,
            storage_name TEXT,
            source_storage TEXT,
            destination_storage TEXT,
            source TEXT,
            destination TEXT,
            target TEXT,
            options TEXT NOT NULL,
            priority TEXT NOT NULL,
            state TEXT NOT NULL,
            reason_code TEXT,
            preview_fingerprint TEXT,
            preview_expires_at TEXT,
            -- 미리보기(dry-run) summary.json 사본(2026-09-17): 지문은 이 객체의 해시라
            -- 컨펌 창이 "무엇을 컨펌하는지"(개수·크기)를 보여줄 수 있다. result_summary
            -- 는 실행 종단 결과라 컨펌 시점엔 항상 NULL 이었다("(요약 없음)" 사고).
            preview_summary TEXT,
            volcano_job_ref TEXT,
            artifact_uri TEXT,
            result_summary TEXT,
            -- files/bytes 파이프라인(슬라이스 14 설계 §2.3): set_artifact가
            -- result_summary의 "files"/"bytes"를 typed 컬럼으로 승격한다. 슬라이스 15의
            -- runner가 mpifileutils 출력을 파싱해 실제로 이 키를 채운다 -- files는
            -- "항목(items)" 의미로 통일했고(dsync/nsync Items, drm Removed N items,
            -- dscan total_entries), scan/rm은 설계상 bytes가 없어 NULL이다.
            -- BIGINT여야 한다: PostgreSQL의 INTEGER는 int4(최대 2147483647)라
            -- 2GiB를 넘는 첫 sync에서 set_artifact UPDATE가 22003(integer out of
            -- range)로 터진다 -- 그 예외는 stepper의 _finalize 앞에서 나므로 잡이
            -- Executing에 박힌 채 틱마다 재클레임되고 vcjob이 영영 GC되지 않는다.
            -- (SQLite는 INTEGER가 동적 64비트라 증상이 안 잡힌다. BIGINT도 SQLite에선
            --  INTEGER affinity로 같게 동작한다.)
            files_count BIGINT,
            bytes_count BIGINT,
            worker_pool TEXT,
            precondition TEXT,
            confirmed_fingerprint TEXT,
            phase_refs TEXT,
            -- 제출 대기(슬라이스 17 설계 §2.3/§2.4). **무엇을 재는가**:
            -- created_at -> 첫 비-Pending 전이(= set_job_state 가 실제로 불린 시각)
            -- 까지의 초. 그 사이에는 스테퍼 틱 간격이 통째로 들어간다 -- 즉 이 값은
            -- **DMS 내부 픽업 지연**이지 **Volcano 큐 대기가 아니다**. 진짜 큐 대기는
            -- 살아 있는 PodGroup 라이브 뷰에만 있고(잡이 끝나면 PodGroup 이 삭제된다),
            -- 그것을 이력으로 남기려면 후속 슬라이스가 필요하다(설계 §7).
            -- 컬럼명을 submit_wait_seconds 로 둔 이유가 이것이다: 화면 라벨
            -- "제출 대기"와 스키마가 같은 것을 말해야 한다(queue_wait_seconds 는
            -- 슬라이스 14 가 붙였던 바로 그 오해를 스키마에 다시 심는 이름이었다).
            -- set_job_state 가 그 엣지에서 한 번만 쓴다(write-once). NULL = 기록 전
            -- (아직 Pending/백필 불가분/시각 오염) -- 집계에서 제외하고 제외 건수를
            -- 표면화한다. BIGINT 는 files_count 와 같은 규약(두 경로 동일 선언형).
            submit_wait_seconds BIGINT,
            -- 슬라이스 20(설계 §2.2): 스케줄 대기의 앵커 -- _submit_execution 이
            -- execution vcjob 제출 직후 write-once 로 남기는 시각(ISO-8601 UTC).
            -- 전이 행(scan: Preflight→Running, sync/rm: Executing→Executing 자기
            -- 전이)의 at 과 같은 틱의 값이지만, 전이 해석(세 모듈 교차 불변식)에
            -- 의존하지 않는 명시적 계약으로 컬럼에 둔다(플랜 D1). preview/preflight
            -- 제출은 이 앵커를 남기지 않는다 -- sync/rm 은 vcjob 이 둘이라 단일
            -- 컬럼에 두 대기를 섞으면 안 된다.
            exec_submitted_at TEXT,
            -- 스케줄 대기(슬라이스 20 설계 §2.2): exec_submitted_at -> 스테퍼가
            -- 처음 RUNNING 을 관측한 틱까지의 초. submit_wait_seconds(DMS 내부
            -- 픽업 지연)와 **다른 것**을 잰다 -- 이 값이 Volcano 큐 대기의
            -- **근사**다(스테퍼 틱 5s + vcjob status 갱신 지연이 더해지고,
            -- Completing 등도 RUNNING 으로 접힌다 -- execution_volcano._VCJOB_PHASE).
            -- _poll_execution 의 첫 RUNNING 관측에서 별도 UPDATE + IS NULL 술어로
            -- 한 번만 쓴다(write-once). NULL = 관측 없음(마이그레이션 이전 잡/
            -- Running 미도달 실패/한 틱 완료/스텁 백엔드) -- 백필은 불가능하다:
            -- 원천이 DB 어디에도 없다(설계 §2.5). 집계는 NULL 을 제외하고 제외
            -- 건수를 표면화한다. 0 은 정상값(같은 틱 스케줄)이다. BIGINT 는
            -- submit_wait_seconds 와 같은 규약(두 경로 동일 선언형).
            sched_wait_seconds BIGINT,
            -- 슬라이스 25(실행 단계 진단): 실패 종단 시 스테퍼가 파드 로그를 박제하는
            -- 자리. JSON {"phase", "at", "entries": [{"pod", "log", "truncated"}]} --
            -- 파드당 꼬리 16KB, 항목 최대 4, 총 <=64KB(builds.LOG_TEXT_MAX 와 같은
            -- 총량, stepper 상수와 계약 테스트가 강제). write-once 는 SQL 술어
            -- (IS NULL, archive_diag_logs)가 강제한다. NULL = 박제 없음(성공 종단/
            -- 배포 전 종단/박제 실패 -- 백필하지 않는다, 설계 §7). 항목의 log 이
            -- null 이면 "그 파드 로그를 얻을 수 없었다"는 뜻이고 ""(빈 로그)는
            -- 정상값이다 -- 둘을 뭉개지 않는다. 다행 조회(list_jobs 등 4곳)는 이
            -- 컬럼을 절대 싣지 않는다 -- 5초 폴링에 최대 50x64KB 가 실리는 builds
            -- I2 의 그 문제를 재발시키지 않기 위해서다.
            diag_logs TEXT,
            -- 2026-10-16 pod-gc 완료 시각: 종단 잡의 preflight Pod·(실패) vcjob 을 지운 뒤 찍는다(pod_gc). NULL = 아직
            -- (또는 이 컬럼 이전 잡 -- 첫 패스가 한 번 훑고 찍는다). 예전엔 표시가 없어 GC 가 같은 앞쪽 200건만 되풀이했다.
            pods_gc_at TEXT,
            -- 2026-10-26 결과 파일 자동 만료(artifact_expiry). 종단 후 보존일(DMS_ARTIFACT_RETENTION_DAYS)이 지나 결과
            -- 파일 정리를 맡긴 시각(정리 아웃박스 request_purges 의 kind expiry 행과 같은 트랜잭션에서 찍는다). NULL = 만료
            -- 전. 값이 있으면 열람 API 가 410 artifact_expired 를 준다 -- 행·전이·요약·지문은 남고 파일만 지운다.
            artifacts_expired_at TEXT,
            -- 2026-12-08 미리보기 생략 승인(stepper 가 Preflight → Executing 에서 batches FOR SHARE 아래 한 문장 CAS 로 찍는다
            -- -- DataJobsRepository.enter_execution_skipping_preview). JSON {batch_id, by, at, round_seq, env_listed}. NULL = 생략
            -- 승인 없음(미리보기·확인을 거친 잡·단건·scan). confirmed_fingerprint(사람이 본 미리보기 지문)와 다른 칸이다.
            skip_preview_grant TEXT,
            -- 2026-12-25 결과를 모르는 실행 create 를 마지막으로 보낸 시각(stepper._submit_phase -- 보내기 전에 적고, 답을 받으면 되돌린다).
            -- 그 vcjob 은 잡이 끝난 뒤에 뜰 수 있다 -- 겹치는 새 작업이 SUBMIT_SETTLE_SECONDS 동안 기다린다. NULL = 없음.
            exec_unsettled_at TEXT,
            -- 2026-12-25 실행 관문에서 겹치는 작업을 기다린 시간(배치 소요 시간): path_hold_at = 지금(또는 끝날 때) 기다리기 시작한 시각,
            -- path_hold_seconds = 끝난 기다림의 합(초). NULL = 기다린 적 없음(또는 이 칸 이전 잡 -- 백필할 원천이 없다).
            path_hold_at TEXT,
            path_hold_seconds BIGINT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_data_jobs_state ON data_jobs (state, updated_at)",
        # 요청 삭제 트랜잭션(request_purges.delete_terminal)이 요청마다 request_id 로 잡을 잠그고 지운다 -- 인덱스가 없으면
        # 200건 일괄 삭제가 행 잠금을 쥔 채 전체 스캔을 수백 번 한다. 상세 화면·오케스트레이터의 list_jobs(request_id=)도
        # 같은 이득을 본다. data_jobs.request_id 는 v1 컬럼이라 CREATE 목록에 바로 둔다(_ensure_columns 뒤일 필요 없음).
        "CREATE INDEX IF NOT EXISTS idx_data_jobs_request ON data_jobs (request_id)",
        # 사용량 분석의 스토리지별 조회(2026-10-20 -- 스토리지 탭 목록·지표 정렬 창 1만·내보내기 묶음의 storage_name =
        # :sn AND target IN (…)·한 타깃 이력·탭 요약 GROUP BY). 없으면 전부 성공 잡 전체를 훑는다(PG 실측 6.5만 잡: IN 500
        # 묶음 95ms→4ms, 이력 9ms→0.1ms, 요약 64ms→9ms). 부분 인덱스(WHERE operation='scan' AND state='Succeeded')를
        # 쓰지 않는 이유: 질의가 state 를 바인딩(:s)으로 넘겨 psycopg 자동 prepare 뒤의 generic plan 에서 그 술어를 증명하지
        # 못하고 Seq Scan 으로 떨어진다(실측; sqlite 는 바인딩 값을 보고 써서 테스트로 못 잡는다). 모두 v1 컬럼이라 CREATE
        # 목록에 바로 둔다(_ensure_columns 뒤일 필요 없음).
        "CREATE INDEX IF NOT EXISTS idx_data_jobs_scan_target"
        " ON data_jobs (storage_name, state, operation, target, updated_at)",
        """CREATE TABLE IF NOT EXISTS storages (
            storage_name TEXT PRIMARY KEY,
            mount_path TEXT NOT NULL,
            managed_root TEXT NOT NULL,
            backend_type TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            user_enabled INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'Unknown',
            status_detail TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            -- 스토리지 종류(2026-10-25 dms-k8s D11): 'filesystem' | 'pv' | 'both'. NULL = filesystem(종전 동작).
            kind TEXT,
            -- PV 목적지 sync 결과의 기본 소유자 uid·gid(2026-10-26 사용자 지시 -- 기본 0·0 = root). pv·both 에서만 쓰인다
            -- (filesystem 은 저장만 하고 무시). BIGINT: 유효 범위가 0..4294967294(execution_manifests.valid_owner)라
            -- PostgreSQL INTEGER(int4, 최대 2147483647)면 큰 uid 가 22003 으로 터진다(files_count 와 같은 규약). NULL(기배포
            -- ALTER 직후)은 migrate 의 _backfill_storage_default_owner 가 0 으로 채우고, 코드도 0 으로 읽는다
            -- (repositories.k8s.storage_default_owner 하나로만 읽는다).
            default_uid BIGINT NOT NULL DEFAULT 0,
            default_gid BIGINT NOT NULL DEFAULT 0,
            -- Site(위치, 2026-12-22): 등록 라우트가 필수로 받는다. NULL = 이 칸 이전에 등록된 행 = 미지정(그 스토리지가 낀
            -- nsync 에는 Site 쌍별 추가 한도가 걸리지 않는다 -- repositories/nsync_site_limits.py).
            site TEXT)""",
        """CREATE TABLE IF NOT EXISTS policies (
            tool TEXT PRIMARY KEY,
            max_nodes INTEGER NOT NULL,
            procs_per_node INTEGER NOT NULL,
            queue TEXT NOT NULL DEFAULT 'dms-data',
            default_priority TEXT NOT NULL DEFAULT 'mid',
            max_priority TEXT NOT NULL DEFAULT 'high',
            preview_timeout_seconds INTEGER,
            execution_timeout_seconds INTEGER NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            -- 배치 지정 상한(2026-12-15): 배치가 노드·프로세스를 지정했을 때 올라갈 수 있는 끝.
            -- NULL = 기본값과 같음(시드는 칸을 쓰지 않는다), 실효값은 placement.batch_limit.
            -- max_nodes·procs_per_node 는 정책 기본값(단건과 비운 배치)이다.
            override_max_nodes INTEGER,
            override_max_procs_per_node INTEGER)""",
        """CREATE TABLE IF NOT EXISTS identity_denylist (
            subject_type TEXT NOT NULL,
            subject TEXT NOT NULL,
            reason TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (subject_type, subject))""",
        # identity_probe_targets: LDAP 노드 신원 프로브 대상(2026-10-26 dms-k8s LDAP 코드 삭제로 쓰는 코드가 없다). 빈 채로
        # 남긴다 -- DROP 은 전수 열거 그물(test_migrations)·ALL_TABLES 계약을 함께 바꿔야 하고(runs 선례) 얻는 것이 없다.
        """CREATE TABLE IF NOT EXISTS identity_probe_targets (
            username TEXT PRIMARY KEY,
            last_requested_at TEXT NOT NULL)""",
        f"""CREATE TABLE IF NOT EXISTS agent_reports (
            id {auto_pk},
            node_name TEXT NOT NULL,
            report TEXT NOT NULL,
            reported_at TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_agent_reports_node ON agent_reports (node_name, reported_at)",
        "CREATE INDEX IF NOT EXISTS idx_agent_reports_at ON agent_reports (reported_at)",
        """CREATE TABLE IF NOT EXISTS agent_nodes (
            node_name TEXT PRIMARY KEY,
            report TEXT NOT NULL,
            reported_at TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS accounts (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            email TEXT,
            disabled INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            -- root 실행 자격 부여(2026-10-12, privileged.py): 1 = 특권 세션 관리자가 계정 화면에서 줬다. NULL/0 = 없음
            -- (env 목록 DMS_PRIVILEGED_REQUESTERS 는 따로). 역할 admin · 활성일 때만 효력, 강등이 지운다.
            root_granted INTEGER,
            -- 세션 세대(2026-11-03): 비밀번호 변경·계정 생성마다 새 난수(32 hex). 세션 쿠키의 epoch 와 다르면 401
            -- session_revoked(api.auth.current_identity). NULL = 옛 행(키 없는 옛 세션과 같다고 본다).
            session_epoch TEXT)""",
        # 계정 셀프서비스 인증번호(2026-08-20): 4자리(2026-11-03 부터 6자리)·5분 TTL. (username, purpose)
        # 당 최신 1개만 유효(발급이 upsert). attempts 는 무차별 대입을 막는
        # 시도 카운터(상한 초과 시 코드 무효). 새 테이블이라 _ensure_columns 보강은
        # 불필요 -- CREATE IF NOT EXISTS 가 기배포 DB 에도 그대로 생성한다.
        """CREATE TABLE IF NOT EXISTS verification_codes (
            username TEXT NOT NULL,
            purpose TEXT NOT NULL,
            code TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            PRIMARY KEY (username, purpose))""",
        # 인증번호 누적 실패(2026-10-01 리뷰): verification_codes.attempts 는 코드 한 개의 상한이라
        # 재발급마다 0 으로 돌아간다 -- 그것만으로는 "5번 틀리고 재발급"을 반복해 4자리를 하루 ~30%
        # 확률로 맞힌다. (username, purpose)별 실패를 window_start 부터 하루 동안 누적해 상한을 넘으면
        # 발급·소비를 모두 막는다(repositories/accounts.py). 코드 행과 달리 재발급·만료에 지워지지 않고,
        # 성공한 소비만 지운다. 새 테이블이라 _ensure_columns 불필요.
        """CREATE TABLE IF NOT EXISTS verification_failures (
            username TEXT NOT NULL,
            purpose TEXT NOT NULL,
            window_start TEXT NOT NULL,
            failures INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (username, purpose))""",
        # 사용자 sync 허용 스토리지 쌍(2026-09-30 사용자 결정: "기본 전부 불가에 허용 쌍을
        # 추가"). 방향이 있다(소스 -> 목적지). 행이 없으면 비관리자 sync 는 전부 거부된다
        # (repositories/sync_pairs.py). 새 테이블이라 _ensure_columns 보강은 불필요 --
        # CREATE IF NOT EXISTS 가 기배포 DB 에도 그대로 생성한다. PK 가 조회 경로라 별도
        # 인덱스는 없다(목록은 스토리지 수의 제곱 이하로 작다).
        """CREATE TABLE IF NOT EXISTS sync_pairs (
            source_storage TEXT NOT NULL,
            destination_storage TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            PRIMARY KEY (source_storage, destination_storage))""",
        # nsync Site 쌍별 추가 한도(2026-12-22, repositories/nsync_site_limits.py): (소스 Site -> 목적지 Site)에 걸리는 절대
        # 상한. 숫자 칸 NULL = 그 칸은 한도 없음(max_nodes 는 면당). 행이 없으면 정책 한도만 걸린다(sync_pairs 의 "빈 표 = 전부
        # 거부"와 반대 방향 -- 업그레이드 무해). 새 테이블이라 _ensure_columns 보강은 불필요 -- CREATE IF NOT EXISTS 가 기배포
        # DB 에도 그대로 생성한다. PK 가 조회 경로라 별도 인덱스는 없다. Site 이름이 키다 -- 스토리지를 지우거나 Site 를 바꿔도
        # 행은 남는다.
        """CREATE TABLE IF NOT EXISTS nsync_site_limits (
            source_site TEXT NOT NULL,
            destination_site TEXT NOT NULL,
            max_nodes INTEGER,
            procs_per_node INTEGER,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            PRIMARY KEY (source_site, destination_site))""",
        # 포탈 메일 설정(2026-10-01, repositories/mail_settings.py): 단일 행(id=1). NULL 칸은 env 기본값
        # (Settings.mailer_backend·mail_relay_*·mail_service_name)을 쓴다(mail_config.resolve_mail_config).
        # 릴레이 토큰은 평문이 아니라 secret_box 봉인(v1:...)으로만 둔다. 새 테이블이라 _ensure_columns 불필요.
        """CREATE TABLE IF NOT EXISTS mail_settings (
            id INTEGER PRIMARY KEY,
            backend TEXT,
            relay_scheme TEXT,
            relay_host TEXT,
            relay_port INTEGER,
            relay_token_enc TEXT,
            timeout_seconds REAL,
            service_name TEXT,
            updated_at TEXT,
            updated_by TEXT)""",
        # 사용량 분석 리포트 요약 캐시(2026-10-02, repositories/scan_digests.py): 성공 scan 잡 1건의 dscan-report.json
        # 을 **모양 투영한 결과**(routes_usage._project_report)를 잡 단위로 둔다. 리포트는 성공 종단 잡의 불변 산출물이라
        # 한 번 읽으면 끝이다 -- 목록(타깃마다 최신 스캔의 용량·파일 수·hot 비율)·내보내기(전 타깃)가 매번 아티팩트를
        # 수백 건 열지 않게 한다. 투영 뒤 값만 저장하므로(경로 문자열 배제) 원본 리포트의 신뢰 경계를 넘지 않는다.
        # 새 테이블이라 _ensure_columns 불필요.
        """CREATE TABLE IF NOT EXISTS scan_report_digests (
            job_id TEXT PRIMARY KEY,
            digest TEXT NOT NULL,
            created_at TEXT NOT NULL)""",
        # 요청 삭제의 정리 아웃박스(2026-10-08, repositories/request_purges.py). API 가 요청·잡 행을 지우는 **같은
        # 트랜잭션**에서 넣고, 컨트롤러 request-purge 루프가 k8s 객체·아티팩트를 정리한 뒤 지운다. 행 = 정리 대기. DB 밖
        # 잔재를 찾는 열쇠(job_id·phase_refs·base)가 원 행과 함께 사라지지 않게 여기로 옮긴다. 인덱스 없음(대기 행만
        # 담기는 작은 테이블). 새 테이블이라 _ensure_columns 불필요.
        #   jobs          JSON [{"job_id", "phase_refs": {..}|null, "artifact_uri": str|null}]
        #   artifact_base 삭제 시점 strip_scheme(resolve_artifact_base). NULL = 모름(→ 파일 단계 보류, null≠"")
        #   stage         'k8s' | 'files' | 'purging' (완료 = 행 삭제)
        #   outcomes      JSON {"jobs": {job_id: 'deleted'|'absent'|'left_old_base'}, "k8s_deleted": int} -- 정보용,
        #                 진행 판정에 안 쓴다(request_purger 가 쓰고 request_purged 이벤트에 싣는다)
        #   last_error    마지막 실패·지연 사유 코드(진행하면 NULL 로 리셋) -- NOT NULL 이면 「지연」으로 보인다
        #   requested_by  audit_actor(identity)
        #   kind          NULL = 요청 삭제(원래 의미 -- 기배포 행도 NULL), 'expiry' = 결과 파일 자동 만료(2026-10-26,
        #                 artifact_expiry -- 원 요청·잡 행이 **살아 있다**, 파일만 지운다). 그 밖의 값 = 변조(루프가 멈춘다).
        #                 만료 중인 요청을 삭제하면 그 행이 요청 삭제 행으로 바뀐다(_enqueue 가 kind 를 NULL 로).
        #   purge_group   정리 레인(2026-11-19): 배치 청크 삭제(batch-delete 루프)가 넣은 행 = 그 batch_id, 나머지 NULL. due() 가
        #                 레인을 돌아가며 집는다(큰 배치 삭제가 다른 삭제의 정리를 굶기지 않게). 배치보다 오래 사는 묶음 키라
        #                 이름이 batch_id 가 아니다(배치 삭제 그물이 「배치와 함께 지워라」를 요구하지 않게).
        """CREATE TABLE IF NOT EXISTS request_purges (
            request_id TEXT PRIMARY KEY,
            jobs TEXT NOT NULL,
            artifact_base TEXT,
            stage TEXT NOT NULL,
            outcomes TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            next_attempt_at TEXT NOT NULL,
            requested_by TEXT NOT NULL,
            requested_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            kind TEXT,
            purge_group TEXT)""",
        # 지운 요청의 잡 가운데 성공 아닌 종단(답 없이 끊긴 실행 create 가 있었으면 성공도)의 경로(2026-12-25). 지울 때 그 실행이 클러스터에 아직 남아 있을 수 있어, 정리 루프가 없어진 것을
        # 확인할 때까지 겹치는 새 작업이 기다리게 한다(data_jobs.ended_overlapping). 아웃박스 행과 함께 지워진다(finish).
        """CREATE TABLE IF NOT EXISTS purged_jobs (
            job_id TEXT PRIMARY KEY,
            request_id TEXT NOT NULL,
            operation TEXT NOT NULL,
            tool TEXT,
            storage_name TEXT,
            target TEXT,
            source_storage TEXT,
            source TEXT,
            destination_storage TEXT,
            destination TEXT,
            state TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            exec_unsettled_at TEXT)""",
        # 배치 단위 삭제의 묘비·진행 장부(2026-11-19 -- repositories/request_purges.py 「백그라운드 경로」). 행 = 컨트롤러
        # batch-delete 루프가 청크로 지우는 중인 배치(배치 행이 없는 dangling 묶음도 이 행이 묘비다). 배치 행이 있으면 그 상태도
        # 'Deleting' 이다(이중 표지). 마무리 트랜잭션이 배치 행·항목과 함께 지운다. batch_id 컬럼이라 BATCH_DELETE_TABLES 에 있다.
        #   requested_by        시작한 세션 관리자(audit_actor) -- 청크·마무리 감사와 정리 아웃박스의 actor
        #   prior_status        묘비 전 배치 상태(Completed|Cancelled), dangling 은 NULL
        #   max_commit_order    묘비 순간 자식의 최대 commit_order(자식 0 이면 NULL) -- 이보다 큰 자식은 지우지 않는다
        #   scan_storage        미등록 스토리지 정리에서 왔으면 그 이름(청크마다 순수성 재판정)
        #   scan_after          청크 고르기 커서(commit_order, NULL = 처음부터)
        #   last_error          막힘·실패 사유 코드(NULL = 정상 진행) -- 「삭제 지연」으로 보인다
        #   blocked_request_id  막힘의 문제 자식(진단 포인터 -- 요청 id 를 담지만 이름이 request_id 가 아니라 요청 삭제 그물
        #                       밖이다: 그 자식이 지워지면 가리킬 대상이 사라지는 것이 정상이고, 진행하면 NULL 로 지운다)
        # 인덱스 없음(PK 와 소수 행 전체 읽기). 새 테이블이라 _ensure_columns 불필요.
        """CREATE TABLE IF NOT EXISTS batch_deletions (
            batch_id TEXT PRIMARY KEY,
            requested_by TEXT NOT NULL,
            requested_at TEXT NOT NULL,
            prior_status TEXT,
            dangling INTEGER NOT NULL,
            expected_request_count INTEGER NOT NULL,
            max_commit_order INTEGER,
            item_count INTEGER NOT NULL,
            scan_storage TEXT,
            deleted_request_count INTEGER NOT NULL DEFAULT 0,
            chunks INTEGER NOT NULL DEFAULT 0,
            scan_after INTEGER,
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            blocked_request_id TEXT,
            next_attempt_at TEXT NOT NULL,
            updated_at TEXT NOT NULL)""",
        # API 파드 자체 artifact base 점검(2026-11-23, api/base_monitor.py): 파드(instance = HOSTNAME)마다 한 행을 upsert
        # 한다. Ready 가 아닌 파드는 Service 밖이라 HTTP 로는 그 상태가 절대 보이지 않는다 -- 시작 게이트에 걸린 새 파드의
        # 「노드 X: 아티팩트 경로 점검 실패」는 옛 파드가 서빙하는 포탈에 이 행으로만 보인다. ok NULL = 아직 점검 전(모름 ≠
        # 실패). 24시간 지난 행은 모니터가 지운다. request·job·batch id 컬럼이 없어 삭제 그물과 무관하다.
        """CREATE TABLE IF NOT EXISTS api_base_checks (
            instance TEXT PRIMARY KEY,
            node_name TEXT,
            uri TEXT,
            ok INTEGER,
            reason TEXT,
            posture TEXT,
            fstype TEXT,
            gate_state TEXT,
            started_at TEXT NOT NULL,
            checked_at TEXT,
            first_ok_at TEXT,
            ready_at TEXT)""",
        # 노드 배치 제외(2026-10-02, repositories/node_exclusions.py): 관리자가 고른 노드를 DMS 잡 배치 후보에서 뺀다.
        # 행 = 제외 중. 빈 테이블 = 제외 없음(업그레이드 무해 -- sync_pairs 의 "빈 테이블 = 전부 거부"와 반대 방향).
        # agent_nodes 에 플래그를 두지 않는 이유: 그 행은 보고마다 지우고 다시 넣는다(agents.ingest). 새 테이블이라
        # _ensure_columns 불필요.
        """CREATE TABLE IF NOT EXISTS node_exclusions (
            node_name TEXT PRIMARY KEY,
            reason TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL)""",
        # --- k8s 인벤토리(2026-10-25 dms-k8s RBAC·PV 설계 §3, repositories/k8s.py) ---
        # 외부 k8s 클러스터의 RoleBinding·PVC·PV·StorageClass 스냅숏과 그것을 가져오는 동기화 실행 이력. 새 테이블이라
        # _ensure_columns 불필요(CREATE IF NOT EXISTS 가 기배포 DB 에도 그대로 만든다). 요청·잡을 가리키는 열이 없다
        # (request_id/job_id/entity_id 이름을 쓰지 않는다 -- 요청 삭제 그물 밖이 정상). JSON 칸은 dump_json 텍스트, 시각은
        # ISO TEXT.
        # k8s_sync_settings: 단일 행(id=1). 호출 노드(primary·secondary)와 주기. interval_seconds NULL = env 기본값
        # (DMS_K8S_SYNC_INTERVAL_SECONDS) -- DB 값이 env 를 이긴다(mail_settings 와 같은 규칙). 행이 없으면 전부 기본값.
        """CREATE TABLE IF NOT EXISTS k8s_sync_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            primary_node TEXT,
            secondary_node TEXT,
            interval_seconds INTEGER,
            updated_by TEXT,
            updated_at TEXT)""",
        # k8s_clusters: 등록한 외부 클러스터. 토큰은 secret_box 봉인(token_enc)으로만. config_rev 는 주소·토큰·TLS 가 바뀔 때
        # +1 -- 바뀌기 전에 가져온 결과(run.config_rev 가 다름)는 적용하지 않고 버린다(discarded). applied_run_seq 는 마지막으로
        # 적용한 run 의 seq(그보다 오래된 run 은 superseded). failover_after 는 primary 의 노드성 실패 뒤 secondary 1회 대체 시각.
        # check_requested_at(2026-10-28)은 「보조 연결 확인」 요청 시각 -- secondary 가 그 클러스터를 trigger=check 로 1회 가져가면
        # 지운다(k8s_sync 「배정」 (3)). NULL = 요청 없음.
        """CREATE TABLE IF NOT EXISTS k8s_clusters (
            name TEXT PRIMARY KEY,
            api_server TEXT NOT NULL,
            tls_server_name TEXT,
            ca_pem TEXT,
            insecure_skip_tls_verify INTEGER NOT NULL DEFAULT 0,
            token_enc TEXT,
            enabled INTEGER NOT NULL DEFAULT 1,
            fingerprint TEXT,
            sync_requested_at TEXT,
            last_attempt_at TEXT,
            last_success_at TEXT,
            last_reason TEXT,
            last_error TEXT,
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            server_version TEXT,
            failover_after TEXT,
            check_requested_at TEXT,
            config_rev INTEGER NOT NULL DEFAULT 0,
            applied_run_seq INTEGER,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL)""",
        # k8s_sync_runs: 동기화 시도 1건 = 1행. status = claimed|received|applied|failed|expired|superseded|discarded.
        # payload 는 받은 결과(투영 목록)이고 종단(applied·superseded·discarded·failed)에서 NULL 로 비운다.
        f"""CREATE TABLE IF NOT EXISTS k8s_sync_runs (
            seq {auto_pk},
            run_id TEXT NOT NULL UNIQUE,
            cluster_name TEXT NOT NULL,
            node_name TEXT NOT NULL,
            role TEXT NOT NULL,
            trigger TEXT NOT NULL,
            status TEXT NOT NULL,
            claimed_at TEXT NOT NULL,
            deadline_at TEXT NOT NULL,
            finished_at TEXT,
            applied_at TEXT,
            config_rev INTEGER NOT NULL,
            reason TEXT,
            phase TEXT,
            http_status INTEGER,
            error TEXT,
            server_version TEXT,
            duration_ms INTEGER,
            counts TEXT,
            warnings TEXT,
            changes TEXT,
            payload TEXT)""",
        "CREATE INDEX IF NOT EXISTS idx_k8s_sync_runs_cluster ON k8s_sync_runs (cluster_name, seq)",
        "CREATE INDEX IF NOT EXISTS idx_k8s_sync_runs_status ON k8s_sync_runs (status)",
        "CREATE INDEX IF NOT EXISTS idx_k8s_sync_runs_node ON k8s_sync_runs (node_name, seq)",
        # 스냅숏 4표: 키는 늘 (cluster_name, ...) -- namespace 는 클러스터마다만 유일하다. 컨트롤러 k8s-inventory 루프가
        # 성공 run 을 diff 로 적용한다(바뀐 행만). 지운 클러스터의 행은 같은 루프가 묶음 단위로 정리한다.
        """CREATE TABLE IF NOT EXISTS k8s_storage_classes (
            cluster_name TEXT NOT NULL,
            name TEXT NOT NULL,
            provisioner TEXT,
            parameters TEXT,
            reclaim_policy TEXT,
            volume_binding_mode TEXT,
            PRIMARY KEY (cluster_name, name))""",
        """CREATE TABLE IF NOT EXISTS k8s_pvs (
            cluster_name TEXT NOT NULL,
            name TEXT NOT NULL,
            driver TEXT,
            volume_handle TEXT,
            volume_attributes TEXT,
            nfs_server TEXT,
            nfs_path TEXT,
            storage_class TEXT,
            claim_namespace TEXT,
            claim_name TEXT,
            capacity TEXT,
            access_modes TEXT,
            phase TEXT,
            reclaim_policy TEXT,
            volume_mode TEXT,
            PRIMARY KEY (cluster_name, name))""",
        """CREATE TABLE IF NOT EXISTS k8s_pvcs (
            cluster_name TEXT NOT NULL,
            namespace TEXT NOT NULL,
            name TEXT NOT NULL,
            uid TEXT,
            storage_class TEXT,
            volume_name TEXT,
            phase TEXT,
            capacity TEXT,
            access_modes TEXT,
            created_at TEXT,
            PRIMARY KEY (cluster_name, namespace, name))""",
        "CREATE INDEX IF NOT EXISTS idx_k8s_pvcs_volume ON k8s_pvcs (cluster_name, volume_name)",
        # dms_user·access·subject_mismatch 는 적용 시점에 k8s_rbac.derive_binding 이 계산한 값(인식하지 않은 바인딩은 NULL).
        # subject_mismatch NULL = 해당 없음(User subject 가 없거나 인식하지 않은 바인딩).
        """CREATE TABLE IF NOT EXISTS k8s_role_bindings (
            cluster_name TEXT NOT NULL,
            namespace TEXT NOT NULL,
            name TEXT NOT NULL,
            role_kind TEXT,
            role_name TEXT,
            subjects TEXT,
            dms_user TEXT,
            access TEXT,
            subject_mismatch INTEGER,
            PRIMARY KEY (cluster_name, namespace, name))""",
        "CREATE INDEX IF NOT EXISTS idx_k8s_role_bindings_user ON k8s_role_bindings (dms_user)",
        # StorageClass → DMS 스토리지(+경로 템플릿 덮어쓰기). 키가 SC 이름 하나인 이유: SC 이름은 전 클러스터에서 유일하다는
        # 사이트 전제(설계 D10) -- 두 클러스터에 같은 이름이 보이면 화면이 경고한다. path_template NULL = 백엔드 프리셋.
        """CREATE TABLE IF NOT EXISTS k8s_storage_class_maps (
            storage_class TEXT PRIMARY KEY,
            storage_name TEXT NOT NULL,
            path_template TEXT,
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL)""",
        f"""CREATE TABLE IF NOT EXISTS user_scan_paths (
            id {auto_pk},
            username TEXT NOT NULL,
            storage_name TEXT NOT NULL,
            path TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (username, storage_name, path))""",
        """CREATE TABLE IF NOT EXISTS builds (
            build_id TEXT PRIMARY KEY,
            -- seq는 개념적으로 NOT NULL UNIQUE(단조 증가 생성 순서, requests.commit_order와
            -- 같은 용도)여야 하지만 여기 걸지 않는다: 신규 DB는 이 CREATE TABLE로,
            -- 기존(구형) DB는 _ensure_columns의 ALTER TABLE ADD COLUMN으로 채워지는데
            -- SQLite의 ALTER TABLE ADD COLUMN은 UNIQUE/PRIMARY KEY 제약을 아예 허용하지
            -- 않고, NOT NULL도 NULL이 아닌 DEFAULT 없이는 못 붙인다 -- 두 경로가 같은
            -- 스키마로 수렴해야 하므로 제약은 애플리케이션(create()의 MAX(seq)+1)에 둔다.
            seq INTEGER,
            -- repo_url: 로컬 소스 빌드 전환(슬라이스 33) 후에는 **빌드 노드의 소스
            -- 절대 경로**를 담는다(git_ref 는 상수 'local'). 컬럼명을 바꾸지 않는
            -- 이유: 두 컬럼 다 NOT NULL 이라 rename 없이는 구형 DB 와 신형 DB 가
            -- 같은 스키마로 수렴할 수 없다(SQLite ALTER 제약, 위 seq 주석과 동일).
            -- 옛 행(git clone 시절)은 URL·브랜치를 그대로 보존한다.
            repo_url TEXT NOT NULL,
            git_ref TEXT NOT NULL,
            commit_sha TEXT,
            -- tag: 운영자 지정 이미지 태그(NULL = 파생 b+빌드ID 앞 8자). 관례 태그
            -- (dNN)를 지정하면 매니페스트-우선 배포가 포탈 빌드로 완결된다 --
            -- 동봉 매니페스트와 live 태그가 일치해 드리프트 배지가 뜨지 않는다.
            tag TEXT,
            images TEXT,
            node_name TEXT NOT NULL,
            state TEXT NOT NULL,
            reason_code TEXT,
            log_uri TEXT,
            log_text TEXT,
            created_at TEXT NOT NULL,
            finished_at TEXT,
            -- 2026-10-26 pod-gc 완료 시각: 종단 빌드의 빌드·프로브 파드를 지운 뒤 찍는다(pod_gc, data_jobs.pods_gc_at 과 같은
            -- 규칙). NULL = 아직(또는 이 컬럼 이전 빌드 -- 첫 패스가 한 번 훑고 찍는다). 예전엔 표시가 없어 종단 빌드가 200건을
            -- 넘으면 GC 가 같은 앞쪽 200건만 되풀이하고 그 뒤 빌드의 파드는 남았다.
            pods_gc_at TEXT)""",
        f"""CREATE TABLE IF NOT EXISTS releases (
            id {auto_pk},
            component TEXT NOT NULL,
            image TEXT NOT NULL,
            tag TEXT NOT NULL,
            -- digest: 제출 때 레지스트리에서(무응답이면 이력의 마지막 Applied 행에서) 읽어 image 에 고정한 값(2026-12-12). NULL = 고정
            -- 안 됨 또는 옛 행.
            digest TEXT,
            state TEXT NOT NULL,
            reason_code TEXT,
            -- seq: 배치 안 적용 순서(전역 단조 증가). builds.seq와 같은 이유로
            -- 제약은 여기 걸지 않고 create_batch()의 MAX(seq)+1이 지킨다.
            seq INTEGER,
            -- progress: 마지막으로 관찰된 DaemonSet updated_number_scheduled.
            -- RolloutWatcher는 틱마다 새로 생성되므로(controller.build_loops의
            -- 람다) "지난 틱에 몇 노드까지 갔나"를 인스턴스에 담아 둘 수 없다 --
            -- 회수 시계를 정체 기준으로 재려면 이 값이 행에 남아야 한다.
            progress INTEGER,
            -- redeploy(2026-12-12): 값 있음 = 라이브와 리포·태그가 같거나 라이브를 못 읽었다 -> 이미지 글자가 같아도 파드를
            -- 새로 만들어야 한다(rollout_watcher 가 파드 템플릿 어노테이션으로 강제·확인). 값은 제출 때 만든 난수다 -- 행 id 만
            -- 쓰면 DB 를 복원해 id 가 되풀이될 때 템플릿에 남은 옛 값과 같아 아무것도 재시작하지 않고 Applied 로 닫힌다.
            -- NULL(보통 릴리스·옛 API 가 만든 행) = 이미지 글자 비교만.
            redeploy TEXT,
            actor TEXT NOT NULL,
            applied_at TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_releases_component ON releases (component, id)",
        """CREATE TABLE IF NOT EXISTS component_leases (
            component TEXT PRIMARY KEY,
            holder TEXT NOT NULL,
            expires_at TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS control_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            maintenance INTEGER NOT NULL DEFAULT 0,
            drain INTEGER NOT NULL DEFAULT 0,
            reason TEXT,
            build_node_name TEXT,
            -- 빌드 소스 경로(슬라이스 33): 빌드 노드에서 DMS 저장소가 있는 절대
            -- 경로. NULL = 미설정 -> 빌드 제출이 422(build_source_not_set)로 거절.
            -- build_node_name 과 같은 이유로 여기(운영자가 포탈에서 바꾸는 값)에
            -- 둔다 -- ConfigMap 에 두면 재적용마다 되돌아간다.
            build_source_path TEXT,
            -- 빌드 노드 프록시(2026-09-08): 에어갭 사이트에서 특정 노드만 프록시로
            -- 인터넷에 닿는다. 빌드·프리플라이트 파드 env(HTTP(S)_PROXY/NO_PROXY)로
            -- 실린다. NULL = 프록시 없음. 자격증명이 든 URL 은 저장 거부(routes_control) --
            -- 평문 비밀번호를 DB·이력·화면에 두지 않는다(CLAUDE.md 규약).
            build_http_proxy TEXT,
            build_https_proxy TEXT,
            build_no_proxy TEXT,
            -- 빌드 파드 호스트 네트워크 스위치(2026-09-09): 1 이면 빌드·프리플라이트
            -- 파드를 hostNetwork 로(프록시가 호스트 loopback 에만 묶인 경우 등).
            -- 프록시 호스트가 loopback 이면 스위치와 무관하게 자동으로 켜진다.
            -- NULL/0 = 파드 네트워크.
            build_host_network INTEGER,
            -- 사내 프록시 CA(2026-09-09): 빌드 노드 위의 PEM 파일 절대 경로. TLS 를
            -- 가로채는 프록시(사내 방화벽)가 재서명한 인증서를 빌드 안의 buildah
            -- pull 과 RUN 단계(npm/pip/curl/VCS)가 신뢰하게 hostPath 로 싣는다.
            -- NULL = 없음.
            build_proxy_ca_path TEXT,
            -- 아티팩트 base(슬라이스 18 설계 §2.1). NULL = 미설정 -> env
            -- (DMS_ARTIFACT_BASE_URI) 사용 -- 기존 배포는 동작이 바뀌지 않는다
            -- (시드 불필요, 하위호환). ConfigMap 에 두지 않는 근거는
            -- 20-config.yaml 이 build_node_name 으로 이미 명문화한 그것:
            -- 운영자가 포탈에서 바꾸는 값을 ConfigMap 에 두면 재적용마다 되돌아간다.
            artifact_base_uri TEXT,
            -- 잡 이미지 오버라이드(슬라이스 35): 포탈 릴리스의 job-image 행이 쓴다.
            -- NULL = 미설정 -> env(DMS_JOB_IMAGE). artifact_base_uri 와 같은 패턴
            -- (DB 가 env 를 이긴다) -- 잡 파드 생성 시점마다 해석되므로 재시작 없이
            -- 다음 잡부터 반영된다(resolve_job_image).
            job_image TEXT,
            -- 컨트롤러 관점 검증(설계 §2.4c): 컨트롤러는 read_summary 로 실제
            -- 읽기를 하는 유일한 프로세스라, 마운트가 없으면 "SUCCEEDED 인데
            -- 요약이 없는" 조용한 실패가 난다(stepper 의 summary_unavailable) --
            -- 그 실패를 사전에 화면에 보이게 컨트롤러가 주기 기록을 남긴다.
            -- check_uri 를 함께 남기는 이유: 값 변경 직후 "옛 base 의 결과"를
            -- "새 base 실패"로 오독하지 않도록, 화면이 check_uri != effective 를
            -- "확인 대기 중"으로 구분한다(설계 §4: 모름과 실패를 뭉개지 않는다).
            artifact_base_check_uri TEXT,
            artifact_base_check_ok INTEGER,
            artifact_base_check_reason TEXT,
            artifact_base_check_at TEXT,
            -- 컨트롤러 점검을 한 노드(2026-11-23): API 파드 관점(api_base_checks)과 엇갈릴 때 「어느 노드가 못 보나」를
            -- 화면이 말하게. NULL = 모름(구버전 컨트롤러·노드 이름 조회 실패).
            artifact_base_check_node TEXT,
            -- 포탈 서브네임(2026-10-02): "AI Storage Portal - SSC" 의 "SSC" 같은 사이트 표시 이름.
            -- NULL = 없음(메인 이름만). 운영자가 포탈(관리 → 포탈 설정)에서 바꾸는 값이라 여기.
            portal_subtitle TEXT,
            changed_by TEXT,
            changed_at TEXT)""",
        f"""CREATE TABLE IF NOT EXISTS audit_log (
            id {auto_pk},
            mutation_class TEXT NOT NULL,
            operation TEXT NOT NULL,
            target_key TEXT NOT NULL,
            actor TEXT NOT NULL,
            before_state TEXT,
            after_state TEXT,
            at TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_audit_target ON audit_log (mutation_class, target_key, id)",
        f"""CREATE TABLE IF NOT EXISTS events (
            id {auto_pk},
            request_id TEXT,
            component TEXT NOT NULL,
            severity TEXT NOT NULL,
            event_type TEXT NOT NULL,
            message TEXT,
            payload TEXT,
            at TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_events_request ON events (request_id, id)",
        # purge(prune_events)와 시간순 조회는 request_id로 좁혀지지 않으므로
        # (request_id, id) 인덱스가 커버하지 못한다 -- at 단독 인덱스가 필요하다.
        "CREATE INDEX IF NOT EXISTS idx_events_at ON events (at)",
    ]
    for stmt in stmts:
        db.execute(stmt)
    # --- 死物 정리(슬라이스 27) --- 이 저장소 최초의 파괴적 마이그레이션.
    # runs 는 초기 스키마가 만들었지만 전 소스·테스트에서 읽기/쓰기 0건인
    # 死物이고, 슬라이스 17 이 부활을 명시 배제하고 data_jobs 파생 컬럼을 택했다
    # (BACKLOG). 신규 DB 는 CREATE 목록에서 빠져 애초에 안 생기고, 기배포 DB 는
    # 여기서 지운다 -- IF EXISTS 라 두 경로 모두 멱등이다. 반드시 CREATE 실행
    # 루프 **뒤**에 둔다: 부활 CREATE 가 실수(머지·롤백)로 되돌아와도 "생성 후
    # 삭제"는 '없음'으로 수렴하지만, 역순이면 매 migrate 가 부활시킨다 --
    # tests/test_migrations.py 의 소스 순서 계약이 이 위치를 고정한다.
    # 데이터 손실 없음: INSERT 경로가 애초에 없었고, 배포 절차가 삭제 전
    # 행 수 0 을 실측 재확인한다(플랜 「배포·실증」 0단계).
    db.execute("DROP TABLE IF EXISTS runs")
    _ensure_columns(db)
    _backfill_storage_user_enabled(db)
    _backfill_storage_default_owner(db)
    # purged_jobs 를 모르는 옛 이미지(d75 이하)의 컨트롤러가 정리를 끝낸 요청의 남은 행. 두 행은 한 트랜잭션에서 생기므로 정상 행은 걸리지
    # 않는다. NOT IN 은 쓰지 않는다 -- 행이 많으면 PG 가 해시하지 못해 파드 기동(migrate)이 멈춘다.
    db.execute("DELETE FROM purged_jobs WHERE NOT EXISTS (SELECT 1 FROM request_purges p WHERE p.request_id = purged_jobs.request_id)")
    _widen_count_columns(db)
    # requests.batch_id는 CREATE TABLE(신규 DB) 또는 _ensure_columns의 ALTER(구형 DB)로
    # 보강된 뒤에만 존재가 보장되므로, 이 인덱스는 그 이후에 생성한다.
    # (batch_id, commit_order) 복합(2026-10-11): 작업 목록의 한 배치 필터(?batch_id=, 3초 폴링)가 commit_order DESC 로
    # 쪽을 넘긴다 -- batch_id 단일 인덱스뿐이면 PG 가 UNIQUE(commit_order) 를 역방향으로 훑으며 batch_id 를 걸러, 오래된
    # 배치는 그보다 새로운 요청 전부를 방문했다(32만 행 30ms+, 100만 행 130ms+ -- API 단일 커넥션 RLock 을 쥔 채). 선두
    # 열(batch_id)만 쓰는 다른 조회(배치 요약·배치 단위 삭제·배치 상세)는 이 인덱스의 접두로 그대로 탄다.
    db.execute("CREATE INDEX IF NOT EXISTS idx_requests_batch_order ON requests (batch_id, commit_order)")
    # 옛 단일 인덱스는 위 복합의 접두라 중복이다(쓰기마다 두 벌 유지) -- 지운다. 복합을 **먼저** 만든 뒤 지운다(배치 조회가
    # 인덱스 없이 도는 순간이 없게). IF EXISTS 라 신규·기배포 DB 모두 멱등이고, 옛 이미지로 되돌리면 그 migrate 가 다시
    # 만들 뿐이다(데이터 무관).
    db.execute("DROP INDEX IF EXISTS idx_requests_batch")
    # submit_wait_seconds 는 CREATE(신규) 또는 _ensure_columns(구형)로 보강된 뒤에만
    # 존재하므로 이 인덱스도 그 이후다(idx_requests_batch_order 와 같은 이유).
    # (created_at, submit_wait_seconds) 커버링: 제출 대기 집계 2쿼리가 인덱스만 읽고,
    # 덤으로 기존 created_at BETWEEN 집계 7개(repositories/metrics.py)가 풀스캔에서
    # 레인지 스캔이 된다 -- 이 슬라이스는 읽기 비용의 순증이 아니라 순감이다(설계 §2.3).
    # 인덱스 이름은 선두 컬럼(created_at) 기준이라 컬럼 개명과 무관하게 그대로 둔다.
    db.execute("CREATE INDEX IF NOT EXISTS idx_data_jobs_created"
               " ON data_jobs (created_at, submit_wait_seconds)")
    _backfill_submit_wait(db)
    # 슬라이스 20: sched_wait_seconds 도 CREATE(신규) 또는 _ensure_columns(구형)로
    # 보강된 뒤에만 존재하므로 인덱스는 그 이후다(idx_data_jobs_created 와 같은
    # 순서 규칙). (created_at, sched_wait_seconds) 커버링: job_stats 의 sched_wait
    # 2쿼리가 테이블을 건드리지 않는 인덱스 온리 레인지 스캔이 된다.
    # **백필 호출은 없다**(설계 §2.5): submit_wait 과 달리 원천(Volcano 가 Running
    # 으로 올린 시각)이 state_transitions 에도 없다 -- 지어내는 대신 과거 잡을
    # NULL 로 두고 화면이 제외 건수로 표면화한다(tests 가 이 부재를 계약으로 고정).
    db.execute("CREATE INDEX IF NOT EXISTS idx_data_jobs_created_sched"
               " ON data_jobs (created_at, sched_wait_seconds)")
    # 2026-10-16 pod-gc: 아직 치우지 않은 잡만 담는 부분 인덱스 -- 질의(terminal_jobs_older_than)가 치운 이력 전체를
    # 훑지 않는다. pods_gc_at 이 _ensure_columns 로 보강된 뒤라 여기다(위 인덱스들과 같은 순서 규칙).
    db.execute("CREATE INDEX IF NOT EXISTS idx_data_jobs_gc"
               " ON data_jobs (updated_at) WHERE pods_gc_at IS NULL")
    # 2026-10-26 빌드 pod-gc: 같은 이유의 부분 인덱스(builds.terminal_older_than 이 seq 순으로 아직 치우지 않은 빌드만 본다).
    # builds.pods_gc_at 도 _ensure_columns 로 보강된 뒤라 여기다.
    db.execute("CREATE INDEX IF NOT EXISTS idx_builds_gc"
               " ON builds (seq) WHERE pods_gc_at IS NULL")
    # 2026-10-26 결과 파일 자동 만료: 아직 만료하지 않은 잡만 담는 부분 인덱스 -- 만료 대상 고르기(request_purges.
    # expire_artifacts, updated_at 이 기준일보다 오래된 순)가 만료 이력 전체를 훑지 않는다. artifacts_expired_at 이
    # _ensure_columns 로 보강된 뒤라 여기다(위 인덱스들과 같은 순서 규칙).
    db.execute("CREATE INDEX IF NOT EXISTS idx_data_jobs_expiry"
               " ON data_jobs (updated_at) WHERE artifacts_expired_at IS NULL")
    db.execute(
        """INSERT INTO schema_migrations (version, applied_at)
           SELECT :v, :at WHERE NOT EXISTS
             (SELECT 1 FROM schema_migrations WHERE version = :v)""",
        {"v": "0001-initial", "at": utc_now_iso()},
    )
    # control_state 싱글톤 행 시드
    db.execute(
        """INSERT INTO control_state (id, maintenance, drain)
           SELECT 1, 0, 0 WHERE NOT EXISTS (SELECT 1 FROM control_state WHERE id = 1)""",
    )
    # 도구별 기본 정책 시드 (스펙 §5 "phase별 타임아웃은 정책 행에서"). 멱등하며
    # 기존 행은 절대 덮어쓰지 않는다 — 운영자가 포탈에서 고친 값을 마이그레이션이
    # 되돌리면 안 된다. 행이 없으면 planner가 missing_policy로 전부 거부한다.
    now = utc_now_iso()
    for tool, max_nodes, preview_timeout, execution_timeout in (
        # 모든 도구가 같은 기본값을 쓴다: preview 12h(43200) / execution 24h(86400).
        # 초안의 1h/30m 은 activeDeadlineSeconds 가 실제로 걸리지 않던 시절의 값이라,
        # 데드라인이 진짜로 발동하게 된 뒤로는 대규모 작업을 중간에 죽인다(drm 은 부분
        # 삭제로 남는다). preview 는 dry-run 이지만 대상 트리가 크면 오래 걸린다
        # (preflight/exec_preflight 파드는 정책과 무관한 고정 시한 stepper.PREFLIGHT_DEADLINE_SECONDS --
        # 2026-11-04 부터. 그래서 미리보기가 없는 scan 행의 preview 값은 쓰이지 않는다).
        # 운영자가 포탈 /admin/policies 에서 언제든 조정한다.
        ("scan", 4, 43200, 86400),
        ("dsync", 8, 43200, 86400),
        ("nsync", 8, 43200, 86400),
        ("rm", 4, 43200, 86400),
    ):
        db.execute(
            """INSERT INTO policies (tool, max_nodes, procs_per_node, queue,
                   default_priority, max_priority, preview_timeout_seconds,
                   execution_timeout_seconds, enabled, updated_at, updated_by)
               SELECT :t, :mn, 8, 'dms-data', 'mid', 'high', :pt, :et, 1, :now,
                      'migration-seed'
               WHERE NOT EXISTS (SELECT 1 FROM policies WHERE tool = :t)""",
            {"t": tool, "mn": max_nodes, "pt": preview_timeout,
             "et": execution_timeout, "now": now})


def _column_exists(db, table, column):
    if db.dialect == "sqlite":
        rows = db.query(f"PRAGMA table_info({table})")
        return any(r["name"] == column for r in rows)
    # 슬라이스 30(BACKLOG §2.5 슬라이스 15 잔여): information_schema.columns 는
    # DB 전체 스키마를 본다 -- 다른 스키마의 동명 테이블·컬럼(예: 백업 복원
    # backup.data_jobs)을 "이미 있다"로 오판하면 ALTER 를 건너뛰어, 라이브만
    # 컬럼이 없는 슬라이스 14 실 500 이 재현된다. 비정규화 CREATE/ALTER 가
    # 떨어지는 곳이 current_schema()(search_path 선두)이므로 거기만 본다.
    rows = db.query(
        """SELECT 1 AS x FROM information_schema.columns
           WHERE table_schema = current_schema()
             AND table_name = :t AND column_name = :c""",
        {"t": table, "c": column})
    return bool(rows)


def _widen_count_columns(db):
    # 이미 배포된 DB(d24)는 files_count/bytes_count가 int4로 만들어져 있다 --
    # _ensure_columns는 "없는 컬럼 추가"만 하지 타입을 바꾸지 않으므로 그 DB는
    # CREATE TABLE의 BIGINT 선언을 영영 못 받는다. PostgreSQL의 int4 천장은
    # 2147483647이라 2GiB를 넘는 첫 sync에서 set_artifact UPDATE가 22003으로
    # 터지고, 그 예외가 stepper의 _finalize보다 앞이라 잡이 Executing에 박힌 채
    # 매 틱 재클레임 -> step_error 이벤트 폭주 + vcjob 미회수로 이어진다.
    # 따라서 기존 DB도 여기서 한 번 넓혀 준다.
    if db.dialect != "postgresql":
        return  # SQLite는 INTEGER가 동적 64비트라 넓힐 게 없다(ALTER COLUMN TYPE 미지원이기도 하다).
    for column in ("files_count", "bytes_count"):
        # 멱등성: PostgreSQL은 같은 타입으로의 ALTER TYPE도 허용하지만 매번
        # ACCESS EXCLUSIVE 락을 잡는다 -- migrate는 배포마다 재실행되는 one-shot
        # Job(30-migrate-job.yaml)이라 매 배포가 락을 잡으면 안 되니
        # 현재 타입을 먼저 보고 int4일 때만 친다(그래서 두 번째 실행은 no-op).
        rows = db.query(
            """SELECT data_type FROM information_schema.columns
               WHERE table_schema = current_schema()
                 AND table_name = 'data_jobs' AND column_name = :c""",
            {"c": column})
        if rows and rows[0]["data_type"] == "integer":
            db.execute(f"ALTER TABLE data_jobs ALTER COLUMN {column} TYPE BIGINT")


def _ensure_columns(db):
    # 이미 마이그레이트된(구형) DB엔 CREATE TABLE IF NOT EXISTS가 컬럼을 못 채운다 —
    # schema_migrations를 넘어 실제 컬럼 존재를 확인하고 없으면 ALTER로 보강한다.
    for table, column, coltype in (
        ("data_jobs", "worker_pool", "TEXT"),
        ("data_jobs", "precondition", "TEXT"),
        ("data_jobs", "confirmed_fingerprint", "TEXT"),
        ("data_jobs", "phase_refs", "TEXT"),
        # BIGINT: CREATE TABLE 경로와 같은 선언형이어야 한다(위 int4 천장 주석 참고).
        # SQLite에선 INTEGER와 affinity가 같아 기존 DB에 아무 변화가 없다.
        ("data_jobs", "files_count", "BIGINT"),
        ("data_jobs", "bytes_count", "BIGINT"),
        # 슬라이스 17 제출 대기 -- 기배포 DB 는 CREATE 를 다시 안 탄다(슬라이스 14 의
        # 실 500 교훈: 양쪽에 넣지 않으면 라이브에서만 컬럼이 없다).
        ("data_jobs", "submit_wait_seconds", "BIGINT"),
        # 슬라이스 20 스케줄 대기 -- submit_wait 과 같은 이중 경로 규약(슬라이스 14
        # 의 실 500 교훈: CREATE 만 고치면 기배포 DB 에서만 컬럼이 없다).
        ("data_jobs", "exec_submitted_at", "TEXT"),
        ("data_jobs", "sched_wait_seconds", "BIGINT"),
        # 슬라이스 25 진단 로그 박제 -- 기배포 DB 는 CREATE 를 다시 안 탄다(슬라이스
        # 14 의 실 500 교훈: 양쪽에 넣지 않으면 라이브에서만 컬럼이 없다).
        ("data_jobs", "diag_logs", "TEXT"),
        # 2026-10-16 pod-gc 완료 표시 -- 이중 경로 규약(기배포 DB 는 CREATE 를 다시 안 탄다).
        ("data_jobs", "pods_gc_at", "TEXT"),
        # 2026-10-26 결과 파일 자동 만료 -- 이중 경로 규약(기배포 DB 는 CREATE 를 다시 안 탄다).
        ("data_jobs", "artifacts_expired_at", "TEXT"),
        # 2026-12-08 미리보기 생략 승인 -- 이중 경로 규약. 기배포 행은 NULL = 승인 없음(종전 동작). 백필하지 않는다.
        ("data_jobs", "skip_preview_grant", "TEXT"),
        # 2026-12-25 늦게 뜨는 실행·관문에서 기다린 시간 -- 이중 경로 규약. 기배포 행은 NULL = 없음(종전 동작).
        ("data_jobs", "exec_unsettled_at", "TEXT"),
        ("purged_jobs", "exec_unsettled_at", "TEXT"),
        ("data_jobs", "path_hold_at", "TEXT"),
        ("data_jobs", "path_hold_seconds", "BIGINT"),
        ("request_purges", "kind", "TEXT"),
        # 2026-11-19 정리 아웃박스 레인(청크 삭제가 넣은 행 = 그 batch_id, 나머지 NULL -- due() 공평성) -- 이중 경로 규약.
        ("request_purges", "purge_group", "TEXT"),
        # 2026-09-17 미리보기 요약 사본 -- 같은 이유로 양쪽 선언.
        ("data_jobs", "preview_summary", "TEXT"),
        ("requests", "batch_id", "TEXT"),
        # 슬라이스 19: 기배포 DB 는 CREATE 를 다시 안 탄다 -- 양쪽에 넣지 않으면
        # planner 의 req["auth_method"] 가 라이브에서만 없다(슬라이스 14 교훈).
        ("requests", "auth_method", "TEXT"),
        ("control_state", "build_node_name", "TEXT"),
        # 슬라이스 33 로컬 소스 빌드 -- 기배포 DB 는 CREATE 를 다시 안 탄다(슬라이스
        # 14 의 실 500 교훈: 양쪽에 넣지 않으면 라이브에서만 컬럼이 없다).
        ("control_state", "build_source_path", "TEXT"),
        # 빌드 노드 프록시(2026-09-08) -- 이중 경로 규약(슬라이스 14 교훈).
        ("control_state", "build_http_proxy", "TEXT"),
        ("control_state", "build_https_proxy", "TEXT"),
        ("control_state", "build_no_proxy", "TEXT"),
        ("control_state", "build_host_network", "INTEGER"),
        ("control_state", "build_proxy_ca_path", "TEXT"),
        ("builds", "tag", "TEXT"),
        # 슬라이스 18 아티팩트 base -- 기배포 DB 는 CREATE 를 다시 안 탄다(위
        # submit_wait_seconds 와 같은 이유: 양쪽에 넣지 않으면 라이브에서만 없다).
        ("control_state", "artifact_base_uri", "TEXT"),
        # 슬라이스 35 잡 이미지 오버라이드 -- 이중 경로 규약(슬라이스 14 교훈).
        ("control_state", "job_image", "TEXT"),
        ("control_state", "artifact_base_check_uri", "TEXT"),
        ("control_state", "artifact_base_check_ok", "INTEGER"),
        ("control_state", "artifact_base_check_reason", "TEXT"),
        ("control_state", "artifact_base_check_at", "TEXT"),
        # 컨트롤러 점검 노드(2026-11-23) -- 이중 경로 규약.
        ("control_state", "artifact_base_check_node", "TEXT"),
        # 포탈 서브네임(2026-10-02) -- 이중 경로 규약.
        ("control_state", "portal_subtitle", "TEXT"),
        ("builds", "log_text", "TEXT"),
        ("builds", "seq", "INTEGER"),
        # 2026-10-26 빌드 pod-gc 완료 표시 -- data_jobs.pods_gc_at 과 같은 이중 경로 규약.
        ("builds", "pods_gc_at", "TEXT"),
        ("releases", "reason_code", "TEXT"),
        ("releases", "seq", "INTEGER"),
        ("releases", "progress", "INTEGER"),
        # 2026-12-12 같은 태그 재배포 표지 -- 이중 경로 규약. 기배포 행은 NULL = 종전 동작.
        ("releases", "redeploy", "TEXT"),
        # 슬라이스 32 배치 실행 제어 -- 기배포 DB 는 CREATE 를 다시 안 탄다(슬라이스
        # 14 의 실 500 교훈: 양쪽에 넣지 않으면 라이브에서만 컬럼이 없다).
        ("batches", "priority", "TEXT"),
        ("batches", "node_count", "INTEGER"),
        # 배치 특권 실행 -- 기배포 DB 는 CREATE 를 다시 안 탄다(슬라이스 14 의 실
        # 500 교훈: 양쪽에 넣지 않으면 라이브에서만 컬럼이 없다).
        ("batches", "owner_username", "TEXT"),
        ("batches", "auth_method", "TEXT"),
        # 노드당 프로세스 수 override -- 위와 같은 이중 경로 규약(슬라이스 14 교훈).
        ("batches", "procs_per_node", "INTEGER"),
        # 배치 이름 -- 위와 같은 이중 경로 규약(슬라이스 14 교훈: CREATE 만 고치면
        # 기배포 DB 에서만 컬럼이 없다).
        ("batches", "name", "TEXT"),
        # 확인 회차(2026-10-07) -- 이중 경로 규약. 기배포 행은 NULL = 0회차(BatchesRepository._hydrate).
        ("batches", "preview_round", "INTEGER"),
        # sync 배치 자동 확인(2026-10-11) -- 이중 경로 규약. 기배포 행은 NULL = 꺼짐(종전 동작: 사람이 확인).
        ("batches", "auto_confirm_by", "TEXT"),
        # 배치 미리보기 생략(2026-12-08) -- 이중 경로 규약. 기배포 행은 NULL = 꺼짐(종전 동작: 미리보기를 거친다).
        ("batches", "skip_preview_by", "TEXT"),
        # 스토리지 사용자 공개(2026-09-30, 0 = 관리자 전용) -- 이중 경로 규약. 기배포 행은
        # ALTER 로 NULL 이 되므로 migrate 가 _backfill_storage_user_enabled 로 1(종전 동작:
        # 활성 스토리지는 누구나)을 채운다. 코드도 NULL 을 1 로 읽는다(모름 ≠ 거부).
        ("storages", "user_enabled", "INTEGER"),
        # root 실행 자격 부여(2026-10-12) -- 이중 경로 규약. 기배포 행은 NULL = 부여 없음(종전 동작: env 목록만).
        ("accounts", "root_granted", "INTEGER"),
        # dms-k8s(2026-10-25) 스토리지 종류 D11 · 요청 대상 표기 D17 -- 이중 경로 규약. 기배포 행은 NULL
        # (= filesystem / 표기 없음, 종전 동작). 백필하지 않는다(NULL 이 곧 종전 의미).
        ("storages", "kind", "TEXT"),
        ("requests", "target_label", "TEXT"),
        # 스토리지 기본 소유 uid:gid(2026-10-26) -- 이중 경로 규약. BIGINT 는 CREATE 선언과 같은 형(int4 천장). 기배포 행은
        # ALTER 로 NULL 이 되므로 migrate 가 _backfill_storage_default_owner 로 0(= root:root, 사용자 지정 기본값)을 채운다.
        ("storages", "default_uid", "BIGINT"),
        ("storages", "default_gid", "BIGINT"),
        # 보조 노드 연결 확인 요청 시각(2026-10-28 dms-k8s) -- 이중 경로 규약(k8s_clusters 는 2026-10-25 에 태어나 기배포 DB 가
        # 있다). 기배포 행은 NULL = 요청 없음(종전 동작). 백필하지 않는다.
        ("k8s_clusters", "check_requested_at", "TEXT"),
        # 세션 세대(2026-11-03) -- 이중 경로 규약. 기배포 행은 NULL = 옛 세션 유효(키 없는 세션과 같다). 백필하지 않는다 --
        # 채우면 배포 순간 모든 로그인이 끊긴다. 그 계정의 첫 비밀번호 변경부터 회전한다.
        ("accounts", "session_epoch", "TEXT"),
        # 회차 보존 정리 결과(2026-11-16) -- batch_schedules 는 d28 에 배포된 표라 이중 경로 규약. 기배포 행은 NULL = 아직
        # 정리 없음(0 과 다르다). 백필하지 않는다.
        ("batch_schedules", "pruned_at", "TEXT"),
        ("batch_schedules", "pruned_total", "INTEGER"),
        # 배치 항목 실패 근거(2026-12-09) -- 이중 경로 규약. 기배포 행은 NULL = 근거를 남기지 않은 옛 항목(사유 요약이 예전처럼
        # result_summary 로 읽는다 -- batch_reasons 「항목 근거」). 백필하지 않는다(5만 항목 배치의 잡 summary 를 migrate 가 읽지 않게).
        ("batch_items", "failure_evidence", "TEXT"),
        # 정책 배치 지정 상한(2026-12-15) -- 이중 경로 규약(policies 는 처음부터 있던 표라 기배포 DB 는 CREATE 를 다시 안 탄다 --
        # 빠지면 라이브에서만 정책 PUT 의 쓰기가 없는 칸을 참조해 500 이다). 기배포 행은 NULL = 기본값과 같음(종전 동작).
        # 백필하지 않는다.
        ("policies", "override_max_nodes", "INTEGER"),
        ("policies", "override_max_procs_per_node", "INTEGER"),
        # 스토리지 Site(위치, 2026-12-22) -- 이중 경로 규약. 기배포 행은 NULL = 미지정. 백필하지 않는다(위치를 지어내지 않는다 --
        # 화면이 「미지정」으로 드러내고 관리자가 채운다. 그 전까지 Site 쌍 한도는 그 스토리지에 걸리지 않는다).
        ("storages", "site", "TEXT"),
    ):
        if not _column_exists(db, table, column):
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}")


def _backfill_storage_user_enabled(db):
    """기배포 storages 행의 user_enabled NULL(ALTER 직후) → 1. 기능 이전엔 활성 스토리지를
    누구나 썼으므로 그 동작을 그대로 옮긴다. NULL 행만 건드려 멱등이다(0 = 관리자가
    정한 관리자 전용은 절대 덮지 않는다)."""
    db.execute("UPDATE storages SET user_enabled = 1 WHERE user_enabled IS NULL")


def _backfill_storage_default_owner(db):
    """기배포 storages 행의 default_uid·default_gid NULL(ALTER 직후) → 0(root:root -- 2026-10-26 사용자 지정 기본값). NULL
    칸만 건드려 멱등이다(관리자가 정한 값은 절대 덮지 않는다 -- 0 도 정한 값이라 필터가 IS NULL 이다). 두 칸을 따로 채운다
    (한쪽만 NULL 인 행도 다른 쪽 값을 보존한다)."""
    db.execute("UPDATE storages SET default_uid = 0 WHERE default_uid IS NULL")
    db.execute("UPDATE storages SET default_gid = 0 WHERE default_gid IS NULL")


def _backfill_submit_wait(db):
    """submit_wait_seconds one-shot 백필(설계 §2.3). state_transitions 에서 잡별
    Pending -> 첫 전이 시각을 찾아 created_at 과의 차를 채운다. NULL 행만 채우므로
    멱등이다 -- migrate 는 파드 기동마다(initContainer) 재실행되고, 이미 채워진
    값을 재계산하면 write-once 계약이 마이그레이션 경로로 우회된다(0 도 채워진
    값이다 -- 필터가 IS NULL 이지 = 0 이 아닌 이유). 잔여 NULL 은 아직 Pending 인
    잡뿐이라(조인이 걸러 낸다) 재실행 비용은 무시할 수준이다.
    시각 산술은 SQL 로 이식 불가(julianday=SQLite, EXTRACT=PG 전용) -- 파이썬에서
    빼고 행별 UPDATE 를 친다. 마이그레이션 1회 경로라 허용한다(폴링 경로가 아니고,
    PG 어드바이저리 락 안이라 동시 기동과도 경합하지 않는다)."""
    rows = db.query(
        """SELECT d.job_id, d.created_at, MIN(t.at) AS picked_at
           FROM data_jobs d
           JOIN state_transitions t
             ON t.entity_kind = 'data_job' AND t.entity_id = d.job_id
                AND t.from_state = 'Pending'
           WHERE d.submit_wait_seconds IS NULL
           GROUP BY d.job_id, d.created_at""")
    for row in rows:
        try:
            wait = int(iso_epoch(row["picked_at"]) - iso_epoch(row["created_at"]))
        except (TypeError, ValueError):
            continue          # 시각이 깨진 행은 NULL 로 남긴다(집계 제외 -- 설계 §4)
        if wait < 0:
            continue          # 시계 역행/오염 -- 값을 지어내느니 NULL 이 정직하다
        db.execute(
            "UPDATE data_jobs SET submit_wait_seconds = :w WHERE job_id = :j",
            {"w": wait, "j": row["job_id"]})
