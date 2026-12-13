import uuid
from .. import batch_reasons
from ..batch_scheduler import item_storage_names
from ..db import Database, dump_json, load_json, utc_now_iso
from ..domain import SKIP_PREVIEW_OPERATIONS, TERMINAL_REQUEST_STATES, confirm_gated
from ..skip_preview import SKIP_PREVIEW_ACTOR
from .data_jobs import DataJobsRepository
from .requests import batch_match

_ACTIVE = ("Previewing", "Running")
# 일시중단(2026-12-12 -- batch_cancel 모듈 docstring 「일시중단」): Pausing = 진행 중이던 자식을 끄는 중, Paused = 꺼짐. 둘 다 비종단이고
# 오케스트레이터가 굴리지 않는다(_ACTIVE 밖). 자식을 끈 항목은 Stopped 이고 재시작이 Queued 로 되돌린다.
PAUSE_STATES = ("Pausing", "Paused")
# 오케스트레이터가 굴리거나 확인을 기다리는 상태 -- 일시중단할 수 있는 상태이기도 하다.
DRIVEN_STATES = ("Previewing", "PreviewReady", "Running")
# 항목 쓰기(추가·수정·삭제)가 잠근 배치 행에서 Pausing 을 봤을 때의 sentinel(라우트 409 batch_pausing). 끄는 중에는 받지 않는다: 모든
# 항목이 끝난 것으로 보고 Completed 로 넘기는 판정(finish_pause_if_settled)과 겹치면, 추가한 항목이 끝난 배치에 갇히거나 배치가 재시작
# 없이 되살아난다. 보통 몇 초뿐인 상태라 잃는 것이 없다.
PAUSING = "Pausing"
# 배치 단위 삭제의 묘비 상태(2026-11-19 -- request_purges 「백그라운드 경로」). 비종단·되돌리기 없음: 종단 전용 경로(재실행·
# rescan·기록 삭제·실행 설정)는 상태 CAS 로 저절로 막히고, 항목 쓰기(추가·수정·삭제·교체)는 잠근 행으로 이 값을 보고 sentinel
# DELETING 을 돌려준다(라우트 409 batch_deleting). 오케스트레이터·스케줄러는 모르는 상태로 건너뛴다(_ACTIVE 밖).
DELETING = "Deleting"
# 요청 종단 상태 문자열(list_summaries 의 「살아 있는 자식」 판정). 집합 밖 = 비종단(fail-closed -- 모르는 상태는 살아
# 있다고 센다).
_TERMINAL_REQUEST_VALUES = tuple(sorted(s.value for s in TERMINAL_REQUEST_STATES))
# list_summaries 의 UNION ALL 갈래 수 상한(배치 하나 = 갈래 하나). sqlite 의 복합 SELECT 항 상한(SQLITE_MAX_COMPOUND_SELECT,
# 기본 500)보다 작게 -- 목록 한 쪽은 최대 200행이라 보통 한 묶음이다.
_UNION_CHUNK = 100
# batch_orchestrator._ITEM_TERMINAL 의 거울 -- 배치 완료 CAS(complete_if_all_terminal)의 판정.
_ITEM_TERMINAL = ("Succeeded", "Failed", "Rejected", "Cancelled")
# 비종단이면서 자식이 없는 항목(아직 안 만들었거나 일시중단이 껐다) -- 중단된 배치에서 고치고 지울 수 있고, 취소가 한 번에 막는다.
_IDLE_ITEMS = "('Queued', 'Stopped')"
_NO_QUEUED_ITEM = "NOT EXISTS (SELECT 1 FROM batch_items WHERE batch_id = :b AND status = 'Queued')"
# 종단 배치에서 바꿀 수 있는 실행 설정(update_execution_settings). owner_username·operation·items·auth_method 는
# 밖이다 -- 실행 신원·특권 재료와 대상은 생성 시점 사실이다(항목은 항목 편집 라우트 몫). auto_confirm_by(sync·rm 자동
# 확인을 켠 사람, NULL = 꺼짐)는 라우트가 본문 auto_confirm(bool)을 이 값으로 바꿔 넘긴다. skip_preview_by(미리보기 생략을 켠
# 사람, 2026-12-09 dms-k8s 이식)도 같다 -- 본문 skip_preview(bool). skip_preview_binding(ssc 고유 -- 켜는 순간의 스토리지 경로)은
# 사람이 고르는 설정이 아니라 라우트가 생략 칸과 함께 찍고 지우는 칸이다(dict 로 받아 JSON 으로 쓴다).
_SETTINGS_COLUMNS = ("max_concurrency", "priority", "node_count", "procs_per_node", "options", "auto_confirm_by",
                     "skip_preview_by", "skip_preview_binding")
# update_execution_settings(expect=...) 가 쓰기 직전에 다시 대조할 수 있는 칸(2026-12-08 dms-k8s 55f72f3e 이식) -- 라우트가 읽은
# 배치로 동의·소유 판정을 했으므로, 그 판정의 재료(자동 실행·생략 소유와 옵션)가 그사이 바뀌었으면 쓰지 않는다(SETTINGS_CHANGED).
_SETTINGS_EXPECT_COLUMNS = ("auto_confirm_by", "skip_preview_by", "options")
# update_execution_settings 의 sentinel -- expect 가 지금 행과 다르다(라우트 409 batch_settings_changed).
SETTINGS_CHANGED = "settings_changed"
# batch_id 로 배치에 딸린 행을 담는 테이블 중 **배치 삭제 경로**(BatchesRepository.delete, RequestPurgesRepository.
# delete_batch, 2026-11-19 부터 RequestPurgesRepository.finish_batch_delete -- 아래)가 같은 트랜잭션에서 함께 지우는 것(2026-11-16
# 배치 스케줄러). FK 가 0건이라 빠지면 지운 배치의 스케줄이 고아로 남아 컨트롤러가 batch_not_found 로 일시정지를 쓴다.
# tests/test_api_batch_schedules.py 의 그물이 스키마의 batch_id 컬럼 전수를 이 목록 ∪ BATCH_DELETE_EXEMPT_TABLES 와 대조하고, 세 경로
# 소스에 테이블마다 DELETE 가 있는지 본다(묘비 _begin_batch_delete 도 회차 경계·스케줄·회차 이력을 지운다).
# **순서가 잠금 순서다**: 항목 → 배치 → 회차 경계 → 스케줄 → 회차 이력. 스케줄 발사(BatchSchedulesRepository.fire -- 항목 →
# 배치 → (스토리지 공유 잠금) → 회차 경계 INSERT·상한 정리(_rescan_locked 안) → 스케줄 UPDATE → 회차 이력 INSERT)와 같은
# 방향이라, 삭제 경로도 회차 경계(batch_rounds, 2026-11-16 회차 보존 정리)를 스케줄보다, 스케줄을 회차 이력보다 먼저
# 지운다(거꾸로면 PG 에서 서로 상대 행을 기다려 한쪽이 40P01 로 끊긴다 -- 그물이 소스 순서까지 본다).
# batch_deletions(2026-11-19 청크 삭제의 묘비·진행 장부, dms-k8s 14ee820c 이식)는 batches 바로 다음이다 -- 묘비
# (_begin_batch_delete)·청크·마무리가 항목 → 배치 → 묘비 → (requests → data_jobs) → 회차 경계 → 스케줄 → 회차 이력 순으로
# 잡는다(스토리지 공유 잠금은 쥐지 않는다 -- 묘비가 선 배치는 다시 돌지 않으므로 경로 변경과 직렬화할 것이 없고, 비종단
# Deleting 이라 BatchesRepository.active_referencing_storage 가 그동안 그 스토리지의 경로 변경·삭제를 막는다). 배치 삭제
# **세 경로**(위 둘 + RequestPurgesRepository.finish_batch_delete)가 모두 DELETE 를 갖는다(앞의 둘에선 no-op -- 묘비가 선
# 배치는 지우지 않는다).
BATCH_DELETE_TABLES = ("batch_items", "batches", "batch_deletions", "batch_rounds", "batch_schedules",
                       "batch_schedule_runs")
# 배치당 남기는 회차 경계(batch_rounds) 행 수 -- _rescan_locked 가 같은 트랜잭션에서 그보다 오래된 행을 지운다. 보존 정리는 최신
# K행만 있으면 경계를 계산하므로 설정 상한(DMS_BATCH_SCHEDULE_KEEP_ROUNDS ≤ 100)의 두 배로 둔다.
BATCH_ROUND_HISTORY_CAP = 200
# 회차 경계의 via(누가 회차를 시작했나) -- 사람 :rescan(라우트) | 스케줄 회차(BatchSchedulesRepository.fire).
ROUND_VIAS = ("rescan", "schedule")
# batch_id 를 담지만 배치 기록 삭제(delete)가 지우지 않는 테이블: requests -- 자식 요청은 실행 감사 이력이라 보존하고(delete
# docstring), 배치 단위 삭제(delete_batch)는 요청 삭제 몸통(_purge_locked)이 batch_id 로 전부 지운다.
BATCH_DELETE_EXEMPT_TABLES = ("requests",)
# 미리보기 생략 배치의 대기열 감사(batch/skip_preview_items_queued, 2026-12-08 dms-k8s, 2026-12-09 ssc 이식)에 싣는 seq 목록
# 상한(실패분 재실행 수천 건에서 감사 행이 커지지 않게 -- count 는 전체 수다).
_QUEUED_AUDIT_SEQS = 200

# 배치 항목 상태(라우트·orchestrator 가 쓰는 전부). 상세 요약(view=summary)의 status_counts 가 이 키를 0 으로 먼저 깐다 --
# 화면의 상태 칩이 「0개」를 「모름」과 구별해 보이게(0 은 정상값). 밖의 값(DB 변조)은 그 이름 그대로 센다.
_ITEM_STATUSES = ("Queued", "Materialized", "Stopped", "Succeeded", "Failed", "Rejected", "Cancelled")
# 첫 항목 payload 에서 읽는 스토리지 키(scan·rm = storage, sync = 소스·목적지 쌍 -- domain.validate_batch 가 한 배치에 한
# 종류·한 쌍만 허용하므로 첫 항목의 값이 배치의 값이다). 기존 batches 열과 이름이 겹치지 않는다.
_STORAGE_KEYS = ("storage", "source_storage", "destination_storage")
# 자식 잡 행의 tool 이 이 중 하나면 그것이 도구의 권위다(batch_orchestrator._PREVIEW_TOOLS 의 거울 -- 순환 import 를 피해 두
# 벌이고, tests/test_batch_detail_views.py 가 같음을 고정한다). list_item_tools 가 이때 preview_summary 를 읽지 않는다.
_AUTHORITATIVE_JOB_TOOLS = ("dscan", "drm", "dsync", "nsync")
# list_items_detail 의 seq 부분 조회 한 문장의 IN 목록 상한(sqlite 바인딩 상한보다 넉넉히 작게 -- 상세 쪽 크기 상한과 같다).
_SEQ_CHUNK = 500
# 항목 행(SELECT *)에서 응답·호출자에게 내보내지 않는 칸 -- failure_evidence(2026-12-09 dms-k8s 이식)는 사유 요약(reason_overview)의
# 집계 재료인 DB 원문이라, 검증·집계를 거친 view=reasons 로만 화면에 간다(항목 응답 -- view 없음·all·items·payloads·확인 감사 -- 이
# 원문 JSON 을 메아리하지 않게: DB 가 신뢰 경계). 부르는 곳 셋: list_items · _item_detail_rows · get_item.
_ITEM_INTERNAL_COLUMNS = ("failure_evidence",)


def _strip_internal(row) -> None:
    for column in _ITEM_INTERNAL_COLUMNS:
        row.pop(column, None)


def _payload_or_none(text):
    """항목 payload JSON 을 dict 로 -- 깨진 JSON·dict 아님은 None(DB 가 신뢰 경계: 행 하나 때문에 목록·요약 전체가 500 이
    되지 않게). 원문 문자열은 밖으로 내보내지 않는다."""
    if not isinstance(text, str):
        return None
    try:
        value = load_json(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _storage_fields(payload_text) -> dict:
    """첫 항목 payload(원문 JSON) → {"storage", "source_storage", "destination_storage"}: 문자열인 값만, 나머지(키 없음·
    문자열 아님·깨진 JSON·항목 없음)는 None -- 모름이다. 배치 목록 열(list)과 상세 요약(view=summary)이 이 한 판정을 쓴다."""
    p = _payload_or_none(payload_text) or {}
    return {k: (p[k] if isinstance(p.get(k), str) else None) for k in _STORAGE_KEYS}


def schedule_delete_audit_before(db, row, *, deleted_with_batch: bool) -> dict:
    """('batch_schedule', 'delete') 감사 행의 before -- 스케줄 DELETE 라우트(BatchSchedulesRepository.delete)와 배치 삭제
    경로(_audit_schedule_delete -- 기록 삭제·동기 배치 단위 삭제·묘비·마무리)가 **이 한 벌**을 쓴다(2026-11-16 회차 보존 정리
    이식 -- dms-k8s d29 실증: 라우트 쪽 감사에 pruned_total·pruned_at 이 없어 같은 감사 행인데 경로마다 모양이 달랐다). row =
    batch_schedules 원행(SELECT * -- 수화 전, 호출자가 잠근 행). 스케줄 상태 + 마지막 판정 + 동의 여부 + 회차 보존 정리
    누적(pruned_total·pruned_at -- NULL = 아직 정리 없음, 0 과 다르다; 변조 값은 None) + 함께 지운 실행 기록 수(run_count) +
    deleted_with_batch(배치 삭제가 함께 지웠나). 깨진 spec(DB 변조)은 None 으로 남긴다(감사가 삭제를 막지 않는다). 보존 회차
    경계(batch_rounds)는 스케줄 삭제로 지우지 않으므로 여기 싣지 않는다. 회차 이력을 지우기 **전에** 부른다(run_count)."""
    runs = db.query_one("SELECT COUNT(*) AS n FROM batch_schedule_runs WHERE schedule_id = :s",
                        {"s": row["schedule_id"]})
    pruned = row.get("pruned_total")
    return {"schedule_id": row["schedule_id"], "batch_id": row["batch_id"], "kind": row["kind"],
            "spec": _payload_or_none(row["spec"]), "enabled": row["enabled"] == 1,
            "next_run_at": row["next_run_at"], "armed_by": row["armed_by"],
            "acknowledged_irreversible": row["ack_fingerprint"] is not None,
            "last_run_at": row["last_run_at"], "last_outcome": row["last_outcome"],
            "last_reason_code": row["last_reason_code"], "paused_reason_code": row["paused_reason_code"],
            "pruned_total": pruned if isinstance(pruned, int) and not isinstance(pruned, bool) and pruned >= 0 else None,
            "pruned_at": row.get("pruned_at"),
            "run_count": int(runs["n"]), "deleted_with_batch": bool(deleted_with_batch)}


def _audit_schedule_delete(db, batch_id, *, actor, now) -> None:
    """배치 삭제 경로(BatchesRepository.delete·RequestPurgesRepository.delete_batch, 2026-11-19 부터 백그라운드 삭제의 묘비
    _begin_batch_delete·마무리 finish_batch_delete -- 묘비가 스케줄을 지우므로 마무리에선 보통 no-op)가 스케줄 행을 지우기 **전에**,
    같은 트랜잭션에서 부른다: 그 배치에 스케줄이 있으면 ('batch_schedule', 'delete', batch_id) 감사 행을 남긴다 -- 스케줄 DELETE
    라우트(BatchSchedulesRepository.delete)와 같은 mutation_class·operation·target_key·before 모양(schedule_delete_audit_before,
    deleted_with_batch True), after 는 NULL.
    왜(2026-11-16 리뷰): 배치 삭제 라우트는 require_admin 이라 공유 Bearer 토큰으로도 되고, 예전엔 스케줄과 회차 이력 전체를
    감사 행 없이 지웠다 -- 켜진 스케줄(armed_by·동의)이 흔적 없이 사라졌다. 잠금은 항목 → 배치 → (묘비) → (회차 경계) → 스케줄
    순서 그대로(모든 경로가 항목·배치(백그라운드면 그다음 묘비)를 먼저 쥐거나 지운 뒤에 부른다 -- BATCH_DELETE_TABLES)."""
    lock = " FOR UPDATE" if db.dialect == "postgresql" else ""
    row = db.query_one(f"SELECT * FROM batch_schedules WHERE batch_id = :b{lock}", {"b": batch_id})
    if row is None:
        return
    before = schedule_delete_audit_before(db, row, deleted_with_batch=True)
    db.execute(
        """INSERT INTO audit_log (mutation_class, operation, target_key, actor, before_state, after_state, at)
           VALUES ('batch_schedule', 'delete', :key, :actor, :b, NULL, :at)""",
        {"key": batch_id, "actor": actor, "b": dump_json(before), "at": now})


def _hydrate(row):
    row["options"] = load_json(row["options"])
    # 자동 확인 여부는 켠 사람이 있느냐다(NULL = 꺼짐 -- 구형 행·기본). 화면·API 는 bool 로 읽는다.
    row["auto_confirm"] = row.get("auto_confirm_by") is not None
    # 미리보기 생략도 켠 사람이 있느냐다(NULL = 꺼짐). 이 bool 은 칸이 있다는 표시일 뿐이다 -- 유효한 생략(skip_preview_by ==
    # auto_confirm_by)과 그 순간의 자격은 skip_preview.skip_preview_hold 가 가른다(화면은 skip_preview_hold 를 함께 받는다).
    row["skip_preview"] = row.get("skip_preview_by") is not None
    # 생략 경로 바인딩(ssc 고유): dict 로 읽는다. 깨진 JSON·dict 아님(DB 변조)은 None -- 판정(skip_preview.binding_problem)이 None 을
    # 「바인딩 없음 → 보류」로 다룬다(행 하나 때문에 상세 GET 이 500 이 되지 않게).
    row["skip_preview_binding"] = _payload_or_none(row.get("skip_preview_binding"))
    # 확인 회차 NULL = 업그레이드 전 행·아직 확인 대기가 된 적 없는 배치 = 0회차(모름이 아니라 정의된 시작값이다 --
    # mark_preview_ready 와 confirm 의 SQL 도 COALESCE(preview_round, 0) 로 같은 규칙을 쓴다).
    if row.get("preview_round") is None:
        row["preview_round"] = 0
    return row


class _CancelLost(Exception):
    """begin_cancel 의 배치 CAS 패배 -- 장벽까지 롤백시키려고 던진다(밖으로 새지 않는다)."""


class BatchesRepository:
    def __init__(self, db: Database):
        self._db = db

    def create(self, *, operation, requester_id, actor, max_concurrency, options,
               note, items, status, priority=None, node_count=None,
               procs_per_node=None, owner_username=None, auth_method=None,
               name=None, auto_confirm_by=None, auto_confirm_audit=None, skip_preview_by=None,
               skip_preview_binding=None, skip_preview_audit=None) -> str:
        # priority/node_count/procs_per_node NULL = 미지정(정책 기본) — null≠0
        # (0은 유효값이 아님).
        # owner_username NULL = 비특권 현행. auth_method 기본 None(모름) — 라우트가
        # 늘 실값을 명시하고, 빠뜨린 새 호출자의 배치는 orchestrator 가 token 으로
        # 접는다(requests.create 의 "token" 기본과 같은 fail-closed 방향).
        # name NULL = 이름 없음 — 라우트가 trim·빈값 접기를 끝낸 값만 넘긴다.
        # auto_confirm_by NULL = 자동 확인 꺼짐(기본) — 라우트가 특권 게이트를 통과한 sync·rm 배치에만 켠 사람을 넘긴다.
        # auto_confirm_audit: 켤 때 감사 행 after 에 덧붙일 사실(rm 의 {"acknowledged_irreversible": True}) — 켰을 때만 본다.
        # skip_preview_by NULL = 미리보기 생략 꺼짐(기본) — 라우트가 자동 확인과 같은 사람(불변식)으로만 넘긴다. skip_preview_binding
        # (ssc) = 그 순간의 스토리지 경로 dict(batch_scheduler.storage_binding) — 생략을 켤 때만. skip_preview_audit = 생략 감사
        # 행 after 에 덧붙일 사실({"destructive", "acknowledged_skip_preview"}).
        bid = uuid.uuid4().hex
        now = utc_now_iso()
        with self._db.transaction():
            self._db.execute(
                """INSERT INTO batches (batch_id, operation, requester_id, actor, status,
                       max_concurrency, options, note, item_count, succeeded_count,
                       failed_count, created_at, updated_at, priority, node_count,
                       procs_per_node, owner_username, auth_method, name, auto_confirm_by,
                       skip_preview_by, skip_preview_binding)
                   VALUES (:id,:op,:req,:actor,:st,:mc,:opt,:note,:n,0,0,:now,:now,:pri,:nc,
                       :ppn,:own,:auth,:name,:acb,:spb,:spbind)""",
                {"id": bid, "op": operation, "req": requester_id, "actor": actor,
                 "st": status, "mc": max_concurrency, "opt": dump_json(options),
                 "note": note, "n": len(items), "now": now,
                 "pri": priority, "nc": node_count, "ppn": procs_per_node,
                 "own": owner_username, "auth": auth_method, "name": name,
                 "acb": auto_confirm_by, "spb": skip_preview_by,
                 "spbind": None if skip_preview_binding is None else dump_json(skip_preview_binding)})
            if auto_confirm_by is not None:
                # 생성에서 켠 자동 확인도 감사 행으로 남긴다(2026-10-21, rm 자동 확인과 함께) -- 끄기(auto_confirm_off)와
                # 종단 배치에서 켜기(execution_settings)는 이미 남는데 생성에서 켠 것만 배치 행 말고는 기록이 없었다. rm 은 켠
                # 사람이 「되돌릴 수 없음」에 동의했다는 사실(acknowledged_irreversible)이 여기 남는 유일한 자리다 -- 자동
                # 확인 감사 행(actor system:auto-confirm)의 auto_confirm_by 가 이 행을 가리킨다.
                self._db.execute(
                    """INSERT INTO audit_log (mutation_class, operation, target_key, actor,
                           before_state, after_state, at)
                       VALUES ('batch', 'auto_confirm_on', :key, :actor, :b, :a, :at)""",
                    {"key": bid, "actor": actor, "b": dump_json({"auto_confirm_by": None}),
                     "a": dump_json({"auto_confirm_by": auto_confirm_by, "operation": operation,
                                     **(auto_confirm_audit or {})}), "at": now})
            if skip_preview_by is not None:
                # 생성에서 켠 미리보기 생략(2026-12-09 dms-k8s 이식) -- 자동 확인 감사 행 다음에. 파괴적 배치(rm·delete sync)는 켠
                # 사람이 「미리보기 없이」에 동의했다는 사실(acknowledged_skip_preview)이 여기 남는다. ssc 는 켠 사람이 동의한 스토리지
                # 경로(skip_preview_binding)도 남긴다 -- 경로가 바뀌어 보류됐을 때 무엇에 동의했었는지 보이게.
                after = {"skip_preview_by": skip_preview_by, "operation": operation, **(skip_preview_audit or {})}
                if skip_preview_binding is not None:
                    after["skip_preview_binding"] = skip_preview_binding
                self._db.execute(
                    """INSERT INTO audit_log (mutation_class, operation, target_key, actor,
                           before_state, after_state, at)
                       VALUES ('batch', 'skip_preview_on', :key, :actor, :b, :a, :at)""",
                    {"key": bid, "actor": actor, "b": dump_json({"skip_preview_by": None}),
                     "a": dump_json(after), "at": now})
            for seq, item in enumerate(items):
                self._db.execute(
                    """INSERT INTO batch_items (batch_id, seq, payload, status, request_id,
                           reason_code, created_at, updated_at)
                       VALUES (:b,:s,:p,'Queued',NULL,NULL,:now,:now)""",
                    {"b": bid, "s": seq, "p": dump_json(item), "now": now})
        return bid

    def get(self, batch_id):
        row = self._db.query_one("SELECT * FROM batches WHERE batch_id = :b", {"b": batch_id})
        return None if row is None else _hydrate(row)

    def list(self, limit=100):
        """배치 목록(최신 limit 건) + 「대상 스토리지」 열(_storage_fields -- 첫 항목 payload 에서).

        첫 항목은 `ORDER BY seq LIMIT 1` 이다: 단건 삭제가 seq 를 다시 매기지 않아 구멍이 생기므로 seq = 0 으로 고르면
        첫 항목을 지운 배치가 모름이 된다. 항목이 하나도 없는 배치(삭제로 비운 배치 -- 정상)는 세 값 모두 None.
        파생 테이블로 감싸는 이유: `FROM batches b ... ORDER BY ... LIMIT` 로 쓰면 sqlite 가 정렬 전에 모든 배치 행에서 상관
        서브쿼리를 돈다 -- 감싸면 고른 limit 행만큼만 batch_items PK 를 찾는다. JSON 추출을 SQL 에서 하지 않는 이유: 두
        방언(sqlite·PG)을 같이 써서 json 함수를 쓰지 않는다(repositories/metrics 모듈 docstring) -- 파이썬에서 읽는다.
        원문 payload(first_item_payload)는 응답에 싣지 않는다."""
        rows = self._db.query(
            """SELECT b.*, (SELECT bi.payload FROM batch_items bi
                             WHERE bi.batch_id = b.batch_id ORDER BY bi.seq LIMIT 1) AS first_item_payload
                 FROM (SELECT * FROM batches ORDER BY created_at DESC LIMIT :n) b
                ORDER BY b.created_at DESC""",
            {"n": limit})
        out = []
        for r in rows:
            r.update(_storage_fields(r.pop("first_item_payload", None)))
            out.append(_hydrate(r))
        return out

    def item_overview(self, batch_id) -> dict:
        """배치 상세 요약(GET /api/admin/batches/{id}?view=summary)의 항목 몫 -- 항목 목록 없이 화면 머리가 쓰는 사실:
          item_total     항목 수(행을 센다 -- 0 은 정상값: 삭제로 비운 배치)
          status_counts  {상태: 수}. 알려진 상태(_ITEM_STATUSES)는 0 도 키로 싣는다(칩의 「0개」 = 정상값)
          first_payload  seq 가 가장 작은 항목의 payload(dict) 또는 None(항목 없음·깨진 JSON). 화면이 항목 추가·교체의
                         스토리지 상속에 쓴다 -- 거른 쪽(검색·상태)에서 파생하면 검색 0건이 「항목 없음」이 된다
          storage·source_storage·destination_storage  목록 열과 같은 판정(_storage_fields)
        상태 집계는 idx_batch_items_status(batch_id, status)로 센다."""
        counts = {s: 0 for s in _ITEM_STATUSES}
        total = 0
        for row in self._db.query(
                "SELECT status, COUNT(*) AS n FROM batch_items WHERE batch_id = :b GROUP BY status", {"b": batch_id}):
            n = int(row["n"])
            total += n
            if isinstance(row["status"], str):
                counts[row["status"]] = n
        first = self._db.query_one(
            "SELECT payload FROM batch_items WHERE batch_id = :b ORDER BY seq LIMIT 1", {"b": batch_id})
        text = None if first is None else first["payload"]
        return {"item_total": total, "status_counts": counts, "first_payload": _payload_or_none(text),
                **_storage_fields(text)}

    def count_executing_items(self, batch_id) -> int:
        """Materialized 이고 자식의 최신 잡(list_items_detail 의 job_state 와 같은 「최신 잡 하나」 -- created_at DESC,
        job_id DESC)이 Executing 인 항목 수. 확인 게이트 배치의 미리보기 단계 배너(「이미 실행 중인 항목 N개는 끝까지」)가
        쓴다 -- 포탈이 전체 항목에서 세던 `status === "Materialized" && job_state === "Executing"` 의 서버 몫."""
        row = self._db.query_one(
            """SELECT COUNT(*) AS n FROM batch_items bi
                WHERE bi.batch_id = :b AND bi.status = 'Materialized'
                  AND (SELECT d.state FROM data_jobs d
                        WHERE d.request_id = bi.request_id
                        ORDER BY d.created_at DESC, d.job_id DESC LIMIT 1) = 'Executing'""",
            {"b": batch_id})
        return 0 if row is None else int(row["n"])

    def list_item_tools(self, batch_id):
        """항목마다 상태 + 자식 최신 잡의 도구 재료(job_tool·preview_summary -- list_items_detail 과 같은 열·같은 「최신 잡
        하나」) -- 상세 요약의 direct 안내(batch_orchestrator.direct_tool_counts)용 가벼운 읽기. preview_summary 는
        job_tool 이 권위 있는 도구(_AUTHORITATIVE_JOB_TOOLS)가 아닐 때만 쓰이므로(_preview_tool 의 순서) 그때만 읽는다 --
        SQL 의 CASE 가 그 밖의 행에서 두 번째 상관 서브쿼리를 건너뛰고 원문도 싣지 않는다(2026-11-16 리뷰: direct 배치가
        끝나기 전엔 2.5초 요약 폴링마다 항목 수만큼 돈다). 깨진 JSON 은 None(모름 -- 요약 GET 이 500 이 되지 않게)."""
        tools = {f"t{i}": t for i, t in enumerate(_AUTHORITATIVE_JOB_TOOLS)}
        in_list = ", ".join(":" + k for k in tools)
        rows = self._db.query(
            f"""SELECT t.seq, t.status, t.job_tool,
                       CASE WHEN t.job_tool IN ({in_list}) THEN NULL
                            ELSE (SELECT d.preview_summary FROM data_jobs d
                                   WHERE d.request_id = t.request_id
                                   ORDER BY d.created_at DESC, d.job_id DESC LIMIT 1)
                       END AS preview_summary
                  FROM (SELECT bi.seq, bi.status, bi.request_id,
                               (SELECT d.tool FROM data_jobs d
                                 WHERE d.request_id = bi.request_id
                                 ORDER BY d.created_at DESC, d.job_id DESC LIMIT 1)
                                   AS job_tool
                          FROM batch_items bi
                         WHERE bi.batch_id = :b) t
                 ORDER BY t.seq""", {"b": batch_id, **tools})
        for r in rows:
            text = r.get("preview_summary")
            try:
                r["preview_summary"] = load_json(text) if isinstance(text, str) else None
            except ValueError:
                r["preview_summary"] = None
        return rows

    def item_seq_page(self, batch_id, *, status, offset: int, limit: int, reason=None) -> "tuple[int, list[int]]":
        """view=items 의 검색어 없는 쪽(2026-11-16 리뷰 -- 기본 화면): (전체 수, [offset, offset+limit) 의 seq 목록)을 SQL 로만
        센다(COUNT + ORDER BY seq LIMIT/OFFSET -- idx_batch_items_status·PK). list_item_heads 로 전 항목 payload 를 읽어 파이썬에서
        거르던 것과 같은 결과다: status None 은 전체, 그 밖은 정확 일치(모르는 값은 0건). payload 를 읽지 않으니 깨진 payload 도
        세어진다(heads 경로도 검색어가 없으면 거르지 않고 센다 -- 같다).
        reason(2026-12-09 사유 요약 막대의 거르기 -- dms-k8s 이식): None 은 거르지 않음, batch_reasons.REASON_NONE(「-」)은
        reason_code IS NULL(사유 기록 없음), 그 밖은 정확 일치 -- 검색어 갈래(routes_batches._item_matches → batch_reasons.
        reason_matches)와 같은 규칙. 이 갈래에 빠지면 기본 화면에서 reason 이 조용히 무시돼 거르지 않은 목록이 칩 밑에 보인다."""
        where, params = "batch_id = :b", {"b": batch_id}
        if status is not None:
            where, params = where + " AND status = :st", {**params, "st": status}
        if reason == batch_reasons.REASON_NONE:
            where += " AND reason_code IS NULL"
        elif reason is not None:
            where, params = where + " AND reason_code = :rc", {**params, "rc": reason}
        row = self._db.query_one(f"SELECT COUNT(*) AS n FROM batch_items WHERE {where}", params)
        seqs = self._db.query(f"SELECT seq FROM batch_items WHERE {where} ORDER BY seq LIMIT :n OFFSET :o",
                              {**params, "n": int(limit), "o": int(offset)})
        return (0 if row is None else int(row["n"])), [r["seq"] for r in seqs]

    def list_item_heads(self, batch_id):
        """전 항목의 [{"seq", "payload", "status", "reason_code"}] -- 상세 쪽 조회(view=items)의 검색어 갈래 거르기(검색·상태·사유)
        단계용 가벼운 읽기. 상세 조인(list_items_detail)을 돌지 않는다. 깨진 payload JSON 은 None(_payload_or_none -- 그 항목은
        어떤 검색어에도 걸리지 않고, 다른 쪽·검색은 산다). 응답 행으로 그대로 내보내지 않는다 -- 행의 payload 는 list_items·
        list_items_detail 이 지금처럼 읽는다(지어낸 None 을 화면에 넘기지 않는다). reason_code(2026-12-09)는 사유 요약의 막대를
        누르면 걸리는 reason 거르기(batch_reasons.reason_matches)의 재료다."""
        rows = self._db.query(
            "SELECT seq, payload, status, reason_code FROM batch_items WHERE batch_id = :b ORDER BY seq", {"b": batch_id})
        return [{"seq": r["seq"], "payload": _payload_or_none(r["payload"]), "status": r["status"],
                 "reason_code": r["reason_code"]} for r in rows]

    def reason_overview(self, batch_id) -> dict:
        """배치 사유 요약(GET /api/admin/batches/{id}?view=reasons, 2026-12-09 dms-k8s 이식 -- batch_reasons 모듈 docstring)의 읽기.
        질의:
          ① 상태·사유 집계  GROUP BY (status, reason_code) -- batch_id 는 idx_batch_items_status(batch_id, status)로 좁힌다
          ② 그룹별 seq 표본  실패·거부·취소 항목에 ROW_NUMBER() OVER (PARTITION BY status, reason_code ORDER BY seq) ≤ 5 -- 그룹마다
                            LIMIT 질의를 따로 돌지 않는다(그룹이 상태당 50개면 150번 -- 큰 배치에서 그룹마다 상태 행을 다시 훑는다).
                            창 함수는 sqlite ≥ 3.25 와 PostgreSQL 둘 다 있다(data_jobs 의 ROW_NUMBER 와 같다)
          ③ 실패 근거       Failed 항목의 failure_evidence 를 **같은 글자끼리** GROUP BY(상한 없음 -- 정규 JSON 이라 같은 근거는 같은
                            글자다, batch_items 만 읽는다: ①과 같은 인덱스·같은 행). 5만 항목이 대부분 실패해도 응답 행은 서로 다른
                            근거 수(보통 수십)다. NULL 묶음의 COUNT(request_id) = 근거 없는 옛 항목(legacy) 후보 수 -- 0 이면 아래 둘을
                            돌지 않는다: 새 항목만 있는 배치의 요약은 data_jobs 를 전혀 읽지 않는다(행마다 잡 서브쿼리 없음).
          ④ legacy 분모     근거가 NULL 이고 자식 잡이 있는 Failed 항목 수(EXISTS -- idx_data_jobs_request, 근거 NULL 조건이 앞이다).
                            옛 항목이 남은 배치에서만 돈다(dms-k8s PG 17 실측: 옛 항목 45000 이면 EXISTS 가 Hash Semi Join 으로
                            data_jobs 를 통째로 훑었다 -- 첫 판은 이 모양을 **모든** 배치의 폴링마다 돌았다).
                            **EXISTS 그대로 둔다**(2026-12-10 dms-k8s 실측 -- 일회용 PG 16·17, 5만 항목·옛 Failed 45000, data_jobs
                            7만·31만·100만 행, DMS 세션과 같은 jit=off): 해시는 request_id 한 칸만 담아 좁고, 100만 행에선 플래너가
                            Nested Loop Semi Join(idx_data_jobs_request Index Only Scan)으로 넘어간다(21~66ms). list_summaries 의
                            스칼라 판정(`(SELECT 1 … LIMIT 1) IS NOT NULL`)으로 바꾸면 옛 항목마다 탐침이라 같은 세 규모에서
                            72~122ms 로 늘 더 느렸다 -- 「⑤ 처럼」·「list_summaries 처럼」 바꾸지 마라(다른 질의다 -- 옛 ⑤ JOIN 의
                            문제는 해시에 넓은 result_summary 를 담는 것이었다)
          ⑤ legacy 행       근거가 NULL 이고 요청이 있는 Failed 항목을 최신 seq 부터 FAILED_DETAIL_CAP 개로 자르고(PK (batch_id,
                            seq) 역순 + LIMIT), 그 항목들의 최신 잡(list_items_detail 과 같은 「최신 잡 하나」 -- created_at DESC,
                            job_id DESC; idx_data_jobs_request)의 result_summary·tool 을 읽는다. **조인하지 않고 스칼라 서브쿼리로만**
                            읽는다(2026-12-09 ssc PG16 EXPLAIN): 최신 잡 id 는 LIMIT 서브쿼리 x 의 목록 칸(잘린 행만 계산 -- LIMIT 이
                            x 를 끌어올리지 못하게 막는다)이고, summary·tool 은 그 id 의 PK 탐침 둘이다. dms-k8s 모양(잘린 항목을
                            `JOIN data_jobs d ON d.job_id = (스칼라 서브쿼리)` 로 잇기)은 PG 플래너가 Hash Join 을 골라 data_jobs 를
                            **통째로** Seq Scan 해 해시를 만들었다 -- 잡 31만 행에서 157 ms·임시 파일 ~80 MB 를 폴링마다 썼고 비용이
                            배치가 아니라 시스템 전체 잡 수에 비례했다(「어느 쪽이든 안쪽 LIMIT 이 비용을 묶는다」는 Hash Join 에선
                            거짓이다). psycopg 자동 prepare(같은 문장 5회 실행 뒤 서버 prepare) 뒤 PG 가 고를 수 있는 generic
                            plan(plan_cache_mode=auto)에서도 옛 JOIN 모양은 Hash Join 을 골랐다(2026-12-10 dms-k8s 검토 실측) --
                            이 모양은 custom·generic plan 모두 같은 SubPlan 이다. 이 모양은
                            늘 상한 × 탐침 셋이다(sqlite 엔 LATERAL 이 없어 이렇게 쓴다). 수치는 jit=off(db._SESSION_JIT_OFF_SQL)
                            기준이다 -- 이 모양의 추정 비용(~1.25e5)이 jit_above_cost(1e5)를 넘어, URL 옵션으로 jit 를 켠 배포는
                            폴링마다 LLVM 컴파일 ~7~8ms 가 더 붙는다(dms-k8s 실측: jit=off 에서 이 모양 PG17 44~47ms·PG16
                            27~32ms, 옛 JOIN 이 Nested Loop 를 골랐을 때 23~34ms -- 조금 느린 값이 계획 고정의 값이다). 「JOIN
                            하나로 줄인다」며 되돌리지 마라 -- tests/test_batch_reason_evidence.py 가 실행 SQL 모양을 고정한다. 요청은 있는데 잡이
                            없는 항목(드물다 -- jid NULL)은 빠진다: 잘린 범위에 있으면 그만큼 덜 읽는다 -- capped 는 「분모 ④ > 실제로
                            읽은 수」라 그대로 말한다. 업그레이드 뒤 옛 항목은 재실행·스케줄 회차가 돌면 줄어든다(Queued 로 되돌리는
                            경로가 근거를 지우고 다음 종단이 새로 쓴다).
        한 트랜잭션으로 묶지 않는다(읽기 전용 폴링 -- 진행 중 배치는 질의 사이에 수가 한 틱 움직일 수 있고 다음 폴링이 맞춘다).
        묘비(Deleting) 배치도 그대로 집계한다(읽기 -- 쓰기 경로만 묘비 가드가 막는다). 응답에 경로 문자열은 없다(payload·
        failure_samples[].path 를 읽지 않는다 -- 근거에도 경로가 없다)."""
        counts = self._db.query(
            "SELECT status, reason_code, COUNT(*) AS n FROM batch_items WHERE batch_id = :b GROUP BY status, reason_code",
            {"b": batch_id})
        names = {f"s{i}": s for i, s in enumerate(batch_reasons.REASON_STATUSES)}
        in_list = ", ".join(":" + k for k in names)
        samples = self._db.query(
            f"""SELECT status, reason_code, seq FROM (
                    SELECT status, reason_code, seq,
                           ROW_NUMBER() OVER (PARTITION BY status, reason_code ORDER BY seq) AS rn
                      FROM batch_items WHERE batch_id = :b AND status IN ({in_list})) t
                 WHERE rn <= :k ORDER BY seq""",
            {"b": batch_id, "k": batch_reasons.SAMPLE_SEQS, **names})
        out = batch_reasons.groups_of(counts, samples, statuses_known=_ITEM_STATUSES)
        evidence = self._db.query(
            """SELECT failure_evidence, COUNT(*) AS n, COUNT(request_id) AS with_request FROM batch_items
                WHERE batch_id = :b AND status = 'Failed' GROUP BY failure_evidence""", {"b": batch_id})
        legacy_total, rows = 0, []
        if any(r["failure_evidence"] is None and int(r["with_request"]) > 0 for r in evidence):
            total = self._db.query_one(
                """SELECT COUNT(*) AS n FROM batch_items bi
                    WHERE bi.batch_id = :b AND bi.status = 'Failed' AND bi.failure_evidence IS NULL
                      AND EXISTS (SELECT 1 FROM data_jobs d WHERE d.request_id = bi.request_id)""", {"b": batch_id})
            legacy_total = 0 if total is None else int(total["n"])
            rows = self._db.query(
                """SELECT x.seq,
                          (SELECT d.result_summary FROM data_jobs d WHERE d.job_id = x.jid) AS result_summary,
                          (SELECT d.tool FROM data_jobs d WHERE d.job_id = x.jid) AS tool
                     FROM (SELECT bi.seq,
                                  (SELECT d2.job_id FROM data_jobs d2
                                    WHERE d2.request_id = bi.request_id
                                    ORDER BY d2.created_at DESC, d2.job_id DESC LIMIT 1) AS jid
                             FROM batch_items bi
                            WHERE bi.batch_id = :b AND bi.status = 'Failed' AND bi.failure_evidence IS NULL
                              AND bi.request_id IS NOT NULL
                            ORDER BY bi.seq DESC LIMIT :cap) x
                    WHERE x.jid IS NOT NULL
                    ORDER BY x.seq DESC""", {"b": batch_id, "cap": batch_reasons.FAILED_DETAIL_CAP})
        out["failed_detail"] = batch_reasons.failed_detail(
            rows, legacy_total=legacy_total, evidence_rows=[r for r in evidence if r["failure_evidence"] is not None])
        return out

    def list_summaries(self, batch_ids, *, cap: int, with_scans: bool = True) -> dict:
        """작업 목록(GET /api/user/requests, 관리자 응답)의 배치 자식 행에 붙이는 배치 요약 -- {batch_id: 요약}.
        화면이 /api/admin/batches(최신 100건)와 조인하면 「오래된 배치」와 「배치 기록이 없는 묶음」을 구별하지 못하고, 목록 한
        쪽(50건)엔 배치 자식이 일부만 있어 수를 셀 수 없다 -- 그래서 서버가 센다(배치 단위 삭제의 확인 창이 보이는 수 =
        delete_batch 의 expected_request_count).

        넘어온 모든 batch_id(빈 문자열 포함 -- 열쇠로 쓴 값 전부)에 대해:
          batch_exists               배치 행이 있는가(False = 배치 기록만 지운 dangling 묶음)
          batch_name                 None = 이름 없음(또는 행 없음)
          batch_status               행이 없으면 None
          batch_request_count        재실행 이력을 포함한 전체 자식 수(requests.batch_id -- 항목 참조가 아니다). **cap 을
                                     넘으면 cap + 1 에서 멈춘다**(아래 batch_request_count_capped)
          batch_request_count_capped 자식이 cap 을 넘어 세기를 멈췄다. 2026-11-19 부터 목록의 cap 은 min(5000, 삭제 상한)
                                     (request_purges.list_count_cap)이라 뜻이 「상한 초과」가 아니라 「목록이 센 최대를 넘음 --
                                     정확한 수 모름」이다(포탈은 count > limit 로만 상한 초과를 판정하고, 정확한 수는 확인 창의
                                     미리보기가 센다)
          batch_max_commit_order     그 배치 자식의 최대 commit_order(2026-11-19 -- 삭제 CAS 의 둘째 열쇠). capped·자식 0 이면 None
          batch_deleting             진행 중인 백그라운드 배치 삭제(batch_deletions 행 -- {expected, deleted, requested_at,
                                     requested_by, last_error, blocked_request_id}) 또는 None. dangling 묶음도 받는다
          batch_live_request_count   비종단 자식 수(0 은 정상값). capped 면 None(세지 않았다 -- 모름)
          batch_succeeded_scan_count 성공 scan 잡(사용량 분석 지점 -- data_jobs._scan_target_where)을 가진 자식 수.
                                     비 scan 배치는 0(모름이 아니라 확정값). capped 면 None(세지 않았다)
          batch_item_count           배치 항목 수(batches.item_count -- 항목을 바꾸는 모든 경로가 _recount 로 절대값을
                                     유지한다). 배치 단위 삭제는 항목 수에도 상한이 있어(request_purges
                                     MAX_BATCH_DELETE_ITEMS) 화면이 미리 「고를 수 없음」을 보이려고 싣는다(2026-10-11
                                     검증 지적 -- 자식 1개·항목 1만+ 의 일찍 취소한 CSV 배치가 선택 가능으로 보였다가 서버
                                     에서만 batch_delete_too_large 였다). None = 모름: 배치 행이 없는 묶음(항목은 옛 경합의
                                     잔재뿐이라 세지 않는다), 또는 정수가 아닌·음수 값(DB 신뢰 경계). 0 은 정상값이다

        **세기는 배치마다 cap + 1 에서 멈춘다**(2026-10-11 검증 지적): 이 요약은 관리자 목록의 3초 폴링마다, 불러온 쪽마다
        돈다. 예전엔 화면에 자식 행이 하나라도 보이는 배치의 자식 **전부**를 세고 그 전부로 성공 scan 세미조인을 돌아,
        재스캔이 쌓인 큰 성장 모니터링 배치(자식 2만)에서 PG 가 data_jobs 전체 Seq Scan + Hash Semi Join 으로 계획을 바꿨다
        -- 비용이 그 배치가 아니라 시스템 전체의 성공 scan 수에 비례했고, 문장 하나가 API 단일 커넥션 RLock 을 쥐는 동안
        /readyz 까지 기다렸다. 그래서 배치마다 `LIMIT cap + 1` 서브쿼리로 센다(UNION ALL -- 배치 하나 = 갈래 하나). 성공 scan
        은 cap 이하인 배치만 센다 -- 넘는 배치는 정확한 수를 확인 창의 미리보기가 센다. 성공 scan 판정은 **스칼라 서브쿼리**
        (`(SELECT 1 … LIMIT 1) IS NOT NULL`)다(2026-11-19, dms-k8s 9166b8e2 이식): 예전엔 「갈래 추정 행 수 ≤ cap + 1 이라 EXISTS 가
        data_jobs(request_id) 인덱스 nested loop 로 묶인다」에 기댔는데, cap 이 커지면(dms-k8s 실측 cap 5000 -- 이 라인의 목록 cap 도
        이제 min(5000, 삭제 상한)) 자식 ~4500 이상 갈래에서 PG16 이 EXISTS 를 Hash Semi Join + data_jobs 전체 Seq Scan 으로 바꿨다
        (비용이 다시 시스템 전체 잡 수에 비례). 스칼라 서브쿼리는 PG 가 조인으로 끌어올리지 않아 갈래 크기와 무관하게 자식마다
        인덱스 1행 탐침이다(tests/test_api_request_list_batches.py 가 모양을 고정한다).

        갈래의 자식 읽기는 batch_match(범위 표기) + `ORDER BY batch_id, commit_order` 다 -- `batch_id = :k LIMIT` 로 쓰면 PG
        가 큰 배치(테이블의 몇 %)에서 Seq Scan + LIMIT 를 골라 그 배치의 물리 위치 앞의 행 전부를 읽었다(자식 2만·32만 행에서
        갈래 하나 6ms, 표가 클수록 선형 -- 2026-10-11 검증 지적). 이 모양이면 idx_requests_batch_order 를 cap + 1 만큼만 읽는다.

        **JIT 꺼진 세션 전제**(db._SESSION_JIT_OFF, 2026-10-11 검증 지적): 갈래 하나의 추정 비용은 PG 가 그 배치 자식을
        ~1000행으로 볼 때 ~11k 이고(실제 크기와 무관 -- 큰 배치가 많은 DB 에선 10자식 배치도 그렇게 추정한다), 갈래 100개
        문장의 합이 jit_above_cost(100k)·jit_inline/optimize_above_cost(500k)를 넘는다. PG 기본 jit=on 이면 한 쪽에 큰 배치
        50개가 섞인 목록 GET 이 JIT 컴파일로 5.7초였다(끄면 222ms) -- 그래서 Database 가 세션 JIT 를 끈다. 꺼도 비용은 **쪽에
        보이는 배치 수에 비례**한다(큰 배치 갈래마다 인덱스 cap + 1 행 -- 50배치 ~0.2초, 100배치 ~0.5초, 폴링마다 RLock 을 그만큼
        쥔다). 운영형 분포(작은 배치 위주, 쪽당 17–18배치)는 수 ms 다.

        묶음(_UNION_CHUNK)마다 문장 셋. SELECT * + LEFT JOIN 을 쓰지 않는 이유: requester_id·
        created_at·priority·auth_method·batch_id 같은 열 이름이 두 테이블에서 겹친다. 성공 scan 판정은 data_jobs 단독
        스칼라 서브쿼리다 -- _scan_target_where 의 열 이름엔 접두가 없는데, 바깥 갈래(파생 테이블)는 batch_id·request_id 만
        내보내므로 operation·state·target 이 data_jobs 열로만 풀린다."""
        ids = [b for b in dict.fromkeys(batch_ids) if isinstance(b, str)]
        out = {b: {"batch_exists": False, "batch_name": None, "batch_status": None, "batch_request_count": 0,
                   "batch_request_count_capped": False, "batch_live_request_count": 0,
                   "batch_succeeded_scan_count": 0 if with_scans else None, "batch_item_count": None,
                   "batch_max_commit_order": None, "batch_deleting": None} for b in ids}
        terminal = {f"t{i}": s for i, s in enumerate(_TERMINAL_REQUEST_VALUES)}
        terminal_in = ", ".join(":" + k for k in terminal)
        stop = int(cap) + 1
        for i in range(0, len(ids), _UNION_CHUNK):
            names = {f"i{n}": v for n, v in enumerate(ids[i:i + _UNION_CHUNK])}
            in_list = ", ".join(":" + k for k in names)
            for row in self._db.query(
                    f"SELECT batch_id, name, status, item_count FROM batches WHERE batch_id IN ({in_list})", names):
                s = out[row["batch_id"]]
                s["batch_exists"] = True
                # bool 은 int 의 하위형이라 따로 막는다(DB 신뢰 경계 -- 모르는 값은 None, 0 은 정상값).
                ic = row["item_count"]
                s["batch_item_count"] = ic if isinstance(ic, int) and not isinstance(ic, bool) and ic >= 0 else None
                # 이름 없음의 표현은 None 하나다(라우트가 trim·빈값을 NULL 로 접는다) -- DB 가 신뢰 경계라 빈 이름이
                # 들어와도 None 으로 접는다(화면에 빈 링크가 생기지 않게).
                name = row["name"]
                s["batch_name"] = name if isinstance(name, str) and name.strip() != "" else None
                s["batch_status"] = row["status"]
            arms = " UNION ALL ".join(
                f"""SELECT batch_id, COUNT(*) AS n, MAX(commit_order) AS top,
                           SUM(CASE WHEN state IN ({terminal_in}) THEN 0 ELSE 1 END) AS live
                      FROM (SELECT batch_id, state, commit_order FROM requests WHERE {batch_match(k)}
                             ORDER BY batch_id, commit_order LIMIT :stop) c{n}
                     GROUP BY batch_id""" for n, k in enumerate(names))
            small = []
            for row in self._db.query(arms, {**names, **terminal, "stop": stop}):
                s = out[row["batch_id"]]
                n = int(row["n"])
                if n > cap:
                    s.update(batch_request_count=stop, batch_request_count_capped=True,
                             batch_live_request_count=None, batch_succeeded_scan_count=None)
                    continue
                s["batch_request_count"] = n
                top = row["top"]
                s["batch_max_commit_order"] = top if isinstance(top, int) and not isinstance(top, bool) else None
                # SUM 의 NULL 은 「행 없음」이다(GROUP BY 라 실제로는 생기지 않는다) -- 모름이 아니라 0.
                s["batch_live_request_count"] = 0 if row["live"] is None else int(row["live"])
                small.append(row["batch_id"])
            # 진행 중인 백그라운드 배치 삭제(2026-11-19) -- 묶음마다 한 문장(행은 진행 중인 삭제뿐이라 작다).
            for row in self._db.query(
                    "SELECT batch_id, expected_request_count, deleted_request_count, requested_at, requested_by, "
                    f"last_error, blocked_request_id FROM batch_deletions WHERE batch_id IN ({in_list})", names):
                out[row["batch_id"]]["batch_deleting"] = {
                    "expected": row["expected_request_count"], "deleted": row["deleted_request_count"],
                    "requested_at": row["requested_at"], "requested_by": row["requested_by"],
                    "last_error": row["last_error"], "blocked_request_id": row["blocked_request_id"]}
            # with_scans=False(스케줄 목록 15초 폴링 -- 2026-11-19): 성공 scan 갈래를 건너뛴다(그 화면은 쓰지 않는다 -- None = 세지 않음).
            if not small or not with_scans:
                continue
            params = {f"j{n}": b for n, b in enumerate(small)}
            where = DataJobsRepository._scan_target_where(params)
            arms = " UNION ALL ".join(
                f"""SELECT batch_id, COUNT(*) AS n
                      FROM (SELECT batch_id, request_id FROM requests WHERE {batch_match('j' + str(n))}
                             ORDER BY batch_id, commit_order LIMIT :stop) c{n}
                     WHERE (SELECT 1 FROM data_jobs WHERE data_jobs.request_id = c{n}.request_id AND {where}
                             LIMIT 1) IS NOT NULL
                     GROUP BY batch_id""" for n in range(len(small)))
            for row in self._db.query(arms, {**params, "stop": stop}):
                out[row["batch_id"]]["batch_succeeded_scan_count"] = int(row["n"])
        return out

    def list_awaiting_confirm(self):
        """확인 대기(PreviewReady) 배치. orchestrator 가 **기록만** 하러 돈다(list_active 는 그대로 "굴리는" 상태 --
        라우트가 그 뜻으로 쓴다): 이미 확인돼 실행 중이던 자식이 확인 대기 사이에 끝나면 그 결과를 항목에 남기고,
        전부 끝났으면 완료한다. 새 자식 생성·컨펌·상태 변경은 하지 않는다."""
        rows = self._db.query("SELECT * FROM batches WHERE status = 'PreviewReady' ORDER BY created_at")
        return [_hydrate(r) for r in rows]

    def list_active(self):
        rows = self._db.query(
            "SELECT * FROM batches WHERE status = :a OR status = :b ORDER BY created_at",
            {"a": _ACTIVE[0], "b": _ACTIVE[1]})
        return [_hydrate(r) for r in rows]

    def list_items(self, batch_id):
        rows = self._db.query(
            "SELECT * FROM batch_items WHERE batch_id = :b ORDER BY seq", {"b": batch_id})
        for r in rows:
            r["payload"] = load_json(r["payload"])
            _strip_internal(r)
        return rows

    def list_items_detail(self, batch_id, seqs=None):
        """배치 상세 화면용 items + 자식 요청 조인 필드. list_items 와 별도인 이유:
        orchestrator 루프(5s 틱)는 이 조인이 필요 없다 — 화면 경로만 넓힌다.
        - request_state: 자식 요청의 현재 상태(LEFT JOIN — 미 materialize 는 NULL).
        - files_count: 자식 잡의 처리 파일 수(data_jobs 가 원천). 요청당 잡이
          여럿일 수 있어(취소 경로 등) 최신 잡 하나를 스칼라 서브쿼리로 고른다.
          NULL = 모름(잡 없음/미기록) — 0(파일 없음)과 다르다(null≠0).
        - completed_at: results.completed_at — 종단 요청만 행이 있다(finalize 가
          전이와 원자적으로 남긴다). 비종단은 NULL. updated_at("마지막 전이")을
          완료 시각으로 쓰면 진행 중 요청에 거짓 완료 시각이 찍힌다
          (RecentRequestsSection 의 같은 취지 결정 미러).
        배치 1개의 items 라 LEFT JOIN·서브쿼리 비용은 무리 없다.
        미리보기 조인(2026-10-07, 배치 확인 대화상자): 자식 잡(가장 최근 1개)의 상태·미리보기 요약·만료 시각.
        - job_state: 잡 상태(ConfirmPending = 확인을 기다리는 미리보기 완료 항목). 잡 없음 = NULL.
        - preview_summary: 미리보기 summary 사본(files/bytes/returncode) -- 운영자가 무엇을 확인하는지 보여 준다.
          NULL = 모름(미리보기 전·구형 행). 값 안의 null(예: dsync dryrun 의 bytes)도 그대로 둔다(null≠0).
        - preview_expires_at: 이 시각이 지나면 그 항목은 실행되지 않고 거부된다(stepper expire_previews).
        - job_tool(2026-10-27 d192): 자식 잡의 실제 도구(dsync/nsync/drm/dscan, 계획 전 NULL) -- 미리보기 수의 뜻이 도구마다
          달라(nsync 변경 예정 · dsync 소스 전체 · drm 지울 대상) 확인 합계·항목 라벨이 도구로 가른다(batch_orchestrator
          .preview_files 의 files_by_tool 도). preview_summary.tool 은 v2 러너의 미리보기에만 있다 -- 옛 미리보기도 가르려면 이
          열이고, 둘이 어긋나면 이 열이 권위다(batch_orchestrator._preview_tool·포탈 toolSummary.summaryTool 같은 순서). 다른
          잡 조인 열과 같은 「최신 잡 하나」라 한 항목의 수와 도구가 서로 다른 잡에서 오지 않는다.

        seqs(2026-11-16, 상세 쪽 조회 view=items): 주면 그 seq 의 항목만 같은 조인으로 읽는다 -- 라우트가 가벼운 읽기
        (list_item_heads)로 거르고 자른 **한 쪽**만 넘겨, 큰 배치(항목 1만+)에서 폴링마다 전 항목의 잡 서브쿼리를 돌지 않는다.
        같은 SELECT 에 `AND bi.seq IN (...)` 만 더하므로 행은 전체 조회의 그 seq 행과 같다(순서도 seq). None = 전 항목(view
        없음·all·확인 감사 -- 지금 그대로), 빈 목록 = 문장 없이 []. 없는 seq 는 조용히 빠진다(쪽을 고른 뒤 지워진 항목)."""
        if seqs is None:
            return self._item_detail_rows(batch_id, "", {})
        wanted = sorted({int(s) for s in seqs})
        rows = []
        for i in range(0, len(wanted), _SEQ_CHUNK):
            names = {f"s{n}": v for n, v in enumerate(wanted[i:i + _SEQ_CHUNK])}
            rows.extend(self._item_detail_rows(
                batch_id, " AND bi.seq IN (" + ", ".join(":" + k for k in names) + ")", names))
        return rows

    def _item_detail_rows(self, batch_id, seq_filter, params):
        rows = self._db.query(
            """SELECT bi.*, r.state AS request_state,
                      (SELECT d.files_count FROM data_jobs d
                        WHERE d.request_id = bi.request_id
                        ORDER BY d.created_at DESC, d.job_id DESC LIMIT 1)
                          AS files_count,
                      (SELECT d.state FROM data_jobs d
                        WHERE d.request_id = bi.request_id
                        ORDER BY d.created_at DESC, d.job_id DESC LIMIT 1)
                          AS job_state,
                      (SELECT d.preview_summary FROM data_jobs d
                        WHERE d.request_id = bi.request_id
                        ORDER BY d.created_at DESC, d.job_id DESC LIMIT 1)
                          AS preview_summary,
                      (SELECT d.preview_expires_at FROM data_jobs d
                        WHERE d.request_id = bi.request_id
                        ORDER BY d.created_at DESC, d.job_id DESC LIMIT 1)
                          AS preview_expires_at,
                      (SELECT d.tool FROM data_jobs d
                        WHERE d.request_id = bi.request_id
                        ORDER BY d.created_at DESC, d.job_id DESC LIMIT 1)
                          AS job_tool,
                      res.completed_at AS completed_at
                 FROM batch_items bi
                 LEFT JOIN requests r ON r.request_id = bi.request_id
                 LEFT JOIN results res ON res.request_id = bi.request_id
                WHERE bi.batch_id = :b""" + seq_filter + " ORDER BY bi.seq", {"b": batch_id, **params})
        for r in rows:
            r["payload"] = load_json(r["payload"])
            _strip_internal(r)
            r["preview_summary"] = (load_json(r["preview_summary"])
                                    if r.get("preview_summary") is not None else None)
        return rows

    def get_item(self, batch_id, seq):
        row = self._db.query_one(
            "SELECT * FROM batch_items WHERE batch_id = :b AND seq = :s",
            {"b": batch_id, "s": seq})
        if row is not None:
            row["payload"] = load_json(row["payload"])
            _strip_internal(row)
        return row

    def _recount(self, batch_id):
        """카운터 절대값 재계산(항목 편집·삭제·추가 경로 전용). bump(증분) 대신
        절대값인 이유: 편집·삭제는 임의 상태의 행을 리셋·제거하므로 증분 유지가
        상태별 감산 분기(Succeeded→succeeded-1, Failed|Rejected→failed-1,
        Cancelled→무접촉)를 여기서 또 복제해야 한다 — 분기 복제는 드리프트
        원천이고, 행이 진실이므로 세는 것이 정직하다(reset_all_items 의 "절대값이
        진실" 결정과 같은 방향). 집합 정의는 _record_terminal/bump 경로의 불변식
        그대로: succeeded = Succeeded, failed = Failed|Rejected(Cancelled 는
        어느 쪽도 아니다)."""
        self._db.execute(
            """UPDATE batches SET
                   item_count = (SELECT COUNT(*) FROM batch_items WHERE batch_id = :b),
                   succeeded_count = (SELECT COUNT(*) FROM batch_items
                                       WHERE batch_id = :b AND status = 'Succeeded'),
                   failed_count = (SELECT COUNT(*) FROM batch_items
                                    WHERE batch_id = :b AND status IN ('Failed','Rejected')),
                   updated_at = :now
                 WHERE batch_id = :b""",
            {"b": batch_id, "now": utc_now_iso()})

    def _lock_items_then_batch(self, batch_id, *, with_items=True):
        """항목 쓰기(추가·수정·교체) 트랜잭션의 첫 문장들 -- 잠근 배치 행(hydrate)과 그 순간의 항목 목록을 돌려준다(배치
        행이 없으면 (None, None); with_items=False 면 목록 자리는 [] -- 전체 교체는 기존 목록을 보지 않는다). 반드시
        transaction() 안에서 부른다.

        왜(2026-10-21 리뷰): 배치 전체 규칙(rm 대상 겹침·단일 스토리지 동질성 -- domain.validate_batch)은 **목록 전체**를
        보는 판정이라, 라우트가 트랜잭션 밖 스냅샷으로 판정하면 두 요청(두 탭·두 세션)이 서로의 항목을 못 본 채 둘 다
        통과해 a 와 a/b 가 한 rm 배치에 같이 들어갔다. 그래서 판정을 쓰기와 같은 트랜잭션, 이 잠금 **뒤**의 읽기로 옮긴다.
        PG: 항목 행 → 배치 행 순서로 FOR UPDATE -- 오케스트레이터 _record_terminal(batch_items UPDATE → batches UPDATE,
        다른 프로세스)·replace_items 와 같은 방향이라 교착이 없다(배치 행을 먼저 쥐고 항목을 바꾸면 역순이다). 항목 잠금은
        seq 순(같은 배치를 잠그는 두 트랜잭션이 같은 순서로 집는다). 배치 행 잠금이 직렬화 지점이다 -- 항목이 0개여도
        (잠글 항목 행이 없어도) 두 추가는 여기서 줄을 선다. READ COMMITTED 라 잠금을 얻은 뒤의 목록 읽기는 앞 트랜잭션이
        커밋한 항목을 본다. sqlite(개발·테스트): FOR UPDATE 가 없고, 한 프로세스의 단일 커넥션 RLock(db.transaction)이
        트랜잭션 전체를 직렬화한다."""
        lock = " FOR UPDATE" if self._db.dialect == "postgresql" else ""
        if lock:
            self._db.query(f"SELECT seq FROM batch_items WHERE batch_id = :b ORDER BY seq{lock}", {"b": batch_id})
        row = self._db.query_one(f"SELECT * FROM batches WHERE batch_id = :b{lock}", {"b": batch_id})
        if row is None:
            return None, None
        return _hydrate(row), (self.list_items(batch_id) if with_items else [])

    def _audit_skip_preview_queued(self, batch, *, actor, via, seqs, now) -> None:
        """미리보기 생략이 켜진 배치에 항목이 새로 대기열에 들어간 사실의 감사 행(2026-12-08 dms-k8s, 2026-12-09 ssc 이식) -- 항목
        쓰기와 **같은 트랜잭션**에서 부른다(add_item·update_item_payload·reset_items_to_queued·reset_failed_items). 생략 배치는 진행 중
        Running 을 유지하므로(routes_batches._reopen_after_new_queued) Previewing → Running 넘김 감사(batch/skip_preview_run)가 남지
        않는다 -- 그 공백을 「누가 무엇을 넣었나」로 메운다. actor = 라우트의 사람(audit_actor) -- None(시험 픽스처·다른 호출자)이면
        쓰지 않는다. batch = 그 트랜잭션 첫머리에서 _lock_items_then_batch 로 잠근 배치 행(ssc 의 네 함수가 모두 잠그므로 따로 다시
        읽지 않는다 -- 잠금 순서 batch_items → batches 그대로). 생략이 유효한지(보류 여부)와 무관하게 「생략이 켜진 배치에 실행
        대상이 들어갔다」로 남긴다(보류였으면 그 항목은 미리보기를 거친다 -- 판정은 orchestrator 몫). after = {via, seqs(앞
        _QUEUED_AUDIT_SEQS 개), count, operation, skip_preview_by, status(잠근 행의 상태)}."""
        if actor is None or batch is None or batch.get("skip_preview_by") is None or not seqs:
            return
        ordered = sorted(seqs)
        self._db.execute(
            """INSERT INTO audit_log (mutation_class, operation, target_key, actor, before_state, after_state, at)
               VALUES ('batch', 'skip_preview_items_queued', :key, :actor, NULL, :a, :at)""",
            {"key": batch["batch_id"], "actor": actor, "at": now,
             "a": dump_json({"via": via, "seqs": ordered[:_QUEUED_AUDIT_SEQS], "count": len(ordered),
                             "operation": batch.get("operation"), "skip_preview_by": batch.get("skip_preview_by"),
                             "status": batch.get("status")})})

    def update_item_payload(self, batch_id, seq, payload, *, only_queued: bool, validate=None,
                            queued_audit_actor=None) -> bool:
        """항목 편집 = payload 교체 + **Queued 리셋**(request_id/reason_code/failure_evidence NULL).
        종단 항목의 payload 만 바꾸면 "이 payload 가 그 결과를 냈다"는 거짓 기록이
        된다(실행 기록 위조 금지) — 편집된 항목은 항상 미실행으로 되돌린다(리셋
        모양은 reset_item_to_queued 와 동일).
        only_queued=True(비종단 배치): WHERE status IN ('Queued','Stopped') 원자 가드 — orchestrator
        materialize(5s 틱)와의 경합에서 영향 행 0 이면 False(호출자가 409). Stopped(일시중단이 끈 항목)도 자식이 없어 고칠 수 있다.
        DB 가 신뢰 경계라 가드는 SQL 한 문장에 둔다 — 읽고 나서 쓰면 그 사이가
        경합 창이다.

        validate(batch, items)(2026-10-21): 잠근 배치 행과 지금 항목 목록으로 편집 뒤 배치 규칙을 판정하는 콜백
        (_lock_items_then_batch docstring). 던지면 트랜잭션째 롤백되고 예외가 호출자로 간다(라우트 422). 배치 행이
        없으면(그 사이 삭제) False -- 아무것도 쓰지 않는다.
        queued_audit_actor(2026-12-09 ssc 이식): 라우트가 넘기면 미리보기 생략 배치에서 같은 트랜잭션에 대기열 감사 행(via update --
        _audit_skip_preview_queued)."""
        guard = f" AND status IN {_IDLE_ITEMS}" if only_queued else ""
        with self._db.transaction():
            batch, items = self._lock_items_then_batch(batch_id)
            if batch is None:
                return False
            if batch["status"] == DELETING:
                return DELETING                # 묘비 뒤(2026-11-19) -- 쓰지 않는다(라우트 409 batch_deleting)
            if batch["status"] == PAUSING:
                return PAUSING                 # 끄는 중 -- 라우트 409 batch_pausing
            if validate is not None:
                validate(batch, items)
            n = self._db.execute_count(
                f"""UPDATE batch_items SET payload = :p, status = 'Queued',
                        request_id = NULL, reason_code = NULL, failure_evidence = NULL, updated_at = :now
                      WHERE batch_id = :b AND seq = :s{guard}""",
                {"p": dump_json(payload), "now": utc_now_iso(),
                 "b": batch_id, "s": seq})
            if n == 0:
                return False
            self._recount(batch_id)
            self._audit_skip_preview_queued(batch, actor=queued_audit_actor, via="update", seqs=[seq],
                                            now=utc_now_iso())
        return True

    def delete_item(self, batch_id, seq, *, only_queued: bool) -> bool:
        """항목 삭제. seq 는 재부여하지 않는다(구멍 유지) — seq 는 항목 식별자라
        재부여하면 남은 항목이 삭제된 항목의 이력(요청 링크·사유)을 사칭한다.
        orchestrator 는 seq 연속성을 가정하지 않는다(목록 길이·상태만 본다 —
        test_orchestrator_tolerates_seq_gap_from_deleted_item 이 고정).
        only_queued 원자 가드는 update_item_payload 와 같은 이유."""
        guard = f" AND status IN {_IDLE_ITEMS}" if only_queued else ""
        with self._db.transaction():
            batch, _ = self._lock_items_then_batch(batch_id, with_items=False)
            if batch is not None and batch["status"] == DELETING:
                return DELETING                # 묘비 뒤(2026-11-19) -- 항목은 마무리가 지운다(라우트 409 batch_deleting)
            if batch is not None and batch["status"] == PAUSING:
                return PAUSING                 # 끄는 중 -- 라우트 409 batch_pausing
            n = self._db.execute_count(
                f"DELETE FROM batch_items WHERE batch_id = :b AND seq = :s{guard}",
                {"b": batch_id, "s": seq})
            if n == 0:
                return False
            self._recount(batch_id)
            if batch is not None and batch["status"] == "Paused":
                # 중단된 배치에서 마지막 남은 항목을 지웠으면 재시작할 것이 없다 -- 굴리지 않는 상태라 아무도 완료로 넘기지 않는다.
                self.complete_if_all_terminal(batch_id, from_status="Paused")
        return True

    def add_item(self, batch_id, payload, *, validate=None, queued_audit_actor=None) -> "int | None":
        """항목 추가: seq = MAX(seq)+1(빈 배치는 0). COUNT 가 아닌 이유: 중간
        삭제로 구멍이 있으면 COUNT 는 살아있는 꼬리 seq 와 PK 충돌하거나 구멍을
        재사용해 "seq = 등록 순서" 의미가 흐려진다(releases.seq 의 MAX+1 관례와
        같은 결정). MAX 조회와 INSERT 는 한 트랜잭션 — 동시 추가가 같은 seq 를
        받으면 PK(batch_id, seq) 충돌로 한쪽이 죽는 fail-closed.

        배치 행이 없으면 None(아무것도 쓰지 않는다 -- 라우트가 404 batch_not_found). 라우트가 배치를 읽은 뒤 INSERT 전에
        배치가 지워지면(배치 단위 삭제·배치 기록 삭제) 배치 없는 고아 항목이 생겼다(2026-10-10) -- 트랜잭션 첫 문장들에서
        배치 행을 다시 본다(_lock_items_then_batch -- PG 는 항목 행 → 배치 행 잠금).
        validate(batch, items)(2026-10-21): 추가 뒤 배치 규칙(rm 겹침·스토리지 동질성) 판정 콜백 -- 잠금 뒤 읽은 목록으로
        보므로 동시 추가·수정이 서로의 항목을 못 본 채 둘 다 통과하지 않는다. 던지면 롤백 + 호출자로(라우트 422).
        queued_audit_actor(2026-12-09 ssc 이식): 라우트가 넘기면 미리보기 생략 배치에서 같은 트랜잭션에 대기열 감사 행(via add)."""
        now = utc_now_iso()
        with self._db.transaction():
            batch, items = self._lock_items_then_batch(batch_id)
            if batch is None:
                return None
            if batch["status"] == DELETING:
                return DELETING                # 묘비 뒤(2026-11-19) -- 라우트 409 batch_deleting
            if batch["status"] == PAUSING:
                return PAUSING                 # 끄는 중 -- 라우트 409 batch_pausing
            if validate is not None:
                validate(batch, items)
            row = self._db.query_one(
                "SELECT COALESCE(MAX(seq) + 1, 0) AS next_seq FROM batch_items "
                "WHERE batch_id = :b", {"b": batch_id})
            seq = row["next_seq"]
            self._db.execute(
                """INSERT INTO batch_items (batch_id, seq, payload, status, request_id,
                       reason_code, created_at, updated_at)
                   VALUES (:b,:s,:p,'Queued',NULL,NULL,:now,:now)""",
                {"b": batch_id, "s": seq, "p": dump_json(payload), "now": now})
            self._recount(batch_id)
            self._audit_skip_preview_queued(batch, actor=queued_audit_actor, via="add", seqs=[seq], now=now)
        return seq

    def replace_items(self, batch_id, items, *, validate=None) -> "bool | None":
        """항목 전량 교체(CSV 재업로드 동선): 기존 batch_items 전량 DELETE + 신규
        INSERT(seq 0..n-1 재부여) + 카운터 절대값 재계산 — 한 트랜잭션. 단건
        삭제(delete_item)는 seq 구멍을 유지하지만(남은 항목의 이력 사칭 방지)
        여기는 **전량 신규**라 지킬 이력이 없다 — 0..n-1 재부여가 "CSV 행 순서 =
        seq" 라는 생성(create)과 같은 계약을 복원한다. 전량 Queued 신규 ⇒ 종단
        항목 0 ⇒ _recount 가 succeeded/failed 를 0 으로 되돌린다(절대값 정직 —
        감산 분기 없음). 배치 status 는 무접촉 — 교체가 곧 실행은 아니다(라우트 주석).

        반환 True = 교체함, None = 배치 행이 없다(아무것도 쓰지 않았다 -- 라우트 404 batch_not_found), False = 배치가
        종단(Completed/Cancelled)이 아니다(아무것도 쓰지 않았다 -- 라우트 409 batch_items_not_replaceable). 라우트가
        배치를 읽고 CSV 전체를 검증하는 동안 배치가 지워지면(배치 단위 삭제·배치 기록 삭제) 예전엔 배치 없는 고아 항목
        N개를 INSERT 하고 200 을 냈다 -- 그 묶음엔 자식이 없어 delete_batch 도 batch_not_found 라 영영 지울 길이 없었다
        (2026-10-10 검증 지적, add_item 과 같은 경합). 그래서 트랜잭션 안에서 배치 행과 상태를 다시 본다 -- 라우트의 종단
        판정과 이 쓰기 사이에 :rescan·항목 추가가 배치를 되살린 경합도 같은 자리에서 닫힌다. 잠금 순서는 batch_items →
        batches(PG): 오케스트레이터 _record_terminal(batch_items UPDATE → batches UPDATE, 다른 프로세스)과 같은 방향이다
        -- 배치 행을 먼저 쥐고 항목을 DELETE 하면 그 경로와 역순이라 교착이다(_lock_items_then_batch -- 추가·수정도 같은
        순서다). validate(batch, items)(2026-10-21): 새 목록의 배치 규칙 판정을 잠근 배치 행(연산·옵션·동시 실행 상한)으로
        같은 트랜잭션에서 한다 -- 라우트가 읽은 뒤 바뀐 옵션으로 판정하지 않는다. 던지면 롤백 + 호출자로(라우트 422)."""
        now = utc_now_iso()
        with self._db.transaction():
            batch, _ = self._lock_items_then_batch(batch_id, with_items=False)
            if batch is None:
                return None
            if batch["status"] == DELETING:
                return DELETING                # 묘비 뒤(2026-11-19) -- 라우트 409 batch_deleting
            if batch["status"] not in ("Completed", "Cancelled"):
                return False
            if validate is not None:
                validate(batch, [])
            self._db.execute("DELETE FROM batch_items WHERE batch_id = :b",
                             {"b": batch_id})
            for seq, item in enumerate(items):
                self._db.execute(
                    """INSERT INTO batch_items (batch_id, seq, payload, status, request_id,
                           reason_code, created_at, updated_at)
                       VALUES (:b,:s,:p,'Queued',NULL,NULL,:now,:now)""",
                    {"b": batch_id, "s": seq, "p": dump_json(item), "now": now})
            self._recount(batch_id)
        return True

    def _touch_item(self, batch_id, seq, **fields):
        fields["updated_at"] = utc_now_iso()
        sets = ", ".join(f"{k} = :{k}" for k in fields)
        params = {**fields, "b": batch_id, "s": seq}
        self._db.execute(f"UPDATE batch_items SET {sets} WHERE batch_id = :b AND seq = :s", params)

    def set_item_materialized(self, batch_id, seq, request_id) -> bool:
        """Queued 항목 → Materialized(Queued 가드만). orchestrator 는 payload 까지 보는 claim_queued_item 을 쓴다 --
        이건 payload 비교가 필요 없는 호출자(테스트 픽스처 등)용이다."""
        return self._db.execute_count(
            """UPDATE batch_items SET status = 'Materialized', request_id = :rid, updated_at = :now
                  WHERE batch_id = :b AND seq = :s AND status = 'Queued'""",
            {"rid": request_id, "now": utc_now_iso(), "b": batch_id, "s": seq}) == 1

    def claim_queued_item(self, batch_id, seq, request_id, *, payload_raw) -> bool:
        """Queued 항목을 자식 요청에 묶는다(→ Materialized) -- **호출자 트랜잭션 안에서**, 자식 요청 INSERT 와
        같은 트랜잭션(orchestrator._materialize). 가드: 아직 Queued 이고 payload 가 orchestrator 가 자식을 만든
        그 값(payload_raw = 같은 트랜잭션에서 읽은 저장 문자열)일 때만. 예전엔 무가드 갱신이라
        스냅샷 뒤 관리자가 항목을 고치거나 지운 것을 덮었다 -- 화면엔 새 경로, 실제 자식은 옛 경로라 운영자가
        본 것과 다른 미리보기를 확인하게 된다(2026-10-07 리뷰). 0 행이면 False -- 호출자가 롤백한다."""
        return self._db.execute_count(
            """UPDATE batch_items SET status = 'Materialized', request_id = :rid, updated_at = :now
                  WHERE batch_id = :b AND seq = :s AND status = 'Queued' AND payload = :p""",
            {"rid": request_id, "now": utc_now_iso(), "b": batch_id, "s": seq,
             "p": payload_raw}) == 1

    def still_active_locked(self, batch_id) -> bool:
        """자식을 만드는 트랜잭션의 마지막 확인(orchestrator._materialize -- claim_queued_item **뒤**): 배치 행을 공유 잠금으로 다시 읽어
        아직 굴러가는 상태(_ACTIVE)일 때만 True. 일시중단(begin_pause)은 취소와 달리 Queued 항목을 막지 않으므로 claim 의 Queued 가드로는
        멈추지 않는다. 중단이 먼저면 여기서 Pausing 을 보고 롤백하고, 자식이 먼저면 begin_pause 가 이 커밋을 기다린 뒤 라우트가 그 자식을
        보고 끈다(begin_pause 가 항목 행부터 잠가 claim 과 줄을 선다 -- 공유 잠금은 항목을 잠그지 않는 다른 상태 쓰기까지 막는 둘째 겹이다).
        잠금 순서 항목 → 배치 그대로다."""
        lock = " FOR SHARE" if self._db.dialect == "postgresql" else ""
        row = self._db.query_one(f"SELECT status FROM batches WHERE batch_id = :b{lock}", {"b": batch_id})
        return row is not None and row["status"] in _ACTIVE

    def queued_item_payload_raw(self, batch_id, seq) -> str | None:
        """Queued 항목의 저장 payload 문자열(claim_queued_item 의 비교값). Queued 가 아니거나 없으면 None."""
        row = self._db.query_one(
            "SELECT payload FROM batch_items WHERE batch_id = :b AND seq = :s AND status = 'Queued'",
            {"b": batch_id, "s": seq})
        return None if row is None else row["payload"]

    def _failure_evidence_text(self, request_id) -> str:
        """Failed 로 가는 항목의 실패 근거 글자(2026-12-09 dms-k8s 이식 -- batch_reasons 「항목 근거」): 자식 요청의 최신 잡
        (list_items_detail·reason_overview 와 같은 「최신 잡 하나」 -- created_at DESC, job_id DESC; idx_data_jobs_request)의
        result_summary·tool 을 batch_reasons.failure_evidence 로 접은 정규 JSON. 요청이 없거나 잡이 없으면 잡 없음 표지(NULL 이
        아니다 -- NULL 은 옛 항목 뜻). 자식 요청이 종단한 뒤에 부르므로(stepper 는 set_artifact 로 summary 를 쓴 **뒤** _finalize 로
        요청을 끝낸다 -- 실행·미리보기 실패 모두 _surface_failed_artifact 가 먼저다) 그 잡의 summary 는 끝난 값이다. 미리보기 생략 배치
        자식(원자 승인 -- skip_preview_grant)도 같은 행·같은 순서다(확인 도장·미리보기 사본을 보지 않는다). 예외를 던지지 않는 순수
        접기라 깨진 summary 는 「읽지 못함」 근거가 된다."""
        job = None if request_id is None else self._db.query_one(
            """SELECT result_summary, tool FROM data_jobs WHERE request_id = :r
                ORDER BY created_at DESC, job_id DESC LIMIT 1""", {"r": request_id})
        ev = batch_reasons.NO_JOB_EVIDENCE if job is None else batch_reasons.failure_evidence(job["result_summary"],
                                                                                              job["tool"])
        return batch_reasons.evidence_json(ev)

    def set_item_status(self, batch_id, seq, status, *, reason_code=None):
        # 가드 없는 직접 쓰기(시험 픽스처용 -- src 호출자 없음, 운영 경로는 finish_item_if_materialized). Failed 면 실패 근거도 같은
        # UPDATE 로 남긴다(항목을 Failed 로 만드는 모든 길이 근거를 남긴다 -- 그 밖은 NULL).
        evidence = None
        if status == "Failed":
            row = self._db.query_one("SELECT request_id FROM batch_items WHERE batch_id = :b AND seq = :s",
                                     {"b": batch_id, "s": seq})
            evidence = self._failure_evidence_text(None if row is None else row["request_id"])
        self._touch_item(batch_id, seq, status=status, reason_code=reason_code, failure_evidence=evidence)

    def finish_item_if_materialized(self, batch_id, seq, status, *, reason_code=None, request_id=None) -> bool:
        """Materialized 항목 → 종단(status) CAS(2026-10-16). 자식 결과를 항목에 옮기는 세 곳 -- orchestrator 의 기록, 배치
        취소 라우트, 컨트롤러의 취소 그물 -- 이 같은 항목을 동시에 기록할 수 있다: 무조건 쓰기면 늦은 쪽이 앞의 결과를
        덮고 집계(bump_counts)가 두 번 오른다. True 를 받은 쪽만 집계한다.
        request_id(2026-12-12 -- 호출자가 결과를 읽은 그 자식): 주면 항목이 아직 그 자식을 가리킬 때만 쓴다. 일시중단 → 재시작은 같은
        항목을 곧바로 새 자식에 묶으므로, 옛 자식의 늦은 기록이 새 자식의 항목을 끝낼 수 있었다.

        실패 근거(2026-12-09 dms-k8s b9eaae5a 이식 -- batch_reasons 「항목 근거」): Failed 면 항목이 가리키는 자식 요청의 최신 잡에서
        근거를 접어(_failure_evidence_text) **이 CAS UPDATE 에** 함께 쓴다 -- 사유 요약이 폴링마다 큰 summary 를 다시 읽지 않게.
        근거를 읽은 그 요청을 아직 가리킬 때만 이긴다(request_id 가드 -- 읽고 쓰는 사이에 항목이 다른 자식에 묶였으면 그 결과를 옛
        자식 것으로 덮지 않는다; Materialized 인데 요청이 NULL 인 비정상 행은 IS NULL 로 같은 판정 -- 그물의 「요청 행 없음 →
        Cancelled」와 같은 행). Failed 가 아닌 종단은 NULL(재실행으로 남은 옛 근거를 지운다 -- 취소 그물이 요청 없는 항목에 이 함수를
        "Cancelled" 로 직접 부르는 길(batch_cancel.sweep_cancelled)도 그래서 NULL 이다; Failed 진입이 record_item_terminal 하나뿐이라고
        가정하지 않는다). 트랜잭션은 열지 않는다(record_item_terminal 이 Failed 갈래를 집계와 묶어 연다 -- 중첩 BEGIN 없음); 읽기
        둘은 잠그지 않는다(항목 행은 CAS 가, 끝난 요청의 잡은 더 바뀌지 않는다)."""
        params = {"st": status, "rc": reason_code, "now": utc_now_iso(), "b": batch_id, "s": seq, "ev": None}
        guard = ""
        if request_id is not None:
            guard, params["rid"] = " AND request_id = :rid", request_id
        if status == "Failed":
            row = self._db.query_one(
                "SELECT request_id FROM batch_items WHERE batch_id = :b AND seq = :s AND status = 'Materialized'",
                {"b": batch_id, "s": seq})
            if row is None:
                return False
            rid = row["request_id"]
            if request_id is not None and rid != request_id:
                return False
            params["ev"] = self._failure_evidence_text(rid)
            if rid is None:
                guard = " AND request_id IS NULL"
            else:
                guard, params["rid"] = " AND request_id = :rid", rid
        return self._db.execute_count(
            f"""UPDATE batch_items SET status = :st, reason_code = :rc, failure_evidence = :ev, updated_at = :now
                  WHERE batch_id = :b AND seq = :s AND status = 'Materialized'{guard}""", params) == 1

    def begin_cancel(self, batch_id, *, from_states) -> bool:
        """배치 취소의 시작(2026-10-16 사용자 보고: 「배치작업 Cancel 했는데 몇분 후에 ... 아직 돌아가고 있는 launcher/worker
        pod」 -- batch_cancel 모듈 docstring): **한 트랜잭션**으로 Queued(와 일시중단이 끈 Stopped) 항목을 Cancelled 로 막고(orchestrator 의
        claim_queued_item -- Queued 가드 -- 이 0 행이 되어 자식 요청 INSERT 까지 롤백된다) 배치를 Cancelling 으로 CAS 한다.
        CAS 가 0 행이면(그 사이 완료·다른 취소) 전부 롤백하고 False -- 장벽만 커밋되고 배치가 완료되는 창(검증 지적: 장벽 뒤
        틱이 complete_if_all_terminal 로 Completed 를 만들고 되돌린 Queued 항목이 영영 안 도는 배치)이 없다. 잠금 순서는
        batch_items → batches(orchestrator·삭제와 같은 방향).

        Cancelling 은 **비종단**이다: orchestrator 가 굴리지 않고(list_active 밖), 종단 배치 전용 경로(기록 삭제·재실행·항목
        교체·실행 설정 변경·배치 단위 삭제)가 받지 않는다 -- 예전엔 Cancelled 를 먼저 보여 취소 도중 배치 기록을 지우면 남은
        자식이 그물 밖으로 빠졌다(검증 지적). 자식이 다 끝나면 finish_cancel_if_settled 가 Cancelled 로 넘긴다.

        첫 문장은 항목(seq 순) → 배치 잠금이다(2026-12-12): 재시작(resume_if_paused)과 같은 순서라 두 관리자가 취소와 재시작을 함께
        눌러도 교착(40P01) 대신 한쪽이 CAS 를 진다. 일시중단의 늦은 기록(record_paused_child)이 쥔 항목도 여기서 기다려, 그 결과
        (Stopped)를 아래 UPDATE 가 본다."""
        names = [f"f{i}" for i in range(len(from_states))]
        try:
            with self._db.transaction():
                now = utc_now_iso()
                self._lock_items_then_batch(batch_id, with_items=False)
                self._db.execute(
                    f"""UPDATE batch_items SET status = 'Cancelled', reason_code = 'cancelled_by_batch', failure_evidence = NULL,
                              updated_at = :now
                          WHERE batch_id = :b AND status IN {_IDLE_ITEMS}""", {"now": now, "b": batch_id})
                moved = self._db.execute_count(
                    f"UPDATE batches SET status = 'Cancelling', updated_at = :now "
                    f"WHERE batch_id = :b AND status IN ({', '.join(':' + n for n in names)})",
                    {"now": now, "b": batch_id, **dict(zip(names, from_states))})
                if moved != 1:
                    raise _CancelLost()
        except _CancelLost:
            return False
        return True

    def finish_cancel_if_settled(self, batch_id) -> bool:
        """Cancelling → Cancelled CAS: 살아 있는(비종단) 자식 요청도, 아직 기록 안 된 항목(Queued·Stopped·Materialized)도 없을 때만.
        취소 라우트가 끝에, 컨트롤러 그물(batch_cancel.sweep_cancelled)이 매 틱 부른다. 남은 게 있으면 False -- Cancelling 에
        머물고 그물이 마저 끝낸다."""
        return self._db.execute_count(
            f"""UPDATE batches SET status = 'Cancelled', updated_at = :now
                 WHERE batch_id = :b AND status = 'Cancelling'
                   AND NOT EXISTS (SELECT 1 FROM requests WHERE {batch_match('b')}
                                   AND state IN ('Pending', 'Planned', 'Running'))
                   AND NOT EXISTS (SELECT 1 FROM batch_items WHERE batch_id = :b
                                   AND status IN ('Queued', 'Stopped', 'Materialized'))""",
            {"now": utc_now_iso(), "b": batch_id}) == 1

    def cancelling_batch_ids(self, *, before) -> "list[str]":
        """Cancelling 에 before(ISO) 전부터 머문 배치 -- 라우트가 끝내지 못한(종료 실패·API 재시작) 취소. 컨트롤러 그물이 마저
        끝낸다. 진행 중인 라우트와 겹치지 않게 유예를 둔다(updated_at 기준 -- 라우트가 자식마다 touch_cancelling 으로 민다)."""
        return [r["batch_id"] for r in self._db.query(
            "SELECT batch_id FROM batches WHERE status = 'Cancelling' AND updated_at < :t ORDER BY updated_at",
            {"t": before})]

    def touch_cancelling(self, batch_id) -> None:
        """취소·일시중단 라우트의 생존 신호(자식마다): Cancelling·Pausing 배치의 updated_at 을 민다 -- 큰 배치·느린 apiserver 로 라우트가 그물
        유예(batch_cancel.CANCEL_SWEEP_GRACE_SECONDS)보다 오래 걸려도 그물이 아직 라우트가 닿지 않은 자식을 겹쳐 끝내지 않게
        (검증 지적: Cancelled 항목 기록은 batches 를 건드리지 않아 유예가 begin_cancel 시각에 묶여 있었다)."""
        self._db.execute(
            "UPDATE batches SET updated_at = :now WHERE batch_id = :b AND status IN ('Cancelling', 'Pausing')",
            {"now": utc_now_iso(), "b": batch_id})

    def bar_queued_if_cancelling(self, batch_id) -> int:
        """Cancelling 배치에 경합으로 끼어든 Queued·Stopped 항목을 다시 막는다(컨트롤러 그물·취소 라우트의 마지막 -- 자가 치유). 배치가
        지금 Cancelling 일 때만."""
        return self._update_idle_items(
            batch_id,
            f"""UPDATE batch_items SET status = 'Cancelled', reason_code = 'cancelled_by_batch', failure_evidence = NULL,
                      updated_at = :now
                  WHERE batch_id = :b AND status IN {_IDLE_ITEMS}
                    AND EXISTS (SELECT 1 FROM batches WHERE batch_id = :b AND status = 'Cancelling')""",
            idle=_IDLE_ITEMS)

    def _update_idle_items(self, batch_id, sql, *, idle) -> int:
        """남은 항목(idle 상태)을 한꺼번에 고치는 그물의 쓰기 하나. 항목 전부를 seq 순으로 잠근 뒤 고친다 -- 조건에 맞는 행을 UPDATE 가
        고른 순서(물리 순서)로 잠그면, seq 순으로 잠그는 편집·멈춤·재실행과 엇갈려 교착(40P01)이 난다(_lock_items_then_batch). 컨트롤러가
        매 틱 부르고 보통 0건이므로 고칠 것이 없으면 잠그지 않는다(5만 항목 FOR UPDATE 를 매 틱 하지 않는다)."""
        if self._db.query_one(f"SELECT 1 AS x FROM batch_items WHERE batch_id = :b AND status IN {idle} LIMIT 1",
                              {"b": batch_id}) is None:
            return 0
        with self._db.transaction():
            self._lock_items_then_batch(batch_id, with_items=False)
            return self._db.execute_count(sql, {"now": utc_now_iso(), "b": batch_id})

    def unrecorded_items(self, batch_id) -> "list[dict]":
        """자식은 끝났는데(또는 요청 행이 사라졌는데) 아직 Materialized 인 항목: (seq, request_id, state -- 요청의 종단 상태, 행이 없으면
        None). 멈춘 배치의 컨트롤러 그물이 매 틱 부르므로 살아 있는 자식은 여기서 걸러 한 문장으로 끝낸다(5만 항목 ~20ms -- 항목마다
        요청을 읽으면 ~3초였다)."""
        names = [f"s{i}" for i in range(len(_TERMINAL_REQUEST_VALUES))]
        return self._db.query(
            f"""SELECT i.seq, i.request_id, r.state FROM batch_items i LEFT JOIN requests r ON r.request_id = i.request_id
                 WHERE i.batch_id = :b AND i.status = 'Materialized'
                   AND (r.request_id IS NULL OR r.state IN ({', '.join(':' + n for n in names)}))
                 ORDER BY i.seq""", {"b": batch_id, **dict(zip(names, _TERMINAL_REQUEST_VALUES))})

    def live_children_of_cancelled(self, *, before, limit: int = 50) -> "list[dict]":
        """멈춘(취소·일시중단) 배치 밑에 아직 끝나지 않은 자식 요청(2026-10-16 -- 컨트롤러 그물). (batch_id, status(배치), request_id, seq).
        대상 배치: Cancelling(일시중단이면 Pausing) 이고 before 전부터 머문 것(라우트가 끝내지 못한 취소 -- 진행 중 라우트와 겹치지 않게 유예),
        또는 Cancelled(일시중단이면 Paused) 인데 살아 있는 자식이 남은 것(이 수정 이전 경합의 잔재). requests 의 상태 인덱스로 비종단만 훑는다.
        순서는 **무작위**다(검증 지적): commit_order 순 LIMIT 이면 종료가 계속 실패하는(웹훅 거부·변조된 ref) 자식 limit 개가
        매 틱 같은 칸을 차지해, 뒤에 취소된 다른 배치의 자식이 영영 끝나지 않았다. 대상은 취소된 배치의 비종단 자식뿐이라
        정렬 비용은 작다(정상 경로에선 0 행)."""
        return self._db.query(
            """SELECT r.batch_id, b.status, r.request_id, i.seq
                 FROM requests r
                 JOIN batches b ON b.batch_id = r.batch_id
                 LEFT JOIN batch_items i ON i.batch_id = r.batch_id AND i.request_id = r.request_id
                WHERE r.state IN ('Pending', 'Planned', 'Running')
                  AND (b.status IN ('Cancelled', 'Paused')
                       OR (b.status IN ('Cancelling', 'Pausing') AND b.updated_at < :t))
                ORDER BY RANDOM() LIMIT :n""", {"t": before, "n": limit})

    # --- 일시중단·재시작(2026-12-12 -- batch_cancel 모듈 docstring 「일시중단」) ------------------------------------------------

    def begin_pause(self, batch_id, *, actor) -> bool:
        """일시중단의 시작: 굴러가는 배치(DRIVEN_STATES) → Pausing + 감사 행(batch/pause), 한 트랜잭션. False = 그 사이 상태가 바뀌었다(아무것도
        쓰지 않았다). Queued 항목은 건드리지 않는다 -- 굴리지 않는 상태라 자식이 생기지 않는다(만드는 중이던 틱은 still_active_locked 가
        막는다). 자식을 끄는 것은 이 커밋 **뒤** 라우트·그물의 일이다(batch_cancel.stop_children)."""
        with self._db.transaction():
            batch, _ = self._lock_items_then_batch(batch_id, with_items=False)
            if batch is None or batch["status"] not in DRIVEN_STATES:
                return False
            now = utc_now_iso()
            self._db.execute("UPDATE batches SET status = 'Pausing', updated_at = :now WHERE batch_id = :b",
                             {"now": now, "b": batch_id})
            self._audit_pause(batch_id, "pause", actor=actor, before={"status": batch["status"]},
                              after={"status": "Pausing"}, now=now)
        return True

    def _audit_pause(self, batch_id, operation, *, actor, before, after, now) -> None:
        self._db.execute(
            """INSERT INTO audit_log (mutation_class, operation, target_key, actor, before_state, after_state, at)
               VALUES ('batch', :op, :key, :actor, :b, :a, :at)""",
            {"op": operation, "key": batch_id, "actor": actor, "b": dump_json(before), "a": dump_json(after), "at": now})

    def last_pause(self, batch_id) -> "dict | None":
        """마지막 일시중단을 누가 언제 했나(배치 상세의 배너) -- 감사 행이 근거다. 없으면 None."""
        row = self._db.query_one(
            """SELECT actor, at FROM audit_log WHERE mutation_class = 'batch' AND target_key = :b AND operation = 'pause'
                ORDER BY id DESC LIMIT 1""", {"b": batch_id})
        return None if row is None else {"by": row["actor"], "at": row["at"]}

    def record_paused_child(self, batch_id, seq, request_id) -> "str | None":
        """일시중단이 끈 자식을 항목에 기록한다. 바꾼 뒤의 항목 상태, 또는 None(항목이 더는 그 자식을 가리키지 않는다 -- 아무것도 쓰지
        않았다). 판정은 배치의 **지금** 상태다(끄는 동안 취소될 수 있다):
          Pausing·Paused                    Stopped(request_id 유지 -- 화면이 끈 작업으로 잇는다, 집계 없음)
          Previewing·PreviewReady·Running   Queued(늦은 기록 -- 배치가 이미 다시 굴러간다. 멈춘 채 두면 아무도 집지 않는다)
          그 밖(취소 중·종단·삭제 중·행 없음)   Cancelled
        항목 행 → 배치 행을 잠가 읽은 뒤 쓴다: 한 UPDATE 의 부분 질의로 상태를 읽으면 문장 시작 스냅숏이라, 겹친 취소가 먼저 커밋돼도
        Stopped 로 써서 취소 중인 배치가 끝나지 못한다."""
        pg = self._db.dialect == "postgresql"
        with self._db.transaction():
            item = self._db.query_one(
                f"""SELECT status, request_id FROM batch_items
                     WHERE batch_id = :b AND seq = :s{' FOR UPDATE' if pg else ''}""", {"b": batch_id, "s": seq})
            if item is None or item["status"] != "Materialized" or item["request_id"] != request_id:
                return None
            batch = self._db.query_one(
                f"SELECT status FROM batches WHERE batch_id = :b{' FOR SHARE' if pg else ''}", {"b": batch_id})
            status = None if batch is None else batch["status"]
            if status in PAUSE_STATES:
                fields = {"status": "Stopped", "reason_code": "stopped_by_batch_pause"}
            elif status in DRIVEN_STATES:
                fields = {"status": "Queued", "request_id": None, "reason_code": None}
            else:
                fields = {"status": "Cancelled", "reason_code": "cancelled_by_batch"}
            self._touch_item(batch_id, seq, failure_evidence=None, **fields)
        if fields["status"] == "Queued":
            self.reopen_if_queued(batch_id)               # 확인 대기는 Queued 를 집지 않는다(PreviewReady 일 때만 바뀐다)
        return fields["status"]

    def requeue_paused_item(self, batch_id, seq, request_id) -> bool:
        """자식 요청 행이 사라진 Materialized 항목(컨트롤러 그물, Pausing·Paused 배치) → Queued. 이을 작업이 없으니 Stopped 가 아니고,
        재시작하면 새로 만든다."""
        same = "request_id IS NULL" if request_id is None else "request_id = :rid"
        params = {"now": utc_now_iso(), "b": batch_id, "s": seq}
        if request_id is not None:
            params["rid"] = request_id
        return self._db.execute_count(
            f"""UPDATE batch_items SET status = 'Queued', request_id = NULL, reason_code = NULL, failure_evidence = NULL,
                       updated_at = :now
                 WHERE batch_id = :b AND seq = :s AND status = 'Materialized' AND {same}""", params) == 1

    def requeue_stopped_items(self, batch_id) -> int:
        """굴러가는 배치에 남은 Stopped 항목 → Queued(orchestrator._drive 의 자가 치유). 정상 경로에선 0 이다 -- 재시작이 모두 되돌린다.
        재확인이 없는 옛 컨트롤러가 겹쳐 돈 배포 순간의 잔재처럼 하나라도 남으면 배치가 영영 끝나지 않는다. 확인 대기면 미리보기로
        돌린다(되돌린 항목이 본 적 없는 채 확인에 묻히지 않게)."""
        n = self._update_idle_items(
            batch_id,
            """UPDATE batch_items SET status = 'Queued', request_id = NULL, reason_code = NULL, failure_evidence = NULL,
                      updated_at = :now
                WHERE batch_id = :b AND status = 'Stopped'
                  AND EXISTS (SELECT 1 FROM batches WHERE batch_id = :b AND status IN ('Previewing', 'PreviewReady', 'Running'))""",
            idle="('Stopped')")
        if n:
            self.reopen_if_queued(batch_id)
        return n

    def pause_rows_to_settle(self) -> "list[dict]":
        """컨트롤러 그물이 볼 중단 배치: 끄는 중(Pausing) 전부와, 꺼졌는데 기록 안 된 항목(Materialized)이 남은 Paused."""
        return self._db.query(
            """SELECT batch_id, status, updated_at FROM batches b
                WHERE status = 'Pausing'
                   OR (status = 'Paused' AND EXISTS (SELECT 1 FROM batch_items i
                                                      WHERE i.batch_id = b.batch_id AND i.status = 'Materialized'))
                ORDER BY updated_at""")

    def pause_settled(self, batch_id) -> bool:
        """끌 것이 DB 에 남지 않았나: 살아 있는(비종단) 자식 요청도 Materialized 항목도 없다."""
        return self._db.query_one(
            f"""SELECT 1 AS x FROM batches WHERE batch_id = :b
                  AND NOT EXISTS (SELECT 1 FROM requests WHERE {batch_match('b')}
                                  AND state IN ('Pending', 'Planned', 'Running'))
                  AND NOT EXISTS (SELECT 1 FROM batch_items WHERE batch_id = :b AND status = 'Materialized')""",
            {"b": batch_id}) is not None

    def stopped_job_ids(self, batch_id) -> "list[str]":
        """일시중단이 끈 잡 id -- 그 파드가 사라졌는지 볼 대상(batch_cancel.leftovers). 항목이 아니라 잡의 사유로 찾는다: 멈춘 항목을 고치면
        request_id 가 비고 지우면 행이 없어, 항목으로 이으면 그 잡을 놓친다."""
        return [r["job_id"] for r in self._db.query(
            f"""SELECT job_id FROM data_jobs WHERE state = 'Cancelled' AND reason_code = 'stopped_by_batch_pause'
                   AND request_id IN (SELECT request_id FROM requests WHERE {batch_match('b')})""", {"b": batch_id})]

    def finish_pause_if_settled(self, batch_id) -> "str | None":
        """Pausing → Paused, 또는 남은 항목이 모두 종단이면 Completed(중단 직전에 마지막 자식이 끝났다 -- 재시작할 것이 없다). 끌 것이 남았거나
        (pause_settled) Pausing 이 아니면 None. 항목 → 배치를 잠근 **뒤** 다시 읽어 정한다. 파드가 사라졌는지는 호출자(finish_pause)가 이
        트랜잭션 밖에서 먼저 봤다(k8s 왕복 동안 행을 쥐지 않는다)."""
        with self._db.transaction():
            batch, _ = self._lock_items_then_batch(batch_id, with_items=False)
            if batch is None or batch["status"] != PAUSING or not self.pause_settled(batch_id):
                return None
            if self.complete_if_all_terminal(batch_id, from_status=PAUSING):
                return "Completed"
            self._db.execute("UPDATE batches SET status = 'Paused', updated_at = :now WHERE batch_id = :b",
                             {"now": utc_now_iso(), "b": batch_id})
        return "Paused"

    def resume_if_paused(self, batch_id, *, actor) -> "dict | str | None":
        """재시작(:resume) 한 트랜잭션: Paused 배치의 Stopped 항목을 모두 Queued 로 되돌리고(옛 자식과의 연결을 끊는다 -- 새 자식이 처음부터
        돈다) 배치를 다시 굴린다 -- 확인 게이트 연산(domain.confirm_gated)은 Previewing(미리보기부터 다시, 확인·자동 확인·생략 규칙
        그대로), scan 은 Running. 새 회차가 아니다(끝난 항목은 그대로 두고 이어서 돈다 -- batch_rounds 를 쓰지 않는다). 감사 batch/resume.
        반환 {"status", "requeued"} | PAUSING(꺼진 줄 알았는데 자식이 살아 있다 -- 그물이 끝낼 때까지 받지 않는다) | None(Paused 가 아니다)."""
        with self._db.transaction():
            batch, _ = self._lock_items_then_batch(batch_id, with_items=False)
            if batch is None or batch["status"] != "Paused":
                return None
            if not self.pause_settled(batch_id):
                return PAUSING
            to_status = "Previewing" if confirm_gated(batch["operation"]) else "Running"
            now = utc_now_iso()
            n = self._db.execute_count(
                """UPDATE batch_items SET status = 'Queued', request_id = NULL, reason_code = NULL, failure_evidence = NULL,
                          updated_at = :now
                      WHERE batch_id = :b AND status = 'Stopped'""", {"now": now, "b": batch_id})
            self._db.execute("UPDATE batches SET status = :s, updated_at = :now WHERE batch_id = :b",
                             {"s": to_status, "now": now, "b": batch_id})
            self._audit_pause(batch_id, "resume", actor=actor, before={"status": "Paused"},
                              after={"status": to_status, "requeued": n, "operation": batch["operation"],
                                     "auto_confirm_by": batch["auto_confirm_by"],
                                     "skip_preview_by": batch["skip_preview_by"]}, now=now)
        return {"status": to_status, "requeued": n}

    def reject_queued_item(self, batch_id, seq, *, reason_code, expected_payload) -> bool:
        """자식을 만들기 전에 거부된 항목(orchestrator _materialize 의 재검증 실패) -> Rejected + 실패 1.
        **아직 Queued 이고 payload 가 거부 판정에 쓴 그 값일 때만**(원자 가드): orchestrator 가 읽은 목록 뒤에 관리자가
        항목을 지웠으면 0행, 고쳤으면(편집은 Queued 를 유지한다) 저장값이 달라 0행 -- 집계도 하지 않고 다음 틱이 새
        payload 로 다시 판정한다. 무조건 bump 하면 지워진 항목 몫이 failed_count 에 남았고(2026-10-01 리뷰), payload
        를 안 보면 고친 항목이 옛 경로의 사유로 거부됐다(2026-10-07 리뷰 -- claim_queued_item 과 같은 가드). UPDATE 에도
        payload 를 거는 이유: Postgres READ COMMITTED 에서 SELECT 와 UPDATE 사이에 편집이 커밋되면 UPDATE 가 새 행
        버전을 다시 평가해 0 행이 된다."""
        changed = 0
        with self._db.transaction():
            row = self._db.query_one(
                "SELECT payload FROM batch_items WHERE batch_id = :b AND seq = :s AND status = 'Queued'",
                {"b": batch_id, "s": seq})
            if row is None or load_json(row["payload"]) != expected_payload:
                return False
            changed = self._db.execute_count(
                """UPDATE batch_items SET status = 'Rejected', reason_code = :r, failure_evidence = NULL, updated_at = :now
                   WHERE batch_id = :b AND seq = :s AND status = 'Queued' AND payload = :p""",
                {"r": reason_code, "now": utc_now_iso(), "b": batch_id, "s": seq, "p": row["payload"]})
            if changed == 1:
                self.bump_counts(batch_id, failed=1)
        return changed == 1

    def reset_item_to_queued(self, batch_id, seq):
        # 실패 근거도 지운다(2026-12-09) -- Queued 로 되돌리는 모든 길이 지워야 「Failed 가 아닌 항목의 근거 = NULL」이 선다
        # (reset_failed_items·reset_all_items 가 이 함수를 지난다).
        self._touch_item(batch_id, seq, status="Queued", request_id=None, reason_code=None, failure_evidence=None)

    def update_meta(self, batch_id, **fields):
        """메타데이터 부분 갱신(name/note): **넘어온 키만** 만진다 — 키 부재는
        무접촉이고, 명시적 None 은 NULL 로 지운다(호출자가 빈 문자열→None 접기를
        끝낸 값만 넘긴다). items·실행 제어 컬럼은 여기로 못 들어온다 — 라우트가
        메타 두 키만 추려 넘기는 계약(즉시 실행 모델, routes_batches 주석)."""
        if not fields:
            return 1
        fields["updated_at"] = utc_now_iso()
        sets = ", ".join(f"{k} = :{k}" for k in fields)
        # 묘비가 선 배치(Deleting, 2026-11-19)는 고치지 않는다 -- 반환 = 영향 행 수(0 = 행 없음 또는 Deleting, 라우트가 가른다).
        # IS NULL OR: 상태가 NULL 인 변조 행에서 `status <> 'Deleting'` 은 NULL(거짓)이라 이전 동작(무조건 쓰기)을 지킨다.
        return self._db.execute_count(
            f"UPDATE batches SET {sets} WHERE batch_id = :b AND (status IS NULL OR status <> 'Deleting')",
            {**fields, "b": batch_id})

    def update_execution_settings(self, batch_id, fields, *, before, actor, audit_extra=None,
                                  expect=None) -> "bool | str":
        """종단 배치의 실행 설정(_SETTINGS_COLUMNS) 부분 갱신 + 감사 행, 한 트랜잭션.

        가드는 SQL 한 문장(WHERE status IN 종단)이다 -- 라우트가 읽은 뒤 :rescan·항목 추가가 배치를 다시 돌리기
        시작하면 영향 행 0 = False(호출자 409). 읽고 나서 쓰면 그 사이가 경합 창이고, 이미 materialize 된 자식은
        배치 행을 다시 읽지 않아 "일부 자식은 옛값, 일부는 새값"이 된다(patch_batch docstring 의 이유).
        감사: 메타(name/note) 수정과 달리 audit_log 에 남긴다(mutation_class 'batch') -- 옵션(delete·chown)·노드
        수는 root 로 도는 다음 재실행이 무엇을 하는지를 바꾸므로 누가 무엇을 바꿨는지가 남아야 한다. before/after 는
        바뀐 키만 담는다(호출자가 실제로 달라진 키만 넘긴다). audit_extra 는 열이 아닌 사실을 after 에만 덧붙인다(rm 자동
        확인을 켤 때의 {"acknowledged_irreversible": True} -- 2026-10-21; SQL 에는 들어가지 않는다). options·
        skip_preview_binding(ssc -- dict)은 JSON 으로 쓴다(감사 행에는 dict 그대로).

        expect(2026-12-08 dms-k8s 리뷰, 2026-12-09 이식 -- _SETTINGS_EXPECT_COLUMNS 의 부분집합 → 호출자가 읽은 값, options 는 풀어 낸
        dict): 쓰기 전에 같은 트랜잭션에서 배치 행을 잠가(PG FOR UPDATE) 지금 값과 대조하고, 하나라도 다르면 아무것도 쓰지 않고
        SETTINGS_CHANGED 를 돌려준다(호출자 409 batch_settings_changed). 상태 가드만으로는 종단 배치에서 겹친 두 변경(또는 어느
        상태에서나 받는 브레이크 :auto-confirm-off·:skip-preview-off)을 못 가른다 -- 「자동 실행 끄기」와 「생략 켜기」가 겹치면 자동
        실행 NULL·생략만 남고, 「delete 켜기」와 비파괴 sync 의 「생략 켜기」가 겹치면 아무도 동의하지 않은 파괴적 생략이 남는다.
        바인딩은 대조하지 않는다(생략 칸과 함께 움직일 뿐인 파생 값이다) -- 대신 바인딩을 찍는 쓰기는 지금 항목의 스토리지가 그
        안에 드는지 잠근 항목으로 다시 본다(아래 주석). 반환 = True(썼다) | False(행 없음·종단 아님) | SETTINGS_CHANGED."""
        unknown = set(fields) - set(_SETTINGS_COLUMNS)
        if unknown or not fields:
            # 컬럼명은 SQL 문자열로 조립되므로 허용 목록 밖 키는 여기서 끊는다(호출자 버그 = 조용한 무시 금지).
            raise ValueError(f"bad execution settings fields: {sorted(unknown) or 'empty'}")
        bad_expect = set(expect or ()) - set(_SETTINGS_EXPECT_COLUMNS)
        if bad_expect:
            raise ValueError(f"bad execution settings expect: {sorted(bad_expect)}")
        params = {k: (dump_json(v) if k in ("options", "skip_preview_binding") and v is not None else v)
                  for k, v in fields.items()}
        sets = ", ".join(f"{k} = :{k}" for k in fields)
        now = utc_now_iso()
        with self._db.transaction():
            binding = fields.get("skip_preview_binding")
            if binding is not None:
                # (ssc) 생략 경로 바인딩을 찍는 쓰기: 라우트가 항목을 읽어 묶은 뒤 그 사이 항목 전체 교체(생략이 아직 꺼져 있어 항목
                # 검증의 이름 범위 밖)가 커밋됐으면 바인딩 밖 스토리지 항목을 가진 생략 배치가 남는다(auto_confirm_hold 는 묶은 경로만
                # 대조하고 이름을 다시 세지 않는다). 항목 → 배치 순으로 잠그고(_lock_items_then_batch -- 항목 쓰기와 같은 방향) 지금
                # 항목의 스토리지 ⊆ 바인딩을 다시 본다. 아니면 SETTINGS_CHANGED.
                locked, items = self._lock_items_then_batch(batch_id)
                if locked is None:
                    return False
                if not set(item_storage_names(items)) <= set(binding):
                    return SETTINGS_CHANGED
                cur = locked
            elif expect:
                lock = " FOR UPDATE" if self._db.dialect == "postgresql" else ""
                cur = self._db.query_one(
                    f"SELECT auto_confirm_by, skip_preview_by, options FROM batches WHERE batch_id = :b{lock}",
                    {"b": batch_id})
                if cur is None:
                    return False
                cur = {**cur, "options": load_json(cur["options"])}
            if expect and any(cur[k] != v for k, v in expect.items()):
                return SETTINGS_CHANGED
            n = self._db.execute_count(
                f"""UPDATE batches SET {sets}, updated_at = :now
                      WHERE batch_id = :b AND status IN ('Completed', 'Cancelled')""",
                {**params, "now": now, "b": batch_id})
            if n == 0:
                return False
            self._db.execute(
                """INSERT INTO audit_log (mutation_class, operation, target_key, actor,
                       before_state, after_state, at)
                   VALUES ('batch', 'execution_settings', :key, :actor, :b, :a, :at)""",
                {"key": batch_id, "actor": actor, "b": dump_json(before),
                 "a": dump_json({**fields, **(audit_extra or {})}), "at": now})
        return True

    def _deleting_or_false(self, batch_id) -> "bool | str":
        """브레이크 UPDATE 가 0 행일 때(읽은 뒤 그 사이 바뀜): 묘비가 섰으면 DELETING, 아니면 False -- 라우트가 409 batch_deleting 과
        멱등 200 을 가른다(PG READ COMMITTED 는 문장마다 새 스냅숏이라 0 행을 만든 묘비 커밋이 여기서 보인다)."""
        row = self._db.query_one("SELECT status FROM batches WHERE batch_id = :b", {"b": batch_id})
        return DELETING if row is not None and row["status"] == DELETING else False

    def disable_auto_confirm(self, batch_id, *, actor) -> "bool | str":
        """자동 확인(sync·rm) 끄기 -- **어느 상태에서나**(실행 설정 변경과 달리 종단 한정이 아니다), 감사 행과 한 트랜잭션.

        끄기는 실행을 줄이기만 한다(다음 확인을 사람이 한다) -- 미리보기 중에 "결과를 보고 직접 확인하겠다" 는 운영자의
        브레이크라 진행 중에 쓸 수 있어야 한다. 켜기는 여기 없다: 생성·실행 설정 변경(특권 게이트, 종단 한정)뿐이다.
        켠 사람(before)을 같은 문장의 조건으로 쓴다 -- 읽은 뒤 그 사이 다른 쓰기가 바꿨으면 0 행이라 감사 행이 거짓
        before 를 남기지 않는다. 이미 꺼져 있으면 False(쓰지 않는다 -- updated_at 만 튀는 것도 거짓 변경 기록).

        미리보기 생략(2026-12-08 dms-k8s, 2026-12-09 이식)도 같은 UPDATE 에서 끈다 -- 생략은 자동 확인의 상위 단계라(skip_preview
        모듈) 자동 확인 없이 남은 생략은 뜻이 없다. 결과는 「직접 확인」이다. ssc 의 생략 경로 바인딩(skip_preview_binding)도 같은
        UPDATE 에서 지운다(생략 칸을 지우는 모든 곳의 규칙). 감사 before·after 에는 **skip_preview_by 가 NULL 이 아니었을 때만** 그
        키를 더한다: 생략이 꺼진 배치의 감사 모양은 이 기능 전과 바이트 단위로 같다(tests/test_batch_auto_confirm.py 의 골든). 읽은
        skip_preview_by 도 같은 문장의 조건이다(그 사이 바뀌었으면 0 행 -- 거짓 before 를 남기지 않는다). auto_confirm_by 가 NULL 인데
        skip_preview_by 만 남은 행(변조·옛 행)은 여기서 일찍 돌아간다 -- 그 칸은 disable_skip_preview(:skip-preview-off)가 지운다.

        묘비가 선 배치(Deleting -- 2026-11-19 백그라운드 배치 단위 삭제)는 쓰지 않고 sentinel DELETING 을 돌려준다(라우트 409
        batch_deleting). UPDATE 의 상태 조건이 원자 가드다(읽은 뒤 묘비가 서면 0 행 -- 그때 다시 읽어 같은 sentinel 로 접는다)."""
        now = utc_now_iso()
        with self._db.transaction():
            row = self._db.query_one("SELECT auto_confirm_by, skip_preview_by, status FROM batches WHERE batch_id = :b",
                                     {"b": batch_id})
            if row is None:
                return False
            if row["status"] == DELETING:
                return DELETING
            if row["auto_confirm_by"] is None:
                return False
            skip_was = row["skip_preview_by"]
            params = {"now": now, "b": batch_id, "was": row["auto_confirm_by"]}
            if skip_was is None:
                skip_guard = " AND skip_preview_by IS NULL"
            else:
                skip_guard = " AND skip_preview_by = :skip_was"
                params["skip_was"] = skip_was
            n = self._db.execute_count(
                f"""UPDATE batches SET auto_confirm_by = NULL, skip_preview_by = NULL, skip_preview_binding = NULL,
                           updated_at = :now
                      WHERE batch_id = :b AND auto_confirm_by = :was{skip_guard}
                        AND (status IS NULL OR status <> 'Deleting')""", params)
            if n == 0:
                return self._deleting_or_false(batch_id)
            before = {"auto_confirm_by": row["auto_confirm_by"]}
            after = {"auto_confirm_by": None}
            if skip_was is not None:
                before["skip_preview_by"] = skip_was
                after["skip_preview_by"] = None
            self._db.execute(
                """INSERT INTO audit_log (mutation_class, operation, target_key, actor,
                       before_state, after_state, at)
                   VALUES ('batch', 'auto_confirm_off', :key, :actor, :b, :a, :at)""",
                {"key": batch_id, "actor": actor, "b": dump_json(before), "a": dump_json(after), "at": now})
        return True

    def disable_skip_preview(self, batch_id, *, actor) -> "bool | str":
        """미리보기 생략 끄기(2026-12-08 dms-k8s, 2026-12-09 이식, :skip-preview-off) -- **어느 상태에서나**, 감사 행과 한
        트랜잭션. 결과는 「미리보기 후 자동 실행」이다(auto_confirm_by 는 그대로 -- 모두 끄려면 :auto-confirm-off). 실행을 줄이기만
        하므로 켜기와 달리 진행 중에도 받는다: 끈 뒤 Preflight 를 마치는 자식은 stepper 의 원자 승인(batches FOR SHARE 아래 CAS)이
        0 행이라 미리보기로 물러서고, Queued 항목은 orchestrator Running 분기가 Previewing 으로 되돌린다. 이미 Executing 인 자식은
        끝까지 돈다(자동 확인 끄기와 같은 규칙). auto_confirm_by 가 NULL 인데 이 칸만 남은 행(변조·옛 행 -- 보류
        skip_preview_without_auto_confirm)도 지운다. ssc 의 생략 경로 바인딩도 같은 UPDATE 에서 지운다(감사 모양은 k8s 와 같다 --
        켤 때의 경로는 켠 감사 행에 남아 있다). 읽은 값을 같은 문장의 조건으로 쓴다(그 사이 바뀌었으면 0 행 -- 감사 행이 거짓
        before 를 남기지 않는다). 이미 꺼져 있으면 False(쓰지 않는다). 묘비가 선 배치(Deleting)는 쓰지 않고 sentinel
        DELETING(disable_auto_confirm 과 같은 원자 가드)."""
        now = utc_now_iso()
        with self._db.transaction():
            row = self._db.query_one("SELECT skip_preview_by, status FROM batches WHERE batch_id = :b", {"b": batch_id})
            if row is None:
                return False
            if row["status"] == DELETING:
                return DELETING
            if row["skip_preview_by"] is None:
                return False
            n = self._db.execute_count(
                """UPDATE batches SET skip_preview_by = NULL, skip_preview_binding = NULL, updated_at = :now
                      WHERE batch_id = :b AND skip_preview_by = :was AND (status IS NULL OR status <> 'Deleting')""",
                {"now": now, "b": batch_id, "was": row["skip_preview_by"]})
            if n == 0:
                return self._deleting_or_false(batch_id)
            self._db.execute(
                """INSERT INTO audit_log (mutation_class, operation, target_key, actor,
                       before_state, after_state, at)
                   VALUES ('batch', 'skip_preview_off', :key, :actor, :b, :a, :at)""",
                {"key": batch_id, "actor": actor, "b": dump_json({"skip_preview_by": row["skip_preview_by"]}),
                 "a": dump_json({"skip_preview_by": None}), "at": now})
        return True

    def delete(self, batch_id, *, require_terminal: bool = False, actor=None) -> bool:
        """배치 삭제: batches 행 + batch_items 행만, 한 트랜잭션. 자식
        requests/data_jobs/results 는 **보존**한다 — 실행 감사 이력이고,
        requests.batch_id 는 역사적 표식으로 남는다(배치 역참조가 404 가 되는
        것은 수용 — 화면 소비처 실측상 요청→배치 링크는 없다). 종단 배치 한정
        가드는 라우트 몫(batch_not_deletable — 라우트는 아래 require_terminal CAS 로 부른다).

        자식 요청은 관리자의 작업(요청) **개별** 삭제(request_purges.delete_terminal,
        2026-10-08) 대상이 아니다 — batch_id 가 NULL 이 아니면 batch_child_not_deletable
        로 거부한다(배치 행이 살아 있으면 자식을 지울 때 orchestrator 집계가 영구
        정체한다). 이 메서드로 배치 기록을 지운 뒤 남는 자식(배치 행이 없는 batch_id)은
        작업 목록의 배치 기록 없는 묶음(배치 칸 「기록 없음 xxxxxxxxxxxx」)으로 **배치 단위** 삭제할 수 있다
        (request_purges.delete_batch, 2026-10-10 -- 자식 전부 + 남은 항목을 한 트랜잭션).
        그래서 이 메서드는 「배치 기록만 정리하고 실행 이력은 남긴다」는 쓰임새로 남는다.

        배치 스케줄(2026-11-16)과 그 회차 이력, 회차 경계(batch_rounds -- 회차 보존 정리)도 같은 트랜잭션에서 지운다
        (BATCH_DELETE_TABLES -- 배치 단위 삭제도 같다). 잠금 순서는 항목 → 배치 → 회차 경계 → 스케줄 → 회차 이력: 스케줄
        발사(BatchSchedulesRepository.fire)와 같은 방향이라 교착이 없다. 트랜잭션은
        중첩되지 않으니(db.transaction) 스케줄 저장소를 부르지 않고 문장을 여기 둔다. 감사 행(batch_schedule 류)은 남고, 스케줄이
        있었으면 그 삭제도 ('batch_schedule', 'delete') 감사 행으로 남긴다(_audit_schedule_delete -- actor 는 라우트가 넘기는
        audit_actor, 넘기지 않은 호출자(테스트 픽스처)는 "unknown").

        require_terminal=True(배치 삭제 라우트 전용, 2026-11-16): 종단(Completed/Cancelled) CAS -- 항목 → 배치를 잠근
        (_lock_items_then_batch) 행이 종단일 때만 지우고, 아니면(그 사이 스케줄 회차·다른 관리자의 :rescan·항목 추가로
        되살아났거나 이미 지워졌다) 아무것도 쓰지 않고 False. 라우트가 상태를 읽고 무조건 지우면 그 몇 ms 사이에 되살아난
        배치를 지워 살아 있는 자식이 배치 없는 고아로 돈다(스케줄러의 회차가 사람 없이 그 창을 연다). 잠금
        순서는 위와 같은 항목 → 배치 → 스케줄. 기본(False)은 상태를 보지 않는다 -- 다른 호출자(테스트 픽스처·경합 재현)는
        그대로. 반환 = 배치 행을 지웠나(기본 경로는 늘 True -- 없는 배치도 no-op 으로 끝난다)."""
        with self._db.transaction():
            if require_terminal:
                batch, _ = self._lock_items_then_batch(batch_id, with_items=False)
                if batch is None or batch["status"] not in ("Completed", "Cancelled"):
                    return False
            self._db.execute("DELETE FROM batch_items WHERE batch_id = :b",
                             {"b": batch_id})
            self._db.execute("DELETE FROM batches WHERE batch_id = :b",
                             {"b": batch_id})
            # 묘비(2026-11-19) -- require_terminal 경로는 종단 CAS 를 통과했으니 묘비가 선 배치(Deleting)가 아니다: no-op 이지만
            # 그물(세 경로 모두 BATCH_DELETE_TABLES 의 테이블마다 DELETE, 순서 = 잠금 순서)이 보는 모양을 지킨다. 상태를 보지 않는
            # 기본 경로(테스트 픽스처)는 묘비도 함께 지운다(남은 자식은 dangling 묶음 -- 작업 목록의 배치 단위 삭제로).
            self._db.execute("DELETE FROM batch_deletions WHERE batch_id = :b", {"b": batch_id})
            # 회차 경계(2026-11-16) -- BATCH_DELETE_TABLES 순서 = 잠금 순서: 스케줄보다 먼저(발사가 _rescan_locked 에서 회차 경계를
            # 스케줄 UPDATE 보다 먼저 쥔다). 배치 기록을 지우면 남은 자식은 dangling 묶음이라 회차 정리 대상이 아니다(스케줄도 함께 간다).
            self._db.execute("DELETE FROM batch_rounds WHERE batch_id = :b", {"b": batch_id})
            _audit_schedule_delete(self._db, batch_id, actor=actor if actor is not None else "unknown",
                                   now=utc_now_iso())
            self._db.execute("DELETE FROM batch_schedules WHERE batch_id = :b", {"b": batch_id})
            self._db.execute("DELETE FROM batch_schedule_runs WHERE batch_id = :b", {"b": batch_id})
        return True

    def set_status(self, batch_id, status):
        self._db.execute(
            "UPDATE batches SET status = :s, updated_at = :now WHERE batch_id = :b",
            {"s": status, "now": utc_now_iso(), "b": batch_id})

    def set_status_if(self, batch_id, status, *, from_states) -> bool:
        """배치 상태 CAS: 지금 상태가 from_states 중 하나일 때만 status 로. 라우트는 요청 앞에서 읽은 배치 행으로
        판단하는데, 그 사이 취소·확인·orchestrator 전이가 끼면 무조건 쓰기는 그것을 덮는다(취소된 배치 부활 등)."""
        if not from_states:
            return False
        names = [f"f{i}" for i in range(len(from_states))]
        return self._db.execute_count(
            f"UPDATE batches SET status = :s, updated_at = :now "
            f"WHERE batch_id = :b AND status IN ({', '.join(':' + n for n in names)})",
            {"s": status, "now": utc_now_iso(), "b": batch_id,
             **dict(zip(names, from_states))}) == 1

    def reopen_if_queued(self, batch_id) -> bool:
        """PreviewReady 인데 Queued 항목이 있으면 Previewing 으로(한 문장). 확인(confirm)이 Queued 때문에 거절된 배치가
        확인 대기에 영영 갇히지 않게 하는 자가 치유 -- 정상 경로(라우트의 Previewing 복귀)를 놓친 경우에만 쓸모가 있다."""
        return self._db.execute_count(
            """UPDATE batches SET status = 'Previewing', updated_at = :now
                  WHERE batch_id = :b AND status = 'PreviewReady'
                    AND EXISTS (SELECT 1 FROM batch_items WHERE batch_id = :b AND status = 'Queued')""",
            {"now": utc_now_iso(), "b": batch_id}) == 1

    def mark_preview_ready(self, batch_id) -> bool:
        """Previewing → PreviewReady, 단 **Queued 항목이 하나도 없을 때만**(한 문장). orchestrator 는 틱 스냅샷으로
        "전원 미리보기 끝" 을 판정하는데, 그 뒤 API 가 항목을 추가·재실행했으면 미리보기 안 된 Queued 가 있는 채로
        확인 대기가 되고, 확인하면 그 항목이 사람 확인 없이 root 로 돈다(2026-10-07 리뷰). 0 행이면 다음 틱이 판정한다."""
        return self._db.execute_count(
            f"""UPDATE batches SET status = 'PreviewReady', preview_round = COALESCE(preview_round, 0) + 1,
                       updated_at = :now
                  WHERE batch_id = :b AND status = 'Previewing' AND {_NO_QUEUED_ITEM}""",
            {"now": utc_now_iso(), "b": batch_id}) == 1

    def complete_if_all_terminal(self, batch_id, *, from_status) -> bool:
        """from_status → Completed, 단 **모든 항목이 종단일 때만**(한 문장). 스냅샷 뒤 추가된 Queued 항목을 둔 채
        완료로 덮으면 그 항목은 아무도 집지 않는다(종단 배치는 루프 밖)."""
        ph = ", ".join(f"'{s}'" for s in _ITEM_TERMINAL)
        return self._db.execute_count(
            f"""UPDATE batches SET status = 'Completed', updated_at = :now
                  WHERE batch_id = :b AND status = :cur
                    AND NOT EXISTS (SELECT 1 FROM batch_items
                                     WHERE batch_id = :b AND status NOT IN ({ph}))""",
            {"now": utc_now_iso(), "b": batch_id, "cur": from_status}) == 1

    def current_round_seq(self, batch_id) -> int:
        """이 배치의 지금 회차 = MAX(batch_rounds.round_seq), 행이 없으면 0(생성 회차 -- 회차 경계는 _rescan_locked 만 남긴다).
        미리보기 생략의 승인 기록(data_jobs.skip_preview_grant.round_seq)·보류 경고 키(batch_orchestrator._SKIP_HELD_ROUND)·넘김
        감사(skip_preview_run)·orchestrator 이벤트 문구의 「round N」이 같은 값을 쓴다(2026-12-08 dms-k8s, 2026-12-09 ssc 이식).
        실패분·선택 재실행·항목 추가는 회차를 만들지 않는다."""
        row = self._db.query_one("SELECT COALESCE(MAX(round_seq), 0) AS n FROM batch_rounds WHERE batch_id = :b",
                                 {"b": batch_id})
        return int(row["n"])

    def enter_running_skipping_preview(self, batch_id, *, by, env_listed, summary) -> bool:
        """미리보기 생략 배치의 Previewing → Running 넘김(2026-12-08 dms-k8s, 2026-12-09 ssc 이식 --
        batch_orchestrator._enter_running_skipping_preview) + 감사 행, 한 트랜잭션. 이 감사 행(batch/skip_preview_run, actor
        skip_preview.SKIP_PREVIEW_ACTOR)이 그 회차의 기존 batch/confirm 을 대신한다(「실행이 시작됐다」는 배치 쪽 기록).

        동의 절은 confirm 의 자동 확인 절과 같은 모양이다: 같은 문장에서 skip_preview_by = auto_confirm_by = by 이고 연산이 생략
        집합이며, 그 계정이 지금 활성 관리자이고 env 특권 목록(호출자가 env_listed 로 넘긴다)이거나 root 부여가 있을 때만 통과한다.
        batches 행 자체를 UPDATE 하므로 브레이크(:skip-preview-off·:auto-confirm-off)·취소와 행 잠금이 충돌해 PG 가 다시 평가한다 --
        「브레이크 200 을 받았는데 옛 읽기로 넘어가는」 창이 없다. (ssc) 스토리지 경로 바인딩·배치 요청자 자격은 호출자가 바로 앞에서
        본 skip_preview_hold 몫이다(SQL 밖). **자식 상태는 넣지 않는다**(1차 설계의 「미리보기 단계 자식 없음」 NOT EXISTS 는 요청의
        모든 잡을 보고 Python 은 최신 잡 하나만 봐서, 옛 잡 행이 남은 요청 하나로 영원히 갈렸다): 자식 상태는 안전 조건이 아니다 --
        넘긴 직후 미리보기 자식이 보이면 Running 분기의 기존 그물이 Previewing 으로 되돌린다(실행된 것은 없다). 자식의 실행 근거는
        자식마다의 원자 승인(DataJobsRepository.enter_execution_skipping_preview)이다.
        반환 True = 넘겼다, False = 0 행(그 사이 동의·상태가 바뀜 -- 아무것도 쓰지 않았다). after = {status, skip_preview_by,
        round_seq(같은 트랜잭션의 current_round_seq), **summary(items·queued·options)}."""
        ops = sorted(SKIP_PREVIEW_OPERATIONS)
        params = {"now": utc_now_iso(), "b": batch_id, "by": by, "env": 1 if env_listed is True else 0,
                  **{f"o{i}": o for i, o in enumerate(ops)}}
        op_in = ", ".join(f":o{i}" for i in range(len(ops)))
        with self._db.transaction():
            n = self._db.execute_count(
                f"""UPDATE batches SET status = 'Running', updated_at = :now
                      WHERE batch_id = :b AND status = 'Previewing'
                        AND skip_preview_by = :by AND auto_confirm_by = :by AND operation IN ({op_in})
                        AND EXISTS (SELECT 1 FROM accounts WHERE username = :by AND role = 'admin' AND disabled = 0
                                      AND (:env = 1 OR root_granted = 1))""", params)
            if n == 0:
                return False
            after = {"status": "Running", "skip_preview_by": by, "round_seq": self.current_round_seq(batch_id),
                     **summary}
            self._db.execute(
                """INSERT INTO audit_log (mutation_class, operation, target_key, actor,
                       before_state, after_state, at)
                   VALUES ('batch', 'skip_preview_run', :key, :actor, :b, :a, :at)""",
                {"key": batch_id, "actor": SKIP_PREVIEW_ACTOR, "b": dump_json({"status": "Previewing"}),
                 "a": dump_json(after), "at": params["now"]})
        return True

    def confirm(self, batch_id, *, actor, summary, expected_round, expected_auto_confirm_by=None,
                auto_confirm_env_listed=False) -> bool:
        """확인 게이트 배치(sync·rm -- domain.confirm_gated) 확인(PreviewReady → Running) + 감사 행, 한 트랜잭션
        (2026-10-07).

        가드는 SQL 한 문장(WHERE status = 'PreviewReady')이다 -- 라우트가 읽은 뒤 그 사이 항목 추가·재실행으로 배치가
        Previewing 으로 되돌아갔으면 영향 행 0 = False(호출자 409). 읽고 나서 set_status 로 쓰면 운영자가 본 것과 다른
        배치(사람이 보지 않은 새 항목 포함)를 확인하게 된다. 감사: 확인이 곧 root 실행 시작인데 자식 전이 actor 는
        batch-orchestrator 뿐이라, 이 행이 없으면 누가 확인했는지가 어디에도 남지 않는다(실행 설정 변경과 같은
        mutation_class 'batch'). after_state 에 확인 시점의 항목 수·미리보기 완료 수·옵션을 남긴다.
        Queued 항목이 있으면 확인하지 않는다(같은 문장) -- 미리보기 안 된 항목이 확인에 묻어 root 로 도는 것을 막는
        마지막 둑이다(mark_preview_ready 와 라우트의 Previewing 복귀가 앞 둑). 확인 회차(expected_round)도 같은 문장에서
        본다 -- 운영자가 대화상자를 연 뒤 배치가 Previewing 을 거쳐 다시 확인 대기가 됐으면(ABA) 다른 회차라 0 행이다.

        확인 도장(같은 트랜잭션): 지금 ConfirmPending 인 자식 잡에 confirmed_fingerprint = preview_fingerprint 를 찍는다.
        orchestrator 는 Running 에서 **도장이 지금 미리보기와 같은 자식만** 실행한다 -- 도장 없는 미리보기(업그레이드 전
        옛 코드가 Running 중에 만든 것, 다시 미리보기해 지문이 바뀐 것)가 보이면 배치를 Previewing 으로 되돌린다. 상태
        수준의 둑만으로는 "운영자가 본 미리보기" 와 "본 적 없는 미리보기" 를 구별할 수 없었다(2026-10-07 리뷰).

        자동 확인(expected_auto_confirm_by, 2026-10-11 -- orchestrator 만 넘긴다): 확인을 **그 동의**에 묶는다 -- 같은
        문장에서 켠 사람이 아직 그 사람이고(그 사이 :auto-confirm-off 가 커밋됐으면 NULL 이라 0 행) 그 계정이 지금도
        활성 관리자일 때만 통과한다. 틱이 배치를 읽은 뒤 운영자가 「자동 실행 끄기」를 눌러 200 을 받았는데 루프가 옛
        읽기로 확인해 root 로 돌던 창(2026-10-11 리뷰 재현)을 닫는다. 자격도 같은 문장에서 다시 본다: env 목록(설정 --
        SQL 밖이라 호출자가 auto_confirm_env_listed 로 넘긴다, 재시작 전엔 바뀌지 않는다)이거나 **지금** 계정 화면 부여
        (root_granted = 1)가 서 있어야 한다 -- 부여가 DB 로 옮겨 온 뒤(2026-10-12)에도 이 절은 역할·활성만 봐서, 직전
        판정(auto_confirm_hold) 뒤 회수된 부여가 그 틱의 확인(rm 이면 되돌릴 수 없는 root 삭제)을 막지 못했다(2026-10-21 리뷰
        재현). 사람의 확인 라우트는 None(조건 없음).

        도장(confirmed_fingerprint)은 미리보기 생략의 승인(data_jobs.skip_preview_grant, 2026-12-09 ssc 이식)과 **다른 칸**이다 --
        도장은 「사람이(또는 자동 확인이) 본 미리보기 지문」이고, 승인은 「미리 동의한 사람의 동의가 그 순간 유효했다」는 기록이다.
        생략 배치에서 물러선 자식(미리보기를 거친 자식)은 이 확인과 도장으로 실행된다."""
        now = utc_now_iso()
        consent = ""
        params = {"now": now, "b": batch_id, "r": expected_round}
        if expected_auto_confirm_by is not None:
            consent = """ AND auto_confirm_by = :by
                        AND EXISTS (SELECT 1 FROM accounts WHERE username = :by AND role = 'admin' AND disabled = 0
                                      AND (:env = 1 OR root_granted = 1))"""
            params["by"] = expected_auto_confirm_by
            params["env"] = 1 if auto_confirm_env_listed is True else 0
        with self._db.transaction():
            n = self._db.execute_count(
                f"""UPDATE batches SET status = 'Running', updated_at = :now
                      WHERE batch_id = :b AND status = 'PreviewReady' AND COALESCE(preview_round, 0) = :r
                        AND {_NO_QUEUED_ITEM}{consent}""",
                params)
            if n == 0:
                return False
            stamped = self._db.execute_count(
                """UPDATE data_jobs SET confirmed_fingerprint = preview_fingerprint, updated_at = :now
                      WHERE state = 'ConfirmPending' AND preview_fingerprint IS NOT NULL
                        AND request_id IN (SELECT request_id FROM batch_items
                                            WHERE batch_id = :b AND status = 'Materialized'
                                              AND request_id IS NOT NULL)""",
                {"now": now, "b": batch_id})
            summary = {**summary, "preview_round": expected_round, "stamped": stamped}
            self._db.execute(
                """INSERT INTO audit_log (mutation_class, operation, target_key, actor,
                       before_state, after_state, at)
                   VALUES ('batch', 'confirm', :key, :actor, :b, :a, :at)""",
                {"key": batch_id, "actor": actor, "b": dump_json({"status": "PreviewReady"}),
                 "a": dump_json({"status": "Running", **summary}), "at": now})
        return True

    def bump_counts(self, batch_id, *, succeeded=0, failed=0):
        self._db.execute(
            """UPDATE batches SET succeeded_count = succeeded_count + :s,
                   failed_count = failed_count + :f, updated_at = :now WHERE batch_id = :b""",
            {"s": succeeded, "f": failed, "now": utc_now_iso(), "b": batch_id})

    def _rescan_locked(self, batch_id, *, to_status, via, actor) -> "int | None":
        """전체 재실행의 몸통(2026-11-16) -- **호출자 트랜잭션 안, _lock_items_then_batch 뒤에서만** 부른다. 라우트
        (:rescan → rescan_if_terminal)와 배치 스케줄러의 회차(BatchSchedulesRepository.fire)가 같은 이 함수를 쓴다 -- 「스케줄
        회차 = 전체 재실행」을 복사본이 아니라 코드로 보장한다.

        배치 상태 CAS 가 먼저다(WHERE status IN 종단 → to_status, 카운터 0 -- 전체 재시작이라 절대값이 진실). 0 행이면(그 사이
        재실행·항목 추가로 되살아났거나 취소 중) 아무것도 쓰지 않고 None -- 호출자가 409(라우트) 또는 롤백(스케줄)한다. 이긴
        쪽만 종단 항목 전부를 Queued 로 되돌린다(request_id·reason_code·failure_evidence NULL -- reset_item_to_queued 와 같은 모양;
        성공 항목도 -- 용도가 성장 모니터링이다). 비종단(Queued/Materialized) 항목은 무접촉. 반환 = 되돌린 항목 수(0 은 정상값).
        실패 근거(2026-12-09)를 여기서 지우므로 스케줄 회차도 앞 회차의 근거를 남기지 않는다(다음 종단이 새로 쓴다).

        예전 라우트는 상태를 읽고 → reset_all_items(자체 트랜잭션) → 무조건 set_status 라, 읽기와 쓰기 사이에 버튼 두 번·재실행
        → 취소가 끼면 이미 확인돼 Running 인 배치를 Previewing 으로, Cancelling 을 Previewing 으로 덮었다(2026-11-16 리뷰).

        **회차 경계**(2026-11-16 회차 보존 정리 -- batch_round_prune.py): 상태 CAS 를 이긴 쪽만, 같은 트랜잭션에서 batch_rounds 에
        1행(round_seq = 이 배치의 MAX+1, floor_order = 지금 이 배치 자식의 MAX(commit_order) -- 자식이 없으면 NULL, via·actor·
        requeued)을 남기고 BATCH_ROUND_HISTORY_CAP 보다 오래된 행을 지운다. **회차를 세는 곳은 여기 하나다** -- 회차를 새로
        시작하는 경로를 만들면 이 몸통을 거쳐야 보존 정리가 그 회차를 센다(실패분·선택 재실행·항목 추가는 회차를 만들지 않고
        지금 회차에 붙는다). 정확성 전제(바꾸지 마라):
          1) 회차 N 의 자식은 회차 N+1 이 시작되기 전에 모두 커밋돼 있다 -- 이 함수는 종단 배치에서만 이기고(Completed = 모든
             항목 종단, Cancelled = Queued·Materialized 항목 없음), 자식 INSERT 와 항목 claim 은 한 트랜잭션이다
             (batch_orchestrator._materialize). 항목·배치를 잠그고 종단을 확인한 뒤 MAX 를 읽으므로(PG READ COMMITTED 는 문장마다
             그 전 커밋을 본다) 그 MAX 가 회차 N 자식 전부를 본다.
          2) 회차 N+1 의 자식은 경계보다 크다 -- 되살린 Queued 항목에서만 생기고 insert_pending 은 전역 MAX(commit_order)+1 이다.
             단 commit_order 는 「현존 행 기준」 단조라 경계 행(그 순간 이 배치의 최대 자식, 「닻」)이 지워지면 번호가 재사용될
             수 있다 -- 그래서 보존 정리는 최신 회차의 경계 자식을 절대 지우지 않는다(BatchSchedulesRepository 의 _cut_from:
             upto = min(cut, anchor - 1)).
        경계가 실제보다 늦게 잡히는 오차(롤링 배포 중 옛 파드가 기록 없이 회차를 시작함 등)는 늘 「더 오래 보존」 쪽이다."""
        if via not in ROUND_VIAS:
            raise ValueError(f"unknown round via: {via!r}")
        now = utc_now_iso()
        if self._db.execute_count(
                """UPDATE batches SET status = :st, succeeded_count = 0, failed_count = 0, updated_at = :now
                      WHERE batch_id = :b AND status IN ('Completed', 'Cancelled')""",
                {"st": to_status, "now": now, "b": batch_id}) != 1:
            return None
        requeued = self._db.execute_count(
            # IN 목록 = batch_orchestrator._ITEM_TERMINAL 과 같은 집합
            """UPDATE batch_items SET status = 'Queued', request_id = NULL, reason_code = NULL, failure_evidence = NULL,
                      updated_at = :now
                  WHERE batch_id = :b AND status IN ('Succeeded','Failed','Rejected','Cancelled')""",
            {"now": now, "b": batch_id})
        # 회차 경계 -- idx_requests_batch_order 역방향 1행(batch_match + 인덱스 순서, requests.batch_match docstring).
        top = self._db.query_one(
            f"SELECT commit_order FROM requests WHERE {batch_match('b')} "
            "ORDER BY batch_id DESC, commit_order DESC LIMIT 1", {"b": batch_id})
        seq = self._db.query_one(
            "SELECT COALESCE(MAX(round_seq), 0) + 1 AS n FROM batch_rounds WHERE batch_id = :b", {"b": batch_id})["n"]
        self._db.execute(
            """INSERT INTO batch_rounds (batch_id, round_seq, started_at, floor_order, via, actor, requeued)
               VALUES (:b, :seq, :now, :floor, :via, :actor, :rq)""",
            {"b": batch_id, "seq": seq, "now": now, "floor": None if top is None else top["commit_order"],
             "via": via, "actor": actor, "rq": requeued})
        self._db.execute("DELETE FROM batch_rounds WHERE batch_id = :b AND round_seq <= :old",
                         {"b": batch_id, "old": int(seq) - BATCH_ROUND_HISTORY_CAP})
        return requeued

    def active_referencing_storage(self, storage_name) -> bool:
        """비종단 배치(Completed/Cancelled 밖 -- 모르는 상태도 활성으로 본다)의 항목 payload 가 이 스토리지를 가리키나 --
        스토리지 경로 변경·삭제 가드(routes_storages)가 요청 가드(RequestsRepository.active_referencing_storage)와 함께 본다.
        요청만 보면 배치의 자식 묶음 사이(한 묶음이 끝나고 다음 묶음이 아직 안 생긴 틈 -- 스토리지를 껐다 켜서 일부러 만들 수도
        있다)와 회차 발사 직후 첫 자식 전에는 「쓰는 요청 없음」이라, 남은 항목이 바뀐 경로에서 root 로 돌았다(2026-11-16 리뷰 --
        자동 확인 배치면 사람 없이 끝까지). 깨진 payload(DB 변조)는 건너뛴다(가드가 500 이 되지 않게).
        일시중단(Pausing·Paused, 2026-12-12)은 활성이다: 살아 있는 요청은 없지만 재시작하면 같은 상대 경로를 다시 돈다 -- 그래서 재시작은
        스토리지를 다시 잠그지 않는다(중단 전후 내내 비종단이라 이 가드가 경로 변경을 막는다. 종단에서 되살리는 회차와 다르다).
        삭제 중(Deleting -- 백그라운드 배치 단위 삭제의 묘비, 2026-11-19)은 **활성이 아니다**: 되살리는 모든 길이 종단 상태 CAS 에
        막혀 그 항목은 다시 돌지 않고, 청크 삭제는 스토리지 경로를 읽지 않는다. 활성으로 세면 큰 배치를 지우는 동안(유지보수·drain
        중엔 루프가 쉰다, 막힌 자식이면 백오프가 길어진다) 그 스토리지의 경로 변경·삭제·재등록이 근거 없이 막혔다(이식 리뷰)."""
        rows = self._db.query(
            """SELECT bi.payload FROM batch_items bi JOIN batches b ON b.batch_id = bi.batch_id
                WHERE b.status NOT IN ('Completed', 'Cancelled', 'Deleting')""")
        for r in rows:
            p = _payload_or_none(r["payload"])
            if p is not None and storage_name in tuple(p.get(k) for k in _STORAGE_KEYS):
                return True
        return False

    def _lock_item_storages(self, batch_id) -> None:
        """이 배치 항목이 가리키는 스토리지 행을 공유 잠금(PG FOR SHARE) -- 호출자 트랜잭션 안에서만, 항목 → 배치 잠금 **뒤**에
        부른다. 회차 발사(batch_schedules.fire)·사람의 :rescan(rescan_if_terminal)이 배치를 되살리는 순간과 스토리지 경로 변경
        (StoragesRepository.update 의 FOR UPDATE + 사용 중 판정)을 직렬화한다: 변경이 먼저 잠그면 되살리기가 기다렸다가 새 경로를
        읽어 바인딩 판정에서 멈추고, 되살리기가 먼저 잠그면 변경이 기다렸다가 비종단 배치를 보고 storage_in_use 로 거부된다.
        sqlite 는 단일 커넥션 + RLock 이 이미 직렬화한다(잠금 구문이 없다). 이름순으로 잠근다(두 되살리기 사이 순서 고정)."""
        if self._db.dialect != "postgresql":
            return
        names = set()
        for r in self._db.query("SELECT payload FROM batch_items WHERE batch_id = :b", {"b": batch_id}):
            p = _payload_or_none(r["payload"])
            if p is not None:
                names.update(v for v in (p.get(k) for k in _STORAGE_KEYS) if isinstance(v, str))
        for name in sorted(names):
            self._db.query("SELECT storage_name FROM storages WHERE storage_name = :n FOR SHARE", {"n": name})

    def rescan_if_terminal(self, batch_id, *, actor) -> "dict | None":
        """전체 재실행(:rescan) 한 트랜잭션: 항목 → 배치 잠금 → 종단(Completed/Cancelled)일 때만 _rescan_locked(via "rescan",
        actor = 누른 사람 -- 회차 경계 행에 남는다). 다음 상태는 잠근 배치 행의 연산으로 정한다(domain.confirm_gated -- sync·rm·
        미지 연산은 Previewing, scan 은 Running). 반환 {"status", "requeued"} | None(배치가 없거나 종단이 아니다 -- 아무것도 쓰지
        않았다)."""
        with self._db.transaction():
            batch, _ = self._lock_items_then_batch(batch_id, with_items=False)
            if batch is None or batch["status"] not in ("Completed", "Cancelled"):
                return None
            self._lock_item_storages(batch_id)
            to_status = "Previewing" if confirm_gated(batch["operation"]) else "Running"
            requeued = self._rescan_locked(batch_id, to_status=to_status, via="rescan", actor=actor)
            if requeued is None:
                return None
        return {"status": to_status, "requeued": requeued}

    def reset_all_items(self, batch_id) -> int:
        # (2026-11-16 부터 :rescan 라우트·스케줄러는 상태 CAS 와 한 트랜잭션인 rescan_if_terminal/_rescan_locked 를 쓴다 --
        # 이건 상태를 보지 않는 항목 리셋만이다.)
        # 전체 재실행(:rescan): 종단 item 전부를 Queued 로 되돌린다. 성공 item 도
        # 포함하는 이유는 성장 모니터링(같은 대상 재스캔) 유스케이스. 비종단
        # (Queued/Materialized) item 은 무접촉 — 활성 자식과의 충돌은 라우트의
        # 종단 배치 가드가 막지만 repo 층에서도 종단만 만진다(이중 방어).
        with self._db.transaction():
            rows = self._db.query(
                # IN 목록 = batch_orchestrator._ITEM_TERMINAL 과 같은 집합
                "SELECT seq FROM batch_items WHERE batch_id = :b AND status IN "
                "('Succeeded','Failed','Rejected','Cancelled')", {"b": batch_id})
            for r in rows:
                self.reset_item_to_queued(batch_id, r["seq"])
            # 카운터는 감산이 아니라 0 리셋 — 전체 재시작이라 절대값이 진실이다.
            self._db.execute(
                """UPDATE batches SET succeeded_count = 0, failed_count = 0,
                       updated_at = :now WHERE batch_id = :b""",
                {"now": utc_now_iso(), "b": batch_id})
        return len(rows)

    # 반환 annotation 이 문자열인 이유: 클래스 본문 스코프에서 `list` 는 이 클래스의
    # list() 메서드라, 따옴표 없이 쓰면 def 시점에 'function' object is not
    # subscriptable 로 죽는다(실측).
    def reset_items_to_queued(self, batch_id, seqs, *, queued_audit_actor=None) -> "list[int] | str":
        """선택 재실행: 호출자가 준 seq 목록 중 **종단 항목만** Queued 로 되돌리고
        실제로 되돌린 seq 를 돌려준다(부분 성공 모델 — 나머지의 사유 분류는
        라우트 몫).
        reset_all_items/reset_failed_items 와 달리 대상이 **필터가 아니라 목록**이라
        종단 판정을 SELECT 로 미리 읽지 않고 UPDATE 의 WHERE 에 실어 원자적으로
        건다 — 읽고 나서 쓰면 그 사이 orchestrator(5s 틱)가 항목을 materialize/
        종단화할 수 있다(update_item_payload 의 only_queued 가드와 같은 이유,
        방향만 반대다). 영향 행 0 = 없는 seq 이거나 비종단 — 호출자가 판별한다.
        카운터는 bump(감산)가 아니라 _recount(절대값): 되돌린 항목이 Succeeded /
        Failed|Rejected / Cancelled 중 무엇이었는지에 따라 감산 분기가 갈리는데,
        그 분기를 여기서 또 복제하면 드리프트 원천이다(_recount docstring 의
        "행이 진실" 결정 재사용). 전체 리셋(reset_all_items)의 0 리셋도 못 쓴다 —
        고르지 않은 종단 항목의 카운트는 살아 있어야 한다.
        되돌린 것이 하나도 없으면 _recount 도 건너뛴다: 카운터를 안 흔드는 것이
        무접촉의 정의고, updated_at 만 튀는 것도 거짓 변경 기록이다.
        묘비(Deleting, 2026-11-19)가 선 배치면 아무것도 쓰지 않고 DELETING 을 돌려준다(라우트 409 batch_deleting) -- 라우트가
        Completed 를 읽은 뒤 묘비가 서면 항목만 Queued·request_id NULL 로 바뀌고 카운터가 흔들린 채 마무리 감사에 남았다(이식 리뷰).
        항목 → 배치 잠금(다른 쓰기와 같은 순서) 뒤에 판정한다. 일시중단(Pausing·Paused, 2026-12-13)이 먼저 들어왔어도 같다 -- 그 상태
        글자를 돌려준다(라우트 409 batch_pausing·batch_paused): 쓰면 「재실행」을 눌렀는데 아무것도 돌지 않는 배치가 된다.
        queued_audit_actor(2026-12-09 ssc 이식): 라우트가 넘기면 미리보기 생략 배치에서 같은 트랜잭션에 대기열 감사 행(via rerun --
        되돌린 것이 있을 때만, 잠근 배치 행으로)."""
        done = []
        with self._db.transaction():
            batch, _ = self._lock_items_then_batch(batch_id, with_items=False)
            if batch is not None and batch["status"] in (DELETING, *PAUSE_STATES):
                return batch["status"]
            for seq in seqs:
                n = self._db.execute_count(
                    # IN 목록 = batch_orchestrator._ITEM_TERMINAL 과 같은 집합
                    """UPDATE batch_items SET status = 'Queued', request_id = NULL,
                           reason_code = NULL, failure_evidence = NULL, updated_at = :now
                         WHERE batch_id = :b AND seq = :s
                           AND status IN ('Succeeded','Failed','Rejected','Cancelled')""",
                    {"now": utc_now_iso(), "b": batch_id, "s": seq})
                if n > 0:
                    done.append(seq)
            if len(done) > 0:
                self._recount(batch_id)
                self._audit_skip_preview_queued(batch, actor=queued_audit_actor, via="rerun", seqs=done,
                                                now=utc_now_iso())
        return done

    def reset_failed_items(self, batch_id, *, queued_audit_actor=None) -> "int | str":
        # 묘비(Deleting)·일시중단(Pausing·Paused) 원자 가드 -- reset_items_to_queued 와 같은 이유·같은 sentinel.
        # queued_audit_actor(2026-12-09 ssc 이식): 라우트가 넘기면 미리보기 생략 배치에서 같은 트랜잭션에 대기열 감사 행(via
        # rerun_failed -- _audit_skip_preview_queued, 잠근 배치 행으로).
        with self._db.transaction():
            batch, _ = self._lock_items_then_batch(batch_id, with_items=False)
            if batch is not None and batch["status"] in (DELETING, *PAUSE_STATES):
                return batch["status"]
            rows = self._db.query(
                """SELECT seq FROM batch_items WHERE batch_id = :b AND (status = 'Failed' OR status = 'Rejected')
                    ORDER BY seq""", {"b": batch_id})
            for r in rows:
                self.reset_item_to_queued(batch_id, r["seq"])
            if rows:
                self.bump_counts(batch_id, failed=-len(rows))
                self._audit_skip_preview_queued(batch, actor=queued_audit_actor, via="rerun_failed",
                                                seqs=[r["seq"] for r in rows], now=utc_now_iso())
        return len(rows)
