"""요청 삭제(2026-10-08): DB 즉시 삭제 트랜잭션 + 정리 아웃박스(request_purges).

- 왜 한 트랜잭션인가(설계 D1): 종단 요청 삭제는 API 가 원 행을 **한 커밋으로** 지운다. 그래서 목록·상세·잡·로그·
  아티팩트 열람·사용량·지표의 모든 읽기 경로가 그 즉시 일관된다 -- 읽기 경로마다 「삭제 중」 필터를 둘 필요가 없다
  (그런 경로가 열 곳이 넘고, 하나만 빠져도 화면이 거짓을 보인다).
- DB 밖 잔재(k8s Pod·vcjob, 아티팩트 `<base>/<job_id>`)를 찾는 열쇠(job_id·phase_refs·삭제 시점 base)는 원 행과 함께
  사라지지 않게 **같은 트랜잭션에서** request_purges 행으로 옮긴다. 컨트롤러 request-purge 루프가 그 행을 보고 멱등하게
  정리한 뒤 finish 로 지운다(행 = 정리 대기). API 는 FS·k8s 를 전혀 만지지 않는다(설계 D2 -- 비 root 잡의 phase 디렉터리는
  cap 없는 제어면이 지울 수 없고, api 에는 pods RBAC 가 없다).
- 감사(설계 D10): 요청마다 audit_log('request', 'delete', request_id) 1행. 지우는 행들이 가진 감사 가치(누가 언제
  컨펌·취소했나, root 실행 여부·실행 신원)를 상한 있는 스냅숏(_snapshot)으로 영구 테이블에 남긴다 -- events 는 30일
  prune 대상이고 삭제 대상과 같은 키라 감사 장소가 될 수 없다.
- 이벤트는 쓰지 않는다: 이벤트는 업무 트랜잭션 밖 단독 INSERT 가 규약이고(observability.py), 성공 기록은 감사 행이다.
  정리 단계의 이벤트(request_id=NULL)는 컨트롤러 루프가 남긴다.

**배치 단위 삭제**(delete_batch, 2026-10-10): 배치 자식은 개별로는 지우지 않는다(delete_terminal 의
batch_child_not_deletable). 대신 배치 하나 = 자식 요청 **전부**(`requests.batch_id = :b` -- 항목의 request_id 가 아니다:
재실행은 항목의 request_id 를 NULL 로 되돌리므로 옛 자식은 batch_id 로만 찾는다) + batch_items + batches 행을 **한
트랜잭션**으로 지운다 -- 전부 아니면 전무. 자식을 하나씩 커밋하면 그 사이 :rescan·재실행·항목 추가가 배치를 되살려
"일부만 지워진 살아 있는 배치" 가 남는다. 배치 행이 없는 자식 묶음(배치 기록만 지운 BatchesRepository.delete 의 잔재,
dangling)도 같은 메서드로 묶음째 지운다. 잠금 순서는 batch_items → batches → requests(request_id 순) → data_jobs --
오케스트레이터 _record_terminal·reject_queued_item(batch_items → batches)과 planner·요청 삭제(requests → data_jobs)를 둘 다
지키는 방향이다. 역순으로 함께 잠그는 경로를 새로 만들면 교착이다. 회차 경계 → 배치 스케줄 → 회차 이력(2026-11-16)은 맨
끝이다 -- 스케줄 발사·기록(항목 → 배치 → 회차 경계 → 스케줄 → 회차, batches.BATCH_DELETE_TABLES)과 같은 방향. 감사는 자식마다
기존 ('request','delete') 행(스냅숏에 batch_id) + 배치마다 ('batch','delete') 행 1개(_batch_bounded -- 배치 이름·옵션·실행
신원·항목은 다른 어디에도 남지 않는다). 확인 창의 자식 수가 CAS(「자식 수 = 버전」)인데, 회차 보존 정리(아래)가 수를 줄일 수
있어 이제 근사다 -- 정리가 지운 수만큼 새 회차가 같은 수로 생기면 통과할 수 있다(새 회차가 끝나고 조용한 창까지 지나야 하고,
배치 **전체** 삭제를 고른 상황이라 수용 -- 2026-11-19 부터 확인 창이 최대 commit_order 도 CAS 로 보낸다:
expected_max_commit_order).

**동기 경로 / 백그라운드 경로**(2026-11-19 사용자 결정 「배치 단위 삭제 상한 기본 50000개로」 -- delete_batch_auto): 위의 「한
트랜잭션 -- 전부 아니면 전무」는 이제 **동기 경로**(자식 ≤ DMS_BATCH_DELETE_SYNC_MAX_CHILDREN, 기본 500 -- 테스트베드 환산
0.36–0.43초)에만 해당한다. 그보다 큰 배치(상한 DMS_BATCH_DELETE_MAX_CHILDREN, 기본 50000)를 한 트랜잭션으로 지우면 API 단일
커넥션 RLock 을 테스트베드 환산 36–43초 쥐어 readiness 를 3–5회 연속 놓친다(NotReady). 그래서:
  - A단계(batch_delete_check, 트랜잭션 밖 -- 문장마다 RLock): 동기 경로와 같은 순서의 판정(패리티 테스트). 확인 창 미리보기도
    같은 함수.
  - B단계(_begin_batch_delete, 짧은 묘비 트랜잭션 -- 로컬 ~75ms): 상태·수·최대 commit_order CAS·자식 상태·조용한 창 재확인 →
    배치 상태 Deleting(비종단·되돌리기 없음) + batch_deletions 행(이중 표지 -- 배치 행이 없는 dangling 묶음도) + 회차 경계·
    스케줄·회차 이력 삭제(스케줄 발사·회차 보존 정리가 저절로 멈춘다) + ('batch','delete_start') 감사.
  - 컨트롤러 batch-delete 루프(batch_deleter.py)가 delete_batch_chunk(자식 ≤ DELETE_CHUNK = 한 트랜잭션, 잠근 행으로 전부
    재판정, _purge_locked(per_request_audit=False, purge_group=batch_id), 청크마다 ('batch','delete_chunk') 요약 감사 1행) →
    finish_batch_delete(항목·배치·묘비·꼬리 DELETE + ('batch','delete') 배치 스냅숏)로 끝낸다. 커서·백오프·막힘 사유는 묘비 행에
    영속한다(컨트롤러가 죽거나 바뀌어도 이어서 끝난다). 막히면 지우지 않고 「삭제 지연」(defer_batch_delete -- fail-closed).
  - 묘비 뒤 되살림 경로(항목 추가·수정·삭제·교체·재실행·메타·실행 설정·rescan·스케줄 무장·기록 삭제)는 상태 CAS 와 409
    batch_deleting(저장소 원자 가드 포함)으로 막힌다. 그 1–2분 동안 남은 자식이 목록·사용량에 보이며 줄어든다(읽기 경로의 일시
    불일치 -- 원래의 「한 커밋 일관성」을 이 경로에서는 포기했다, BACKLOG).
  잠금 순서는 하나다: batch_items → batches → batch_deletions → requests(request_id 순) → data_jobs → batch_rounds →
  batch_schedules → batch_schedule_runs. 감사는 백그라운드 경로에서 자식별 32 KiB 스냅숏 대신 청크 요약이다(자식 5만이면 자식별
  행 ~70MB·감사 화면 1000쪽 -- 자식별로 되돌리려면 delete_batch_chunk 의 per_request_audit=True 한 줄).

**회차 보존 정리**(prune_round_children, 2026-11-16 사용자 결정 「스케줄 배치는 최근 K회차만」(기본 10) -- batch_round_prune.py): 컨트롤러
루프가 고른 경계(commit_order ≤ upto) 이하의 종단 자식을 청크(≤ 100)마다 한 트랜잭션으로 같은 몸통(_purge_locked,
per_request_audit=False)에 맡긴다 -- 셋째 호출자. 잠금 순서 requests(request_id 순) → data_jobs → batch_schedules(맨 끝, 카운터)
-- 배치 단위 삭제와 같은 방향이고 batch_items·batches·batch_rounds 는 잠그지 않는다. 감사는 자식별 행 대신 청크마다
('batch','prune_rounds', batch_id) 1행(actor system:batch-scheduler, 자식별 최소 기록 -- _prune_bounded).

**결과 파일 자동 만료**(kind 'expiry', 2026-10-26 -- 사용자 결정 「파일만 만료하고 행은 남김」, artifact_expiry 루프): 같은
아웃박스·같은 정리 루프(k8s → files → purging, 전역 purge 파드 하나)를 쓰되 **원 요청·잡 행은 지우지 않는다**.
expire_artifacts 가 한 트랜잭션에서 잡에 artifacts_expired_at 을 찍고(열람 API 가 그 즉시 410) kind 'expiry' 행을 넣는다.
요청 삭제 행과 거꾸로, 루프의 안전 확인은 「원 행이 없다」가 아니라 「잡이 그대로 있고 종단이며 만료 표시가 있다」
(invalid_expiry_targets -- DB 복원으로 표시가 사라졌으면 파일을 건드리지 않는다)이고, 끝(finish_expiry)은 아웃박스 행만
지운다(scrub 없음). 만료 정리 중인 요청을 삭제하면 _enqueue 가 그 행을 요청 삭제 행으로 바꾼다(kind NULL -- 잡 열쇠
합집합·단계 처음부터). 아웃박스 PK 가 request_id 라 요청 하나에 행 하나다.

**삭제 목록이 곧 일관성의 전부다** -- 저장소 전체에 FK 가 0건이라, request_id·job_id 를 담는 테이블을 새로 만들고 여기
(PURGED_TABLES·_purge_locked·finish)에 넣지 않으면 그 행은 조용히 고아가 된다. tests/test_repo_request_purges.py 가
스키마의 request_id/job_id/entity_id 컬럼 전수를 열거해 PURGED_TABLES ∪ PURGE_EXEMPT_TABLES 와 대조한다.
"""
import re

from ..config import BATCH_DELETE_MAX_CHILDREN_CEILING
from ..db import Database, dump_json, iso_plus, load_json, utc_now_iso
from ..domain import TERMINAL_DATA_JOB_STATES, TERMINAL_REQUEST_STATES, DataJobState
from .batches import DELETING, _audit_schedule_delete
from .requests import batch_match

# 요청을 지울 때 그 요청·잡·plan 을 가리키는 행을 지우는 테이블(_purge_locked -- delete_terminal·delete_batch 공용 몸통 --
# 이 전부 DELETE 한다).
PURGED_TABLES = ("requests", "results", "plans", "data_jobs", "state_transitions", "events",
                 "scan_report_digests")
# 요청·잡 id 를 담지만 지우지 않는 테이블 -- 명시 허용 목록:
#   batch_items    단건 삭제(delete_terminal)는 항목이 가리키는 요청을 거부한다(batch_child_not_deletable). 배치 단위
#                  삭제(delete_batch)는 batch_id 로 배치째(자식 요청과 함께) 지운다 -- request_id 로 지우는 행이 아니다.
#   audit_log      감사는 보존한다(target_key 문자열). 삭제 기록 자신도 여기 남는다.
#   request_purges 이 저장소의 아웃박스 -- 정리가 끝나면 finish 가 지운다.
#   purged_jobs    아웃박스의 곁 표(지운 잡의 경로 -- _purge_locked 가 넣는다) -- 역시 finish 가 지운다.
PURGE_EXEMPT_TABLES = ("batch_items", "audit_log", "request_purges", "purged_jobs")

# 상태 문자열 집합 비교 -- DB 가 신뢰 경계라 열거형 변환(ValueError)을 거치지 않는다. 집합 밖 = 비종단(fail-closed).
_TERMINAL_REQ = frozenset(s.value for s in TERMINAL_REQUEST_STATES)
_TERMINAL_JOB = frozenset(s.value for s in TERMINAL_DATA_JOB_STATES)
# 지울 수 있는 배치 상태 = routes_batches._TERMINAL_BATCH 의 거울(테스트가 동일성을 고정한다). 집합 밖(Previewing·
# PreviewReady·Running·모르는 값) = 거부.
_TERMINAL_BATCH = ("Completed", "Cancelled")

# 배치 단위 삭제의 크기 상한(2026-11-19 사용자 결정 「배치 단위 삭제 상한 기본 50000개로」 -- 모듈 docstring 「동기 경로 /
# 백그라운드 경로」). API 는 프로세스 하나·커넥션 하나라 트랜잭션 동안 DB RLock 이 /readyz 를 포함한 모든 요청을 멈춘다(db.py).
#   자식 상한: 설정 키 DMS_BATCH_DELETE_MAX_CHILDREN(기본 50000, 1–MAX_BATCH_DELETE_CHILDREN_CEILING -- settings.
#         batch_delete_max_children, 라우트가 cap 으로 넘긴다). 모듈 상수를 두지 않는다(설정과 갈린다). 역사: 2026-10-26 1000 →
#         2000, 2026-11-16 → 5000(한 트랜잭션 -- 5000 = 테스트베드 환산 ~3.5–4초), 2026-11-19 → 50000(청크 삭제로 바꿔서 -- 한
#         트랜잭션이면 테스트베드 환산 36–43초·RSS +674MiB 라 readiness 를 3–5회 연속 놓친다).
#   동기 문턱: DMS_BATCH_DELETE_SYNC_MAX_CHILDREN(기본 500, 0–1000) 이하만 API 한 트랜잭션(로컬 0.21–0.24초 · 테스트베드 환산
#         0.36–0.43초). 넘으면 묘비(짧은 트랜잭션) + 컨트롤러 batch-delete 루프가 DELETE_CHUNK 개씩.
#   항목: 자식이 적어도 항목은 많을 수 있다(큰 CSV 배치를 일찍 취소). 묘비·동기 경로가 항목을 잠그고 마무리가 감사 스냅숏으로
#         직렬화한다 -- 10000 그대로(MAX_CSV_ROWS 와 같다). 넘으면 batch_delete_too_many_items.
#   호출당 자식 합(MAX_DELETE_CALL_CHILDREN): 고른 배치의 확인 창 자식 수 합(동기·백그라운드 모두) -- 묘비 판정의 총비용을 묶는다.
#         불변식 CEILING ≤ 이 값(배치 하나는 늘 예산 안 -- within_call_budget 의 첫 배치 규칙). 넘는 배치는 batch_delete_call_budget.
#   동기 합(SYNC_CALL_FACTOR × 문턱): 한 호출의 동기 경로 자식 합 상한 -- HTTP 응답 시간을 묶는다. 넘는 작은 배치는 거절하지 않고
#         백그라운드로 보낸다(라우트).
# 목록 API 의 배치 요약(BatchesRepository.list_summaries)은 min(BATCH_LIST_COUNT_CAP, cap) 에서 세기를 멈춘다(3초 폴링 비용 --
# 큰 배치 하나 cap 50000 이면 폴링당 PG 190–197ms). 정확한 수는 확인 창의 미리보기(batch_delete_check)가 센다. 포탈은 상한을 서버
# 값으로만 보인다(routes_request_purge.delete_limits -- tests/test_batch_delete_limits_mirror.py 가 거울이 없음을 본다).
MAX_BATCH_DELETE_CHILDREN_CEILING = BATCH_DELETE_MAX_CHILDREN_CEILING
MAX_BATCH_DELETE_ITEMS = 10000
MAX_DELETE_CALL_CHILDREN = 100000
SYNC_CALL_FACTOR = 2
BATCH_LIST_COUNT_CAP = 5000
# 백그라운드 청크 크기 -- 청크 요약 감사 1행이 자식별 최소 기록까지 32 KiB 안에 담는 크기(측정 25.5 KB, 설계 §2.2). 청크 하나 =
# 한 트랜잭션(컨트롤러 커넥션 -- API RLock 과 무관, 로컬 ~14ms · 테스트베드 환산 ~45ms).
DELETE_CHUNK = 100
# 청크 고르기의 창·호출당 훑기 예산(_prune_pick 과 같은 이유 -- 막힌 자식이 앞에 쌓여도 비용이 묶인다).
DELETE_PICK_WINDOW = 500
DELETE_PICK_SCAN_BUDGET = 5000
# 한 HTTP 호출 안 배치 트랜잭션 사이의 양보(초) -- 단일 코어에서도 다른 요청(/readyz)이 RLock 을 얻게(설계 §2.2: 쉼 1ms 면 대기 =
# 트랜잭션 1개, 쉼 0 이면 2개).
RLOCK_YIELD_SECONDS = 0.002
# 백그라운드 삭제 막힘의 백오프(초) -- min(15·2^attempts, BACKOFF_CAP_SECONDS).
DELETE_BACKOFF_BASE_SECONDS = 15
# 청크 감사의 executor(actor 는 시작한 세션 관리자다 -- 누가 지웠나는 사람이고, 무엇이 실행했나는 이 값).
BATCH_DELETE_EXECUTOR = "system:batch-delete"
# 묘비 상태(batches.DELETING 과 같은 값).
_DELETING = DELETING


# 상한 사유 -- 거부 응답에 {limit, count, count_at_least} 를 싣는 코드(포탈 blockText 가 숫자를 끼운다).
LIMIT_REASONS = ("batch_delete_too_large", "batch_delete_too_many_items")


def list_count_cap(cap) -> int:
    """목록·폴링 요약의 세기 상한 = min(BATCH_LIST_COUNT_CAP, cap) -- cap 을 그보다 낮게 설정하면 목록이 「상한 초과」를 정확히 안다."""
    return min(BATCH_LIST_COUNT_CAP, int(cap))


# 회차 보존 정리 고르기(_prune_pick, 2026-11-16 검증 지적): 경계 이하 자식을 인덱스 순서로 창(PRUNE_PICK_WINDOW)만큼 잘라 그
# 안에서만 판정하고, 한 호출은 PRUNE_PICK_SCAN_BUDGET 행까지만 훑는다(넘으면 커서를 돌려 다음 호출이 이어서) -- 청크 비용을 남은
# 정리 대기량이 아니라 이 두 수에 묶는다. 판정 1행 ≈ 4µs(로컬 PG16)라 최악(앞이 전부 막힘)도 호출당 ~20ms.
PRUNE_PICK_WINDOW = 500
PRUNE_PICK_SCAN_BUDGET = 5000


def within_call_budget(selections, budget=None):
    """[(batch_id, expected)] → (take, rest): 앞에서부터 expected 합이 budget(기본 = 호출 시점의 MAX_DELETE_CALL_CHILDREN)
    이하인 동안 담는다(선택 순서 그대로). 첫 배치는
    늘 담는다 -- 배치 하나는 이미 설정 상한(≤ MAX_BATCH_DELETE_CHILDREN_CEILING ≤ budget)으로 묶이고, 혼자 넘으면 삭제 경로가
    상한·CAS 로 판정한다(포탈 툴바의 미리 판정도 같은 규칙). 한 번 넘으면 그 뒤는 전부 rest 다(뒤의 작은 배치를 끼워 넣어 순서를 바꾸지 않는다 -- 다음 호출이 이어서 지운다).
    expected 를 믿지 않아도 예산이 안전한 이유: 동기 delete_batch 는 인덱스만 읽는 상한 + 1 세기 직후 실제 자식 수가 expected 와
    다르면 **자식을 잠그기 전에** batch_changed 로 끝나고(2026-11-19 일찍 CAS), 묘비(_begin_batch_delete)도 같은 세기로 CAS 를
    본다. 그래서 expected 를 작게 속여 예산에 끼워 넣은 배치가 치르는 값은 배치마다 그 세기(로컬 PG16 5만 ≈ 23ms)뿐이다. bool·음수 같은 변조 값은 0 으로
    세지 않고 budget 으로 센다(fail-closed)."""
    if budget is None:
        budget = MAX_DELETE_CALL_CHILDREN
    take, rest, used = [], [], 0
    for sel in selections:
        n = sel[1]
        n = n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else budget
        if rest or (take and used + n > budget):
            rest.append(sel)
            continue
        take.append(sel)
        used += n
    return take, rest

STAGES = ("k8s", "files", "purging")
BACKOFF_CAP_SECONDS = 900
SNAPSHOT_MAX_BYTES = 32 * 1024
_TRANSITIONS_MAX = 30
_MESSAGE_MAX = 500
_RAW_MAX = 1000
# IN 목록 한 번의 자리표시자 수 상한(scan_digests._CHUNK 와 같은 값).
_CHUNK = 500

# 다행 조회는 diag_logs(행당 최대 64KB)를 싣지 않는다(data_jobs._ROW_COLUMNS_SANS_DIAG 와 같은 이유) -- 스냅숏에도
# 넣지 않으므로 읽을 이유가 없다.
_JOB_COLUMNS = ("job_id, request_id, tool, operation, state, reason_code, storage_name, source_storage, "
                "destination_storage, source, destination, target, worker_pool, files_count, bytes_count, "
                "artifact_uri, phase_refs, created_at, updated_at")
_PURGED_JOB_COLUMNS = ("job_id, request_id, operation, tool, storage_name, target, source_storage, source, "
                       "destination_storage, destination, state, updated_at, exec_unsettled_at")
_ROW_COLUMNS = ("request_id, jobs, artifact_base, stage, outcomes, attempts, last_error, next_attempt_at, "
                "requested_by, requested_at, updated_at, kind, purge_group")
# 아웃박스 행 종류(request_purges.kind): NULL = 요청 삭제(원래 의미), EXPIRY_KIND = 결과 파일 자동 만료(모듈 docstring).
EXPIRY_KIND = "expiry"
EXPIRY_ACTOR = "artifact-expiry"
# 배치 감사 스냅숏의 배치 행 키(_batch_bounded). 변조로 거대해진 값을 접을 때 남기는 골격 키.
_BATCH_KEYS = ("batch_id", "name", "note", "operation", "status", "requester_id", "actor", "owner_username",
               "auth_method", "options", "max_concurrency", "priority", "node_count", "procs_per_node",
               "item_count", "succeeded_count", "failed_count", "preview_round", "created_at", "updated_at")
_BATCH_SKELETON_KEYS = ("batch_id", "name", "operation", "status", "requester_id", "actor", "owner_username",
                        "auth_method", "created_at")
_ID_MAX = 64
# 배치 id 형식(uuid4().hex, BatchesRepository.create -- routes_request_purge._BID_RE 와 같은 모양).
_BATCH_ID_RE = re.compile(r"[0-9a-f]{32}")


class _Lost(Exception):
    """마지막 CAS DELETE(또는 배치 삭제의 배치 행 CAS·유령 자식 재확인)가 졌다 -- 트랜잭션을 롤백시키려고 던진다(밖으로
    새지 않는다)."""


def _skip(*, reason_code) -> dict:
    # reason_code= 키워드 리터럴로만 부른다 -- AST 추출기(tests/test_reason_codes_coverage.py)가 그 자리만 본다.
    return {"deleted": False, "reason": reason_code}


def _batch_skip(*, reason_code, request_id=None, **limit_fields) -> dict:
    """delete_batch 의 거부 -- request_id 는 문제가 된 자식(없으면 None). 키는 늘 있다(화면이 「배치 X: …(작업 abc…)」
    로 붙인다). 단건 _skip 과 나눈 이유: 단건 반환 모양({"deleted","reason"})은 기존 계약이라 키를 늘리지 않는다.
    limit_fields(2026-11-19): 상한 사유(batch_delete_too_large·batch_delete_too_many_items)일 때만 {limit, count, count_at_least}
    -- 포탈이 「삭제 불가 — 작업 N개가 … 상한 M개를 넘습니다」로 숫자를 끼운다(count 를 모르면 None, count_at_least 가 하한)."""
    return {"deleted": False, "reason": reason_code, "request_id": request_id, **limit_fields}


def _limit_fields(limit, *, count=None, count_at_least=None) -> dict:
    return {"limit": limit, "count": count, "count_at_least": count_at_least}


def _valid_count(value) -> "int | None":
    # DB 신뢰 경계: bool 은 int 의 하위형이라 따로 막는다. 음수·정수 아님 = 모름(None).
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _clip(value):
    # 감사 골격용: 변조로 거대해진 문자열 값을 원문 앞부분으로 접는다(증거 보존 + 상한).
    return value[:_RAW_MAX] if isinstance(value, str) else value


def _short_str(value):
    # 정리 감사 자식 기록용(_prune_summary): 문자열만 _ID_MAX 로 접고, 나머지(부재·변조 타입)는 None.
    return value[:_ID_MAX] if isinstance(value, str) else None


def _prune_dest_owner(block):
    """자식 payload dest_owner(k8s_access.direct_dest_owner 블록) → 정리 감사용 {"rule", "owner"?} | None. dict 가 아니면
    None(해당 없음·변조). owner 는 문자열일 때만 키를 둔다(rule "none" 블록엔 owner 가 없다 -- 없는 값을 null 로 지어내지 않는다)."""
    if not isinstance(block, dict):
        return None
    out = {"rule": _short_str(block.get("rule"))}
    if isinstance(block.get("owner"), str):
        out["owner"] = _short_str(block["owner"])
    return out


def _parse(text):
    """DB 의 JSON 텍스트 -- 깨졌으면 None(신뢰 경계: 변조된 한 행이 삭제 트랜잭션 전체를 500 으로 만들지 않게).
    RecursionError: 깊게 중첩된 변조 JSON(`[[[[…`)은 디코더가 재귀 한도에서 던진다 -- 깨진 것과 같다."""
    try:
        return load_json(text)
    except (ValueError, TypeError, RecursionError):
        return None


def _parse_or_raw(text):
    """감사용: 깨진 JSON 은 버리지 않고 원문 앞부분을 남긴다(증거 보존). 정상이면 그대로."""
    try:
        return load_json(text)
    except (ValueError, TypeError, RecursionError):
        return {"unparsed": str(text)[:_RAW_MAX]}


def _lean_item(item) -> dict:
    """배치 감사의 줄인 항목 모양(_batch_bounded 2~4단계): payload 를 빼고, 값이 null 인 request_id·reason_code 키도 뺀다
    -- 대기·취소 항목이 {"seq","status"} 만 남아 32 KiB 안에 몇 배 더 들어간다. 키가 없음 = null(줄였다는 사실은
    truncated 가 말한다). seq·status 는 늘 둔다."""
    out = {"seq": item["seq"], "status": item["status"]}
    for k in ("request_id", "reason_code"):
        if item[k] is not None:
            out[k] = item[k]
    return out


def _fits(snapshot) -> "str | None":
    text = dump_json(snapshot)
    return text if len(text.encode("utf-8")) <= SNAPSHOT_MAX_BYTES else None


def _only_scan_of(req, jobs, storage_name) -> bool:
    """미등록 스토리지 scan 이력 정리(scan_storage=)의 단건 판정: 요청이 scan 이고, 잡이 있으면 잡 전부가 그 스토리지의
    scan, 잡이 없으면(계획 전 거부·취소 -- 지운 스토리지로 낸 scan 은 planner 가 storage_missing 으로 거부한다) payload
    storage 가 그 이름이다. 다른 연산·다른 스토리지가 하나라도 섞이면 False(그 요청은 이 정리의 대상이 아니다). 배치
    판정(_batch_scan_mixed)의 자식 규칙과 같다."""
    if req.get("operation") != "scan":
        return False
    if jobs:
        return all(j["operation"] == "scan" and j["storage_name"] == storage_name for j in jobs)
    return _payload_storage(req.get("payload")) == storage_name


def _payload_storage(text) -> "str | None":
    p = _parse(text)
    return p.get("storage") if isinstance(p, dict) else None


def _batch_scan_mixed(batch, items, reqs, jobs_by_rid, storage_name) -> "tuple[bool, str | None]":
    """배치 판정(scan_storage=): 배치째 지워도 그 스토리지의 scan 기록**만** 사라지는가. (섞임 여부, 문제 자식 id).
    배치 행이 있으면 scan 이어야 하고, 남은 항목 전부의 payload storage 가 그 이름이어야 한다(종단 배치의 항목 교체는 새
    항목끼리만 단일 스토리지를 본다 -- 옛 자식은 X, 지금 항목은 Y 인 배치가 있을 수 있다: 지우면 Y 의 배치 정의가 함께
    사라진다). 자식은 scan 이고, 잡이 있으면 잡 전부가 그 스토리지의 scan, 잡이 없으면(계획 전 거부·취소) payload storage
    가 그 이름이어야 한다. 깨진 payload 는 섞임(fail-closed)."""
    if batch is not None and batch.get("operation") != "scan":
        return True, None
    for it in items:
        if _payload_storage(it["payload"]) != storage_name:
            return True, it.get("request_id")
    for r in reqs:
        jobs = jobs_by_rid.get(r["request_id"], [])
        ok = (r.get("operation") == "scan"
              and (all(j["operation"] == "scan" and j["storage_name"] == storage_name for j in jobs) if jobs
                   else _payload_storage(r["payload"]) == storage_name))
        if not ok:
            return True, r["request_id"]
    return False, None


class RequestPurgesRepository:
    def __init__(self, db: Database):
        self._db = db

    def _lock(self) -> str:
        # claim_steppable·set_phase_ref 관례: PG 만 행 잠금(sqlite 는 단일 커넥션 RLock 이 이미 직렬화한다).
        return " FOR UPDATE" if self._db.dialect == "postgresql" else ""

    def _in(self, sql_template: str, ids, extra: "dict | None" = None) -> int:
        """IN 목록 문장을 _CHUNK 묶음으로 실행하고 영향 행 수 합을 돌려준다. 빈 목록은 no-op(IN () 은 문법 오류)."""
        ids = list(ids)
        total = 0
        for i in range(0, len(ids), _CHUNK):
            names = {f"i{n}": v for n, v in enumerate(ids[i:i + _CHUNK])}
            params = {**(extra or {}), **names}
            total += self._db.execute_count(
                sql_template.format(", ".join(":" + k for k in names)), params)
        return total

    def _query_in(self, sql_template: str, ids, extra: "dict | None" = None) -> list[dict]:
        """_in 의 조회판 -- 묶음마다 SELECT 하고 행을 이어 붙인다(묶음 안의 순서만 SQL 이 정한다). 빈 목록은 []."""
        ids = list(ids)
        rows: list[dict] = []
        for i in range(0, len(ids), _CHUNK):
            names = {f"i{n}": v for n, v in enumerate(ids[i:i + _CHUNK])}
            rows.extend(self._db.query(
                sql_template.format(", ".join(":" + k for k in names)), {**(extra or {}), **names}))
        return rows

    # ---- 삭제(API) ----

    def _storage_registered(self, storage_name) -> bool:
        return self._db.query_one(
            "SELECT 1 AS x FROM storages WHERE storage_name = :n", {"n": storage_name}) is not None

    def scan_storage_selection(self, storage_name) -> dict:
        """미등록 스토리지 scan 이력 정리(2026-10-12)의 대상: 그 스토리지의 scan 요청 전부 -- 그 스토리지의 scan 잡을 가진
        요청(잡 상태 무관: 사용량 분석의 지점인 성공 scan 과 같은 대상의 실패·취소 scan 을 함께) + 잡 없이 끝난 scan 요청
        중 payload storage 가 그 이름인 것(계획 전 거부·취소). rm·sync 는 사용량과 무관해 넣지 않는다.
        반환 {"singles": [request_id, ...](batch_id NULL, 제출 순), "batches": {batch_id: 지금 자식 수}(첫 등장 순)}.

        **판정은 하지 않는다** -- 읽은 순간의 목록일 뿐이다. 삭제는 delete_terminal·delete_batch(scan_storage=)가 잠근
        행으로 미등록·순수성을 다시 판정한다. batch_id 가 배치 id 형식(32 hex)이 아닌 행("" 등 비정상)은 단건 쪽에 둔다 --
        delete_terminal 이 batch_child_not_deletable 로 거부해 그 사실이 응답에 남는다(배치 경로로 보내 지어낸 배치 id 로
        묶지 않는다). data_jobs.storage_name 에는 인덱스가 없다 -- 관리자의 드문 정리라 전체 훑기를 받아들인다."""
        return self._scan_history(storage_name=storage_name).get(storage_name, {"singles": [], "batches": {}})

    def unregistered_scan_history(self) -> dict:
        """등록 목록에 없는 스토리지 이름마다의 scan_storage_selection 모양 + 섞인 배치(mixed_batches: {batch_id: 자식
        수}) -- 사용량 분석의 미등록 스토리지 목록(GET …/unregistered-storages)용. **이름은 그 스토리지의 scan 잡이 있는
        것만** 싣는다(잡 없는 거부 요청만 있는 이름 -- 등록된 적 없는 오타 이름 등 -- 은 사용량 분석에 나온 적이 없다); 그
        이름의 잡 없는 scan 요청은 정리 대상으로 함께 센다. 질의는 이름 수와 무관한 묶음 몇 개다(화면을 열 때마다 돈다 --
        이름마다 전체 훑기를 하지 않는다).

        섞인 배치 = delete_batch(scan_storage=) 가 storage_history_batch_mixed 로 거부할 배치(_batch_scan_mixed 를 잠그지
        않은 행으로 미리 돌린다) -- 목록이 「지울 수 있는 수」를 부풀리지 않게(다른 스토리지 자식이 섞인 배치는 두 이름
        아래에 같은 자식 수로 세어졌다). 진짜 판정은 여전히 삭제 트랜잭션이 한다."""
        hist = self._scan_history(unregistered_only=True)
        bids = [b for h in hist.values() for b in h["batches"]]
        owner = {b: name for name, h in hist.items() for b in h["batches"]}
        mixed = self._mixed_batches(owner) if bids else set()
        for h in hist.values():
            h["mixed_batches"] = {b: n for b, n in h["batches"].items() if b in mixed}
            h["batches"] = {b: n for b, n in h["batches"].items() if b not in mixed}
        return hist

    def _scan_history(self, *, storage_name=None, unregistered_only=False) -> dict:
        """scan_storage_selection·unregistered_scan_history 의 공용 몸통 -- 이름 -> {"singles", "batches"}."""
        params: dict = {}
        where = "j.operation = 'scan' AND j.storage_name IS NOT NULL"
        if storage_name is not None:
            where += " AND j.storage_name = :x"
            params["x"] = storage_name
        if unregistered_only:
            where += " AND NOT EXISTS (SELECT 1 FROM storages s WHERE s.storage_name = j.storage_name)"
        found: list[tuple] = []             # (commit_order, name, request_id, batch_id)
        for r in self._db.query(
                f"""SELECT DISTINCT j.storage_name AS name, r.request_id, r.batch_id, r.commit_order
                    FROM data_jobs j JOIN requests r ON r.request_id = j.request_id WHERE {where}""", params):
            found.append((r["commit_order"], r["name"], r["request_id"], r["batch_id"]))
        # 한 이름을 고를 때(정리 회차)는 잡이 다 지워져도 그 이름의 잡 없는 요청을 계속 찾는다 -- 마지막 잡 보유 요청을
        # 지운 다음 회차가 잡 없는 나머지를 놓치지 않게. 목록(전 이름)은 잡이 있는 이름만(위 docstring).
        names = {storage_name} if storage_name is not None else {f[1] for f in found}
        if names:
            # 잡 없는 scan 요청 -- payload storage 로만 스토리지를 안다(JSON 이라 SQL 로 거르지 않는다: 방언마다 다르다).
            for r in self._db.query(
                    """SELECT r.request_id, r.batch_id, r.commit_order, r.payload FROM requests r
                       WHERE r.operation = 'scan'
                             AND NOT EXISTS (SELECT 1 FROM data_jobs j WHERE j.request_id = r.request_id)"""):
                name = _payload_storage(r["payload"])
                if name in names:
                    found.append((r["commit_order"], name, r["request_id"], r["batch_id"]))
        found.sort(key=lambda f: (f[0], f[2]))
        out: dict = {}
        for _, name, rid, b in found:
            h = out.setdefault(name, {"singles": [], "batches": {}})
            if isinstance(b, str) and _BATCH_ID_RE.fullmatch(b):
                h["batches"].setdefault(b, 0)
            else:
                h["singles"].append(rid)
        counts = {r["batch_id"]: int(r["n"]) for r in self._query_in(
            "SELECT batch_id, COUNT(*) AS n FROM requests WHERE batch_id IN ({}) GROUP BY batch_id",
            [b for h in out.values() for b in h["batches"]])}
        for h in out.values():
            h["batches"] = {b: counts.get(b, 0) for b in h["batches"]}
        return out

    def _mixed_batches(self, owner: dict) -> set:
        """owner(batch_id -> 그 배치를 고른 스토리지 이름) 중 _batch_scan_mixed 가 섞였다고 할 배치 -- 잠그지 않은 읽기
        (목록 표시용 예측). 배치 행·항목·자식·잡을 묶음 질의로 읽는다."""
        bids = list(owner)
        batches = {r["batch_id"]: r for r in self._query_in(
            "SELECT batch_id, operation FROM batches WHERE batch_id IN ({})", bids)}
        items: dict = {}
        for r in self._query_in("SELECT batch_id, request_id, payload FROM batch_items WHERE batch_id IN ({})", bids):
            items.setdefault(r["batch_id"], []).append(r)
        kids: dict = {}
        for r in self._query_in(
                "SELECT batch_id, request_id, operation, payload FROM requests WHERE batch_id IN ({})", bids):
            kids.setdefault(r["batch_id"], []).append(r)
        jobs_by_rid: dict = {}
        for j in self._query_in("SELECT request_id, operation, storage_name FROM data_jobs WHERE request_id IN ({})",
                                [k["request_id"] for ks in kids.values() for k in ks]):
            jobs_by_rid.setdefault(j["request_id"], []).append(j)
        return {b for b in bids
                if _batch_scan_mixed(batches.get(b), items.get(b, []), kids.get(b, []), jobs_by_rid, owner[b])[0]}

    def audit_scan_history_purge(self, storage_name, *, actor, summary, now=None) -> None:
        """미등록 스토리지 정리 한 회차의 묶음 감사 1행(누가 어느 스토리지를 정리했나). 지운 요청·배치마다의 감사
        ('request'·'batch', 'delete')는 _purge_locked·delete_batch 가 이미 남긴다 -- 이 행은 그것들을 「스토리지 정리」로
        묶는 색인이다. mutation_class 를 'storage' 로 두지 않는다: StoragesRepository.last_known_config 가 그 부류의 최근
        행을 스토리지 설정으로 읽는다. summary 는 회차 상한(단건 200·배치 10)으로 이미 작다 -- 그래도 32 KiB 를 넘으면
        id 목록을 빼고 수만 남긴다."""
        text = _fits(summary)
        if text is None:
            text = dump_json({k: v for k, v in summary.items() if not isinstance(v, list)} | {"truncated": True})
        self._db.execute(
            """INSERT INTO audit_log (mutation_class, operation, target_key, actor, before_state, after_state, at)
               VALUES ('storage_history', 'purge', :k, :actor, :b, NULL, :at)""",
            {"k": storage_name, "actor": actor, "b": text, "at": now or utc_now_iso()})

    def delete_terminal(self, request_id, *, actor, artifact_base, quiet_seconds, now=None,
                        scan_storage=None) -> dict:
        """종단 요청 1건을 한 트랜잭션으로 지운다. 반환 {"deleted": True, "job_ids": [...]} 또는
        {"deleted": False, "reason": <사유 코드>}(판정 순서 = 화면 문구 순서, 첫 해당).

        게이트(전부 트랜잭션 안에서 잠근 행으로 판정):
          request_not_found          행 없음(동시에 다른 관리자가 먼저 지운 경우 포함)
          batch_child_not_deletable  batch_id 가 NULL 이 아니거나("" 포함 -- truthy 검사 금지) batch_items 가 가리킴.
                                     배치 자식을 지우면 오케스트레이터가 영구 정체하고 배치 취소가 깨진다(설계 §6.4)
          request_not_deletable      요청 비종단, 또는 마지막 CAS DELETE 패배
          request_job_active         요청은 종단인데 비종단 잡이 있다(취소↔planner 경합 잔재·고아 화해 창). 잡이 아직
                                     돌거나 곧 제출될 수 있어 지우면 실행이 고아가 된다
          request_recently_finished  요청·잡의 마지막 갱신이 조용한 창(quiet_seconds) 안 -- 오래된 stepper·planner
                                     스냅숏과 종료 중 파드에 대한 심층 방어(구조적 보강은 set_phase_ref·
                                     create_plan_and_job 이 한다)

        트랜잭션을 이 메서드가 소유한다(Database.transaction 은 중첩되지 않는다) -- 안에서 다른 저장소의 트랜잭션 소유
        메서드를 부르지 않고 원시 SQL 만 쓴다. 게이트 뒤의 삭제·아웃박스·감사 몸통은 트랜잭션을 열지 않는 집합 코어
        _purge_locked 로 뽑아 배치 단위 삭제(delete_batch)와 같이 쓴다 -- 삭제 문장을 두 벌로 두면 PURGED_TABLES 와
        어긋난다. 잠금 순서는 requests → data_jobs: 다른 경로는 두 테이블을 한 트랜잭션에서 함께 잠그지 않거나(stepper
        set_job_state·set_phase_ref 는 data_jobs 만, finalize_from_job 은 requests 만) 같은 방향이라(planner
        create_plan_and_job) 교착이 없다.

        artifact_base 는 삭제 시점 strip_scheme(resolve_artifact_base) -- None 은 「모름」(정리 루프가 파일 단계를
        보류한다). 빈 문자열을 넘기지 말 것(라우트가 None 으로 접는다).

        scan_storage(선택, 미등록 스토리지 scan 이력 정리 2026-10-12): 주면 같은 트랜잭션 안에서 두 판정을 더한다 --
          storage_registered         그 이름이 지금 storages 에 있다(정리 대상을 고른 뒤 같은 이름으로 다시 등록됨 --
                                     등록된 스토리지의 이력은 이 경로로 지우지 않는다)
          storage_history_mismatch   요청이 scan 이 아니거나 잡이 없거나 잡 하나라도 그 스토리지의 scan 이 아니다
        나머지 게이트·삭제 몸통은 그대로다(일반 작업 삭제와 같은 감사·아웃박스)."""
        now = now or utc_now_iso()
        lock = self._lock()
        try:
            with self._db.transaction():
                req = self._db.query_one(
                    f"SELECT * FROM requests WHERE request_id = :r{lock}", {"r": request_id})
                if req is None:
                    return _skip(reason_code="request_not_found")
                if scan_storage is not None and self._storage_registered(scan_storage):
                    return _skip(reason_code="storage_registered")
                if req["batch_id"] is not None:
                    return _skip(reason_code="batch_child_not_deletable")
                if self._db.query_one(
                        "SELECT 1 AS x FROM batch_items WHERE request_id = :r LIMIT 1", {"r": request_id}):
                    # batch_id 는 NULL 인데 항목이 가리킨다 = 비정상 DB -- 지우지 않는다(fail-closed).
                    return _skip(reason_code="batch_child_not_deletable")
                if req["state"] not in _TERMINAL_REQ:
                    return _skip(reason_code="request_not_deletable")
                jobs = self._db.query(
                    f"SELECT {_JOB_COLUMNS} FROM data_jobs WHERE request_id = :r "
                    f"ORDER BY created_at, job_id{lock}", {"r": request_id})
                if scan_storage is not None and not _only_scan_of(req, jobs, scan_storage):
                    return _skip(reason_code="storage_history_mismatch")
                if any(j["state"] not in _TERMINAL_JOB for j in jobs):
                    return _skip(reason_code="request_job_active")
                if self._recently_touched(req, jobs, now=now, quiet_seconds=quiet_seconds):
                    return _skip(reason_code="request_recently_finished")
                job_ids = self._purge_locked([req], {request_id: jobs}, actor=actor,
                                             artifact_base=artifact_base, now=now, batch_id=None)
        except _Lost:
            # 경합 패배 -- 조용한 성공으로 보고하지 않는다(그 사이 상태가 바뀌었거나 다른 관리자가 지웠다).
            return _skip(reason_code="request_not_deletable")
        return {"deleted": True, "job_ids": job_ids}

    def _purge_locked(self, reqs, jobs_by_rid, *, actor, artifact_base, now, batch_id,
                      per_request_audit: bool = True, purge_group=None) -> list[str]:
        """reqs(이미 잠그고 게이트를 통과한 요청 행들, request_id 순)와 그 잡들을 지운다. 반환 = 지운 job_id 전부(reqs
        순서, 요청 안에선 jobs_by_rid 의 순서). batch_id None = 단건 경로(CAS 에 batch_id IS NULL), 문자열 = 배치 경로
        (CAS 에 batch_id = :bid -- 그 배치의 자식만).

        **트랜잭션을 열지 않는다** -- delete_terminal·delete_batch·prune_round_children 이 소유한다(Database.transaction 은
        중첩되지 않는다). 순서: 감사 스냅숏(지우기 전에 읽는다) → 집합 DELETE(_in 묶음) → 자식마다 events(감사의
        events_deleted 를 정확히 남기려고 자식마다) → 마지막 CAS DELETE(합이 len(reqs) 가 아니면 _Lost -- 잠금이 없는 sqlite
        경로와 잠금 누락에 대한 이중 가드, 진 쪽은 전부 롤백) → 자식마다 정리 아웃박스 행 + 감사 행.

        per_request_audit=False(회차 보존 정리 -- prune_round_children 만, 2026-11-16): 자식별 스냅숏(_snapshot -- 자식당 읽기
        3개)과 ('request','delete') 감사 행을 남기지 않고, events 는 묶음으로 지운다(events_deleted 를 셀 필요가 없다). 감사는
        호출자가 청크마다 ('batch','prune_rounds') 요약 1행으로 남긴다. **같은 것**: PURGED_TABLES 삭제 집합·순서, requests
        CAS·_Lost, 정리 아웃박스 _enqueue -- 삭제 목록을 두 벌로 두지 않는다. 배치 청크 삭제(delete_batch_chunk, 2026-11-19)가
        넷째 호출자다(per_request_audit=False, purge_group=batch_id -- 정리 레인)."""
        rids = [r["request_id"] for r in reqs]
        plan_ids = [r["plan_id"] for r in self._query_in(
            "SELECT plan_id FROM plans WHERE request_id IN ({})", rids)]
        job_ids = [j["job_id"] for rid in rids for j in jobs_by_rid.get(rid, [])]
        snapshots = ({r["request_id"]: self._snapshot(r, jobs_by_rid.get(r["request_id"], [])) for r in reqs}
                     if per_request_audit else {})
        for kind, ids in (("data_job", job_ids), ("plan", plan_ids), ("request", rids)):
            self._in("DELETE FROM state_transitions WHERE entity_kind = :k AND entity_id IN ({})",
                     ids, {"k": kind})
        self._in("DELETE FROM scan_report_digests WHERE job_id IN ({})", job_ids)
        # 성공 아닌 잡은 종단이어도 그 실행이 클러스터에 남아 있을 수 있다 -- 겹치는 새 작업이 기다리게 경로를 남긴다(ended_overlapping). 성공한 잡도
        # 답 없이 끊긴 create 가 앞서 있었으면 남긴다: 끝난 vcjob 이 이름을 쥐고 있는 동안은 409 로 막히지만, 지우면 그것이 새로 뜬다.
        self._in(f"INSERT INTO purged_jobs ({_PURGED_JOB_COLUMNS}) SELECT {_PURGED_JOB_COLUMNS} FROM data_jobs "
                 "WHERE request_id IN ({}) AND (state <> :ok OR exec_unsettled_at IS NOT NULL) ON CONFLICT (job_id) DO NOTHING", rids,
                 {"ok": DataJobState.SUCCEEDED.value})
        self._in("DELETE FROM data_jobs WHERE request_id IN ({})", rids)
        self._in("DELETE FROM plans WHERE request_id IN ({})", rids)
        self._in("DELETE FROM results WHERE request_id IN ({})", rids)
        if per_request_audit:
            for rid in rids:
                snapshots[rid]["events_deleted"] = self._db.execute_count(
                    "DELETE FROM events WHERE request_id = :r", {"r": rid})
        else:
            self._in("DELETE FROM events WHERE request_id IN ({})", rids)
        states = sorted(_TERMINAL_REQ)
        params = {f"s{i}": s for i, s in enumerate(states)}
        if batch_id is None:
            owner = "batch_id IS NULL"
        else:
            owner = "batch_id = :bid"
            params["bid"] = batch_id
        removed = self._in(
            "DELETE FROM requests WHERE request_id IN ({}) AND " + owner + " AND state IN ("
            + ", ".join(f":s{i}" for i in range(len(states))) + ")", rids, params)
        if removed != len(reqs):
            raise _Lost()
        # 이미 있는 아웃박스 행(DB 복원으로 되살아난 요청을 다시 지움 -- _enqueue)은 **묶음마다 한 번** 읽는다. 자식마다
        # 한 번씩 읽으면 PG 가 그 문장을 자동 준비(prepare)한 뒤 대개 비어 있는 테이블의 통계로 고른 일반 계획(Seq Scan)을
        # 재사용해, 같은 트랜잭션이 방금 넣은 행과 아직 정리되지 않은 이전 삭제의 행 전부를 자식마다 훑었다 -- 1000자식
        # 배치 연속 10건에서 아웃박스 조회만 57ms → 448ms 로 늘어 RLock 을 쥐는 시간을 키웠다(2026-10-10 검증 지적).
        old_rows = {r["request_id"]: r for r in self._query_in(
            "SELECT request_id, jobs FROM request_purges WHERE request_id IN ({})" + self._lock(), rids)}
        for req in reqs:
            rid = req["request_id"]
            jobs = jobs_by_rid.get(rid, [])
            self._enqueue(rid, [self._outbox_job(j) for j in jobs], old=old_rows.get(rid),
                          artifact_base=artifact_base, actor=actor, now=now, purge_group=purge_group)
            if not per_request_audit:
                continue
            self._db.execute(
                """INSERT INTO audit_log (mutation_class, operation, target_key, actor,
                       before_state, after_state, at)
                   VALUES ('request', 'delete', :r, :actor, :b, NULL, :at)""",
                {"r": rid, "actor": actor, "b": self._bounded(snapshots[rid], req, jobs), "at": now})
        return job_ids

    def delete_batch(self, batch_id, *, expected_request_count, actor, artifact_base, quiet_seconds,
                     max_children, max_items=MAX_BATCH_DELETE_ITEMS, now=None, scan_storage=None,
                     expected_max_commit_order=None) -> dict:
        """배치 하나(또는 배치 행이 없는 자식 묶음 -- dangling)를 한 트랜잭션으로 지운다(모듈 docstring 「배치 단위
        삭제」). 반환 {"deleted": True, "request_ids": [...], "job_ids": [...], "dangling": bool} 또는
        {"deleted": False, "reason": <사유>, "request_id": <문제 자식 id | None>}.

        **동기 경로**(2026-11-19): 라우트(delete_batch_auto)는 확인 창 수 ≤ 동기 문턱(DMS_BATCH_DELETE_SYNC_MAX_CHILDREN, 기본
        500)인 배치만 이 메서드로 보낸다 -- 실제 수가 다르면 아래 CAS 가 batch_changed 로 끝나므로 이 메서드가 문턱을 넘는 배치를
        지우는 일은 구조적으로 없다. 더 큰 배치는 묘비 + 컨트롤러 청크(_begin_batch_delete·delete_batch_chunk).

        판정(전부 트랜잭션 안에서 잠근 행으로, 첫 해당이 사유 -- 순서가 곧 화면 문구 순서이고 A단계 batch_delete_check·B단계
        _begin_batch_delete 와 같다 -- 패리티 테스트가 고정한다):
          batch_deleting             묘비가 섰다(상태 Deleting 또는 batch_deletions 행 -- 진입점이 먼저 거르므로 경합 그물,
                                     진입점이 「이미 삭제 중」(already)으로 접는다)
          batch_not_deletable        배치 행이 있는데 상태가 Completed/Cancelled 밖(Previewing·PreviewReady·Running·
                                     모르는 값)
          batch_not_found            배치 행도 자식도 남은 항목도 없다
          batch_delete_too_large     자식 > max_children(설정 상한 -- limit·count_at_least 를 싣는다)
          batch_delete_too_many_items 항목 > max_items(2026-11-19 사유를 갈랐다 -- limit·count|count_at_least)
          batch_changed              자식 수 != expected_request_count(확인 창이 본 수 -- 자식 수가 버전이다), 최대
                                     commit_order != expected_max_commit_order(주면 -- 2026-11-19 BACKLOG 「최대 commit_order
                                     CAS 강화안」 해소: 회차 보존 정리가 지운 수만큼 새 회차가 생긴 배치를 「본 것」으로 통과시키지
                                     않는다), 또는 마지막 CAS·유령 자식 재확인 패배. 세기 직후 **자식을 잠그기 전에** 본다(일찍
                                     CAS -- expected 를 작게 속인 5만 배치가 자식 전부를 SELECT * FOR UPDATE 로 잠그지 못하게)
          batch_child_shared         자식을 **다른** 배치의 항목이 가리킨다(비정상 DB -- fail-closed). 단건 경로의
                                     batch_child_not_deletable(「배치 단위로 선택해 삭제하세요」)을 쓰지 않는다 -- 이미
                                     배치 단위로 고른 사람에게 같은 말을 돌려주게 된다(2026-10-11 검증 지적). 처방은 그
                                     항목을 가진 다른 배치를 먼저 지우는 것이다
          request_not_deletable      비종단 자식(배치는 종단인데 자식이 살아 있는 cancel 경합 잔재 등)
          request_job_active         종단 자식의 비종단 잡
          request_recently_finished  자식·잡의 갱신이 조용한 창 안. batches.updated_at 에는 걸지 않는다 -- 이름·메모만
                                     고쳐도 바뀌어 「방금 이름 바꾼 배치는 삭제 불가」가 된다
        자식 수준 판정(마지막 셋)은 범주마다 자식 전체를 먼저 보고 다음 범주로 넘어간다. 문제 자식 id 를 함께 돌려준다.

        **배치 행도 자식도 없이 항목만 남은 묶음**(옛 add_item·replace_items 경합의 잔재, 롤링 업데이트 겹침 동안 옛 API
        파드의 add_item -- 2026-10-11 검증 지적)도 지운다: 예전엔 batch_not_found 라 그 항목을 지울 길이 없었고, 그 항목이
        단건 요청을 가리키면 그 요청의 단건 삭제까지 batch_child_not_deletable 로 영영 막혔다. 자식이 0 이므로
        expected_request_count 는 0 이어야 하고, 감사 행(dangling, child_count 0)이 지운 항목을 남긴다.

        **상한 판정은 상한 + 1 행까지만 읽고 한다**(2026-10-11 검증 지적): 예전엔 항목·자식을 전부 잠그고 읽은 뒤에야
        batch_delete_too_large 를 냈다 -- 자식 2만 배치를 거절하는 데만 2만 행을 읽고 잠가(PG 74ms) 그동안 API 전체(RLock)와
        그 자식들을 만지는 planner·finalize 가 기다렸다. 그래서 항목은 `ORDER BY seq LIMIT max_items + 1` 로 잠그고(PK
        (batch_id, seq) 순서 그대로), 자식은 전부 잠그기 **전에** 인덱스만 읽는 `LIMIT max_children + 1` 세기로 거른다.
        상한 안의 배치는 LIMIT 에 닿지 않으니 전부 잠긴다(의미 그대로). 세기와 잠금 사이에 자식이 늘어 상한을 넘는 경합은
        잠금 조회의 같은 LIMIT 와 그 뒤의 len 검사가 다시 잡는다. 판정 순서(배치 상태 → 없음 → 상한 → …)는 그대로다 --
        상한을 넘으면 자식·항목이 0 이 아니라 batch_not_found 일 수 없다.

        잠금 순서 batch_items → batches → requests → data_jobs(모듈 docstring). 항목을 먼저 쥐므로 그 사이 오케스트레이터
        _materialize 의 claim UPDATE 는 기다렸다가 0행(지운 항목) → _ClaimLost 로 자식 INSERT 까지 롤백된다 -- 지운 배치의
        자식은 다시 생기지 않는다. 마지막의 유령 재확인(SELECT … WHERE batch_id = :b)은 PG READ COMMITTED 의 FOR UPDATE 가
        동시에 INSERT 된 행을 보지 못하는 틈을 문장마다 새 스냅숏으로 막는다. 종단 배치에 Queued 항목이 남은 것은 정상
        모양이라(항목 수정·CSV 교체는 종단 배치를 되살리지 않는다) 항목 상태 게이트는 두지 않는다 -- 그런 항목엔 자식이
        없다.

        scan_storage(선택, 미등록 스토리지 scan 이력 정리 2026-10-12): 주면 판정 둘을 더한다 -- 배치 상태 다음에
        storage_registered(그 이름이 지금 등록돼 있다), 잡을 잠근 뒤 storage_history_batch_mixed(배치 행·남은 항목·자식·잡
        중 하나라도 그 스토리지의 scan 이 아니다 -- _batch_scan_mixed. 문제 자식 id 를 함께). 이 경로의
        expected_request_count 는 사용자가 본 수가 아니라 라우트가 직전에 센 수다 -- 「본 것만 지운다」는 CAS 의 몫을 순수성
        판정이 대신한다(섞이지 않은 배치는 지워도 그 스토리지의 scan 기록만 사라진다)."""
        now = now or utc_now_iso()
        lock = self._lock()
        try:
            with self._db.transaction():
                # 상한 + 1 까지만 -- 넘으면 아래에서 batch_delete_too_many_items(위 docstring 「상한 판정」).
                items = self._db.query(
                    "SELECT seq, status, request_id, reason_code, payload, created_at, updated_at "
                    f"FROM batch_items WHERE batch_id = :b ORDER BY seq LIMIT :ni{lock}",
                    {"b": batch_id, "ni": int(max_items) + 1})
                batch = self._db.query_one(f"SELECT * FROM batches WHERE batch_id = :b{lock}", {"b": batch_id})
                if batch is not None and batch["status"] == _DELETING:
                    return _batch_skip(reason_code="batch_deleting")
                if batch is not None and batch["status"] not in _TERMINAL_BATCH:
                    return _batch_skip(reason_code="batch_not_deletable")
                # 묘비 행(배치 행이 없는 dangling 묶음의 묘비 포함) -- 잠금 순서 항목 → 배치 → 묘비(BATCH_DELETE_TABLES).
                if self._db.query_one(f"SELECT 1 AS x FROM batch_deletions WHERE batch_id = :b{lock}", {"b": batch_id}):
                    return _batch_skip(reason_code="batch_deleting")
                if scan_storage is not None and self._storage_registered(scan_storage):
                    return _batch_skip(reason_code="storage_registered")
                # 자식 수·최대 commit_order 를 상한 + 1 까지만 센다(인덱스만, 잠그지 않는다 -- _head).
                n, top = self._head(batch_id, int(max_children) + 1)
                if batch is None and n == 0 and len(items) == 0:
                    return _batch_skip(reason_code="batch_not_found")
                if n > max_children:
                    return _batch_skip(reason_code="batch_delete_too_large",
                                       **_limit_fields(max_children, count_at_least=int(max_children) + 1))
                if len(items) > max_items:
                    return _batch_skip(reason_code="batch_delete_too_many_items",
                                       **self._items_over(batch, max_items))
                # 일찍 CAS(위 docstring) -- 자식 전부를 잠그고 읽기 전에.
                if n != expected_request_count or (expected_max_commit_order is not None
                                                   and top != expected_max_commit_order):
                    return _batch_skip(reason_code="batch_changed")
                reqs = self._db.query(
                    # 범위 표기(batch_match) -- 등식이면 PG 일반 계획(prepare 5회 뒤)이 큰 배치에서 pkey 전체를 훑는다.
                    f"SELECT * FROM requests WHERE {batch_match('b')} ORDER BY request_id LIMIT :nc{lock}",
                    {"b": batch_id, "nc": int(max_children) + 1})
                # 세기와 잠금 사이의 경합 그물(자식이 늘었거나 줄었다).
                if len(reqs) > max_children:
                    return _batch_skip(reason_code="batch_delete_too_large",
                                       **_limit_fields(max_children, count_at_least=int(max_children) + 1))
                if len(reqs) != expected_request_count:
                    return _batch_skip(reason_code="batch_changed")
                if expected_max_commit_order is not None and reqs and max(
                        (r["commit_order"] for r in reqs if _valid_count(r["commit_order"]) is not None),
                        default=None) != expected_max_commit_order:
                    return _batch_skip(reason_code="batch_changed")
                rids = [r["request_id"] for r in reqs]
                foreign = self._query_in(
                    "SELECT request_id FROM batch_items WHERE batch_id <> :b AND request_id IN ({})",
                    rids, {"b": batch_id})
                if foreign:
                    # 가장 작은 request_id -- A·B단계(창 질의의 ORDER BY request_id)와 같은 문제 자식(패리티).
                    return _batch_skip(reason_code="batch_child_shared",
                                       request_id=min(f["request_id"] for f in foreign))
                for r in reqs:
                    if r["state"] not in _TERMINAL_REQ:
                        return _batch_skip(reason_code="request_not_deletable", request_id=r["request_id"])
                jobs_by_rid: dict[str, list] = {}
                for j in self._query_in(
                        f"SELECT {_JOB_COLUMNS} FROM data_jobs WHERE request_id IN ({{}}) "
                        f"ORDER BY request_id, created_at, job_id{lock}", rids):
                    jobs_by_rid.setdefault(j["request_id"], []).append(j)
                if scan_storage is not None:
                    mixed, culprit = _batch_scan_mixed(batch, items, reqs, jobs_by_rid, scan_storage)
                    if mixed:
                        return _batch_skip(reason_code="storage_history_batch_mixed", request_id=culprit)
                for r in reqs:
                    if any(j["state"] not in _TERMINAL_JOB for j in jobs_by_rid.get(r["request_id"], [])):
                        return _batch_skip(reason_code="request_job_active", request_id=r["request_id"])
                for r in reqs:
                    if self._recently_touched(r, jobs_by_rid.get(r["request_id"], []), now=now,
                                              quiet_seconds=quiet_seconds):
                        return _batch_skip(reason_code="request_recently_finished", request_id=r["request_id"])
                job_ids = self._purge_locked(reqs, jobs_by_rid, actor=actor, artifact_base=artifact_base,
                                             now=now, batch_id=batch_id)
                self._db.execute("DELETE FROM batch_items WHERE batch_id = :b", {"b": batch_id})
                if batch is not None and self._db.execute_count(
                        "DELETE FROM batches WHERE batch_id = :b AND status IN ('Completed', 'Cancelled')",
                        {"b": batch_id}) != 1:
                    raise _Lost()
                # 묘비(2026-11-19) -- 위에서 없음을 잠가 봤으니 no-op 이지만 그물(세 경로 모두 BATCH_DELETE_TABLES 의 테이블마다
                # DELETE, 순서 = 잠금 순서)이 보는 모양을 지킨다.
                self._db.execute("DELETE FROM batch_deletions WHERE batch_id = :b", {"b": batch_id})
                # 회차 경계 + 배치 스케줄 + 회차 이력(2026-11-16 -- batches.BATCH_DELETE_TABLES 순서 = 잠금 순서: 회차 경계를
                # 스케줄보다, 스케줄을 회차 이력보다 먼저, 스케줄 발사·기록과 같은 방향). 스케줄이 있었으면 그 삭제를 감사 행으로
                # 남긴다(_audit_schedule_delete).
                self._db.execute("DELETE FROM batch_rounds WHERE batch_id = :b", {"b": batch_id})
                _audit_schedule_delete(self._db, batch_id, actor=actor, now=now)
                self._db.execute("DELETE FROM batch_schedules WHERE batch_id = :b", {"b": batch_id})
                self._db.execute("DELETE FROM batch_schedule_runs WHERE batch_id = :b", {"b": batch_id})
                if self._db.query_one(f"SELECT 1 AS x FROM requests WHERE {batch_match('b')} LIMIT 1", {"b": batch_id}):
                    raise _Lost()                     # 유령 자식 -- 사용자가 보지 않은 자식은 지우지 않는다
                self._db.execute(
                    """INSERT INTO audit_log (mutation_class, operation, target_key, actor,
                           before_state, after_state, at)
                       VALUES ('batch', 'delete', :b, :actor, :before, NULL, :at)""",
                    {"b": batch_id, "actor": actor, "at": now,
                     "before": self._batch_bounded(batch, items, rids, dangling=batch is None)})
        except _Lost:
            # 그 사이 상태가 바뀌었거나 다른 관리자가 지웠다 -- 조용한 성공이 아니다. 다시 시도하면 된다.
            return _batch_skip(reason_code="batch_changed")
        return {"deleted": True, "request_ids": rids, "job_ids": job_ids, "dangling": batch is None}

    # ---- 배치 단위 삭제의 공용 조각(2026-11-19) ----

    def _head(self, batch_id, nc) -> "tuple[int, int | None]":
        """그 배치 자식의 (수, 최대 commit_order) -- nc 행까지만 센다(인덱스만, 잠그지 않는다). 모양은 batch_match + 인덱스 순서
        (requests.batch_match docstring -- `batch_id = :b LIMIT` 면 PG 가 큰 배치에서 Seq Scan + LIMIT 를 고른다). 수가 nc 에 닿으면
        최대 commit_order 는 창의 최대(전체의 최대가 아닐 수 있다) -- 호출자는 상한을 넘는 배치의 top 을 쓰지 않는다."""
        row = self._db.query_one(
            f"SELECT COUNT(*) AS n, MAX(commit_order) AS top FROM (SELECT commit_order FROM requests "
            f"WHERE {batch_match('b')} ORDER BY batch_id, commit_order LIMIT :nc) c",
            {"b": batch_id, "nc": int(nc)})
        return int(row["n"]), _valid_count(row["top"])

    def _items_over(self, batch, max_items) -> dict:
        """항목 상한 초과의 숫자 -- 배치 행이 있으면 batches.item_count(_recount 가 절대값으로 유지 -- 정확), 없거나 정수가 아니면
        상한 + 1 이상이라는 사실만."""
        ic = _valid_count(batch.get("item_count")) if batch is not None else None
        if ic is not None and ic > max_items:
            return _limit_fields(max_items, count=ic)
        return _limit_fields(max_items, count_at_least=int(max_items) + 1)

    @staticmethod
    def _window(cols) -> str:
        """그 배치 자식의 창 -- 상한 + 1(:nc) 행까지 idx_requests_batch_order 순서로(표 크기가 아니라 배치 크기에 비례하는 모양,
        설계 §18 C3). 판정은 이 FROM 서브쿼리 **바깥**에 둔다(_prune_pick 과 같은 이유 -- PG 가 판정을 안으로 밀어 넣지 못한다)."""
        return (f"(SELECT {cols} FROM requests WHERE {batch_match('b')} "
                "ORDER BY batch_id, commit_order LIMIT :nc) c")

    def _first(self, sql, params) -> "str | None":
        row = self._db.query_one(sql, params)
        return None if row is None else row["request_id"]

    def batch_delete_check(self, batch_id, *, cap, quiet_seconds, max_items=MAX_BATCH_DELETE_ITEMS,
                           expected_request_count=None, expected_max_commit_order=None, now=None,
                           scan_storage=None) -> dict:
        """A단계 판정(2026-11-19) -- **트랜잭션 없이**, 문장마다 RLock 을 따로 잡는다(5만 자식 배치에서 문장당 로컬 PG16 ≤ ~0.16초 --
        잡 게이트·조용한 창이 가장 비싸다, tests/perf_cap50k.py api_a·preview). 백그라운드 경로의 사전 판정과 확인 창 미리보기(POST /api/admin/requests:delete-preview)가 같은 함수를 쓴다.
        판정 순서는 동기 delete_batch 의 사유 순서와 같다(첫 해당이 사유 -- 패리티 테스트):
          batch_deleting · batch_not_deletable · storage_registered · batch_not_found · batch_delete_too_large ·
          batch_delete_too_many_items · batch_changed(expected 를 줬을 때만) · batch_child_shared · request_not_deletable ·
          storage_history_batch_mixed(scan_storage) · request_job_active · request_recently_finished
        모든 상태 비교에 IS NULL OR 를 붙인다 -- `state NOT IN (종단)` 은 NULL 상태를 통과시킨다(SQL 3값 논리, fail-open).
        창 질의는 상한 판정(n ≤ cap) 뒤에만 돈다 -- 그래서 창(cap + 1)이 자식 전부를 덮는다. 문제 자식은 request_id 가 가장
        작은 것(동기 경로가 request_id 순으로 보는 것과 같은 자식).

        상한을 넘으면 정확한 수를 다시 세지 않고 하한(count_at_least = cap + 1)만 싣는다 -- 미리보기도 같다(2026-11-19 커밋 보안 리뷰:
        미리보기가 10·cap + 1 까지 다시 세면 자식이 아주 많은 배치에서 한 문장이 RLock 을 수 초 쥘 수 있었다. 포탈은 「N개 이상」으로 보인다).
        반환 {"reason": 코드|None, "request_id", "limit", "count", "count_at_least", "exists", "status", "operation", "name",
        "request_count", "request_count_capped", "max_commit_order", "item_count", "item_count_capped"} -- 판정이 멈춘 자리까지
        채운 값이다(미리보기가 수·이름을 보인다)."""
        now = now or utc_now_iso()
        out = {"reason": None, "request_id": None, "limit": None, "count": None, "count_at_least": None,
               "exists": False, "status": None, "operation": None, "name": None, "request_count": 0,
               "request_count_capped": False, "max_commit_order": None, "item_count": None, "item_count_capped": False}

        def stop(reason, rid=None, **lim):
            out.update(reason=reason, request_id=rid, **lim)
            return out

        batch = self._db.query_one(
            "SELECT status, operation, item_count, name FROM batches WHERE batch_id = :b", {"b": batch_id})
        if batch is not None:
            out.update(exists=True, status=batch["status"], operation=batch["operation"],
                       name=batch["name"] if isinstance(batch["name"], str) and batch["name"].strip() else None)
        ic = _valid_count(batch["item_count"]) if batch is not None else None
        if ic is None:
            ic = int(self._db.query_one(
                "SELECT COUNT(*) AS n FROM (SELECT 1 AS x FROM batch_items WHERE batch_id = :b LIMIT :ni) t",
                {"b": batch_id, "ni": int(max_items) + 1})["n"])
            out["item_count_capped"] = ic > max_items
        out["item_count"] = ic
        n, top = self._head(batch_id, int(cap) + 1)
        out.update(request_count=n, request_count_capped=n > cap, max_commit_order=None if n > cap else top)
        if batch is not None and batch["status"] == _DELETING:
            return stop("batch_deleting")
        if batch is not None and batch["status"] not in _TERMINAL_BATCH:
            return stop("batch_not_deletable")
        if self._db.query_one("SELECT 1 AS x FROM batch_deletions WHERE batch_id = :b", {"b": batch_id}):
            return stop("batch_deleting")
        if scan_storage is not None and self._storage_registered(scan_storage):
            return stop("storage_registered")
        if batch is None and n == 0 and ic == 0:
            return stop("batch_not_found")
        if n > cap:
            return stop("batch_delete_too_large", **_limit_fields(cap, count_at_least=int(cap) + 1))
        if ic > max_items:
            if out["item_count_capped"]:
                return stop("batch_delete_too_many_items", **_limit_fields(max_items, count_at_least=int(max_items) + 1))
            return stop("batch_delete_too_many_items", **_limit_fields(max_items, count=ic))
        if expected_request_count is not None and (
                n != expected_request_count
                or (expected_max_commit_order is not None and top != expected_max_commit_order)):
            return stop("batch_changed")
        rt, jt = sorted(_TERMINAL_REQ), sorted(_TERMINAL_JOB)
        p = {"b": batch_id, "nc": int(cap) + 1, "cut": iso_plus(now, -int(quiet_seconds)),
             **{f"t{i}": v for i, v in enumerate(rt)}, **{f"j{i}": v for i, v in enumerate(jt)}}
        t_in = ", ".join(f":t{i}" for i in range(len(rt)))
        j_in = ", ".join(f":j{i}" for i in range(len(jt)))
        rid = self._first(
            f"""SELECT c.request_id FROM {self._window('request_id')}
                 WHERE (SELECT 1 FROM batch_items bi WHERE bi.request_id = c.request_id AND bi.batch_id <> :b
                         LIMIT 1) IS NOT NULL
                 ORDER BY c.request_id LIMIT 1""", {"b": batch_id, "nc": p["nc"]})
        if rid is not None:
            return stop("batch_child_shared", rid)
        rid = self._first(
            f"""SELECT c.request_id FROM {self._window('request_id, state')}
                 WHERE c.state IS NULL OR c.state NOT IN ({t_in}) ORDER BY c.request_id LIMIT 1""",
            {k: v for k, v in p.items() if not k.startswith("j") and k != "cut"})
        if rid is not None:
            return stop("request_not_deletable", rid)
        if scan_storage is not None:
            mixed, culprit = self._scan_mixed_check(batch, batch_id, scan_storage, {"b": batch_id, "nc": p["nc"]})
            if mixed:
                return stop("storage_history_batch_mixed", culprit)
        rid = self._first(
            f"""SELECT c.request_id FROM {self._window('request_id')}
                 WHERE (SELECT 1 FROM data_jobs j WHERE j.request_id = c.request_id
                          AND (j.state IS NULL OR j.state NOT IN ({j_in})) LIMIT 1) IS NOT NULL
                 ORDER BY c.request_id LIMIT 1""",
            {k: v for k, v in p.items() if not k.startswith("t") and k != "cut"})
        if rid is not None:
            return stop("request_job_active", rid)
        rid = self._first(
            f"""SELECT c.request_id FROM {self._window('request_id, updated_at')}
                 WHERE c.updated_at IS NULL OR c.updated_at > :cut
                    OR (SELECT 1 FROM data_jobs j WHERE j.request_id = c.request_id
                          AND (j.updated_at IS NULL OR j.updated_at > :cut) LIMIT 1) IS NOT NULL
                 ORDER BY c.request_id LIMIT 1""", {"b": batch_id, "nc": p["nc"], "cut": p["cut"]})
        if rid is not None:
            return stop("request_recently_finished", rid)
        return out

    def _scan_mixed_check(self, batch, batch_id, name, p) -> "tuple[bool, str | None]":
        """_batch_scan_mixed 의 창 질의판(A단계): 배치 연산 → 항목 payload → 자식(연산·잡 스토리지·잡 없는 자식의 payload) 순.
        자식 문제는 request_id 가 가장 작은 것(동기 경로는 request_id 순으로 처음 걸린 자식 -- 같은 자식)."""
        if batch is not None and batch["operation"] != "scan":
            return True, None
        for it in self._db.query(
                "SELECT request_id, payload FROM batch_items WHERE batch_id = :b ORDER BY seq", {"b": batch_id}):
            if _payload_storage(it["payload"]) != name:
                return True, it["request_id"]
        q = {**p, "sn": name}
        found = [self._first(
            f"""SELECT c.request_id FROM {self._window('request_id, operation')}
                 WHERE c.operation IS NULL OR c.operation <> 'scan' ORDER BY c.request_id LIMIT 1""", p),
                 self._first(
            f"""SELECT c.request_id FROM {self._window('request_id')}
                 WHERE (SELECT 1 FROM data_jobs j WHERE j.request_id = c.request_id
                          AND (j.operation IS NULL OR j.operation <> 'scan' OR j.storage_name IS NULL
                               OR j.storage_name <> :sn) LIMIT 1) IS NOT NULL
                 ORDER BY c.request_id LIMIT 1""", q)]
        for r in self._db.query(
                f"""SELECT c.request_id, c.payload FROM {self._window('request_id, payload')}
                     WHERE (SELECT 1 FROM data_jobs j WHERE j.request_id = c.request_id LIMIT 1) IS NULL
                     ORDER BY c.request_id""", p):
            if _payload_storage(r["payload"]) != name:
                found.append(r["request_id"])
                break
        found = [f for f in found if f is not None]
        return (True, min(found)) if found else (False, None)

    @staticmethod
    def _start_snapshot(batch, *, dangling, n, top, items, scan_storage, sync_threshold, cap) -> str:
        """('batch','delete_start') 감사 before -- 배치 골격 + 묘비 사실(배치 전체 스냅숏·항목 사다리는 마무리의 ('batch','delete')
        가 남긴다 -- 그때까지 배치 행·항목은 그대로다). 32 KiB 를 넘으면(변조로 거대해진 값) 골격 값을 원문 앞부분으로 접는다."""
        snap = {"batch": None if batch is None else {k: batch.get(k) for k in _BATCH_SKELETON_KEYS},
                "prior_status": None if batch is None else batch.get("status"), "dangling": dangling,
                "expected_request_count": n, "max_commit_order": top, "item_count": items,
                "scan_storage": scan_storage, "sync_threshold": sync_threshold, "cap": cap}
        text = _fits(snap)
        if text is not None:
            return text
        snap["batch"] = None if batch is None else {k: _clip(batch.get(k)) for k in _BATCH_SKELETON_KEYS}
        snap["prior_status"] = _clip(snap["prior_status"])
        snap["scan_storage"] = _clip(scan_storage)
        return _fits(snap) or dump_json({**snap, "batch": None, "truncated": True})

    def _deleting(self, batch_id, *, already, request_count=None) -> dict:
        if request_count is None:
            row = self._db.query_one(
                "SELECT expected_request_count FROM batch_deletions WHERE batch_id = :b", {"b": batch_id})
            request_count = None if row is None else _valid_count(row["expected_request_count"])
        return {"deleted": False, "deleting": True, "already": already, "request_count": request_count}

    def _begin_batch_delete(self, batch_id, *, expected_request_count, expected_max_commit_order, actor, cap,
                            max_items, quiet_seconds, sync_threshold, now, scan_storage) -> dict:
        """B단계 = 묘비(2026-11-19) -- 한 트랜잭션(API RLock 로컬 ~75ms, 5만 자식·항목 5000). 상태·수·최대 commit_order CAS·자식
        상태·조용한 창만 다시 본다(잡 게이트·다른 배치 참조·순수성은 A단계 -- 종단 뒤 바뀌지 않는 성질이고, 청크가 잠근 행으로
        전부 다시 판정한다: 경합·변조로 빠져나간 자식은 지워지지 않고 그 삭제가 「지연」으로 멈춘다 -- fail-closed).
        잠금 순서 batch_items → batches → batch_deletions → batch_rounds → batch_schedules → batch_schedule_runs(D6).
          1 항목(상한 + 1) FOR UPDATE · 2 배치 FOR UPDATE(Deleting 이면 already, 비종단 batch_not_deletable) · 3 묘비 행 FOR
          UPDATE(있으면 already) · 4 storage_registered · 5 세기 CAS(not_found·too_large·too_many_items·batch_changed) ·
          6 자식 게이트 한 문장(비종단 먼저 → 조용한 창) · 7 배치 상태 CAS → Deleting · 8 묘비 행 INSERT(ON CONFLICT -- dangling
          동시 묘비는 PK 가 직렬화 지점이다, 진 쪽은 batch_changed) · 9 회차 경계·스케줄(+감사)·회차 이력 DELETE(스케줄 발사·회차
          보존 정리가 저절로 멈춘다) · 10 ('batch','delete_start') 감사."""
        lock = self._lock()
        try:
            with self._db.transaction():
                items = self._db.query(
                    f"SELECT seq FROM batch_items WHERE batch_id = :b ORDER BY seq LIMIT :ni{lock}",
                    {"b": batch_id, "ni": int(max_items) + 1})
                batch = self._db.query_one(f"SELECT * FROM batches WHERE batch_id = :b{lock}", {"b": batch_id})
                if batch is not None and batch["status"] == _DELETING:
                    return self._deleting(batch_id, already=True)
                if batch is not None and batch["status"] not in _TERMINAL_BATCH:
                    return _batch_skip(reason_code="batch_not_deletable")
                if self._db.query_one(f"SELECT 1 AS x FROM batch_deletions WHERE batch_id = :b{lock}", {"b": batch_id}):
                    return self._deleting(batch_id, already=True)
                if scan_storage is not None and self._storage_registered(scan_storage):
                    return _batch_skip(reason_code="storage_registered")
                n, top = self._head(batch_id, int(cap) + 1)
                if batch is None and n == 0 and len(items) == 0:
                    return _batch_skip(reason_code="batch_not_found")
                if n > cap:
                    return _batch_skip(reason_code="batch_delete_too_large",
                                       **_limit_fields(cap, count_at_least=int(cap) + 1))
                if len(items) > max_items:
                    return _batch_skip(reason_code="batch_delete_too_many_items", **self._items_over(batch, max_items))
                if n != expected_request_count or (expected_max_commit_order is not None
                                                   and top != expected_max_commit_order):
                    return _batch_skip(reason_code="batch_changed")
                rt = sorted(_TERMINAL_REQ)
                p = {"b": batch_id, "nc": int(cap) + 1, "cut": iso_plus(now, -int(quiet_seconds)),
                     **{f"t{i}": v for i, v in enumerate(rt)}}
                t_in = ", ".join(f":t{i}" for i in range(len(rt)))
                gate = self._db.query_one(
                    f"""SELECT c.request_id,
                               CASE WHEN c.state IS NULL OR c.state NOT IN ({t_in}) THEN 1 ELSE 2 END AS why
                          FROM {self._window('request_id, state, updated_at')}
                         WHERE c.state IS NULL OR c.state NOT IN ({t_in}) OR c.updated_at IS NULL OR c.updated_at > :cut
                         ORDER BY why, c.request_id LIMIT 1""", p)
                if gate is not None:
                    if int(gate["why"]) == 1:
                        return _batch_skip(reason_code="request_not_deletable", request_id=gate["request_id"])
                    return _batch_skip(reason_code="request_recently_finished", request_id=gate["request_id"])
                if batch is not None and self._db.execute_count(
                        "UPDATE batches SET status = 'Deleting', updated_at = :now "
                        "WHERE batch_id = :b AND status IN ('Completed', 'Cancelled')",
                        {"b": batch_id, "now": now}) != 1:
                    raise _Lost()
                if self._db.execute_count(
                        """INSERT INTO batch_deletions (batch_id, requested_by, requested_at, prior_status, dangling,
                               expected_request_count, max_commit_order, item_count, scan_storage, deleted_request_count,
                               chunks, scan_after, attempts, last_error, blocked_request_id, next_attempt_at, updated_at)
                           VALUES (:b, :by, :now, :prior, :dangling, :n, :top, :items, :ss, 0, 0, NULL, 0, NULL, NULL,
                                   :now, :now)
                           ON CONFLICT (batch_id) DO NOTHING""",
                        {"b": batch_id, "by": actor, "now": now,
                         "prior": None if batch is None else batch["status"], "dangling": 1 if batch is None else 0,
                         "n": n, "top": top, "items": len(items), "ss": scan_storage}) != 1:
                    raise _Lost()
                self._db.execute("DELETE FROM batch_rounds WHERE batch_id = :b", {"b": batch_id})
                _audit_schedule_delete(self._db, batch_id, actor=actor, now=now)
                self._db.execute("DELETE FROM batch_schedules WHERE batch_id = :b", {"b": batch_id})
                self._db.execute("DELETE FROM batch_schedule_runs WHERE batch_id = :b", {"b": batch_id})
                self._db.execute(
                    """INSERT INTO audit_log (mutation_class, operation, target_key, actor, before_state, after_state, at)
                       VALUES ('batch', 'delete_start', :b, :actor, :before, NULL, :at)""",
                    {"b": batch_id, "actor": actor, "at": now,
                     "before": self._start_snapshot(batch, dangling=batch is None, n=n, top=top, items=len(items),
                                                    scan_storage=scan_storage, sync_threshold=sync_threshold,
                                                    cap=cap)})
        except _Lost:
            return _batch_skip(reason_code="batch_changed")
        return self._deleting(batch_id, already=False, request_count=n)

    def delete_batch_auto(self, batch_id, *, expected_request_count, actor, artifact_base, quiet_seconds, cap,
                          sync_max, allow_sync: bool, expected_max_commit_order=None,
                          max_items=MAX_BATCH_DELETE_ITEMS, now=None, scan_storage=None) -> dict:
        """배치 단위 삭제의 진입점(2026-11-19 -- 라우트 두 곳: 작업 삭제·미등록 스토리지 정리). 반환(셋 중 하나):
          {"deleted": True, "mode": "sync", "request_ids", "job_ids", "dangling"}        동기 경로(delete_batch 결과 + mode)
          {"deleted": False, "deleting": True, "already": bool, "request_count": int}   백그라운드(새로 세움 / 이미 진행 중)
          {"deleted": False, "reason": 코드, "request_id": rid|None, (상한 사유면) limit·count·count_at_least}
        1) 묘비 행이 이미 있으면 already(expected 를 보지 않는다 -- 다시 누르면 이어서 하는 것이 멱등의 뜻이다).
        2) allow_sync 이고 확인 창 수 ≤ sync_max 면 동기 delete_batch(실제 수가 문턱을 넘으면 그 CAS 가 batch_changed).
        3) 그 밖: A단계(batch_delete_check -- 트랜잭션 밖) → B단계(_begin_batch_delete -- 묘비 트랜잭션)."""
        now = now or utc_now_iso()
        if self._db.query_one("SELECT 1 AS x FROM batch_deletions WHERE batch_id = :b", {"b": batch_id}):
            return self._deleting(batch_id, already=True)
        if allow_sync and expected_request_count <= sync_max:
            r = self.delete_batch(batch_id, expected_request_count=expected_request_count, actor=actor,
                                  artifact_base=artifact_base, quiet_seconds=quiet_seconds, max_children=cap,
                                  max_items=max_items, now=now, scan_storage=scan_storage,
                                  expected_max_commit_order=expected_max_commit_order)
            if r["deleted"]:
                return {**r, "mode": "sync"}
            if r["reason"] == "batch_deleting":
                return self._deleting(batch_id, already=True)
            return r
        chk = self.batch_delete_check(batch_id, cap=cap, quiet_seconds=quiet_seconds, max_items=max_items,
                                      expected_request_count=expected_request_count,
                                      expected_max_commit_order=expected_max_commit_order, now=now,
                                      scan_storage=scan_storage)
        if chk["reason"] == "batch_deleting":
            return self._deleting(batch_id, already=True)
        if chk["reason"] is not None:
            lim = ({k: chk[k] for k in ("limit", "count", "count_at_least")}
                   if chk["reason"] in LIMIT_REASONS else {})
            return {"deleted": False, "reason": chk["reason"], "request_id": chk["request_id"], **lim}
        return self._begin_batch_delete(batch_id, expected_request_count=expected_request_count,
                                        expected_max_commit_order=expected_max_commit_order, actor=actor, cap=cap,
                                        max_items=max_items, quiet_seconds=quiet_seconds, sync_threshold=sync_max,
                                        now=now, scan_storage=scan_storage)

    # ---- 백그라운드 청크 삭제(2026-11-19 -- 컨트롤러 batch-delete 루프 전용, batch_deleter.py) ----

    def batch_deletions_due(self, now=None) -> list[dict]:
        """재시도 시각이 된 묘비 행(오래된 삭제부터) -- 루프가 돌림차례로 청크를 하나씩 돌린다."""
        return self._db.query(
            "SELECT * FROM batch_deletions WHERE next_attempt_at <= :now ORDER BY requested_at, batch_id",
            {"now": now or utc_now_iso()})

    _DELETION_KEYS = ("batch_id", "requested_by", "requested_at", "dangling", "expected_request_count",
                      "deleted_request_count", "last_error", "blocked_request_id", "updated_at")

    def _deletion_out(self, row) -> dict:
        out = {k: row.get(k) for k in self._DELETION_KEYS}
        out["dangling"] = row.get("dangling") == 1
        return out

    def batch_deletions_list(self, *, limit: int = 50) -> list[dict]:
        """진행 중인 배치 삭제(오래된 순 limit 건) + 배치 이름(없으면 None) -- GET /api/admin/request-purges 의 batch_deletions."""
        rows = self._db.query(
            """SELECT d.*, b.name AS batch_name FROM batch_deletions d LEFT JOIN batches b ON b.batch_id = d.batch_id
               ORDER BY d.requested_at, d.batch_id LIMIT :n""", {"n": limit})
        out = []
        for r in rows:
            o = self._deletion_out(r)
            name = r.get("batch_name")
            o["name"] = name if isinstance(name, str) and name.strip() else None
            out.append(o)
        return out

    def batch_deletions_for(self, batch_ids) -> dict:
        """{batch_id: 진행 요약} -- 목록 요약·배치 상세의 「삭제 중 N%」 재료(없으면 키 없음)."""
        return {r["batch_id"]: self._deletion_out(r) for r in self._query_in(
            "SELECT * FROM batch_deletions WHERE batch_id IN ({})", list(dict.fromkeys(batch_ids)))}

    @staticmethod
    def _pick_case() -> "tuple[str, dict]":
        """청크 고르기 술어(_delete_pick·_pick_ok 공용) -- 파생 테이블 c(request_id·state·updated_at) 위의 CASE(1 = 지금 지울 수
        있어 보임). 요청 종단, 조용한 창 밖(시각 모름 = 고르지 않음), 비종단·창 안·시각 모름인 잡이 없음(잡 state NULL 도 막힘 --
        IS NULL OR), **다른** 배치(:b 가 아닌)의 항목이 가리키지 않음(자기 배치 항목은 정상 -- 마무리가 지운다). CASE 의 NULL 은
        ELSE 0(fail-closed). 바인드: :cut·:b + 반환한 종단 상태 목록."""
        rt, jt = sorted(_TERMINAL_REQ), sorted(_TERMINAL_JOB)
        case = f"""CASE WHEN c.state IN ({", ".join(f":t{i}" for i in range(len(rt)))})
                              AND c.updated_at <= :cut
                              AND (SELECT 1 FROM data_jobs j WHERE j.request_id = c.request_id
                                     AND (j.state IS NULL OR j.state NOT IN ({", ".join(f":j{i}" for i in range(len(jt)))})
                                          OR j.updated_at IS NULL OR j.updated_at > :cut) LIMIT 1) IS NULL
                              AND (SELECT 1 FROM batch_items bi WHERE bi.request_id = c.request_id
                                     AND bi.batch_id <> :b LIMIT 1) IS NULL
                         THEN 1 ELSE 0 END"""
        return case, {**{f"t{i}": s for i, s in enumerate(rt)}, **{f"j{i}": s for i, s in enumerate(jt)}}

    def _pick_ok(self, batch_id, request_id, *, top, cut) -> bool:
        """자식 하나가 지금 고르기 술어를 통과하는가 -- 바퀴 끝 막힘 판정에서 「재판정은 지울 수 있다는데 고르기는 못 골랐다」를
        경합(지금은 통과 -- 다음 틱이 고른다)과 술어 어긋남(늘 못 고른다 -- 막힘으로 표면화)으로 가른다."""
        if top is None:
            return False
        case, params = self._pick_case()
        row = self._db.query_one(
            f"""SELECT {case} AS ok FROM (SELECT batch_id, request_id, commit_order, state, updated_at FROM requests
                                         WHERE request_id = :r AND {batch_match('b')} AND commit_order <= :top) c""",
            {**params, "b": batch_id, "r": request_id, "top": int(top), "cut": cut})
        return row is not None and row["ok"] == 1

    def _delete_pick(self, batch_id, *, top, limit, cut, after) -> "tuple[list[dict], int | None]":
        """청크 고르기(잠그지 않음) -- _prune_pick 과 같은 창 모양(DELETE_PICK_WINDOW·DELETE_PICK_SCAN_BUDGET, 커서 after = 그 번호
        초과부터, None = 하한 없이 처음부터). 고르는 자식: commit_order ≤ 묘비의 최대(그보다 큰 자식은 묘비 뒤에 생긴 것 -- 지우지
        않는다) + _pick_case(요청 종단, 조용한 창 밖, 막는 잡 없음, 다른 배치 항목 참조 없음). top 이 None(묘비 때 자식 0)이면 고를
        것이 없다."""
        if top is None:
            return [], None
        case, case_params = self._pick_case()
        # 커서가 없으면(바퀴의 처음) 하한을 두지 않는다 -- `commit_order > 0` 이면 commit_order 0 인 자식(변조)이 고르기에서 늘 빠지는데
        # 막힘 판정(_judge_locked)은 지울 수 있다고 봐, 「고를 것 없음 + 막힘 없음」으로 진행도 표면화도 없이 돌았다(2026-11-19 검증
        # 지적). 음수(변조)도 함께 고르고 잠근 행 재판정이 batch_changed 로 막는다(fail-closed -- 사유가 묘비 행·지연 표시에 남는다).
        lo = _valid_count(after)
        params = {"b": batch_id, "top": int(top), "cut": cut, "w": DELETE_PICK_WINDOW, **case_params}

        def window_sql(lower: bool) -> str:
            return f"""SELECT c.request_id, c.commit_order, {case} AS ok
                    FROM (SELECT batch_id, request_id, commit_order, state, updated_at FROM requests
                           WHERE {batch_match('b')}{" AND commit_order > :lo" if lower else ""} AND commit_order <= :top
                           ORDER BY batch_id, commit_order LIMIT :w) c
                   ORDER BY c.batch_id, c.commit_order"""

        sql_first, sql_next = window_sql(False), window_sql(True)
        picked: list[dict] = []
        scanned = 0
        while True:
            rows = (self._db.query(sql_first, params) if lo is None
                    else self._db.query(sql_next, {**params, "lo": lo}))
            for row in rows:
                if row["ok"] == 1:
                    picked.append(row)
                    if len(picked) >= limit:
                        return picked, row["commit_order"]
            scanned += len(rows)
            last = rows[-1]["commit_order"] if rows else None
            if len(rows) < DELETE_PICK_WINDOW or _valid_count(last) is None:
                return picked, None
            lo = last
            if scanned >= DELETE_PICK_SCAN_BUDGET:
                return picked, lo

    def _judge_locked(self, r, jobs, *, batch_id, top, referenced, now, quiet_seconds, scan_storage) -> "str | None":
        """잠근(또는 막힘 진단용으로 읽은) 자식 하나의 재판정 -- 첫 해당이 사유, 지울 수 있으면 None(fail-closed)."""
        co = r["commit_order"]
        if r["batch_id"] != batch_id or _valid_count(co) is None or top is None or co > top:
            return "batch_changed"
        if r["request_id"] in referenced:
            return "batch_child_shared"
        if r["state"] not in _TERMINAL_REQ:
            return "request_not_deletable"
        if any(j["state"] not in _TERMINAL_JOB for j in jobs):
            return "request_job_active"
        if self._recently_touched(r, jobs, now=now, quiet_seconds=quiet_seconds):
            return "request_recently_finished"
        if scan_storage is not None and not _only_scan_of(r, jobs, scan_storage):
            return "storage_history_batch_mixed"
        return None

    def delete_batch_chunk(self, batch_id, *, artifact_base, quiet_seconds, limit=DELETE_CHUNK, now=None) -> dict:
        """백그라운드 청크 하나 = 한 트랜잭션(자식 ≤ limit). 반환(하나):
          {"gone": True}                               묘비 행이 없다(이미 끝남·다른 소유자가 마무리)
          {"done": True}                               자식이 하나도 남지 않았다 -- 루프가 finish_batch_delete 를 부른다
          {"blocked": 사유, "request_id": rid}          끝까지 훑었는데(처음부터든 커서부터든) 고를 것이 없고 남은 첫 자식을
                                                        지울 수 없다(루프가 defer_batch_delete -- 커서는 처음으로)
          {"deleted": [rid], "job_ids", "skipped": {사유: 수}, "scan_next"}   진행(빈 목록 = 훑기 예산 소진·고르기 뒤 풀린 경합)
          {"lost": True}                               CAS 패배(롤백 -- 다음 틱 재시도, 커서 그대로)
        잠금 순서 batch_deletions → requests(request_id 순) → data_jobs(→ _purge_locked 안의 request_purges 기존 행) -- D6 의 부분
        순서. 잠근 행으로 전부 다시 판정한다(_judge_locked -- 다른 배치 참조·잡·순수성은 B단계가 보지 않았다). 지운 자식은
        _purge_locked(per_request_audit=False, purge_group=batch_id)이고 감사는 청크마다 ('batch','delete_chunk') 요약 1행(actor =
        시작한 세션 관리자, executor system:batch-delete -- _prune_summary·_prune_bounded). 진행 수·청크 수·커서·막힘 사유는 묘비
        행에 영속한다(컨트롤러가 바뀌어도 이어서 끝난다)."""
        now = now or utc_now_iso()
        lock = self._lock()
        cut = iso_plus(now, -int(quiet_seconds))
        skipped: dict[str, int] = {}
        try:
            with self._db.transaction():
                d = self._db.query_one(f"SELECT * FROM batch_deletions WHERE batch_id = :b{lock}", {"b": batch_id})
                if d is None:
                    return {"gone": True}
                top = _valid_count(d["max_commit_order"])
                after = _valid_count(d["scan_after"])
                picked, scan_next = self._delete_pick(batch_id, top=top, limit=limit, cut=cut, after=after)
                if not picked:
                    if scan_next is not None:           # 훑기 예산 소진 -- 커서만 저장하고 이어서(같은 틱·다음 틱)
                        self._save_cursor(batch_id, scan_next, now)
                        return {"deleted": [], "job_ids": [], "skipped": {}, "scan_next": scan_next}
                    # 끝까지 훑었는데 고를 것이 없다 -- 처음부터 훑었든 중간부터 훑었든(앞쪽은 이 바퀴에 이미 지나왔다) 여기서 막힘을
                    # 판정한다. 중간부터 끝까지 훑은 뒤 되감기만 하고 돌아가면, 고를 수 없는 자식이 훑기 예산(DELETE_PICK_SCAN_BUDGET)
                    # 보다 많을 때 「처음부터 → 예산 소진(커서) → 끝까지 → 되감기」가 끝없이 돌고 blocked·백오프·last_error·경고
                    # 이벤트에 끝내 닿지 않았다(포탈엔 「삭제 지연」 대신 「삭제 중 N%」 -- 2026-11-19 검증 지적). 커서는 처음으로
                    # 돌린다(막혔으면 백오프 뒤, 풀렸으면 다음 틱에 처음부터 다시 훑는다).
                    if after is not None:
                        self._save_cursor(batch_id, None, now)
                    first = self._db.query_one(
                        f"SELECT * FROM requests WHERE {batch_match('b')} ORDER BY batch_id, commit_order LIMIT 1",
                        {"b": batch_id})
                    if first is None:
                        return {"done": True}
                    jobs = self._db.query(
                        f"SELECT {_JOB_COLUMNS} FROM data_jobs WHERE request_id = :r ORDER BY created_at, job_id",
                        {"r": first["request_id"]})
                    referenced = {x["request_id"] for x in self._db.query(
                        "SELECT request_id FROM batch_items WHERE request_id = :r AND batch_id <> :b",
                        {"r": first["request_id"], "b": batch_id})}
                    reason = self._judge_locked(first, jobs, batch_id=batch_id, top=top, referenced=referenced,
                                                now=now, quiet_seconds=quiet_seconds, scan_storage=d["scan_storage"])
                    if reason is None:
                        if self._pick_ok(batch_id, first["request_id"], top=top, cut=cut):
                            # 고르기 뒤 풀렸다(경합) -- 다음 틱이 처음부터 훑어 고른다.
                            return {"deleted": [], "job_ids": [], "skipped": {}, "scan_next": None}
                        # 재판정은 지울 수 있다는데 고르기 술어는 늘 못 고른다(술어 어긋남 -- 변조된 시각 문자열의 SQL 문자열 비교 대
                        # 파이썬 비교. 상태·참조·commit_order 범위 술어는 두 쪽이 같은 값을 본다). 고르지 못하는 자식은 지우지
                        # 않고(fail-closed) 조용히 돌지도 않게 막힘으로 표면화한다 -- 어긋날 수 있는 유일한 술어인 조용한 창의 사유로.
                        reason = "request_recently_finished"
                    return {"blocked": reason, "request_id": first["request_id"]}
                rids = sorted(r["request_id"] for r in picked)
                reqs, jobs_by_rid = self._prune_lock(rids)
                found = {r["request_id"] for r in reqs}
                for rid in rids:
                    if rid not in found:
                        skipped["request_not_found"] = skipped.get("request_not_found", 0) + 1
                referenced = {x["request_id"] for x in self._query_in(
                    "SELECT request_id FROM batch_items WHERE batch_id <> :b AND request_id IN ({})", rids,
                    {"b": batch_id})}
                keep, first_skip = [], None
                for r in reqs:
                    jobs = jobs_by_rid.get(r["request_id"], [])
                    why = self._judge_locked(r, jobs, batch_id=batch_id, top=top, referenced=referenced, now=now,
                                             quiet_seconds=quiet_seconds, scan_storage=d["scan_storage"])
                    if why is None:
                        keep.append(r)
                    else:
                        skipped[why] = skipped.get(why, 0) + 1
                        if first_skip is None:
                            first_skip = (why, r["request_id"])
                job_ids: list[str] = []
                if keep:
                    kept_jobs = {r["request_id"]: jobs_by_rid.get(r["request_id"], []) for r in keep}
                    job_ids = self._purge_locked(keep, kept_jobs, actor=d["requested_by"], artifact_base=artifact_base,
                                                 now=now, batch_id=batch_id, per_request_audit=False,
                                                 purge_group=batch_id)
                    chunk_seq = (_valid_count(d["chunks"]) or 0) + 1
                    summary = {"batch_id": batch_id, "chunk_seq": chunk_seq, "executor": BATCH_DELETE_EXECUTOR,
                               **self._prune_summary(keep, kept_jobs, job_ids), "skipped": dict(skipped)}
                    self._db.execute(
                        """INSERT INTO audit_log (mutation_class, operation, target_key, actor, before_state, after_state, at)
                           VALUES ('batch', 'delete_chunk', :b, :actor, :before, NULL, :at)""",
                        {"b": batch_id, "actor": d["requested_by"], "before": self._prune_bounded(summary), "at": now})
                self._db.execute(
                    """UPDATE batch_deletions SET deleted_request_count = deleted_request_count + :n,
                           chunks = chunks + :c, scan_after = :sa, last_error = :e, blocked_request_id = :br,
                           attempts = CASE WHEN :n > 0 THEN 0 ELSE attempts END, next_attempt_at = :now, updated_at = :now
                         WHERE batch_id = :b""",
                    {"n": len(keep), "c": 1 if keep else 0, "sa": scan_next,
                     "e": None if keep or first_skip is None else first_skip[0],
                     "br": None if keep or first_skip is None else first_skip[1], "now": now, "b": batch_id})
        except _Lost:
            return {"lost": True}
        # stuck: 고른 것을 잠근 행 재판정이 전부 막았다(첫 사유·문제 자식) -- 루프가 백오프한다(고르기 술어가 보지 않는 판정 --
        # 순수성·다른 배치 참조 경합 -- 으로 같은 자식을 매 틱 다시 고르는 고리를 백오프로 늦춘다).
        stuck = None if keep or first_skip is None else [first_skip[0], first_skip[1]]
        return {"deleted": [r["request_id"] for r in keep], "job_ids": job_ids, "skipped": skipped,
                "scan_next": scan_next, "stuck": stuck}

    def _save_cursor(self, batch_id, scan_after, now) -> None:
        self._db.execute("UPDATE batch_deletions SET scan_after = :sa, updated_at = :now WHERE batch_id = :b",
                         {"sa": scan_after, "now": now, "b": batch_id})

    def finish_batch_delete(self, batch_id, *, now=None) -> dict:
        """마무리(컨트롤러 전용, 한 트랜잭션): 항목 → 배치 → 묘비 잠금 → 유령 재확인(자식이 남았으면 {"remaining": True} -- 청크로
        돌아간다) → 꼬리 DELETE(BATCH_DELETE_TABLES 순 -- 배치 삭제 셋째 경로) → ('batch','delete') 감사(배치 스냅숏 -- status 는
        prior_status 로: 「무엇을 지웠나」이고 Deleting 은 과정이다. 자식 id 는 청크 감사 행에 있다 -- child_request_ids []).
        배치 행의 상태가 Deleting 이 아니면(변조·옛 이미지 롤백 뒤 재롤포워드) 아무것도 지우지 않고 blocked(batch_not_deletable).
        반환 {"done": True, "requests", "chunks"} | {"gone": True} | {"remaining": True} | {"blocked", "request_id"} | {"lost": True}."""
        now = now or utc_now_iso()
        lock = self._lock()
        try:
            with self._db.transaction():
                items = self._db.query(
                    "SELECT seq, status, request_id, reason_code, payload, created_at, updated_at "
                    f"FROM batch_items WHERE batch_id = :b ORDER BY seq{lock}", {"b": batch_id})
                batch = self._db.query_one(f"SELECT * FROM batches WHERE batch_id = :b{lock}", {"b": batch_id})
                d = self._db.query_one(f"SELECT * FROM batch_deletions WHERE batch_id = :b{lock}", {"b": batch_id})
                if d is None:
                    return {"gone": True}
                if batch is not None and batch["status"] != _DELETING:
                    return {"blocked": "batch_not_deletable", "request_id": None}
                if self._db.query_one(f"SELECT 1 AS x FROM requests WHERE {batch_match('b')} LIMIT 1", {"b": batch_id}):
                    return {"remaining": True}
                self._db.execute("DELETE FROM batch_items WHERE batch_id = :b", {"b": batch_id})
                if batch is not None and self._db.execute_count(
                        "DELETE FROM batches WHERE batch_id = :b AND status = 'Deleting'", {"b": batch_id}) != 1:
                    raise _Lost()
                self._db.execute("DELETE FROM batch_deletions WHERE batch_id = :b", {"b": batch_id})
                self._db.execute("DELETE FROM batch_rounds WHERE batch_id = :b", {"b": batch_id})
                _audit_schedule_delete(self._db, batch_id, actor=d["requested_by"], now=now)
                self._db.execute("DELETE FROM batch_schedules WHERE batch_id = :b", {"b": batch_id})
                self._db.execute("DELETE FROM batch_schedule_runs WHERE batch_id = :b", {"b": batch_id})
                shown = None if batch is None else {**batch, "status": d["prior_status"]}
                extra = {"chunked": True, "requested_at": d["requested_at"],
                         "expected_request_count": d["expected_request_count"],
                         "deleted_request_count": d["deleted_request_count"], "chunks": d["chunks"],
                         "max_commit_order": d["max_commit_order"]}
                self._db.execute(
                    """INSERT INTO audit_log (mutation_class, operation, target_key, actor, before_state, after_state, at)
                       VALUES ('batch', 'delete', :b, :actor, :before, NULL, :at)""",
                    {"b": batch_id, "actor": d["requested_by"], "at": now,
                     "before": self._batch_bounded(shown, items, [], dangling=d["dangling"] == 1,
                                                   child_count=_valid_count(d["deleted_request_count"]), extra=extra)})
        except _Lost:
            return {"lost": True}
        return {"done": True, "requests": d["deleted_request_count"], "chunks": d["chunks"]}

    def defer_batch_delete(self, batch_id, *, reason_code, request_id=None, now=None) -> bool:
        """막힘·실패 백오프: attempts+1, last_error·blocked_request_id, next_attempt_at = now + min(15·2^attempts, 900)초. 포기는
        없다(배치 상세·툴바에 「삭제 지연」으로 보이고 저절로 재개된다 -- 묘비는 되돌릴 수 없다). 반환 = 사유가 바뀌었나(루프가
        바뀔 때만 경고 이벤트를 남긴다)."""
        now = now or utc_now_iso()
        with self._db.transaction():
            row = self._db.query_one(
                f"SELECT attempts, last_error FROM batch_deletions WHERE batch_id = :b{self._lock()}", {"b": batch_id})
            if row is None:
                return False
            attempts = _valid_count(row["attempts"]) or 0
            delay = min(DELETE_BACKOFF_BASE_SECONDS * 2 ** min(attempts, 6), BACKOFF_CAP_SECONDS)
            self._db.execute(
                """UPDATE batch_deletions SET attempts = :a, last_error = :e, blocked_request_id = :r,
                       next_attempt_at = :next, updated_at = :now WHERE batch_id = :b""",
                {"a": attempts + 1, "e": reason_code, "r": request_id, "next": iso_plus(now, delay), "now": now,
                 "b": batch_id})
        return row["last_error"] != reason_code

    # ---- 회차 보존 정리(2026-11-16 -- 컨트롤러 batch-round-prune 루프 전용, 모듈 docstring) ----

    def _prune_pick(self, batch_id, *, upto_order, limit, quiet_cut, after=None) -> "tuple[list[dict], int | None]":
        """고르기(잠그지 않음): 경계 이하 자식 중 **지금 지울 수 있어 보이는 것**만 commit_order 순 limit 건 + 다음 훑기 시작점.
        반환 (고른 행들, scan_next) -- after·scan_next 는 commit_order 커서(그 번호 **초과**부터 훑는다), scan_next None = 경계까지
        다 훑었다(다음 호출은 처음부터).

        막힘 조건(요청 비종단·조용한 창·비종단 잡·창 안의 잡·항목 참조)인 자식은 고르면서 건너뛴다 -- 지울 수 없는 자식이 앞자리를
        차지해 진행이 막히지 않게(비종단 잔재 100개가 앞에 있으면 영원히 진행하지 못했다 -- 설계 비판 #2). 잠근 뒤 재판정은 경합
        방어다.

        **창 모양**(2026-11-16 검증 지적): 경계 이하 자식을 `ORDER BY batch_id, commit_order LIMIT 창`(idx_requests_batch_order 를
        창만큼만 읽는다)으로 먼저 자른 FROM 서브쿼리 **바깥에서** 판정한다. 판정을 같은 WHERE 에 두면 PG16 이 판정 서브쿼리의
        선택도를 모른 채(IS NULL 기본 선택도 둘 → rows=1 추정) Bitmap Heap Scan + top-N 정렬을 골라 경계 이하 **전부**에 판정을
        돌렸다(로컬 PG16, 경계 이하 2.5만: 고르기 80ms·청크 ~100ms -- 청크 비용이 청크 크기가 아니라 남은 대기량에 비례). LIMIT 을
        품은 서브쿼리는 PG 가 바깥 조건을 안으로 밀어 넣지 못해 창 크기가 판정 횟수의 상한이다. 한 호출은 창을 넘겨 가며
        PRUNE_PICK_SCAN_BUDGET 행까지만 훑고, 다 못 훑었으면 scan_next 를 돌려 루프(batch_round_prune._SCAN_FROM)가 다음 호출을 그
        뒤부터 시작한다 -- 막힌 자식이 앞에 아무리 많아도 호출마다 비용이 묶이고 진행이 멈추지 않는다(건너뛴 막힌 자식은 경계 끝까지
        훑은 뒤 처음부터 다시 본다). limit 건을 채우면 마지막으로 고른 자식이 scan_next 다(그 뒤는 아직 안 봤다).
        판정 꼴이 스칼라 서브쿼리(… LIMIT 1) IS NULL 인 이유: PG 가 anti-join 을 Hash + data_jobs 전체 Seq Scan 으로 바꾸지
        못하게(list_summaries 와 같은 이유). 시각을 모르는 행(updated_at NULL)은 고르지 않는다(CASE 의 NULL 은 ELSE 0 --
        _recently_touched 와 같은 fail-closed)."""
        rt, jt = sorted(_TERMINAL_REQ), sorted(_TERMINAL_JOB)
        window = PRUNE_PICK_WINDOW
        lo = after if isinstance(after, int) and not isinstance(after, bool) and after >= 0 else 0
        params = {"b": batch_id, "upto": int(upto_order), "cut": quiet_cut, "w": window,
                  **{f"t{i}": s for i, s in enumerate(rt)}, **{f"j{i}": s for i, s in enumerate(jt)}}
        sql = f"""SELECT c.request_id, c.commit_order,
                         CASE WHEN c.state IN ({", ".join(f":t{i}" for i in range(len(rt)))})
                                   AND c.updated_at <= :cut
                                   AND (SELECT 1 FROM data_jobs j WHERE j.request_id = c.request_id
                                          AND (j.state NOT IN ({", ".join(f":j{i}" for i in range(len(jt)))})
                                               OR j.updated_at IS NULL OR j.updated_at > :cut) LIMIT 1) IS NULL
                                   AND (SELECT 1 FROM batch_items bi WHERE bi.request_id = c.request_id LIMIT 1) IS NULL
                              THEN 1 ELSE 0 END AS ok
                    FROM (SELECT batch_id, request_id, commit_order, state, updated_at FROM requests
                           WHERE {batch_match('b')} AND commit_order > :lo AND commit_order <= :upto
                           ORDER BY batch_id, commit_order LIMIT :w) c
                   ORDER BY c.batch_id, c.commit_order"""
        picked: list[dict] = []
        scanned = 0
        while True:
            rows = self._db.query(sql, {**params, "lo": lo})
            for row in rows:
                if row["ok"] == 1:
                    picked.append(row)
                    if len(picked) >= limit:
                        return picked, row["commit_order"]
            scanned += len(rows)
            last = rows[-1]["commit_order"] if rows else None
            if len(rows) < window or isinstance(last, bool) or not isinstance(last, int):
                return picked, None           # 경계까지 다 훑었다
            lo = last
            if scanned >= PRUNE_PICK_SCAN_BUDGET:
                return picked, lo

    def _prune_lock(self, rids) -> "tuple[list[dict], dict]":
        """잠금(삭제 경로와 같은 순서 -- requests(request_id 순) → data_jobs). (잠근 요청 행들, {request_id: 잡들}). 테스트가
        이 메서드를 감싸 「고른 뒤·잠그기 전」 경합을 흉내 낸다."""
        lock = self._lock()
        reqs = self._query_in("SELECT * FROM requests WHERE request_id IN ({}) ORDER BY request_id" + lock, rids)
        jobs_by_rid: dict[str, list] = {}
        for j in self._query_in(
                f"SELECT {_JOB_COLUMNS} FROM data_jobs WHERE request_id IN ({{}}) "
                f"ORDER BY request_id, created_at, job_id{lock}", rids):
            jobs_by_rid.setdefault(j["request_id"], []).append(j)
        return sorted(reqs, key=lambda r: r["request_id"]), jobs_by_rid

    def prune_round_children(self, batch_id, *, upto_order, limit, actor, artifact_base, quiet_seconds,
                             audit_extra=None, now=None, scan_after=None) -> dict:
        """회차 보존 정리 한 청크 = 한 트랜잭션(batch_round_prune 루프가 고른 경계 upto_order 이하의 그 배치 자식 ≤ limit 개).
        반환 {"deleted": [request_id], "job_ids": [...], "picked": 고른 수, "limit": limit, "skipped": {사유: 수},
        "schedule_gone": bool, "lost": bool, "scan_next": commit_order | None} -- 아무것도 못 지웠으면 아무것도 쓰지 않았다
        (감사·카운터 없음). scan_after·scan_next 는 고르기 커서(_prune_pick docstring -- 루프가 배치마다 들고 다음 호출에 넘긴다,
        None = 처음부터 / 경계까지 다 훑음). _Lost 면 scan_next = scan_after(롤백된 자식을 건너뛰지 않는다).

          1) 고르기(_prune_pick -- 잠그지 않음, 창 단위로 훑으며 막힌 자식은 건너뛴다). 없으면 끝.
          2) 잠금 requests(request_id 순) → data_jobs(_prune_lock)
          3) 스케줄 확인 batch_schedules FOR UPDATE -- 잠금 순서의 **맨 끝**(배치 단위 삭제 꼬리와 같은 방향; 스케줄을 먼저 잡으면
             requests → … → batch_schedules 인 배치 단위 삭제와 역순이라 PG 40P01). 행이 없으면(그 사이 스케줄·배치를 지웠다)
             schedule_gone -- 아무것도 지우지 않는다(스케줄을 지우면 정리도 멈춘다).
          4) 잠근 행으로 다시 판정(fail-closed, 첫 해당이 사유 -- 감사 JSON 의 키로만 남는다): 사라진 행 request_not_found ·
             batch_id 다름/commit_order > upto batch_changed · 어느 항목이든 가리킴 batch_child_not_deletable · 요청 비종단
             request_not_deletable · 비종단 잡 request_job_active · 조용한 창 안(시각 모름 포함) request_recently_finished
          5) _purge_locked(per_request_audit=False) -- PURGED_TABLES 삭제 + 정리 아웃박스(requested_by = actor), CAS 패배는 _Lost
          6) 감사 1행 ('batch', 'prune_rounds', batch_id) -- before = _prune_bounded(요약 + audit_extra)
          7) 스케줄 칸 pruned_at·pruned_total(누적) -- **updated_at 은 절대 건드리지 않는다**(발사·기록 CAS 의 「사람이 그 사이
             고쳤나」 표지라 밀면 다음 회차가 lost 가 된다)
        _Lost 면 롤백하고 lost(루프가 다음 틱에 다시 고른다). 트랜잭션을 이 메서드가 소유한다."""
        now = now or utc_now_iso()
        out = {"deleted": [], "job_ids": [], "picked": 0, "limit": limit, "skipped": {},
               "schedule_gone": False, "lost": False, "scan_next": None}
        if (isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0
                or isinstance(upto_order, bool) or not isinstance(upto_order, int) or upto_order < 1):
            return out
        lock = self._lock()
        quiet_cut = iso_plus(now, -int(quiet_seconds))
        skipped: dict[str, int] = {}

        def skip(reason):
            skipped[reason] = skipped.get(reason, 0) + 1

        try:
            with self._db.transaction():
                picked, out["scan_next"] = self._prune_pick(batch_id, upto_order=upto_order, limit=limit,
                                                            quiet_cut=quiet_cut, after=scan_after)
                out["picked"] = len(picked)
                if not picked:
                    return out
                rids = sorted(r["request_id"] for r in picked)
                reqs, jobs_by_rid = self._prune_lock(rids)
                sched = self._db.query_one(
                    f"SELECT schedule_id FROM batch_schedules WHERE batch_id = :b{lock}", {"b": batch_id})
                if sched is None:
                    out["schedule_gone"] = True
                    return out
                found = {r["request_id"] for r in reqs}
                for rid in rids:
                    if rid not in found:
                        skip("request_not_found")
                referenced = {x["request_id"] for x in self._query_in(
                    "SELECT request_id FROM batch_items WHERE request_id IN ({})", rids)}
                keep = []
                for r in reqs:
                    jobs = jobs_by_rid.get(r["request_id"], [])
                    co = r["commit_order"]
                    if (r["batch_id"] != batch_id or isinstance(co, bool) or not isinstance(co, int)
                            or co > upto_order):
                        skip("batch_changed")
                    elif r["request_id"] in referenced:
                        skip("batch_child_not_deletable")
                    elif r["state"] not in _TERMINAL_REQ:
                        skip("request_not_deletable")
                    elif any(j["state"] not in _TERMINAL_JOB for j in jobs):
                        skip("request_job_active")
                    elif self._recently_touched(r, jobs, now=now, quiet_seconds=quiet_seconds):
                        skip("request_recently_finished")
                    else:
                        keep.append(r)
                out["skipped"] = skipped
                if not keep:
                    return out
                kept_jobs = {r["request_id"]: jobs_by_rid.get(r["request_id"], []) for r in keep}
                job_ids = self._purge_locked(keep, kept_jobs, actor=actor, artifact_base=artifact_base, now=now,
                                             batch_id=batch_id, per_request_audit=False)
                summary = {"batch_id": batch_id, **(audit_extra or {}),
                           **self._prune_summary(keep, kept_jobs, job_ids), "skipped": dict(skipped)}
                self._db.execute(
                    """INSERT INTO audit_log (mutation_class, operation, target_key, actor, before_state, after_state, at)
                       VALUES ('batch', 'prune_rounds', :b, :actor, :before, NULL, :at)""",
                    {"b": batch_id, "actor": actor, "before": self._prune_bounded(summary), "at": now})
                self._db.execute(
                    """UPDATE batch_schedules SET pruned_at = :now, pruned_total = COALESCE(pruned_total, 0) + :n
                        WHERE batch_id = :b""", {"now": now, "n": len(keep), "b": batch_id})
        except _Lost:
            again = scan_after if isinstance(scan_after, int) and not isinstance(scan_after, bool) else None
            return {**out, "deleted": [], "job_ids": [], "skipped": skipped, "lost": True, "scan_next": again}
        out["deleted"] = [r["request_id"] for r in keep]
        out["job_ids"] = job_ids
        return out

    @staticmethod
    def _prune_summary(reqs, jobs_by_rid, job_ids) -> dict:
        """정리 감사의 본문: 지운 수·잡 수·상태별 수·생성 시각 범위 + 자식마다 최소 기록(id·상태·생성 시각·owner_username·
        dest_owner·잡 {id, 상태, tool}). 자식별 32 KiB 스냅숏(_snapshot)은 남기지 않는다(설계 §14 -- 결과 메시지·전이 전문은
        사라진다).

        실행 근거 칸이 run_as_root 가 아닌 이유(d29 라이브 실증 -- 감사 971·972·975 의 14행이 모두 null 이었다): 정리 대상은
        배치 자식뿐인데 orchestrator 는 자식 payload 에 run_as_root 를 싣지 않는다(실려 있으면 DB 변조 -- identity.privilege_policy).
        배치 자식의 root 근거는 privilege_policy 의 배치 자식 판정(특권 목록, 자식마다 같은 값)이라 칸에 담을 정보가 없다. 대신
        자식 payload 에 얼린 값 중 지우면 사라지는 둘을 남긴다:
          owner_username -- 배치의 실행 신원 지정(_materialize 가 batches.owner_username 을 옮긴다). None = 지정 없음(키 부재 --
                            비특권 배치의 정상 모양, 모름이 아니다) 또는 문자열이 아닌 변조 값.
          dest_owner     -- 직접 경로 sync 목적지의 결과 소유 블록(k8s_access.direct_dest_owner)에서 {"rule", "owner"} 만
                            (owner 는 rule "storage" 일 때의 "uid:gid"). None = 해당 없음(scan·rm·명시 chown -- 키 부재) 또는
                            dict 가 아닌 변조 값. storage·pv_root 는 싣지 않는다(목적지 경로를 싣지 않는 최소 기록 원칙).
        값은 _ID_MAX 로 접는다(정상 값은 계정 아이디·"uid:gid" 라 짧다 -- 변조로 거대해진 값이 32 KiB 를 혼자 채우지 않게)."""
        states: dict = {}
        children = []
        for r in reqs:
            st = r.get("state")
            states[str(st)] = states.get(str(st), 0) + 1
            payload = _parse(r.get("payload"))
            payload = payload if isinstance(payload, dict) else {}
            children.append({
                "request_id": _clip(r["request_id"]), "state": _clip(st), "created_at": _clip(r.get("created_at")),
                "owner_username": _short_str(payload.get("owner_username")),
                "dest_owner": _prune_dest_owner(payload.get("dest_owner")),
                "jobs": [{"job_id": _clip(j["job_id"]), "state": _clip(j["state"]), "tool": _clip(j["tool"])}
                         for j in jobs_by_rid.get(r["request_id"], [])]})
        stamps = [r.get("created_at") for r in reqs if isinstance(r.get("created_at"), str)]
        return {"deleted_count": len(reqs), "job_count": len(job_ids), "states": states,
                "oldest_created_at": min(stamps) if stamps else None,
                "newest_created_at": max(stamps) if stamps else None,
                "children": children, "truncated": False}

    @staticmethod
    def _prune_bounded(summary) -> str:
        """정리 감사 before_state -- 32 KiB 상한(감사가 정리를 막는 일은 없다, _bounded 원칙). 넘으면 단계적으로 줄인다:
        children[].jobs 를 뺀다(id·상태·생성 시각·owner_username·dest_owner 는 남는다 -- 둘은 _ID_MAX 로 접혀 있어 청크 100 이면
        이 단계에서 들어간다) → children 을 request_id 목록으로 → 목록을 비우고 수만 남긴다(truncated). 그래도 넘으면
        (변조로 거대해진 값) 고정 키의 짧은 값만."""
        text = _fits(summary)
        if text is not None:
            return text
        snap = {**summary, "truncated": True}
        children = summary.get("children") or []
        for level in ([{k: v for k, v in c.items() if k != "jobs"} for c in children],
                      [c["request_id"] for c in children],
                      []):
            snap["children"] = level
            text = _fits(snap)
            if text is not None:
                return text
        keys = ("batch_id", "schedule_id", "keep_rounds", "rounds_recorded", "cut_round_seq", "upto_order",
                "anchor_order", "deleted_count", "job_count")
        return dump_json({**{k: _clip(summary.get(k)) if isinstance(summary.get(k), str) else summary.get(k)
                             for k in keys if not isinstance(summary.get(k), (dict, list))},
                          "children": [], "truncated": True})

    def round_children_exist(self, batch_id, *, upto_order) -> bool:
        """경계 이하 자식이 하나라도 있나(거르기 없이 LIMIT 1 탐침) -- 루프의 막힘 경고(고를 수 있는 것이 0 인데 자식은 남음 =
        비종단 잔재·항목 참조)용."""
        return self._db.query_one(
            f"SELECT 1 AS x FROM requests WHERE {batch_match('b')} AND commit_order <= :upto "
            "ORDER BY batch_id, commit_order LIMIT 1", {"b": batch_id, "upto": int(upto_order)}) is not None

    def pending_requested_by(self, actor) -> int:
        """이 actor 가 넣은 정리 대기 행 수(만료 행 제외) -- 회차 보존 정리 루프가 자기 대기 행을 상한(BACKLOG_MAX) 아래로
        묶는다(사람이 지운 작업의 정리를 굶기지 않게). 새 kind 를 만들지 않는 이유: 정리 행은 요청 삭제와 같은 끝(finish
        scrub)을 가져야 하고, request-purger 는 모르는 kind 를 purge_row_invalid 로 멈춘다."""
        return int(self._db.query_one(
            "SELECT COUNT(*) AS n FROM request_purges WHERE requested_by = :a AND (kind IS NULL OR kind <> :k)",
            {"a": actor, "k": EXPIRY_KIND})["n"])

    def _enqueue(self, request_id, out_jobs, *, old, artifact_base, actor, now, purge_group=None) -> None:
        """아웃박스 행 INSERT -- 호출자 트랜잭션 안. 같은 request_id 의 행이 이미 있으면(지운 요청이 DB 복원으로 되살아나
        purge_target_still_present 로 멈춰 있던 것을 다시 지움) PK 충돌로 삭제 전체가 500 이 되지 않게 그 행을 새 삭제로
        갱신한다: 잡 목록은 합집합(옛 행만 아는 잡의 열쇠를 잃지 않는다), 단계·실패 이력은 처음부터, base 는 지금 값.
        old = 호출자가 같은 트랜잭션에서 (PG 는 잠가) 읽은 기존 행({"jobs"}) 또는 None(행 없음) -- _purge_locked 가 묶음째
        한 번에 읽는다.

        결과 파일 만료 정리 중(kind 'expiry')인 요청을 지우면 그 행도 여기로 온다 -- 같은 규칙으로 요청 삭제 행이 된다
        (kind NULL). 정리 루프가 그 틱에 옛 모양(만료)으로 읽은 행을 이어서 단계만 바꿔 써도(advance) 잡 집합이 같고 진행
        판정은 FS·k8s 실상태라 결론이 같다 -- 끝은 kind 를 다시 보고(finish_expiry 의 kind 조건) 요청 삭제의 finish 로 간다.
        purge_group(2026-11-19): 정리 레인(배치 청크 삭제 = 그 batch_id, 나머지 None -- due() 공평성). 기존 행을 새 삭제로 바꿀 때도
        이 삭제의 값으로 덮는다."""
        if old is None:
            self._db.execute(
                f"""INSERT INTO request_purges ({_ROW_COLUMNS})
                    VALUES (:r, :jobs, :base, 'k8s', NULL, 0, NULL, :now, :by, :now, :now, NULL, :g)""",
                {"r": request_id, "jobs": dump_json(out_jobs), "base": artifact_base, "now": now, "by": actor,
                 "g": purge_group})
            return
        seen = {j["job_id"] for j in out_jobs}
        prior = _parse(old["jobs"])
        merged = out_jobs + [j for j in (prior if isinstance(prior, list) else [])
                             if isinstance(j, dict) and isinstance(j.get("job_id"), str)
                             and j["job_id"] not in seen]
        self._db.execute(
            """UPDATE request_purges SET jobs = :jobs, artifact_base = :base, stage = 'k8s', outcomes = NULL,
                   attempts = 0, last_error = NULL, next_attempt_at = :now, requested_by = :by,
                   requested_at = :now, updated_at = :now, kind = NULL, purge_group = :g
               WHERE request_id = :r""",
            {"r": request_id, "jobs": dump_json(merged), "base": artifact_base, "now": now, "by": actor,
             "g": purge_group})

    @staticmethod
    def _recently_touched(req, jobs, *, now, quiet_seconds) -> bool:
        stamps = [req["updated_at"], *(j["updated_at"] for j in jobs)]
        if any(not isinstance(s, str) for s in stamps):
            return True                     # 모름 = 지우지 않는다(신뢰 경계, fail-closed)
        return max(stamps) > iso_plus(now, -int(quiet_seconds))

    @staticmethod
    def _outbox_job(job) -> dict:
        refs = _parse(job["phase_refs"])
        uri = job["artifact_uri"]
        return {"job_id": job["job_id"],
                "phase_refs": refs if isinstance(refs, dict) else None,
                "artifact_uri": uri if isinstance(uri, str) else None}

    def _transitions(self, kind, entity_id) -> "tuple[list, bool]":
        # 최신 _TRANSITIONS_MAX 건(컨펌·취소 같은 사람 행위는 뒤쪽 전이다)을 시간 오름차순으로.
        rows = self._db.query(
            """SELECT from_state, to_state, reason_code, actor, at FROM state_transitions
               WHERE entity_kind = :k AND entity_id = :id ORDER BY id DESC LIMIT :n""",
            {"k": kind, "id": entity_id, "n": _TRANSITIONS_MAX + 1})
        return list(reversed(rows[:_TRANSITIONS_MAX])), len(rows) > _TRANSITIONS_MAX

    def _snapshot(self, req, jobs) -> dict:
        """감사 before_state(설계 §3.3). 넣지 않는 것: diag_logs(최대 64KB)·preview_summary·result_summary 원문·
        worker_pool 의 candidates·rejections -- 크기와 경로 노출. payload 는 그대로라 run_as_root·owner_username 이
        보존된다(root 실행 여부의 감사 근거)."""
        truncated = False
        result = self._db.query_one(
            "SELECT terminal_state, reason_code, message, completed_at FROM results WHERE request_id = :r",
            {"r": req["request_id"]})
        if result is not None and isinstance(result["message"], str):
            result["message"] = result["message"][:_MESSAGE_MAX]
        req_transitions, cut = self._transitions("request", req["request_id"])
        truncated = truncated or cut
        out_jobs = []
        for j in jobs:
            wp = _parse(j["worker_pool"])
            ident = wp.get("identity") if isinstance(wp, dict) else None
            identity = ({k: ident.get(k) for k in ("uid", "gid", "privileged", "username")}
                        if isinstance(ident, dict) else None)
            job_transitions, cut = self._transitions("data_job", j["job_id"])
            truncated = truncated or cut
            out_jobs.append({
                "job_id": j["job_id"], "tool": j["tool"], "operation": j["operation"], "state": j["state"],
                "reason_code": j["reason_code"], "storage_name": j["storage_name"],
                "source_storage": j["source_storage"], "destination_storage": j["destination_storage"],
                "source": j["source"], "destination": j["destination"], "target": j["target"],
                "identity": identity, "files_count": j["files_count"], "bytes_count": j["bytes_count"],
                "artifact_uri": j["artifact_uri"], "phase_refs": _parse_or_raw(j["phase_refs"]),
                "created_at": j["created_at"], "updated_at": j["updated_at"],
                "transitions": job_transitions})
        # batch_id: 배치 단위 삭제의 자식이면 소속 배치(단건 경로는 늘 None) -- 배치 행도 함께 지워지므로 자식 감사가
        # 어느 배치였는지를 스스로 말해야 한다(배치 감사 행 ('batch','delete',batch_id) 와 잇는 열쇠).
        request = {k: req.get(k) for k in ("request_id", "operation", "requester_id", "actor", "auth_method",
                                            "resource_key", "priority", "state", "commit_order", "batch_id",
                                            "created_at", "updated_at")}
        request["payload"] = _parse_or_raw(req["payload"])
        return {"request": request, "result": result, "transitions": req_transitions, "jobs": out_jobs,
                "events_deleted": None, "truncated": truncated}

    @staticmethod
    def _bounded(snapshot, req, jobs) -> str:
        """32 KiB 상한(설계 §3.3). 넘으면 잡 전이 → 요청 전이 순으로 비우고 truncated, 그래도 넘으면(변조된 거대
        payload 등) 신원·상태만 남긴 골격으로 접는다. 감사 행이 실패해 삭제 전체가 막히는 일은 없게 한다."""
        text = _fits(snapshot)
        if text is not None:
            return text
        snapshot["truncated"] = True
        for job in snapshot["jobs"]:
            job["transitions"] = []
        text = _fits(snapshot)
        if text is not None:
            return text
        snapshot["transitions"] = []
        text = _fits(snapshot)
        if text is not None:
            return text
        payload = snapshot["request"].get("payload")
        payload = payload if isinstance(payload, dict) else {}
        skeleton = {
            "request": {**{k: snapshot["request"].get(k) for k in (
                "request_id", "operation", "requester_id", "actor", "auth_method", "state", "batch_id",
                "created_at", "updated_at")},
                "run_as_root": payload.get("run_as_root"), "owner_username": payload.get("owner_username")},
            "result": None,
            "transitions": [],
            "jobs": [{k: j.get(k) for k in ("job_id", "tool", "operation", "state", "identity")}
                     for j in snapshot["jobs"]],
            "events_deleted": snapshot["events_deleted"],
            "truncated": True,
        }
        text = _fits(skeleton)
        if text is not None:
            return text
        # 최후: id 만(값 자체가 거대한 변조 행). 잡 id 는 들어가는 만큼.
        ids, minimal = [], {"request": {"request_id": str(req["request_id"])[:_RAW_MAX]},
                            "job_ids": [], "truncated": True}
        for j in jobs:
            ids.append(str(j["job_id"])[:64])
            if len(dump_json({**minimal, "job_ids": ids}).encode("utf-8")) > SNAPSHOT_MAX_BYTES:
                ids.pop()
                break
        return dump_json({**minimal, "job_ids": ids})

    @staticmethod
    def _batch_bounded(batch, items, rids, *, dangling, child_count=None, extra=None) -> str:
        """배치 감사 before_state('batch','delete' 행) -- 32 KiB 상한. 자식 각자의 감사 행이 그 자식의 전부(소속 batch_id·
        payload 포함)를 담으므로 여기선 배치 고유 정보(이름·메모·옵션·실행 신원·항목 -- 배치 행과 함께 지워져 다른 어디에도
        남지 않는다)가 우선이고, 항목 중에서도 **자식이 없는 항목**(Rejected·Queued 등 -- 대상·거부 사유가 여기뿐이다)이
        우선이다. item_count(전체 항목 수)·items_kept(남긴 항목 수)·child_count 는 늘 남는다.

        넘치면(truncated) 아래 순서로 줄인다 -- 단계마다 남는 자리만큼 **자식 id**(가장 중복된 정보: 자식 감사 행마다
        batch_id 가 있다)를 마지막에 채운다:
          1. 항목 전부 그대로
          2. 자식이 있는 항목만 줄인 모양(_lean_item -- payload 를 빼고 값이 null 인 키도 뺀 {seq, status[, request_id]
             [, reason_code]}). 대상은 그 자식의 감사 행에 있다 -- 자식 없는 항목의 대상은 남긴다
          3. 모든 항목을 줄인 모양(거부 사유는 남는다)
          4. 3단계 모양의 항목을 **들어가는 만큼만**: 자식 없는 항목 먼저, 그다음 자식 있는 항목(각각 seq 순). 출력은
             seq 순. 예전엔 3단계 다음이 「항목 비움」이라 경로가 40자 안팎인 항목 ~600개부터 항목이 통째로 사라지고
             중복인 자식 id 만 남았다(2026-10-11 검증 지적)
          5. 배치 행 자체가 거대하면(변조) 골격 키만 원문 앞부분으로 두고 1~4 를 다시
        감사가 삭제를 막는 일은 없다(단건 _bounded 와 같은 원칙). options·payload 는 _parse_or_raw -- 깨진 JSON 도 원문
        일부를 남긴다.
        child_count(2026-11-19 청크 삭제 마무리): 자식 id 를 싣지 않고(청크 감사 행에 있다) 지운 자식 수만 -- 없으면 len(rids).
        extra: 늘 남는 최상위 키(청크 삭제의 chunked·시작 시각·확인 창 수·지운 수·청크 수·최대 commit_order)."""
        b = None
        if batch is not None:
            b = {k: batch.get(k) for k in _BATCH_KEYS}
            if isinstance(b["note"], str):
                b["note"] = b["note"][:_MESSAGE_MAX]
            b["options"] = _parse_or_raw(batch.get("options"))
        full = [{"seq": it["seq"], "status": it["status"], "request_id": it["request_id"],
                 "reason_code": it["reason_code"], "payload": _parse_or_raw(it["payload"])} for it in items]
        extra = dict(extra or {})
        kids = len(rids) if child_count is None else child_count
        snap = {"batch": b, "dangling": dangling, "items": full, "item_count": len(full), "items_kept": len(full),
                "child_count": kids, "child_request_ids": list(rids), **extra, "truncated": False}
        text = _fits(snap)
        if text is not None:
            return text
        snap["truncated"] = True
        lean = [_lean_item(it) for it in full]
        ladder = (full,
                  [it if it["request_id"] is None else _lean_item(it) for it in full],
                  lean)
        heads = [b] if b is None else [b, {k: _clip(b.get(k)) for k in _BATCH_SKELETON_KEYS}]
        for head in heads:
            snap["batch"] = head
            for level in ladder:
                snap["items"], snap["items_kept"] = level, len(level)
                text = RequestPurgesRepository._with_ids_that_fit(snap, rids)
                if text is not None:
                    return text
            text = RequestPurgesRepository._with_items_that_fit(snap, lean, rids)
            if text is not None:
                return text
        return dump_json({"batch": None, "dangling": dangling, "items": [], "item_count": len(full),
                          "items_kept": 0, "child_count": kids, "child_request_ids": [], **extra, "truncated": True})

    @staticmethod
    def _with_items_that_fit(snap, lean, rids) -> "str | None":
        """_batch_bounded 4단계: lean 항목을 자식 없는 것 먼저(그다음 자식 있는 것, 각각 seq 순) 들어가는 만큼 담고(출력은
        seq 순), 남는 자리에 자식 id 를 채운 직렬화. 항목 하나 없이도 넘치면 None. 크기는 한 번 직렬화한 값에 항목마다의
        바이트를 더해 센다(_with_ids_that_fit 과 같은 이유) -- 마지막 _fits 가 계산을 검증한다."""
        snap["items"], snap["items_kept"], snap["child_request_ids"] = [], 0, []
        if _fits(snap) is None:
            return None
        size = len(dump_json(snap).encode("utf-8"))
        order = [it for it in lean if "request_id" not in it] + [it for it in lean if "request_id" in it]
        kept: list[dict] = []
        for it in order:
            add = len(dump_json(it).encode("utf-8")) + (2 if kept else 0)        # ", " 구분자
            if size + add > SNAPSHOT_MAX_BYTES:
                break
            kept.append(it)
            size += add
        while True:
            chosen = sorted(kept, key=lambda it: (not isinstance(it["seq"], int), it["seq"]
                                                  if isinstance(it["seq"], int) else str(it["seq"])))
            snap["items"], snap["items_kept"] = chosen, len(chosen)
            text = RequestPurgesRepository._with_ids_that_fit(snap, rids)
            if text is not None or not kept:
                return text
            kept.pop()

    @staticmethod
    def _with_ids_that_fit(snap, rids) -> "str | None":
        """snap(자식 id 를 뺀 나머지는 고정)에 자식 id 를 들어가는 만큼 채운 직렬화. id 가 하나도 없이도 넘치면 None.
        한 번 직렬화한 크기에 id 마다의 바이트를 더한다(id 마다 전체를 다시 직렬화하면 자식 1000개에서 수십 MB 를
        직렬화한다) -- 마지막 _fits 가 계산을 검증한다."""
        snap["child_request_ids"] = []
        if _fits(snap) is None:
            return None
        size = len(dump_json(snap).encode("utf-8"))
        kept: list[str] = []
        for rid in rids:
            rid = str(rid)[:_ID_MAX]
            add = len(dump_json(rid).encode("utf-8")) + (2 if kept else 0)        # ", " 구분자
            if size + add > SNAPSHOT_MAX_BYTES:
                break
            kept.append(rid)
            size += add
        snap["child_request_ids"] = kept
        text = _fits(snap)
        while text is None and kept:
            kept.pop()
            text = _fits(snap)
        return text

    # ---- 아웃박스(컨트롤러 request-purge 루프 전용) ----

    @staticmethod
    def _hydrate(row) -> "dict | None":
        """jobs·outcomes 를 디코드한다. jobs 가 깨졌거나 목록이 아니면 jobs·job_ids = None(모름 -- 루프는 진행하지
        않는다). job_ids 는 문자열 job_id 만(형식 검사는 FS 를 만지는 쪽 -- artifact_trash -- 이 다시 한다)."""
        if row is None:
            return None
        jobs = _parse(row["jobs"])
        if isinstance(jobs, list):
            row["jobs"] = jobs
            row["job_ids"] = [j["job_id"] for j in jobs
                              if isinstance(j, dict) and isinstance(j.get("job_id"), str)]
        else:
            row["jobs"] = None
            row["job_ids"] = None
        outcomes = _parse(row["outcomes"])
        row["outcomes"] = outcomes if isinstance(outcomes, dict) else {}
        return row

    def get(self, request_id) -> "dict | None":
        return self._hydrate(self._db.query_one(
            f"SELECT {_ROW_COLUMNS} FROM request_purges WHERE request_id = :r", {"r": request_id}))

    def due(self, now=None, *, limit: int = 20, skip_stages=()) -> list[dict]:
        """재시도 시각이 된 행 -- **재시도 시각 순**(같으면 오래된 삭제부터). 삭제 순이면 k8s 단계에서 오래 기다리는
        행(죽은 노드의 Terminating 파드)이 상한(limit)만큼 쌓였을 때 그 행들이 매 틱 가장 오래된 due 라 새 삭제가
        k8s 단계조차 시작하지 못한다(2026-10-09 검증 지적) -- 대기 행은 defer 로 재시도 시각이 뒤로 밀리므로 이 순서가
        돌림차례를 만든다. 새 삭제의 재시도 시각 = 삭제 시각. skip_stages: 루프가 따로 도는 단계(request_purger 는
        'purging' 을 전역 purge 파드 단계에서 다룬다 -- 파드를 기다리는 purging 행들이 상한을 채우지 않게 SQL 에서
        뺀다. 모르는 단계 문자열(변조)은 빠지지 않는다 -- 루프가 보고 purge_row_invalid 로 표면화).

        **레인 공평성**(2026-11-19, 설계 D7): purge_group(배치 청크 삭제가 넣은 행 = 그 batch_id, 나머지 NULL) 단위로 레인마다
        1등, 그다음 2등… 순서로 돌아가며 집는다(ROW_NUMBER() OVER (PARTITION BY COALESCE(purge_group, ''))). 레인 안 순서는 위의
        재시도 시각 돌림차례 그대로이고, NULL 레인 하나에 단건·동기 배치·회차 보존 정리·만료가 지금처럼 선다 -- 5만 자식 배치를
        지운 뒤에도 그 뒤의 삭제가 첫 스윕(~10시간)을 기다리지 않는다(큰 배치 삭제 k개가 동시에 돌면 NULL 레인은 ≥ 1/(k+1) 몫).
        sqlite ≥ 3.25·PG 모두 윈도 함수를 지원한다.

        **순위는 키 열로만 매기고 LIMIT 한 뒤 전체 열을 읽는다**(2026-11-19 검증 지적): 윈도 서브쿼리가 jobs JSON 을 포함한 전체
        열을 실은 채 due 행 전부를 정렬하면 5만 행 한 레인에서 로컬 PG16 ~167ms(대기열 크기에 비례)였다. 키 열(request_id·
        purge_group·next_attempt_at·requested_at)만 정렬하고 고른 limit 행만 기본 키로 다시 읽는다. 비용은 여전히 due 행 수에
        비례한다(정렬 -- 실측은 docs/CHANGELOG 2026-11-19, BACKLOG 「정리 루프 틱 비용」)."""
        skip = list(skip_stages)
        params = {"now": now or utc_now_iso(), "n": limit, **{f"s{i}": s for i, s in enumerate(skip)}}
        not_in = (" AND stage NOT IN (" + ", ".join(f":s{i}" for i in range(len(skip))) + ")") if skip else ""
        cols = ", ".join("p." + c.strip() for c in _ROW_COLUMNS.split(","))
        rows = self._db.query(
            f"""SELECT {cols} FROM (
                  SELECT request_id, lane_rank, next_attempt_at, requested_at FROM (
                    SELECT request_id, next_attempt_at, requested_at,
                           ROW_NUMBER() OVER (PARTITION BY COALESCE(purge_group, '')
                                              ORDER BY next_attempt_at, requested_at, request_id) AS lane_rank
                      FROM request_purges WHERE next_attempt_at <= :now{not_in}) w
                   ORDER BY lane_rank, next_attempt_at, requested_at, request_id LIMIT :n) t
                JOIN request_purges p ON p.request_id = t.request_id
                ORDER BY t.lane_rank, t.next_attempt_at, t.requested_at, t.request_id""", params)
        return [self._hydrate(r) for r in rows]

    def expedite(self, request_id, *, now=None) -> None:
        """이 요청의 k8s 정리를 줄의 맨 앞으로 -- 새 작업이 그 실행이 사라지기를 기다린다(stepper._leftover_hold). 큰 배치를 지운 뒤면 제 차례가 몇
        시간 뒤라, 아무도 지우지 않은 채 새 작업이 시한에 닿는다. 때가 된 행만: 실패·대기의 재시도 간격은 지킨다. 지운 요청이 아니면 no-op.
        옮긴 행끼리의 순서는 남긴다(2026… → 1026…, 되풀이해도 같은 값) -- 모두 같은 시각이면 방금 다녀간 행이 다시 맨 앞이 되어(due 의 돌림차례)
        죽은 노드의 파드 수십 건이 지울 수 있는 행을 시한까지 막는다."""
        self._db.execute(
            """UPDATE request_purges SET next_attempt_at = '1' || substr(next_attempt_at, 2)
               WHERE request_id = :r AND stage = 'k8s' AND next_attempt_at <= :now""", {"r": request_id, "now": now or utc_now_iso()})

    def unsettled_submits(self, request_id) -> list:
        """지운 요청의 잡들이 답을 받지 못한 실행 create 를 보낸 시각들(purged_jobs.exec_unsettled_at -- execution.submit_unsettled 의 재료)."""
        return [r["exec_unsettled_at"] for r in self._db.query(
            "SELECT exec_unsettled_at FROM purged_jobs WHERE request_id = :r AND exec_unsettled_at IS NOT NULL", {"r": request_id})]

    def in_stage(self, stage) -> list[dict]:
        rows = self._db.query(
            f"SELECT {_ROW_COLUMNS} FROM request_purges WHERE stage = :s ORDER BY requested_at, request_id",
            {"s": stage})
        return [self._hydrate(r) for r in rows]

    def advance(self, request_id, stage, *, outcomes: "dict | None" = None, now=None) -> bool:
        """다음 단계로. 진행은 실패 이력을 지운다(attempts 0·last_error NULL·즉시 재시도). outcomes None 은 기존 값
        유지(정보용 -- 진행 판정은 FS·k8s 실상태에서 한다)."""
        if stage not in STAGES:
            raise ValueError(f"unknown purge stage: {stage!r}")
        now = now or utc_now_iso()
        return self._db.execute_count(
            """UPDATE request_purges SET stage = :s, attempts = 0, last_error = NULL,
                   next_attempt_at = :now, updated_at = :now,
                   outcomes = COALESCE(:o, outcomes)
               WHERE request_id = :r""",
            {"s": stage, "now": now, "o": dump_json(outcomes) if outcomes is not None else None,
             "r": request_id}) == 1

    def defer(self, request_id, *, seconds, reason_code=None, outcomes: "dict | None" = None, now=None) -> bool:
        """실패가 아닌 대기(예: 파드 종료 대기) -- attempts 는 그대로. last_error 는 지금의 지연 사유로 바꾼다(None =
        지연 표면화 없음 -- 앞선 실패가 풀려 대기만 남았다는 뜻이라 지운다). outcomes None 은 기존 값 유지(advance 와
        같은 규칙 -- k8s 단계가 여러 틱에 걸쳐 지운 객체 수를 누적한다). 반환 = last_error 가 바뀌었나(호출자가 바뀔
        때만 이벤트를 남겨 스팸을 막는다)."""
        now = now or utc_now_iso()
        with self._db.transaction():
            row = self._db.query_one(
                f"SELECT last_error FROM request_purges WHERE request_id = :r{self._lock()}", {"r": request_id})
            if row is None:
                return False
            self._db.execute(
                """UPDATE request_purges SET next_attempt_at = :next, last_error = :e, updated_at = :now,
                       outcomes = COALESCE(:o, outcomes)
                   WHERE request_id = :r""",
                {"next": iso_plus(now, max(int(seconds), 0)), "e": reason_code, "now": now, "r": request_id,
                 "o": dump_json(outcomes) if outcomes is not None else None})
        return row["last_error"] != reason_code

    def fail(self, request_id, *, reason_code, interval, now=None) -> bool:
        """실패 백오프: attempts+1, last_error, next_attempt_at = now + min(interval × 2^min(attempts, 6), 900).
        포기 상태는 없다 -- 지연(stalled)으로 표면화하고 계속 재시도한다(조용한 포기 금지). 반환 = last_error 가
        바뀌었나(purge_failed 이벤트는 바뀔 때만)."""
        now = now or utc_now_iso()
        with self._db.transaction():
            row = self._db.query_one(
                f"SELECT attempts, last_error FROM request_purges WHERE request_id = :r{self._lock()}",
                {"r": request_id})
            if row is None:
                return False
            attempts = row["attempts"] if isinstance(row["attempts"], int) and row["attempts"] >= 0 else 0
            delay = min(max(int(interval), 1) * 2 ** min(attempts, 6), BACKOFF_CAP_SECONDS)
            self._db.execute(
                """UPDATE request_purges SET attempts = :a, last_error = :e, next_attempt_at = :next,
                       updated_at = :now WHERE request_id = :r""",
                {"a": attempts + 1, "e": reason_code, "next": iso_plus(now, delay), "now": now,
                 "r": request_id})
        return row["last_error"] != reason_code

    def target_still_present(self, request_id, job_ids) -> bool:
        """지운 요청·잡 id 가 requests/data_jobs 에 다시 있나(DB 복원·변조). 참이면 루프는 아무것도 지우지 않는다 --
        살아 있는 행의 파드·아티팩트를 아웃박스가 지우게 두지 않는다."""
        if self._db.query_one("SELECT 1 AS x FROM requests WHERE request_id = :r", {"r": request_id}):
            return True
        ids = list(job_ids or [])
        for i in range(0, len(ids), _CHUNK):
            names = {f"i{n}": v for n, v in enumerate(ids[i:i + _CHUNK])}
            if self._db.query_one(
                    "SELECT 1 AS x FROM data_jobs WHERE job_id IN ("
                    + ", ".join(":" + k for k in names) + ") LIMIT 1", names):
                return True
        return False

    def present_targets(self, rows) -> set:
        """target_still_present 의 묶음판 -- rows({request_id, job_ids}) 중 원 요청이나 잡 하나라도 requests/data_jobs
        에 다시 있는 행의 request_id 집합. job_ids None(깨진 행)은 요청만 본다(target_still_present 와 같다).
        정리 루프의 전역 단계(_live_rows)는 틱마다 두 번 purging·files 행 **전부**를 거르는데, 행마다 두 문장이면 큰 배치
        삭제가 남긴 수천 행의 대기열에서 틱이 행 수에 비례해 느려졌다(PG 실측 5000행 1.2초 -- 그중 70%가 이 확인,
        2026-10-11 검증 지적: 컨트롤러는 루프를 한 프로세스에서 차례로 돌려 planner·stepper 틱까지 밀린다). 묶음(_CHUNK)
        마다 한 문장이다."""
        rows = list(rows)
        rids = [r["request_id"] for r in rows]
        owner = {}
        for r in rows:
            for jid in r.get("job_ids") or []:
                owner.setdefault(jid, set()).add(r["request_id"])
        present = {x["request_id"] for x in self._query_in(
            "SELECT request_id FROM requests WHERE request_id IN ({})", list(dict.fromkeys(rids)))}
        for x in self._query_in("SELECT job_id FROM data_jobs WHERE job_id IN ({})", list(owner)):
            present |= owner[x["job_id"]]
        return present

    def finish(self, request_id, job_ids) -> bool:
        """정리 완료: 늦게 들어온 행을 한 번 더 지우고(최종 scrub) 아웃박스 행을 지운다 -- 한 트랜잭션.
        늦은 INSERT 경로: 종단 가드 스킵·경합 step_error 이벤트, 진단 로그 손상 이벤트, 사용량 digest 재삽입, 늦은
        전이·결과(results -- 경합한 종단 전이의 백스톱). 반환 = 아웃박스 행을 지웠나. 그 사이 원 행이 되살아났으면(target_still_present) 아무것도 지우지 않고
        False -- 살아 있는 요청의 이벤트·전이를 scrub 하지 않는다."""
        ids = list(job_ids or [])
        with self._db.transaction():
            if self.target_still_present(request_id, ids):
                return False
            self._db.execute("DELETE FROM events WHERE request_id = :r", {"r": request_id})
            # results: 삭제 트랜잭션과 경합한 종단 전이(finalize_from_job·set_state_with_result)가 남길 수 있던 고아 --
            # _apply_state 의 잠금·영향 행 확인이 막지만, 지표(plan_rejected)가 results 만 읽으니 백스톱으로 한 번 더.
            self._db.execute("DELETE FROM results WHERE request_id = :r", {"r": request_id})
            self._in("DELETE FROM scan_report_digests WHERE job_id IN ({})", ids)
            self._in("DELETE FROM purged_jobs WHERE job_id IN ({})", ids)
            self._in("DELETE FROM state_transitions WHERE entity_kind = 'data_job' AND entity_id IN ({})", ids)
            self._db.execute(
                "DELETE FROM state_transitions WHERE entity_kind = 'request' AND entity_id = :r",
                {"r": request_id})
            removed = self._db.execute_count(
                "DELETE FROM request_purges WHERE request_id = :r", {"r": request_id})
        return removed == 1

    def pending_count(self, *, include_expiry: bool = True) -> int:
        """정리 대기 행 수. include_expiry=False 면 요청 삭제 행만(만료 행의 잡은 data_jobs 에 살아 있어 잡 수와 이중으로
        세지 않으려는 호출자 -- routes_artifact_base._job_count)."""
        if include_expiry:
            return self._db.query_one("SELECT COUNT(*) AS n FROM request_purges")["n"]
        return self._db.query_one(
            "SELECT COUNT(*) AS n FROM request_purges WHERE kind IS NULL OR kind <> :k", {"k": EXPIRY_KIND})["n"]

    def status(self, *, limit: int = 50) -> dict:
        """GET /api/admin/request-purges 의 원천 -- 정리의 유일한 운영 표면(전역 이벤트 뷰어가 없다). stalled =
        last_error 가 있는 행(실패 백오프 중이거나 오래 대기 중). items 는 오래된 순.

        결과 파일 만료 행(kind 'expiry')은 세지 않는다(2026-10-26) -- 작업 목록의 삭제 툴바가 읽는 표면이라, 아무것도
        지우지 않은 관리자에게 「정리 중 N건」을 보이지 않는다. 만료 정리 현황은 expiry_status(아티팩트 경로 화면)다.
        모르는 kind(변조)는 여기 남는다 -- 루프가 purge_row_invalid 로 멈춘 그 행이 어디서도 안 보이면 안 된다."""
        agg = self._db.query_one(
            """SELECT COUNT(*) AS pending,
                      SUM(CASE WHEN last_error IS NOT NULL THEN 1 ELSE 0 END) AS stalled,
                      MIN(requested_at) AS oldest FROM request_purges WHERE kind IS NULL OR kind <> :k""",
            {"k": EXPIRY_KIND})
        items = self._db.query(
            """SELECT request_id, stage, attempts, last_error, requested_at, requested_by, next_attempt_at
               FROM request_purges WHERE kind IS NULL OR kind <> :k
               ORDER BY requested_at, request_id LIMIT :n""", {"n": limit, "k": EXPIRY_KIND})
        # SUM 은 행 0개면 NULL -- 그때의 지연 건수는 0 이 맞다(행이 없다는 사실이지 모름이 아니다).
        stalled = 0 if agg["stalled"] is None else int(agg["stalled"])
        return {"pending": agg["pending"], "stalled": stalled,
                "oldest_requested_at": agg["oldest"], "items": items,
                # 진행 중인 배치 단위 백그라운드 삭제(2026-11-19 -- 툴바 「배치 삭제 중 k건」·폴링 주기의 재료).
                "batch_deletions": self.batch_deletions_list(limit=limit)}

    # ---- 결과 파일 자동 만료(2026-10-26 -- artifact_expiry 루프가 넣고, request_purger 가 정리한다) ----

    def expire_artifacts(self, *, cutoff, artifact_base, limit, now=None, actor=EXPIRY_ACTOR) -> list[dict]:
        """종단 뒤 cutoff 보다 오래된(updated_at < cutoff) 잡의 결과 파일 정리를 맡긴다 -- **한 트랜잭션**에서 잡에
        artifacts_expired_at 을 찍고 kind 'expiry' 아웃박스 행(요청마다 1개)을 넣는다(찍힌 잡 = 아웃박스 행이 있는 잡 --
        크래시해도 한쪽만 남지 않는다). 반환 = 넣은 행 [{"request_id", "job_ids"}].

        고르는 잡(전부 SQL 술어, 오래된 순 limit 건):
          - 아직 만료 전(artifacts_expired_at IS NULL) -- 찍힌 잡은 빠진다. 표시가 없으면 같은 앞쪽 묶음을 매 틱
            되풀이한다(pod-gc pods_gc_at 교훈, 2026-10-16)
          - 잡 종단 **그리고** 요청 종단 -- 비종단은 절대 고르지 않는다(도는 잡의 `<job_id>` 를 떼어내면 러너가 다시
            만든다). 집합 밖 상태 문자열(변조) = 비종단(fail-closed)
          - updated_at < cutoff: 종단 시각의 근사. updated_at 은 잡마다 단조 비감소라(terminal_jobs_older_than 의 근거)
            만료를 늦출 뿐 일찍 발동시키지 않는다. 경계(정확히 N일)는 아직 아니다
          - 그 요청의 아웃박스 행이 없다 -- 아웃박스는 request_id 가 열쇠라 요청 하나에 행 하나다. 삭제 정리 중(DB
            복원으로 되살아나 purge_target_still_present 로 멈춘 요청 포함)이거나 이미 만료 정리 중인 요청은 빼고, 그 행이
            끝난 뒤의 틱이 본다(빼지 않으면 같은 잡을 매 틱 다시 골라 상한을 채운다)
        PG 는 고른 잡을 `FOR UPDATE OF d SKIP LOCKED` 로 잠근다 -- 어떤 잠금도 기다리지 않는다(retention prune_events 와
        같은 규칙): 요청 삭제는 requests → data_jobs 순으로 잠그고 이 경로는 data_jobs 만 잠그므로, 기다리면 배치 삭제와
        잠금 순환(교착)이 생길 수 있다. 남이 쥔 잡은 다음 틱이 본다. 요청 행은 잠그지 않고 읽기만 한다. 잡을 잠근 동안엔
        삭제가 그 잡을 지울 수 없고 삭제의 아웃박스 INSERT 는 잡 잠금 뒤라 PK 경합이 없지만, 그래도 ON CONFLICT DO
        NOTHING 으로 받고 못 넣은 요청의 잡은 찍지 않는다.

        artifact_base 는 지금 base(strip_scheme). 강제 base 변경 이전에 쓴 잡은 파일이 옛 base 에 있다 -- 정리 루프의
        파일 단계가 지금 base 에서 그 이름을 못 찾고 artifact_left_at_old_base 로 남긴다(옛 base 는 열지도 지우지도
        않는다, 설계 D11). 열람 API 는 원래도 지금 base 로만 경로를 조립하므로(routes_artifacts._base) 만료 표시로 새로
        잃는 열람은 없다."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            return []
        now = now or utc_now_iso()
        jt, rt = sorted(_TERMINAL_JOB), sorted(_TERMINAL_REQ)
        params = {"cutoff": cutoff, "n": limit,
                  **{f"j{i}": s for i, s in enumerate(jt)}, **{f"q{i}": s for i, s in enumerate(rt)}}
        lock = " FOR UPDATE OF d SKIP LOCKED" if self._db.dialect == "postgresql" else ""
        queued: list[dict] = []
        with self._db.transaction():
            rows = self._db.query(
                f"""SELECT d.job_id, d.request_id, d.phase_refs, d.artifact_uri FROM data_jobs d
                    WHERE d.artifacts_expired_at IS NULL AND d.updated_at < :cutoff
                      AND d.state IN ({", ".join(f":j{i}" for i in range(len(jt)))})
                      AND EXISTS (SELECT 1 FROM requests r WHERE r.request_id = d.request_id
                                  AND r.state IN ({", ".join(f":q{i}" for i in range(len(rt)))}))
                      AND NOT EXISTS (SELECT 1 FROM request_purges p WHERE p.request_id = d.request_id)
                    ORDER BY d.updated_at, d.job_id LIMIT :n{lock}""", params)
            by_rid: dict = {}
            for r in rows:
                by_rid.setdefault(r["request_id"], []).append(r)
            for rid, jobs in by_rid.items():
                inserted = self._db.execute_count(
                    f"""INSERT INTO request_purges ({_ROW_COLUMNS})
                        VALUES (:r, :jobs, :base, 'k8s', NULL, 0, NULL, :now, :by, :now, :now, :kind, NULL)
                        ON CONFLICT (request_id) DO NOTHING""",
                    {"r": rid, "jobs": dump_json([self._outbox_job(j) for j in jobs]), "base": artifact_base,
                     "now": now, "by": actor, "kind": EXPIRY_KIND})
                if inserted != 1:
                    continue
                ids = [j["job_id"] for j in jobs]
                self._in("UPDATE data_jobs SET artifacts_expired_at = :now "
                         "WHERE artifacts_expired_at IS NULL AND job_id IN ({})", ids, {"now": now})
                queued.append({"request_id": rid, "job_ids": ids})
        return queued

    def expiry_backlog(self) -> int:
        """정리 대기 중인 만료 행 수 -- artifact_expiry 루프가 이 수를 상한 아래로 묶는다(요청 삭제 정리를 굶기지 않게)."""
        return self._db.query_one(
            "SELECT COUNT(*) AS n FROM request_purges WHERE kind = :k", {"k": EXPIRY_KIND})["n"]

    def invalid_expiry_targets(self, rows) -> set:
        """만료 행 중 **지금 파일을 지워도 되지 않는** 행의 request_id 집합(present_targets 의 거울 -- 요청 삭제 행은 원
        행이 없어야 안전하고, 만료 행은 원 행이 그대로 있어야 안전하다). 행의 잡 전부가 data_jobs 에 있고, 그 요청의
        잡이며, 종단이고, artifacts_expired_at 이 찍혀 있어야 한다 -- DB 복원으로 표시가 사라졌거나(파일을 다시 열람할 수
        있다고 믿는 상태), 잡이 비종단이거나(변조), 다른 요청의 잡이거나, 잡이 없거나, job_ids 가 깨졌으면(None·빈 목록)
        지우지 않는다(fail-closed). 묶음(_CHUNK)마다 한 문장."""
        rows = list(rows)
        owner: dict = {}
        bad: set = set()
        for r in rows:
            ids = r.get("job_ids")
            if not ids:
                bad.add(r["request_id"])
                continue
            for jid in ids:
                owner.setdefault(jid, set()).add(r["request_id"])
        found = {x["job_id"]: x for x in self._query_in(
            "SELECT job_id, request_id, state, artifacts_expired_at FROM data_jobs WHERE job_id IN ({})",
            list(owner))}
        for jid, rids in owner.items():
            x = found.get(jid)
            for rid in rids:
                if (x is None or x["request_id"] != rid or x["state"] not in _TERMINAL_JOB
                        or x["artifacts_expired_at"] is None):
                    bad.add(rid)
        return bad

    def finish_expiry(self, request_id, job_ids) -> bool:
        """만료 정리 완료: 만료 아웃박스 행만 지운다(요청·잡·전이·이벤트는 살아 있는 요청의 것이라 scrub 하지 않는다).
        그 사이 대상이 무효가 됐으면(invalid_expiry_targets -- 표시가 지워진 DB 복원 등) 아무것도 지우지 않고 False.
        kind 조건: 같은 순간 요청이 삭제돼 행이 요청 삭제 행으로 바뀌었으면(_enqueue) 지우지 않는다 -- 그 행은 요청
        삭제의 finish(scrub 포함)로 끝나야 한다. 반환 = 행을 지웠나."""
        with self._db.transaction():
            if self.invalid_expiry_targets([{"request_id": request_id, "job_ids": list(job_ids or [])}]):
                return False
            removed = self._db.execute_count(
                "DELETE FROM request_purges WHERE request_id = :r AND kind = :k",
                {"r": request_id, "k": EXPIRY_KIND})
        return removed == 1

    def expiry_status(self) -> dict:
        """결과 파일 만료 정리 현황(아티팩트 경로 화면 -- GET /api/admin/artifact-base 의 artifact_retention). pending =
        정리 대기 행, stalled = last_error 가 있는 행, last_error = 가장 오래된 지연 행의 사유(없으면 None),
        expired_jobs = 지금까지 만료된 잡 수(행은 남는다 -- 화면이 「만료됨 N건」으로 보인다)."""
        agg = self._db.query_one(
            """SELECT COUNT(*) AS pending,
                      SUM(CASE WHEN last_error IS NOT NULL THEN 1 ELSE 0 END) AS stalled,
                      MIN(requested_at) AS oldest FROM request_purges WHERE kind = :k""", {"k": EXPIRY_KIND})
        stalled_row = self._db.query_one(
            """SELECT last_error FROM request_purges WHERE kind = :k AND last_error IS NOT NULL
               ORDER BY requested_at, request_id LIMIT 1""", {"k": EXPIRY_KIND})
        expired = self._db.query_one(
            "SELECT COUNT(*) AS n FROM data_jobs WHERE artifacts_expired_at IS NOT NULL")["n"]
        # SUM 은 행 0개면 NULL -- 그때의 지연 건수는 0 이 맞다(status 와 같은 규칙).
        return {"pending": agg["pending"], "stalled": 0 if agg["stalled"] is None else int(agg["stalled"]),
                "oldest_requested_at": agg["oldest"],
                "last_error": stalled_row["last_error"] if stalled_row else None,
                "expired_jobs": expired}
