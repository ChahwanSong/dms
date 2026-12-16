# DMS 백로그 (열린 항목)

**남은 일만** 적는다. 완료된 것은 [`CHANGELOG.md`](CHANGELOG.md), 지금 동작은
[`ARCHITECTURE.md`](ARCHITECTURE.md), 왜 그렇게 지었나는
[`docs/history/specs/`](history/specs/).

각 항목은 근거를 `파일:줄`로, 성격을 아이콘으로 표시한다:
🔧 착수 가능(결정만 하면 됨) · ⏸ 의도적 보류(결정이지 결함 아님) · 🔒 외부 자원에 막힘 · 📝 문서/알려진 해석.

**현재 상태**(2026-08-13): 슬라이스 1~30 완료. 배포 태그 제어면 `dms:d41`, 에이전트
`dms-agent:d35`, 잡 러너 `dms-mpifileutils:d35`(태그가 갈리는 건 정상 — 슬라이스마다
바뀐 이미지만 올린다). 슬라이스로 묶인 계획은 더 없다 — 아래는 전부 기능 확장·운영
결정·알려진 제약이다.

---

## 1. 기능 확장 (사용자가 보류 결정)

포탈 기능면에서 슬라이스 26 이 범위를 자른 것들. 결함이 아니라 아직 안 만든 기능이다.

- 🔒 **자동 확인 동의가 스토리지 경로에 묶이지 않는다**(2026-11-16 적대 검토, **우선**). 스케줄은 무장 때 경로를 묶지만(storage_binding),
  배치 자동 확인(`auto_confirm_by`)은 켜는 순간의 경로를 남기지 않는다: 배치가 놀 때 공유 토큰으로 스토리지 경로를 바꿔 두면, 나중에
  누가 `:rescan`·실패분 재실행을 누를 때(또는 스케줄이 걸린 배치를 손으로 재실행할 때) 경로를 보지 않은 채 root 로 자동 확인까지 간다
  (토큰 단독으론 안 됨 — 사람의 평범한 클릭이 필요). 처방: 자동 확인을 켤 때 `storage_binding_digest` 를 배치 행에 찍고
  `auto_confirm_hold` 에서 비교 → 다르면 보류(사람이 확인).
  (2026-12-09) **미리보기 생략 배치는 막았다** — 생략 전용 바인딩(`batches.skip_preview_binding` = 켤 때의 `{이름: [mount_path,
  managed_root]}`, `auto_confirm_hold` 의 마지막 단계 `auto_confirm_storage_changed` — 생략 칸이 있을 때만) + 항목 검증 422
  `batch_skip_preview_storage_mismatch`(ARCHITECTURE §7 「미리보기 생략」 (h)). **자동 확인만 켠 배치는 여전히 열려 있다.** 같은 칸(이름은
  `confirm_binding` 등으로 일반화)·같은 단계를 자동 확인 켜기에도 찍으면 이 항목이 닫힌다 — 결정할 것: 기존 자동 확인 배치의 NULL 행
  (배포 순간 전부 보류로 「강화」하면 안 된다 — NULL 은 비교하지 않거나 다음 켜기 때 찍기).
- 🔒 **스토리지 경로 변경·삭제·생성 API 가 공유 토큰에 열려 있다**(같은 날). `routes_storages` 는 require_admin 이라 모든 노드
  에이전트가 가진 Bearer 토큰으로 mount_path·managed_root 를 바꿀 수 있다 — 지금은 활성 요청·배치 가드와 스케줄 바인딩이 막지만,
  경로 변경 자체를 `admin_session_required` 로 올리는 것이 근본 처방(에이전트·스크립트가 이 API 를 쓰는지 확인 뒤).
- 🔧 **잠금 없는 다른 되살리기 경로**(같은 날, 낮음). 항목 추가·실패분 재실행·선택 재실행은 `_lock_item_storages` 없이 배치를
  되살린다 — 스토리지 경로 변경과의 확인 뒤 쓰기 창이 ms 단위로 남는다(특권 세션 라우트라 토큰 단독으론 못 연다). 통일하려면 세
  경로도 항목·배치 잠금 직후 `_lock_item_storages`.
- ~~**스케줄 자식 요청 누적**~~ — **해소**(2026-11-16 사용자 결정 「배치 회차가 계속 누적되는걸 원하지 않아 최근 10회차만」 —
  dms-k8s 라인의 같은 기능(9166b8e2·0ec5f33b·0b5e7357, 그 라인 기본 처음 5 → 같은 날 10)을 옮겼다): 스케줄이 있는 배치는 최근 `DMS_BATCH_SCHEDULE_KEEP_ROUNDS`
  (기본 10)회차의 자식만 남고, 컨트롤러 `batch-round-prune` 루프가 그보다 오래된 회차의 자식을 요청 삭제와 같은 몸통으로 지운다
  (`batch_round_prune.py` 모듈 docstring, ARCHITECTURE §5 「회차 경계는 `_rescan_locked` 만 남긴다」, deploy/README §12 「스케줄 회차
  보존 정리」). 남은 것:
  - 🔧 **항목 × 보존 회차 > 배치 단위 삭제 상한**(2026-11-19 상한 50000 으로 크게 줄었다). 정리는 자식을 항목 × K(+ 실패분 재실행)
    근처에 묶을 뿐이라, 항목이 5001개 이상인 스케줄 배치(× 10회차 > `DMS_BATCH_DELETE_MAX_CHILDREN` 기본 50000 — 그 전엔 1000 이라 101개
    부터였다)는 정리가 돌아도 **배치 단위로는** 지울 수 없다(`batch_delete_too_large` — 스케줄 추가 창이 「항목 × K > 상한」을 경고만
    한다, 저장은 막지 않는다). 상한 50000 은 측정 근거의 끝(설정 범위 1–50000)이라 더 올리려면 청크 삭제의 5만 넘는 실측부터.
  - ~~**확인 창 자식 수 CAS 가 근사가 됐다**~~ — 해소(2026-11-19, dms-k8s 14ee820c 이식): 본문 `expected_max_commit_order`(선택, strict)를
    수와 함께 CAS 로 본다(동기 세기 직후·묘비 B단계·A단계). 포탈은 확인 창 미리보기의 최대를 늘 보낸다(옛 서버로 미리보기가 404 면 수만).
  - 📝 PG 동시성(정리 청크 ↔ 배치 단위 삭제 ↔ 발사 ↔ 정리 둘 ↔ 스케줄 삭제·배치 기록 삭제): 이 라인엔 PG 테스트 하네스가 없어
    잠금 순서는 PG 흉내 스파이(문장 순서)로 고정하고, 실 행 잠금 테스트 `test_pg_*`(`tests/test_batch_round_prune.py`)는 dialect 가
    postgresql 일 때만 돈다 — 평소 sqlite 스위트에선 건너뛴다. 2026-11-17 리뷰가 sqlite 접속을 PG 스키마로 돌리는 플러그인으로 PG16 에서
    돌려 통과를 확인했다(교착·무한 대기 없음). 2026-12-12 에 conftest 에 PG 갈래(`DMS_TEST_DB=postgresql` + `DMS_TEST_PG_URL`, dms-k8s 이식)를
    들였다 — 켜지 않으면 전처럼 sqlite 다. 켜면 기존 시험 11건이 시험 쪽 이유(sqlite URL 로 다시 연결·`sqlite_master`·SQL 글자 속 콜론)로 실패한다.
- 🔧 **사용량 지표 정렬의 쪽 넘김 비용**(같은 날). bytes·files·hot 정렬은 쪽마다 창(최근 스캔 순 1만)을 다시 정렬한다(데운 캐시
  1만 대상 ~1.3초/쪽). 프로세스 내 메모(키 = 필터·정렬·창 job_id 집합 해시 — 요약이 불변이라 키가 같으면 값도 같다)는 선택.
- 🔧 **배치 상세 view=items 의 깨진 payload**(같은 날, 낮음 — DB 변조). 깨진 항목이 든 쪽과 view=payloads 는 500(그 밖 쪽·검색·
  summary 는 정상, 예전엔 상세 전체가 500). 쪽 경로만 관대하게 읽고 행이 null payload 를 견디게 하면 닫힌다.

- 🔧 **아티팩트 보존 정책(자동 만료)** — 결과 파일 **삭제**는 작업(요청) 선택 삭제(2026-10-08, CHANGELOG)로
  해소됐다: 관리자가 종단 요청을 지우면 DB 행과 함께 결과 파일·남은 파드·로그까지 정리된다. 남은 것은 시간
  기반 자동 만료(N일 지난 종단 잡의 산출물). 넣으면 같은 길이어야 한다 — 컨트롤러는 `<base>/<job_id>` 떼어냄
  (`artifact_trash.detach`, renameat)까지, 실제 삭제는 purge 파드(`purge_runner.build_purge_pod`, ARCHITECTURE
  §7 규칙 13). 정할 것: DB 행을 남기고 파일만 만료할지(그러면 아티팩트 열람 404 를 「만료됨」으로 보일 문구와
  `artifact_uri` 처리 필요), 아웃박스(`request_purges`)를 잡 단위로 넓힐지.
- 🔧 **작업(요청) 삭제 후속**(2026-10-08 범위 밖):
  - **단건 삭제 버튼(요청 상세)** — 지금은 작업 목록의 일괄 선택뿐(`POST /api/admin/requests:delete`). 같은
    저장소 메서드(`RequestPurgesRepository.delete_terminal`)를 쓰므로 버튼 + 같은 엔드포인트에 id 1개면 된다.
  - ~~**삭제된 배치의 자식**~~ — **해소**(2026-10-10, CHANGELOG 「전체 작업: 배치 단위 삭제 + 배치 열」): 배치 행이
    없는 자식 묶음(dangling batch_id)도 작업 목록에서 「기록 없음 xxxxxxxxxxxx」 묶음으로 **배치 단위** 삭제된다
    (`request_purges.delete_batch`). 개별 삭제 거부(`batch_child_not_deletable`)는 그대로다. 배치 행·자식 없이 **항목만**
    남은 묶음(옛 add_item·replace_items 경합, 롤링 업데이트 겹침 동안 옛 api 파드의 add_item 잔재)도 같은 메서드가
    expected 0 으로 지운다(2026-10-11) — 다만 화면엔 보이지 않으므로(자식 행이 없다) API 로 batch_id 를 지정해야 한다.
  - ~~**작업 1000개(또는 항목 10000개)를 넘는 배치의 삭제**~~ — 해소(2026-11-19 사용자 결정 「배치 단위 삭제 상한 기본 50000개로」 —
    dms-k8s 14ee820c·cc52a7e3 이식, CHANGELOG 같은 날 항목): 상한은 설정 `DMS_BATCH_DELETE_MAX_CHILDREN`(기본 50000, 1–50000), 작은
    배치(≤ `DMS_BATCH_DELETE_SYNC_MAX_CHILDREN` 기본 500)는 지금처럼 한 트랜잭션, 큰 배치는 묘비(상태 `Deleting` + `batch_deletions`) +
    컨트롤러 `batch-delete` 청크(≤ 100) — 재개는 묘비 행의 커서·백오프. 함께 해소: `update_meta` 의 무조건 쓰기 → `status <> 'Deleting'`
    조건(0행 = 409 `batch_deleting`), 포탈 상태 라벨 「삭제 중」(`:rescan` 상태 CAS 는 2026-11-16 `rescan_if_terminal` 로 먼저 해소).
    남은 후속(아래 📝 다섯).
  - 📝 **이미 열려 있던 끝난 배치 상세 탭에 「삭제 중」이 뜨지 않는다**(2026-11-19 — dms-k8s d35 테스트베드 실증에서 찾은 같은 동작) —
    끝난(Completed·Cancelled) 배치 상세는 켜진 스케줄이 없으면 `useBatch` 가 폴링하지 않아, 다른 탭·다른 사람이 그 배치를 지우기 시작해도
    미리 열어 둔 화면은 편집·재실행 버튼이 있는 옛 모습 그대로다(그 버튼은 서버가 409 `batch_deleting`/404 로 막는다 — 데이터 위험 없음).
    고친다면 상세가 상태 `Deleting` 을 받았을 때만 짧게 폴링하거나, 끝난 배치도 느린 주기(예 30초)로 요약만 다시 읽기.
  - 📝 **묘비는 되돌릴 수 없다**(2026-11-19) — 「삭제 취소」를 넣으면 반쯤 지워진 살아 있는 배치가 생긴다. 막히면 「삭제 지연」으로
    남아 저절로 다시 시도한다(문제 작업을 취소하거나 조용한 창이 지나면 풀린다). 영구히 막히는 변조 행(묘비 뒤 다른 배치 항목이 자식을
    가리킴 등)은 운영자가 그 항목·작업을 정리해야 끝난다 — 화면 동선은 운영 사례가 생기면. 「삭제 중」 배치는 비종단이라 그 항목이
    가리키는 스토리지의 경로 변경·삭제가 끝날 때까지 `storage_in_use` 다(의도 — 이 라인의 활성 배치 가드를 그대로 둔다).
  - 📝 **백그라운드 삭제 중 읽기 경로의 일시 불일치**(2026-11-19 — 원래 「한 커밋 일관성」을 이 경로에선 포기) — 5만 배치면 1–2분 동안
    남은 자식이 작업 목록·사용량 분석에 보이며 줄어든다(배치 칸 「삭제 중 N%」가 그 사실을 말한다). 읽기 경로마다 「삭제 중」 필터를
    두는 것은 열 곳이 넘어 하지 않았다.
  - 📝 **백그라운드 경로 감사의 자식 경로·결과 메시지 미보존**(2026-11-19 — 판단) — 501개 이상 배치는 자식별 32 KiB 스냅숏 대신 청크
    요약(`('batch','delete_chunk')` — id·상태·잡 id·실행 신원 지정·결과 소유 chown)만 남는다(5만이면 자식별 ~70MB·감사 화면 1000쪽).
    자식별이 필요하면 `delete_batch_chunk` 의 `_purge_locked(per_request_audit=False)` 를 True 로 한 줄(디스크·감사 화면 비용은 위 숫자).
  - 📝 **목록 요약은 5000 에서 세기를 멈춘다**(2026-11-19, `request_purges.BATCH_LIST_COUNT_CAP`) — 3초 폴링 비용을 지키려고. 5000 이
    넘는 배치의 정확한 수·판정은 확인 창의 미리보기(`POST /api/admin/requests:delete-preview`)에서만 보인다(목록·상태 줄은 「5,000개
    이상」, 상한을 넘는 배치는 미리보기도 「상한 + 1 개 이상」 — dms-k8s cc52a7e3 보안 리뷰: 다시 세면 한 문장이 RLock 을 수 초 쥔다).
  - **배치 기록 삭제(배치 화면)의 감사·CAS** — `DELETE /api/admin/batches/{id}`(`repositories/batches.py` `delete`)는
    읽고-지우기라 CAS 가 없고, 감사 행이 없고, 공유 토큰으로도 된다(require_admin). 배치 기록만 지우므로 증거 손실은
    적지만(자식의 감사는 배치 단위 삭제 때 남는다) 일관성을 위해 `('batch','delete_record')` 감사 행 검토.
  - ~~**작업 목록의 배치 필터 / 배치 상세의 「이 배치의 작업 보기」**~~ — **해소**(2026-10-11 검증 2차 수정): 목록 API
    `GET /api/user/requests?batch_id=`(좁히기만 -- 비관리자는 여전히 자기 작업만), 포탈 `/jobs?batch=<id>`(필터 표시 +
    「필터 해제」), 배치 상세 머리줄·「배치 삭제」 창의 링크, 「기록 없음」 칸의 링크. 배치 열의 긴 이름은 끝(가르는 부분)을
    늘 보인다(앞 조각 말줄임 + 뒤 조각).
  - **요청 상세·결과 카드의 배치 링크** — `features/jobs/RequestDetail.tsx` 의 「배치 xxxxxxxx」 링크는 역할 검사가
    없고(비관리자에겐 403 화면), 배치 기록이 지워졌으면 404 로 가는 죽은 링크이며, 8자 표기라 작업 목록 배치 열(이름 또는
    12자)과 다르다. `OutcomeCard.tsx` 의 배치 상세 링크도 dangling 이면 죽는다. 목록 API 와 같은 배치 요약(존재·이름)을
    상세 응답에도 실어 같은 규칙(작업 목록 `BatchCell`)으로 그리면 된다.
  - **정리 루프 처리량** — 틱(15초)당 20행(`request_purger.py` `ROW_LIMIT`)이고, 파드가 남은 행은 첫 스윕(삭제 →
    Terminating)과 둘째 스윕(사라짐 확인) 두 번이 필요해 실처리량은 틱당 ~10행이다 — 작업 1000개 배치는 ~27분(2026-10-10
    검증 실측, 가짜 k8s), 50000개(상한, 2026-11-19)면 ~25시간(외삽 — 미측정)이다. 2026-11-19 부터 백그라운드 배치 삭제가 넣은 행은
    배치마다 별도 레인(`request_purges.purge_group`)이라 `due()` 가 레인을 돌아가며 집는다 — 큰 배치 뒤의 다른 삭제가 그 배치의 첫
    스윕을 기다리지 않는다(굶김만 막는다 — 처리량은 그대로; 회차 보존 정리 행은 대기 100행 상한 — `batch_round_prune.BACKLOG_MAX`). 순서를 바꿔도(스윕한 행 먼저) 총 스윕 수가 같아 총 시간은 그대로다 — 줄이려면 상한을 올리거나(50, 틱 예산
    `TICK_BUDGET_SECONDS` 안에서 실 apiserver 지연 실측 후) 같은 틱 끝에 방금 스윕한 행을 한 번 더 세는 것. 거짓 지연은
    해소됐다(대기를 첫 k8s 스윕부터 잰다 — 예전엔 requested_at 부터 재서 줄 선 시간이 `purge_waiting_pods` 로 찍혔다).
  - **정리 루프 틱 비용이 대기열 크기에 비례**(2026-10-11 검증 지적, 일부 해소) — purge 파드를 못 띄우는 동안(purge_no_node
    등) 큰 배치 삭제의 행이 purging 에 쌓이면 전역 단계(`_reap`·`_settle` 의 `_live_rows`)가 틱마다 두 번 purging·files 행
    **전부**를 읽고, `_complete` 가 purging 행마다 FS stat(`artifact_trash.entry_states`)을 한다. 이 시간은
    `TICK_BUDGET_SECONDS` 에 들지 않고, 컨트롤러는 루프를 한 프로세스에서 차례로 돌려 planner·stepper 틱까지 밀린다.
    원 행 재등장 확인은 묶음 한 번으로 바꿨다(`present_targets` — 로컬 PG 1만 행 1.3초 → 0.37초). 남은 선형 비용:
    `in_stage` 전량 읽기 + 행마다 FS stat(CephFS 에선 로컬보다 몇 배 느릴 것). 후보: 백오프 중인 행(next_attempt_at > now)은
    `_complete` 를 건너뛰기, 틱당 완료 판정 행 수 상한(오래된 것부터 돌림차례), 또는 전역 단계도 틱 예산에 넣기.
    `due()`(레인 공평성, 2026-11-19)도 due 행 전부를 정렬한다(키 열로 순위 → 고른 행만 조인 — dms-k8s 로컬 PG16 아웃박스 5만 행
    131–138ms). 컨트롤러 커넥션이라 readiness 와는 무관하다. 큰 삭제가 겹쳐 대기열이 수십만이 되면 레인별 LIMIT(PG LATERAL) 이나
    `(COALESCE(purge_group,''), next_attempt_at)` 식 인덱스를 검토.
  - **지표 박제** — 잡 통계·처리량·수행시간·요청자별 집계·plan_rejected 가 전부 행 기반이라(`repositories/metrics.py`)
    요청을 지우면 지난 창의 값이 소급해 줄어든다(수용, 확인 창이 안내). 필요하면 일 단위 집계 테이블.
  - **purge 파드 데드라인을 넘는 trash 항목**(2026-10-09 검증 중 확인) — purge 파드는 activeDeadlineSeconds 3600 이라
    한 시간 안에 못 지우는 거대 트리(수천만 파일)는 매번 중간에 죽는다. rm 이 지운 만큼은 남으므로 재시도(백오프 최대
    15분 간격)마다 줄어 결국 끝나지만, 그동안 그 행은 지연으로 보이고 그 파드가 도는 한 시간 동안 다른 요청의 파드는
    기다린다(파드는 언제나 1개). 끊길 때 앞 이름이 하나라도 지워졌으면 그 항목은 `purge_entry_failed` 로 다음부터 혼자
    실리지만, **정렬상 첫 이름**이면 지워진 것이 없어 근거가 없다(`purge_pod_failed` — 파드 수준 실패와 구별 불가) — 그
    항목이 끝날 때까지 함께 실린 행이 매번 같이 기다린다. 실측 필요. 후보: 파드 종료 사유(DeadlineExceeded) 노출로 귀속,
    실패 행에 한해 데드라인 연장, 파드 2개(새 행 전용) 허용.
  - **정리 이벤트 뷰어** — 정리 실패의 상세(`purge_failed`·`purge_ref_rejected`·`artifact_left_at_old_base`·
    `request_purged`, 전부 request_id=NULL)는 events 에만 있고 포탈엔 전역 이벤트 화면이 없다. 지금 표면은
    작업 목록 툴바의 정리 현황(`GET /api/admin/request-purges` — 대기·지연 건수와 첫 지연 사유)뿐이다.
- 🔧 **배치 CSV 업로드/내보내기·템플릿** — CSV 는 프론트 파싱(`lib/csv.ts`). 백엔드화는 미착수. (rm 배치는
  2026-10-21 완료 — CHANGELOG.)
- 🔧 **rm 경로의 다른 요청·배치와의 겹침 판정**(2026-10-21 배치 rm 의 열린 결정 D4) — 한 rm 배치 **안**의 겹침만 422
  `batch_rm_targets_overlap` 이고, 다른 요청과는 「정확히 같은 대상의 rm」(resource_key 같음 → `resource_conflict`)만 막는다.
  진행 중 sync 의 소스·목적지, 다른 rm 의 조상·자손, scan 대상과 겹치는 rm 은 둘 다 계획·실행된다(단건 rm 도 같다).
  대칭 판정(sync 계획 때도 rm 을 보는)이 없으면 반쪽이고, 위험한 순간은 확인 뒤 실행 직전이라 planner 1회 판정으로는
  부족하다 — 경로 접두 잠금 같은 별도 설계감.
- 🔧 **배치 생성 폼의 스토리지 드롭다운** — 현재 자유 입력.
- 🔧 **에이전트 설정 푸시** — 에이전트 설정은 배포 시 고정.
- 🔧 **알림/경보** — 슬라이스 14 비목표("대시보드는 표시만"). 임계 초과 알림 없음.
- 🔧 **러너 카운트 확장**(§러너) — dscan 총바이트 없음(리포트 스키마에 크기 히스토그램뿐,
  `bytes_total` 은 sync 전용), 슬라이스 15 이전 잡 소급 백필 없음, 프리뷰 카운트 DB
  미승격, 파일별 상세·에러 카운트·전송률 없음.
- 🔧 **보조 그룹(2026-10-07) 후속 — 포탈 chown 그룹 선택·자동 chown 그룹 정책**(D7 범위 밖).
  자동 chown 은 uid:**주 gid** 고정(`execution_manifests._auto_chown`)이고, 프로젝트 그룹 소유는 명시
  chown `uid:<gid>` 뿐인데 포탈의 chown 칸은 관리자 전용 고급 옵션이다 — 비관리자 화면은 이제 "관리자에게
  chown 지정을 요청하세요" 로 안내한다(`frontend/src/lib/syncOwnership.ts` chownEditable=false, 2026-10-08 리뷰;
  예전엔 실행할 수 없는 "chown 에 uid:<그룹 gid> 를 지정하세요" 였다). 사용자가 직접 프로젝트 그룹 소유로
  남기는 길은 아직 없다. 처방: 실행 신원의 적용된 보조 gid(잡 스냅숏과 같은 계산) 중에서 고르는 UI, 또는
  "목적지 부모 디렉터리의 그룹을 따른다" 같은 자동 정책(계획 시점 멤버십 검증 `chown_group_not_member`
  는 그대로 둔다).
- 🔧 **요청 상세 재설계(2026-10-08) 범위 밖 후보** — 출력 뷰어 안 검색(n/m)·오류 줄 강조와 이동·「크게 보기」
  대화상자(지금은 브라우저 Ctrl+F — 2,000줄 상한 안에서 전부 DOM 에 있다), URL 딥링크(`?job=&stage=&view=`),
  ConfirmPending pill 한국어 라벨, 잡 취소 2단 확인,
  공용 `Button` 의 focus-visible 링(이번엔 이 화면의 새 요소에만 달았다 -- `features/jobs/ui.ts`).
- 🔧 **요청 상세 「요청 내용」(2026-10-08) 범위 밖 후보** — 노드 탈락 사유(worker_pool.rejections) 표시 — 노드 사유
  어휘(missing_target_mount·missing_tool:<t>·identity_not_ready_on_node…)를 reasonCodes 양쪽에 등록하는 일과 nsync
  오독(rejections 는 dsync 판정) 해소가 먼저. 그 밖에 큐·우선순위 클래스 원문(worker_pool.queue·priority_class —
  지금은 상한으로 깎였을 때만 「high 요청 → mid 적용(정책 상한)」), LDAP 그룹 이름(identity.groups — cn 과 gid 를
  짝지을 수 없다)은 표시하지 않는다.
- 🔧 **모바일(375) 사이드바 접기** — 좁은 폭에서 관리자 사이드바가 본문 위 블록(약 1,060px)이라 첫 화면이 전부 사이드바다.
  요청 상세의 root 배지는 본문 첫 줄이지만 첫 화면 안은 아니다(2026-10-08 실측 y≈1127/667). 셸(`frontend/src/app/AppShell.tsx`)에서
  햄버거·접힘으로 바꾸면 본문이 첫 화면에 온다 — 셸 전역 변경이라 요청 상세 작업 범위 밖.
- 🔧 **앱 전역 의미 글자 대비(WCAG AA 4.5:1)** — 요청 상세는 의미 있는 글자를 `text-ink/70`(흰 바탕 4.94:1)으로
  올렸지만(2026-10-08), 다른 화면은 아직 `text-muted`(#888 — 흰 바탕 3.54:1, canvas 3.28:1)를 본문·표 머리·안내문에
  쓴다: `features/jobs/JobsList.tsx`(표 머리·경로 요약·시각·빈 목록 안내), `SubmitJob.tsx`(「실제 경로」·공백 안내·
  허용 스토리지 조합 note), `formFields.tsx`, 공용 `StatusPill` neutral(「Planned」 3.28:1), 레이아웃 브레드크럼 「>」.
  처방: 화면별로 `text-ink/70` 으로 올리되(장식용 코드 라벨·아이콘은 그대로), 클래스를 단언하는 테스트가 있는지 먼저 본다.
- 🔍 **상태 전이의 일반 종단 가드(검증 필요 — 코드 읽기로만 발견, 2026-10-08 요청 상세 리뷰 중)** — planner 쪽
  경합(취소가 planner 의 읽기와 Planned 쓰기 사이에 끼면 Cancelled 가 Planned 로 되살아나고 잡이 남던 것)은
  2026-10-08 작업 삭제의 선행 보강으로 **닫혔다**: emit 이 `data_jobs.create_plan_and_job`(요청 행 잠금 + plan·job
  INSERT + 조건부 Pending→Planned 한 트랜잭션, 지면 전부 롤백)이고 멱등 분기도 `requests.mark_planned_if_pending`
  (CAS)이다(`tests/test_planner.py` 경합 테스트). 남은 것: `repositories/requests._apply_state` 자체엔 여전히 종단
  가드가 없어 다른 호출자가 같은 모양의 경합을 만들 수 있고, 잡 쪽 `data_jobs.set_job_state` 도 잠금 없는
  SELECT→UPDATE 라 동시 쓰기에서 나중 커밋이 이긴다. 처방 후보: 조건부 UPDATE(`WHERE state = :expected`)·종단
  상태에서의 전이 거부, 재현 테스트부터.
- 🔧 **레지스트리 인증 확장**(2026-10-08 릴리스 태그 목록 결함 수정의 범위 밖) — 태그 조회·digest·삭제는 익명 Bearer
  토큰까지만 한다(`registry._anonymous_token`). (a) 다른 호스트의 토큰 서버(GitLab `…/jwt/auth` 형태)는 요청 위조 방지로
  realm 을 레지스트리와 같은 호스트로 묶어 거부된다 — 필요하면 운영자 허용 목록(설정)으로 연다. (b) Basic·로봇 계정 자격
  증명은 다루지 않는다(비밀 저장·전달 경로가 필요 — 평문 금지 규약).
- 🔧 **진행 중 잡 kill switch**(보조 그룹) — `DMS_IDENTITY_SUPPLEMENTARY_GROUPS=false` 는 계획 시점
  전용이라 이미 스냅숏이 있는 잡의 재확인·적용은 끄지 못한다(`deploy/README.md` §2c 스위치 범위표).
  지금은 drain 후 취소 또는 이미지 롤백뿐이다. 처방 후보: stepper 가 읽는 control_state 플래그로
  "보조 그룹 잡은 제출 보류" 또는 "목록을 비워 주 gid 로" (후자는 단계 사이 drift 를 만들지 않도록
  preflight 부터 다시 돌려야 한다).
- 🔧 **워커 계정 충돌 전용 사유 코드** — 잡 이미지에 같은 이름의 계정이 다른 uid/gid 로 있으면 워커
  셸이 stderr `dms: account … exists with a different uid/gid` + exit 1 로 끝나고 화면엔 사유 없는
  preview_failed/execution_failed 만 보인다(`execution_manifests._identity_materialize_stmt` (2)).
  `DMS_EXEC_REASON=` 마커 + EXECUTION_REASONS·reasonCodes 등록으로 승격하면 운영자가 로그를 안 봐도 된다.
- 🔧 **3홉 '경고' 등급** — 3홉 검증은 base 자체만 본다. base 의 **부모**(공용 디렉터리)가 g+w·o+w 이면
  (보조 gid 0 인정으로 770 도 잠금이 아니다 — `deploy/README.md` §2b-3) 잡이 base 옆에 디렉터리를 만들 수
  있는데 화면엔 초록이다. 부모에 o+x(711·755)가 있어도 초록인데, 그러면 모든 uid 가 base 아래 0644 아티팩트를
  직접 읽는다(§2b-3, 2026-10-08 리뷰로 문서의 711 권고 제거). 처방: 부모 mode 를 읽어 빨강이 아닌 '경고'로
  표시(저장은 막지 않음).
- 🔧 **보조 그룹 없는 잡의 preflight 그룹 자기검증** — `_SUPP_GIDS_SELF_CHECK` 는 그룹이 실린 파드에만
  붙는다(빈 목록 잡의 매니페스트를 이 기능 이전과 바이트 단위로 같게 두려는 결정). 어드미션 웹훅이
  그룹 없는 잡에 supplementalGroups·fsGroup 을 더하면 preflight 만 그 그룹으로 통과할 수 있다(기존
  성질). 처방: 모든 비 root preflight 에 `id -G == {주 gid}` 검사(매니페스트 바이트 동일성 포기).

### 테스트베드 분리 후속 — 2026-10-21 (2026-10-22 브랜치 분리로 정리)

- **k8s 클러스터(`dmsk8s`) 후속은 dms-k8s 라인(별도 Claude 세션)과 그 BACKLOG 소관이다**(`git show origin/dms-k8s:docs/BACKLOG.md`).
  「`overlays/prod` 설치기가 LDAP 을 필수로 요구 — 무 LDAP dms-k8s 사이트와 안 맞음」 은 **이 라인에서는 해당 없음**: main·dms-ssc
  의 prod 설치기(`deploy/overlays/prod`·`deploy/install.sh`·`deploy/verify.sh`)는 LDAP 라인이 맞다. 무 LDAP 설치기는 dms-k8s
  라인 소관(브랜치별 파일 — CLAUDE.md 「브랜치 모델」). 「"LDAP 끔" 명시 스위치」·「점검 스크립트에 `--context` 가 없다」·「포탈
  태그 제안이 `kN` 을 모른다」(증상은 k8s 클러스터만 — 범용 수정을 main 에 넣을지는 그 라인과 정한다)도 그쪽에서 이어 간다.
  「dms-k8s 이미지에서 nslcd 제거」 는 **사용자 결정이 필요하다** — `deploy/docker/**` 는 공용 파일이라 한쪽만 바꾸면 갈라진다.

- 🔧 **호스트 콜드부팅 리허설 미실증**(2026-10-22) — VM 단독 재부팅(k8s-w1·k8s-w2)과 hostnet 유닛 재시작은 실증했고, 그 과정에서
  testbed 부팅 가드의 두 겹 마운트 경합을 고쳤다. 호스트 전체 재부팅(8 VM 동시 기동, pkg-01 Ceph 늦게 올라옴)은 세션에서 할 수
  없다 — 다음 호스트 재부팅 뒤 testbed `make post-boot-check WAIT=900` 이 그 실증이다(testbed ARCHITECTURE §18).
- ~~🔧 **ssc DB 에 제거된 dms-w4·w5 의 `nodes` 행이 남는다**~~ — 해소(2026-11-25, dms-k8s 20950c48 이식: 노드 화면 「리포트 지연」
  행의 「기록 삭제」 = `DELETE /api/admin/nodes/{name}`, 선택 자동 정리 `DMS_AGENT_NODE_FORGET_SECONDS`, deploy/README §12c). 남은 일은
  아래 「노드 기록 정리 후속」.

### 노드 기록 정리 후속 — 2026-11-25

dms-k8s 20950c48(OA 사이트 「사라지지 않는 stale 노드」)의 이식. 지금 동작은 `node_forget` 모듈 docstring·`repositories.agents.forget_node`
docstring, 운영 절차는 deploy/README §12c. dms-k8s 와 다른 점: in_use 근거에 k8s 호출 노드 주/보조(`k8s_primary`·`k8s_secondary`)가 없다
(이 라인에 k8s 연동 설정이 없다).

- 🔍 **라이브 실증** — 아직(ssc 다음 태그): ① 「리포트 지연」 행(위 dms-w4·w5 가 그 대상) 기록 삭제·409 두 갈래(`node_fresh`·
  `node_in_use:build_node`)·공유 토큰 403·404, ② 보고 이력이 많은 노드의 삭제 시간(보존 30일이면 노드당 약 4.3만 행을 한 트랜잭션 —
  API 단일 커넥션이 그동안 막힌다, readiness 문턱 안이어야 한다), ③ 자동 정리를 켰을 때 `apply -k` 로 ClusterRoleBinding
  `dms-controller-nodes-readonly` 가 올라가기 전후의 `agent_node_forget_skipped`(k8s_list_failed → 사라짐), ④ 새 에이전트의
  `machine_key`(호스트 루트 모드 — VM 마다 machine-id 가 다른지; 복제 VM 템플릿이라 같으면 「정확히 1개」 규칙이 힌트를 내지 않는다).
- 📝 **이미 멈춘 옛 이름에는 「새 이름」 힌트가 없다** — 힌트 재료(`machine_key`)는 이 기능을 담은 dms-agent 릴리스 뒤의 보고부터
  생긴다. dms-w4·w5 처럼 그 전에 멈춘 행은 버튼으로만 정리한다.
- 📝 **호스트 이름만 바꾼 경우 자동 정리는 돌지 않을 수 있다** — 옛 Node 객체가 NotReady 로 남아 있으면 「k8s 에 그 Node 가 더는 없을
  때만」 규칙에 걸려 지우지 않는다. 클러스터 운영자가 옛 Node 를 지우거나 버튼으로 정리한다(deploy/README §12c 5). NotReady 를
  「없음」으로 읽는 선택지는 만들지 않았다(재부팅·네트워크 단절 중인 살아 있는 노드와 구분할 수 없다).
- 💡 **노드 화면 「에이전트 없음」 행** — k8s 에 Node 는 있는데 에이전트 보고가 없는 노드(에이전트 파드가 못 뜬 인프라 문제)를 노드
  화면에 행으로. api 의 nodes 읽기 권한(`dms-api-nodes-readonly`)으로 된다. 마운트 현황(`routes_mounts`)은 지금 에이전트 보고·API·컨트롤러
  점검이 있는 노드만 행으로 보인다.
- 💡 **기록 삭제 창의 「k8s 에 이 Node 있음/없음」** — 사람이 지울 때도 클러스터에서 정말 빠졌는지를 창에서 보이게.
- 🔧 **컨트롤 상태 빌드 노드 선택지의 리포트 지연 표시** — 빌드 노드 select 는 리포트 지연 노드도 라벨 없이 선택지로 보인다. 고르면
  빌드 제출이 `build_node_report_stale` 로 거절되니 결함은 아니다.
- 💡 **마운트 현황 열의 관리 디렉토리** — 노드 상세 「마운트」 표에는 2026-11-25 에 넣었다(프런트 조인). 마운트 현황(`GET /api/admin/mounts`)
  응답의 열 모양은 바꾸지 않았다.

- 🔧 **경로 심링크(포크 보고 ④) — 남은 것은 포크 쪽 루트 고정(B)뿐**. d191 에서 DMS 봉쇄(A)를 넣었다(CHANGELOG d191): sync 소스·목적지와
  rm 대상의 managed_root 아래 어느 성분이든(끝 포함) 심링크면 미리보기 preflight·실행 직전 exec_preflight·도구 직전(sync 워커 셸, rm 러너)
  세 번 거부 — C12·C13 모양, 중간 링크, 확인 대기 중·실행 직전 교체까지 라이브로 막혔다. 남는 창: 마지막 검사(워커 셸·러너)와 도구가
  경로를 여는 사이 몇 초 — 경로 부모를 가진 사용자가 그 순간에 맞춰 바꿔야 하는 공격. 완전히 닫으려면 **B(포크)**: 각 루트를 시작에
  한 번 `O_NOFOLLOW` 로 열어 dev/ino 를 고정하고 모든 단계·루트 메타 복원을 그 fd 로(지금은 단계마다 경로로 다시 연다), 소스 루트가
  디렉터리가 아니면 실행 거부, 선택 `--beneath <mount>`(openat2). 보고 https://claude.ai/artifact/T5G9BDAcE943V3b8bCuf2d §4.
- 🔧 **dsync 미리보기는 변경 계획을 내지 않는다**(d192 에 nsync 쪽은 해결 — 확인 창·배치 확인이 nsync 종류별 변경 예정(삭제 포함)을
  보인다). dsync `--dryrun` 은 소스·목적지 walk 수만 찍어(`Items : 0` 은 비교 수) DMS 는 「소스 전체 N개(변경 수는 실행 후 확정)」로
  정직하게 표시만 한다 — 삭제 수·거부될 타입 교체를 미리 못 본다. 처방: 포크 `dsync_strmap_compare` 의 결정 지점(only-src·타입 차이·
  크기 차이·심링크 차이·메타 갱신, `--delete` 의 only-dst)에서 dry-run 에도 세어 `Dry run plan: copy=… remove=… type-change=…
  meta-update=…` 한 줄 → 러너 파서·포탈은 nsync 와 같은 모양으로 읽는다(포크 하네스·잡 이미지 재빌드).
- 🔧 **dsync 가 복사에 실패한 파일을 목적지에 빈 파일로 남긴다**(d192 실증 D2: 0 B·소스 모드 0600). mknod 로 먼저 만들고 내용을 복사하는
  구조라 실패한 파일의 이름이 목적지에 보인다(다시 실행하면 크기가 달라 다시 복사). d193 포탈은 「실패 항목」에 그 사실을 말한다.
  처방(포크): 복사 단계 뒤 집단으로 실패한 목적지 이름을 모아 지우고(청크가 여러 rank 에 갈라져 있어 복사 중 unlink 는 다른 rank 가
  O_CREAT 로 되살린다) 메타데이터 단계에서 그 이름을 건너뛴다 — nsync 는 이미 「실패한 전송이 만든·자른 파일만 지운다」(nsync.md §13.3).
- 📝 **dsync·drm 의 원시 경로로 사유 판정을 흔들 수 있다**(d192 리뷰 contract-35, 낮음). dsync·drm 은 오류 줄에 경로를 이스케이프 없이
  찍어, 줄바꿈이 든 이름이 가짜 `… (errno=28 …)` 줄을 더하면 그 잡의 사유가 `destination_full`·`destination_read_only` 로 바뀔 수 있다
  (수 판정은 최종 블록(2026-11-27 부터 마지막 walk 요약 뒤·timestamp 머리 줄 앞에 정확히 하나 — `parsers._sync_final_block`, dms-k8s
  51300ed2 이식)·마지막 줄만 믿어 막혔고, abort 는 stderr 만 본다). 자기 잡의 표시만 바뀐다 — 처방: 포크 dsync·drm 오류 줄 경로
  이스케이프(nsync 처럼).
- 📝 **dsync walk 오류는 삭제가 켜졌을 때만 보인다**(d192). `Errors detected walking source path` 는 `--delete` 일 때만 찍혀(삭제를 끄는
  안내라서) 삭제 꺼진 dsync 는 소스 일부를 못 읽어도 summary 에 `scan_incomplete` 가 없다(rc 도 0). 처방(포크): walk 오류 수를 늘
  요약 줄로.
- 📝 **quiet 실행은 결과 수·실패 항목·도구 사유가 없다**(의도 — 세 도구 모두 `-q` 가 로그를 NONE 으로). d192 포탈 도움말·결과 화면이
  그렇게 말하고, summary 는 `quiet: true` + 수 null. 결과가 필요하면 quiet 를 끈다.
- 📝 **d192 전에 계획된 direct + 맞지 않는 bufsize 잡은 그대로 돈다**(d192 리뷰 control, 낮음). 제출 검증(422 `direct_bufsize_misaligned`)만
  넣었고 stepper 관문은 없다 — 그런 잡이 중단되면 이제 `tool_aborted` 로 보인다.
- 📝 **테스트베드 CephFS 는 읽어도 atime 이 갱신되지 않는다**(2026-10-27 d190 실측 — `relatime` 마운트인데 노드에서 `cat` 해도 2001
  그대로, 같은 노드 ext4 는 갱신). 사용량 분석의 atime(hot/cold) 분포는 테스트베드에서 의미가 약하다. 프로덕션 스토리지의 atime 동작은
  그 사이트에서 한 번 확인할 것(포탈 문구는 이미 「relatime/open_noatime 환경에선 근사」).
- 📝 **비 root dsync 가 남의 소유 파일을 복사하면 오류 줄 없이 rc 1**(2026-10-27 로컬 확인 — 소유자를 유지할 수 없어서, 자기 파일이면
  rc 0, `--open-noatime` 무관). DMS 비 root 실행은 실행 신원으로 자동 chown 을 싣는 경로라 라이브 D2 는 Succeeded 였다 — chown 없이
  남의 파일을 섞어 돌리는 경로가 생기면 다시 볼 것.
- 🔧 **포크(`nsync-fixes-d189` 7a3189c = 라이브 d192, 2026-10-28 포크 main 에도 ff)의 남은 것**. P3: 배치 여럿에서 ENOSPC 정지 뒤 배치의
  삭제는 돌지 않음(다음 실행이 이어 감) · ENOSPC 뒤에도 진행 중이던 전송은 끝까지 읽혀 버려짐 · 비 root 가 이미 있는 0555 목적지 디렉터리에
  새 자식을 못 만듦 · dsync 미리보기 변경 계획·실패 파일 잔여·경로 이스케이프·walk 오류 수(위 항목들).

### sync 진행률 후속 — 2026-11-27 (dms-k8s 이식)

dms-k8s 의 sync 진행률(그 라인 2026-11-26~27 — 계약 93158201, API f405873b, 러너 abd43c8c·ded1a791, 포탈 92f7a9f1 과 실증 후속)을 옮겼다.
지금 동작은 `dms_job_runner.stream`·`dms_job_runner.progress`·`dms.job_progress` 모듈 docstring, `frontend/src/features/jobs/progressModel.ts`
머리 주석, 계약 `frontend/src/lib/progressContract.json`, ARCHITECTURE §6 「러너 출력은 스트리밍·상한」·§7 「sync 진행률은 표시 전용」, 배포는
deploy/README §12d. dms-k8s 와 다른 점: 결과 파일 만료가 없어 410 갈래가 없다(계약 오류 예·라우트·포탈), drm 대상 종류(runner 6c·6d,
summary `target_kind`)를 그대로 두고 parse_lost 조기 반환에도 싣는다(미리보기 종류 묶기의 유일한 재료), dms-k8s 의 경로 봉쇄 재확인
(`contain.py`·nsync 봉쇄 마커 7b)은 옮기지 않았다, dsync 최종 블록 위조 방어(dms-k8s 51300ed2 — 넘침 시험의 전제)를 같이 옮겼다.

- 🔍 **라이브 실증** — 아직(ssc 다음 태그 — 잡 이미지 재빌드·릴리스가 먼저, deploy/README §12d). ① 러너가 **네 도구 모두**의 mpirun
  경로를 바꿨다: dscan·dsync·drm·nsync 의 미리보기·실행과 복사 중 취소가 예전처럼 끝나는지(summary 핵심 3키·사유 마커·실패 꼬리),
  drm 링크 대상의 「링크만 지움」·미리보기 종류 묶기(`target_kind`)가 그대로인지. ② 비 root dsync(랭크 = 요청자)의 실행·미리보기에서
  /progress 5초·`available:true`·나이, 숨긴 탭 멈춤, no-store, 금지 키 0, 수치가 stdout.log 진행 줄과 일치, 잡 목록·배치 화면 /progress
  0건, 실행 중 stdout.log 가 자라는지. ③ progress.json 소유자(첫 workers 스냅숏 뒤엔 rename 으로 들인 root 소유 inode — API 소유자
  검사 통과)와 임시 파일 `.progress.json.tmp~` 가 출력 목록에 안 뜨는지. ④ dms-k8s 실증 후속 — 종단 전이 뒤 칩 지연 재조회
  (`useArtifacts.ARTIFACTS_SETTLE_MS`), 헛걸음 연속 3회부터 느린 폴링(`PROGRESS_SLOW_AFTER_MISSES`), nsync 배치 여럿의 캡션(스캔·배치
  단계만), dsync 끝 스냅숏의 탐색 수 사실 줄, 일시 `available:false` 에 스냅숏 유지(`progressModel.nextHeld`), 미리보기 진행 중 「미리보기
  요약이 저장되지 않았습니다」 숨김. ⑤ dms-k8s 도 밟지 않은 경로 — 파일 생성 %, 「워커 준비 대기」·「소스 탐색」·「복사 준비」·「스캔·배치
  준비」 문구, noneYet 중립 문구, 90초 정체 경고, 연속 3회 뒤 15초 간격, 실제 탭 숨김. nsync·2노드 dsync 는 테스트베드 노드 CPU 상한
  (노드당 1 — Volcano 에서 기다리는 것은 정상)을 먼저 보고, nsync 배치 여럿은 검증할 때만 배치 크기를 줄여서 본다(dms-k8s 방식).
- 🔧 **summary.json·조기 종료 stderr.log 의 쓰기 통로** — 아래 §4 「러너 root 쓰기가 심링크를 따라간다」의 남은 절반. 이 라인은 랭크가
  요청자로 돌아 dms-k8s 보다 무겁다.
- 🔧 **시간초과·취소의 SIGKILL 이면 넘침 끝 링을 잃는다** — 러너는 SIGTERM 처리기를 두지 않는다(PID 1 신호 의미 유지 — `stream` 모듈
  docstring). 그래서 넘침 모드의 끝 링(≤ 16 MiB — 최종 요약이 있는 꼬리)과 마지막 1초 이내 로그·쓰기 큐 잔량이 사라진다(앞 64 MiB 와
  progress.json 은 남는다). 처방 후보: SIGTERM 에서 끝 링만 붙이고 나가는 처리기(유예 시간 안 — PID 1 의미와의 충돌을 먼저 본다).
- 📝 **dsync 최종 블록 위조 방어로 files·bytes 가 모름이 되는 모양이 늘었다** — walk 요약 0개·3개 이상, 「Updating timestamps」 머리 줄
  2개 이상, 그 구간 안 최종 블록 2개 이상이면 null(`parsers._sync_final_block`). 진짜 dsync 출력은 walk 요약 2·머리 줄 ≤ 1·블록 1 이라
  평소엔 일어나지 않는다(dms-k8s 는 2026-10-28 51300ed2 부터 이 규칙). 받아들인 남는 위험(구간 안 날 경로 줄 하나에 심은 블록)은 그 docstring.
- 📝 **실행 중 응답 하나만 available:false 가 될 수 있다**(dms-k8s d50 실증 F3 — 공유 NFS 에서 러너 rename 과 같은 순간의 읽기로 추정):
  포탈은 같은 잡·단계에서 한 번 받은 스냅숏을 놓지 않아 보이지 않는다. 이 라인 base(CephFS)에서도 생기는지는 모른다. API 처방 후보
  (실패 경로에서 원인 구분 없이 한 번 더 열기 — errno 로 가르지 않고 base 판정은 그 뒤 `BaseProbe` 그대로, 불변식 16)는 화면 문제가 없어
  하지 않았다.
- 📝 **종단 아닌 전이 뒤의 칩은 낡을 수 있다** — 지연 재조회(`ARTIFACTS_SETTLE_MS`)는 종단 전이에서만 예약한다. 미리보기가 끝나
  ConfirmPending 으로 가면 사람이 컨펌할 때까지 다음 전이가 없어, API 노드에 파일이 늦게 보이면(dms-k8s 는 NFS 에서 관찰) 미리보기 칩
  (summary.json·stderr.log 크기)이 새로고침 전까지 낡은 채 남을 수 있다 — 미리보기 결과 카드는 DB(`preview_summary`)라 무관. 넓힐 때의
  비용은 전이당 목록 요청 3회.
- 💡 **drm·dscan 진행률** — 같은 장치로 넓힐 수 있다(`progress` 정규식 표에 도구 추가 + 계약 + `progressModel` 제목). 지금은 sync(dsync·
  nsync)만 progress.json 을 쓴다.
- 💡 **실행 중 stdout.log 꼬리 보기** — stdout.log 는 이제 실행 중에도 이어 쓰지만 출력 목록은 잡 상태 전이 때만(종단 전이 뒤엔 3·10·30초
  뒤 한 번씩 더) 다시 읽어 실행 중 칩 크기는 다음 전이까지 그대로다(진행은 진행 칸의 몫, 스테퍼는 stdout.log 를 읽지 않는다).
- 💡 **진행 계약에 심장박동 값** — 정체 문턱 `progressModel.STALE_AFTER_S`(90) ≥ 러너 `progress.HEARTBEAT_SECONDS`(30) × 3 은 지금
  `progressModel.test` 가 러너 소스를 읽어 고정한다. 계약에 `heartbeat_s` 를 더하면 `test_job_progress_contract.py` 최상위 키 집합도 바꾼다.
- 📝 **nsync 배치가 1개면 끝날 때까지 수치가 없다**(dms-k8s 사용자 승인 「nsync 는 배치 단위로 찍는것 오케이야」 — 포크를 고치지 않는다):
  기본 `batch_files` 100만이면 100만 항목 미만 sync 는 배치 1개라 진행 칸이 단계와 안내만 보인다(막대 없음).
- 📝 **넘침 모드의 dsync 반영 항목 모름** — 항목별 오류·WARN 줄이 파서 상한(결합 메모리 64 MiB)을 넘은 dsync 실행은, 실패가 하나라도
  있거나 링이 줄을 밀어냈으면 summary `files`·`copied_items` 가 null 이라 통계 합계에서 그 잡 몫이 빠진다(결과 카드에 한 줄 안내).
  예전엔 같은 출력에서 launcher 메모리가 수 GB 까지 늘 수 있었다 — 정직한 모름을 고른 대가.
- 📝 **진행 신선도는 노드 시계에 기댄다** — `age_seconds` = API 서버 시각 − progress.json mtime(러너 노드가 찍은 시각 — NTP 가정, 음수는 0).
- 📝 **dsync 복사 % 는 바이트 기준·배치 안**이다 — 크기가 섞이면 체감과 다르다(dms-k8s 실측: 큰 파일이 먼저면 20초에 73%, 남은 작은 파일
  10만 개에 21분). 막대에 기준 문구·HelpTip 을 두고 남은 시간은 숨긴다. 도구가 99.5% 부터 「100%」를 찍으므로 끝나기 전엔 99 로 묶는다.
- 📝 **바꿀 것 없는 재동기화의 결과 카드가 「모름」**(dms-k8s d51 관찰 — 이전부터의 동작, 같은 파서): dsync 는 복사가 없으면 개수 줄을 내지
  않아 summary `files`·`bytes` 가 null 이다 — null≠0 규약에는 맞지만 「0건 반영」이 「모름」으로 보인다. 비교 통계에서 0 을 확정할 수
  있는지 파서 쪽 검토 후보.
- ⏸ **잡 목록·배치 화면에서 진행률 모아 보기** — 하지 않음(dms-k8s 사용자 결정 「포탈에서 각 작업 항목에 들어갔을때만」을 그대로 옮겼다 —
  `JobsList.test`·`BatchDetail.test` 가 /progress 0건을 고정).

### 단계별 등록(위저드) 후속 — 2026-11-27 (dms-k8s 이식)

dms-k8s 의 단일·배치 등록 상단 스테퍼(그 라인 2026-11-26 — ed7fe322·fe87a767·219e8870·798480ab·46caffe3·7bfa2be3·5b7263a1·b1eddc3c·
d7a228f2)를 옮겼다. 지금 동작은 `frontend/src/components/form/Wizard.tsx` 머리 주석(규칙 전문), `features/jobs/submitGates.ts`·
`features/batches/batchGates.ts`, ARCHITECTURE §7 「제출 화면은 단계별 등록」, frontend/README 「제출 화면은 단계별」. 옮기지 않은 것(dms-k8s
전용): PV/PVC(`?pv=` 딥링크·PV 시트·PV 경로 찾기·권한 기준 사용자·PV 루트 결과 소유·rm 빈 PV 경로 넛지 — 이 라인은 「대상 경로」 빈칸
넛지), 서버 CSV 의 스토리지 열(「스토리지를 CSV 로 정하기」 — 이 라인 CSV 는 클라이언트 `parseItemsCsv`, 스토리지 열 없음), 스토리지 카드의
종류 묶음(이 라인은 한 격자 + 백엔드 칩).

- 🔍 **라이브 실증** — 아직(ssc 다음 태그 — dms 이미지만, 잡·에이전트 이미지·마이그레이션 없음). 실 Chrome 1280·768·375 로: ① 관리자 단일
  sync·scan·rm 단계 이동(가로 넘침 0·콘솔 오류 0), rm 검토 제출 빨강, ② 경로 칸 Enter(잘못된 경로면 머묾·유효하면 다음 단계·제출 없음).
  ② **root 기본값 규칙** — 실행 신원을 비우면 ① root 켜짐·검토 「실행 권한」 root, 다른 실행 신원을 적으면 root 가 꺼지고(그 사용자 LDAP
  uid/gid) 바디 `run_as_root: false`, 다시 비우면 되돌아오는지(네트워크 탭으로 바디 확인). ③ 일반 사용자 sync — ② 에서 시작, 허용 쌍
  필터·「허용 조합 없음」, 관리자가 쌍을 해제하면 ② 경보·검토 바 「2단계에서 고치기」, 관리자 전용 스토리지 미노출, open_noatime 칸 없음.
  ④ 배치 scan·sync·rm — 스토리지 카드(소스·목적지 묶음이 서로 선택을 풀지 않음), CSV 붙여넣기·파일 업로드·겹침 잠금, rm 자동 실행 동의 전
  막힌 「다음」이 화면 밖 동의 체크로 포커스·스크롤(1440×900·390×844 — dms-k8s d49 후속과 같은 자리). ⑤ e2e 03·04·07·10·11·12 는 이
  이식에서 단계 흐름으로 고쳤다 — 03 `layoutBatch` 의 동의 체크 포커스 검사는 창 높이에서 체크가 이미 보이면 창 높이를 줄여 전제를
  만든다(이 라인 실행 제어 칸 수가 그 라인과 달라서).
- 📝 **막힌 「다음」의 프로그램 포커스에는 포커스 링이 안 보인다**(dms-k8s d50 관찰 — 같은 코드): `data-wizard-nudge` 가 옮기는 포커스는
  마우스·터치로 「다음」을 누른 뒤의 스크립트 포커스라 `:focus-visible` 이 켜지지 않는다(키보드로 누르면 켜진다). 시각 단서는 스크롤과
  막힌 이유 줄 — 링을 늘 보이려면 넛지 대상에 따로 강조를 둘지 정한다.
- 📝 **터치 연속 탭의 더블클릭 가드**는 dms-k8s d49 에서 390 폭 터치 에뮬레이션으로 확인됐다(둘째 탭이 detail 2 로 걸러짐 — 같은 코드).
  실기기 Safari 는 그 라인도 안 봤다.
- 📝 **브라우저 뒤로 가기의 뜻이 「이전 단계」다** — 제출 뒤 상세에서 뒤로 가면 빈 폼의 옛 단계 항목을 지나야 떠난다(히스토리를 가지칠
  수단이 없어 제출 성공 이동은 push 그대로 — 사이드바 링크로 떠난다).
- 📝 **배치 숫자 칸은 `type="number"` 그대로다** — dms-k8s 는 2026-11-11 에 텍스트 + `inputMode="numeric"` 로 바꿨다(type=number 는 「8e」를
  빈값으로 넘겨 정책 기본이 조용히 실렸다). 위저드와 별개라 이번 이식(바디 불변)에선 옮기지 않았다 — 옮기면 빈값·오류 판정과 바디 시험을
  같이 본다.
- 💡 **위저드 이탈 경고(beforeunload)** — 입력이 있는 채 사이드바 링크·새로고침으로 떠나면 값이 사라진다(새로고침하면 `?step=` 이 첫 막힘
  단계로 맞춰진다 — 빈 폼으로 검토를 보이지 않는다).
- 💡 **스토리지가 많을 때 배치 ② 카드 격자** — 목록 순서 한 격자다. 사이트 스토리지가 많아지면 백엔드별 묶음·접기·검색을 더한다.

### 마운트 현황 판정 후속 — 2026-11-27 (dms-k8s 210cd166 과 의미 맞춤)

dms-k8s 리뷰(그 라인 210cd166 `mount_status._attached`)가 이 라인 「어디에도 안 붙은 열」 규칙의 퍼짐을 찾았다 — 흔적을 신선한
ready·readonly 로만 세면 스토리지를 한 노드에만 붙인 구성(nsync 소스·목적지 분리)에서 그 노드 하나의 리포트 지연·끊긴 마운트가 다른
모든 노드의 absent 를 문제로 만들었다(그 라인 실측 노드 6대에서 문제 노드 1 → 6). 두 라인이 같이 정하기로 했던 의미 차이 셋은 이 라인을
k8s 쪽에 맞춰 닫았다(규칙 원문 `src/dms/api/routes_mounts.py` 모듈 docstring 「문제 판정」, deploy/README §12b 판정 기준 표):
① **흔적의 범위** — `routes_mounts.attached`: ready·readonly + 사유가 host_root_missing 이 아닌 missing(끊긴 마운트·마운트 빠짐·전파 안 됨·
읽기 불가·사유 없음·미지 사유), 에이전트 보고가 있으면 리포트 지연 노드의 칸(마지막 판정)도. 흔적 아님: absent·unreported·disabled·
host_root_missing. readonly 바깥값의 동료는 그대로 신선한 ready 만. ② **writable 이 없는 Ready**(옛 에이전트) — readonly → ready(placement
처럼 writable is False 만 뺀다, null ≠ 실패; 칸 플래그는 None 그대로). 아티팩트 경로 칸도 같다. ③ **아티팩트 경로 읽기 전용** — 「ready 인
동료 base 가 있을 때만」(`base_ready_peer`) → 늘 문제(잡이 어느 노드에서든 써야 한다 — 동료 규칙은 모든 노드 ro 장애를 숨겼다).

- 🔍 **라이브 실증** — 아직(ssc 다음 태그 — dms 이미지만): 한 노드에만 붙인 스토리지에서 그 노드 에이전트를 멈춰 리포트 지연으로 만들어도
  다른 노드의 「경로 없음」은 회색·「문제 있는 노드」 수가 늘지 않는지, mount_path 오타 시험 스토리지는 여전히 모든 신선 노드에 문제 1인지.
  확인 뒤 시험 스토리지는 지우고 에이전트를 되살린다.
- 📝 **알려진 한계: 새로 등록한 한 노드 스토리지의 한 주기 경보** — 흔적(`attached`)에 unreported(그 경로를 아직 보고하지 않음 — k8s 의
  pending)는 들지 않는다. 새로 등록한 스토리지를 붙인 노드가 아직 그 경로를 보고하기 전이고 다른 노드는 벌써 absent 를 보고했으면, 다음
  보고(기본 60초)까지 그 다른 노드들이 문제로 보인다. 신선한 unreported 가 있는 열의 판정을 한 주기 미루면 없앨 수 있지만, unreported 가
  오래 남는 노드(옛 에이전트·스토리지 목록을 못 받는 에이전트)가 오타 검출을 계속 막을 수 있어 두었다(dms-k8s 와 같은 결정). 경보 피로가
  실제로 보이면 다시 본다.
- 📝 **dms-k8s 와 남은 모양 차이**(의미는 위 셋으로 맞췄다 — 응답 모양은 두 라인이 같이 정한다): ⓐ 이 라인은 칸·아티팩트 경로 칸마다
  `problem` 플래그를 싣고 summary 가 그 플래그만 센다(포탈은 플래그 없는 옛 서버에서만 다시 셈, 상태 이름 missing/absent) — k8s 는 행
  `problem_count` 만 싣고 포탈이 열 규칙을 거울로 다시 잰다(상태 이름 broken/absent, 교차 픽스처 `mountProblemCases.json`). ⓑ 리포트 지연
  행 — 이 라인은 칸을 문제로 세지 않고 문제 노드 수에도 넣지 않는다(「보고 끊김」 꼬리표), k8s 는 지연 행을 늘 문제로 센다(problem_count
  null → problem). ⓒ 아티팩트 경로 칸 겹침 — 이 라인은 덮는 등록 스토리지 칸의 missing·absent 를 `covering_storage_missing:<이름>` 으로
  겹치고, k8s 공용 디렉터리 칸은 에이전트의 덮는 마운트(local·differs)로만 판정한다(「다른 노드와 다름」 differs 를 이 라인이 안 옮긴 것은
  §4 「API 자체 artifact base 점검 후속」).

### stepper claim 순환 후속 — 2026-12-07

CHANGELOG 「stepper claim 기아(선두 차단) 수정 — …」. 지금 동작은 `stepper` 모듈 docstring·`DataJobsRepository.claim_steppable`·
`rotate_claimed` docstring·`docs/ARCHITECTURE.md` §4 불변식 「stepper claim 순환」. 운영 진단·롤아웃은 `deploy/README.md` §12e.

- 🔍 **(i) planner `list_pending` LIMIT 50 의 같은 모양** — 매 틱 `plan_error` 를 내는 독 요청(상태를 바꾸지 않는다)이 50건 이상이면
  commit_order 앞자리를 차지해 뒤 요청이 계획되지 않는다(`repositories/requests.py` `list_pending`, `planner.py`). 이번 증상의 원인은
  아니다(배치 항목 요청은 Planned 까지 갔다). 현실성 낮음 — 재현 시험부터.
- 🔍 **(ii) 고아 스윕 LIMIT 200 독 행** — `terminal_jobs_with_live_request`(`controller._stepper_step` 의 고아 스윕)는 매번 실패하는 독 행이
  200건 이상이면 막힌다(현실성 낮음).
- 🔧 **(iii) 데이터 경로 k8s 호출에 요청 타임아웃이 없다** — `execution_volcano` 의 create·get·delete·`read_pod_log` 에 `_request_timeout` 이
  없고(롤아웃 경로만 `ROLLOUT_REQUEST_TIMEOUT_SECONDS`) `read_pod_log` 엔 tail·limit_bytes 도 없다(실패 종단 박제는 파드 최대 4개
  `DIAG_MAX_ENTRIES` 의 로그 전체를 읽은 뒤 꼬리만 남긴다). hang 한 apiserver 연결 하나가 틱을 리스(30s)보다 길게 만들 수 있고, 순환은
  무한 블록을 풀지 못한다 — claim 상한 10 을 올리지 않는 이유이기도 하다. 처방: 호출마다 요청 타임아웃 + 로그 tail/limit_bytes.
- 🔍 **(iv) 리스 획득의 SELECT 뒤 무조건 UPDATE**(`ControlRepository.try_acquire_lease`) — holder 를 파드마다 다르게 한 뒤에도(2026-12-07)
  동시 만료 순간 두 파드가 함께 획득할 창이 남는다. 처방 후보: PG `FOR UPDATE` 또는 조건부 UPDATE 영향 행 수.
- 💡 **(iv-b) 파드 교체 때 간격이 긴 루프의 공백** — holder 를 파드마다 다르게 한 대가로(2026-12-07) 컨트롤러 파드가 새로 만들어지면
  (롤아웃·rollout restart·delete pod·축출) 새 파드는 루프마다 죽은 옛 파드의 마지막 리스 `max(간격×3, 30)`s 가 끝날 때까지 기다린다 —
  기본값으로 pod-gc 약 40분, retention 약 4시간, reconciler·artifact-base-check 약 2분(`deploy/README.md` §12e-3 표). 데이터 영향은 없다.
  처방 후보: SIGTERM 처리기가 지금 루프를 끝낸 뒤 자기 holder 의 리스를 놓고(`expires_at = now`, holder 일치 조건부) 종료한다(PID 1 이라
  지금은 신호를 무시한다 — 유예 30s 안에 끝나야 한다), 또는 인계용 리스 길이를 간격과 떼어 낸다(긴 간격 루프의 리스를 짧게 잡고 실행
  시각은 DB 에 따로 둔다).
- 🔍 **(v) `_defer_summary` 의 base 점검이 틱 시간 식 밖이다** — 첫 호출이 최대 10s(`artifact_base.CHECK_TIMEOUT_SECONDS`)라 「LDAP 예산
  B + 3T = 25s」 식에 들지 않는다. 같은 틱에 LDAP 최악과 겹치면 실효 리스(≈29s)를 넘을 수 있다(기존 구멍, 순환과 무관).
- 💡 **(vi) 규모(steppable N ≥ 수백)** — 스윕 = ⌈N/10⌉ 틱이라 N=300 이면 150초, N=2000 이면 약 17분이다. 먼저 계측: steppable N·스윕 길이
  (대시보드)와 stderr 느린 틱 줄의 제출 수(결과 값이 종착 상태 문자열이라 제출을 구분하려면 어댑터 계측이 필요하다). 임계를 넘으면 셋 중
  하나 — 시간 상자형 다중 청크(남은 청크가 폴링뿐이고 경과 < 2s·LDAP 미사용이면 한 번 더 claim), 레인 분리(Pending 예약 k칸 + 나머지, 두
  레인 모두 순환), 일괄 LIST 폴링(어댑터 인터페이스 변경). **규모에서는 벽시계 창의 재시도 횟수가 스윕에 반비례한다**: 창 안 재시도 =
  창 / 방문 간격이다. `stepper.SUMMARY_DEFER_MAX_SECONDS`(20분, 요약 확정 지연)는 비포화면 약 240번 다시 읽지만 N 이 대략 2400 을 넘으면
  둘째 방문에 이미 만료된다(상수 주석에 적었다). D2 재시도(간격 ≥ 60s × 3회)는 하한 간격이라 스윕이 길면 소진까지 더 걸릴 뿐이다. 수정
  전에는 그런 잡이 아예 방문되지 않았으니 회귀는 아니다 — 스윕 길이 계측을 들일 때 창을 함께 줄이거나(방문 횟수 기준으로 바꾸거나) 본다.
- 💡 **(vii) 수화 불가 행의 종단 처리** — 지금은 건너뛰고 보고(`claim_row_unreadable`)만 한다. phase_refs 를 못 읽으면 ref 로 k8s 정리를
  할 수 없어 종단은 운영자 몫이다. **취소 경로도 깨진 행을 못 읽는다** — `cancel_request` 의 첫 읽기 `data_jobs.list_jobs` 가 같은
  `_hydrate` 라 JSONDecodeError → 500, 요청 삭제는 비종단 잡이라 `request_not_deletable`·`request_job_active`. 그래서 지금 런북
  (`deploy/README.md` §12e)은 「SQL 로 JSON 칸을 고친 뒤(필요하면) 취소」 하나다. fail-closed 종단 + 라벨 회수(`dms.io/job-id`)로 바꾸려면
  새 사유 코드(양쪽 등록)와 「DB 손상 → 종단」 결정이 필요하다(취소가 깨진 행을 견디게 바꾸면 런북도 같이).
- 📝 **(viii) 포화 구간 updated_at 의미 이원화** — steppable N ≥ 10 이면 비종단 updated_at 은 「마지막 변화 또는 마지막 claim」이다(진단
  규칙 `deploy/README.md` §12e-1). 진단에 「마지막 변화」가 꼭 필요해지면 polled_at 분리(스키마 변경 — CREATE TABLE + `_ensure_columns` +
  `_ROW_COLUMNS_SANS_DIAG` + 인덱스)를 다시 검토한다.
- 🔍 **미래 시각 행·시계 스큐**(수정 전도 같음 — 회귀 아님) — 순환은 컨트롤러 시계(`utc_now_iso`)를 찍고 `updated_at < :now` 가드로 미래 행을
  당기지 않으므로, updated_at 이 컨트롤러 now 보다 뒤인 steppable 행(시계가 앞선 API 파드의 전이 — `set_job_state` 는 호출 프로세스 시계;
  DB 직접 쓰기)은 포화가 이어지는 동안 갓 순환된 행들 뒤에 선다. 상한이 시계 스큐만큼 늘고, 먼 미래 값이면 무기한이다(문서화:
  `rotate_claimed` docstring·ARCHITECTURE 「stepper claim 순환」·§12e — 운영자가 고친다). 컨트롤러 시계가 앞으로 튀었다 돌아오면 그 사이
  순환된 행이 미래 시각을 받아 시계가 따라잡을 때까지 맨 뒤에 묶인다. 근본 처방 후보: claim 정렬 키를 `CASE WHEN updated_at > :now THEN ''
  ELSE updated_at END, job_id` 로 바꿔 미래 행을 가장 오래된 것으로 접고, 순환 가드를 steppable 행에 한해 `updated_at <> :now` 로(종단 행은
  상태 가드가 계속 막아 종단 시각 단조성 유지). claim 이 :now 를 받아야 하고 시각을 뒤로 돌리는 첫 쓰기가 된다. 시계 스큐가 실제로
  관측되면 한다.
- 📝 **대시보드 근사 오차 문구가 포화 구간을 반영하지 않는다**(기존 부정확성) — `frontend/src/features/dashboard/JobStatsSection.tsx` 의
  「스테퍼 틱 오차 ±10초」·「스테퍼 틱 5초 오차」(`lib/types.ts` 주석도)는 첫 RUNNING 관측·종단 감지가 매 틱이라고 가정한다. steppable
  N ≥ 10 이면 한 방문 = ⌈N/10⌉ 틱이라 오차가 ⌈N/10⌉×5s 단위로 는다(백엔드 `metrics.py` 주석은 「스테퍼 방문 ±2회」로 고쳤다). 수정 전에는
  포화 시 오차가 무한이었으니 악화는 아니다 — 프런트는 이번에 바꾸지 않았다.
- 🔍 **라이브 실증** — 아직(다음 dms 태그 — dms 이미지만, 에이전트·잡 이미지 무변경): 테스트베드에서 장기 폴링 잡 10건 이상 + 늦은
  Pending 을 만들어 Pending 이 ⌈N/10⌉+1 틱 안에 제출되는지, 컨트롤러 롤아웃 중 새 파드가 `skipped_lease` 로 기다렸다 인계하는지(두 파드가
  같은 루프를 함께 돌지 않는지 — `component_leases.holder` 가 `controller-<파드 이름>-1`), 이벤트 `stepper_rotation_failed`·
  `claim_row_unreadable` 이 0 인지.

### 배치 미리보기 생략 후속 — 2026-12-09 (dms-k8s 3fb89486~fd58379c 이식)

CHANGELOG 「배치 미리보기 생략 — …」. 지금 동작은 `skip_preview` 모듈 docstring·`stepper._skip_preview`·
`DataJobsRepository.enter_execution_skipping_preview`·`batch_orchestrator` 모듈 docstring 「미리보기 생략」·`docs/ARCHITECTURE.md` §7
「배치 재검토·확인 게이트」의 「미리보기 생략」. 운영은 `deploy/README.md` §12f.

- ✅ **라이브 실증 끝**(d209, 2026-12-09 — L1~L10 전부 PASS, CHANGELOG 기록). 되돌릴 일이 생기면 **롤백 전에** 생략 배치를 모두 끈다(§12f).
- 💡 **끝난 배치의 재실행 안내가 지금 보류를 반영하지 않는다**(d209 실증 nit, dms-k8s 도 같음) — 상세 GET 은 진행 중 상태(Previewing·
  PreviewReady·Running)에서만 `skip_preview_hold` 를 계산해, 켠 사람·요청자가 자격을 잃었거나 경로가 바뀐 종단 배치에도 「재실행하거나 항목을
  추가하면 미리보기 없이 사전 점검 뒤 곧바로 실행(root)됩니다」가 뜬다(실제 재실행은 보류돼 미리보기를 거친다 — 안전 쪽 어긋남). 처방: 종단
  상태에서도 hold 를 실어 안내 문장을 「재실행하면 이번 회차는 보류돼 미리보기를 거칩니다(사유)」로 가른다(술어 한 번 — 싸다).
- 🔧 **Executing 분기의 실행 근거 확인(심층 방어 — dms-k8s BACKLOG 「B5」 그대로)** — stepper 의 Executing 분기는 확인 도장도 생략 승인도
  보지 않는다(기존 성질 — DB 에 Executing 을 직접 쓴 행도 그대로 실행된다). 처방: Executing 분기 진입(exec_preflight 제출 직전)에
  `confirmed_fingerprint` 와 `skip_preview_grant` 가 둘 다 없으면 `_fail_closed(execution_not_authorized)`. 정상 경로의 Executing 은 단건 컨펌·
  `_confirm_child`(둘 다 도장)·생략 승인 셋뿐이라 배포 순간 진행 중 잡은 끊기지 않는다. 비용은 Executing 행을 도장 없이 만드는 시험 픽스처
  정비(dms-k8s 약 34파일 — ssc 는 따로 센다)다. 사유 코드 `execution_not_authorized` 는 **그 커밋에서** 서버 리터럴과 `reasonCodes.json`·
  `api.ts` REASON_MESSAGES 를 같이 등록한다(지금은 어디에도 없다 — 양방향 계약). 「도장 없으면 거부」만으로 구현하면 생략 자식이 전부
  끊긴다 — 근거는 둘이다(ARCHITECTURE §7 「미리보기 생략」 (b)).
- 🔧 **rm 미리보기 종류 묶기 복원** — 생략 rm 자식은 `expect_target_kind` 가 없어(`stepper._build_spec` 은 `preview_summary.target_kind` 가 있을
  때만 싣는다) `target_changed_since_preview` 거부가 없다(설계 수용 — 켤 때 동의 문구가 말한다). 승인 트랜잭션 전에는 대상 lstat 종류를 알
  수 없으므로(stepper 는 파일시스템을 만지지 않는다) exec_preflight 결과(러너가 본 종류)를 grant 에 덧붙여 실행 단계에 `expect_target_kind`
  로 싣는 안을 검토한다 — exec_preflight → execution 사이 TOCTOU 만 남는다.
- 🔒 **자동 확인 경로 바인딩**(§1 첫 🔒 항목, 우선) — 생략 배치만 막았다(설계 D-13). 자동 확인만 켠 배치를 닫는 일과 NULL 행 결정은 그
  항목에.
- 💡 **자동 확인에도 요청자 술어를 둘까**(설계 D-14 의 형제) — 생략은 배치 요청자의 지금 자격·세션(`privileged.batch_requester_problem`)을
  보지만 `auto_confirm_hold` 는 보지 않는다. 자동 확인 경로는 강등 자식도 미리보기(재귀 dry-run)를 거치므로 덜 급하다. 스케줄·생략과
  맞추려면 `auto_confirm_hold` 에 같은 술어를 더한다 — 기존 동작 변경이라 사용자 결정이 필요하다.
- 🔧 **켠 사람 자격 회수의 즉시성**(설계 D-16) — 승인·넘김·`BatchesRepository.confirm` 의 accounts 절은 잠금 없는 문장 스냅숏이라 회수 200
  직후에도 진행 중이던 문장 하나는 커밋될 수 있다(지금은 문서화 — 즉시 정지는 브레이크). PG 에서 세 곳 모두 batches FOR SHARE 와
  data_jobs FOR UPDATE 사이에 accounts FOR SHARE 를 더하면 「회수 200 뒤 0 행」이 된다. 계정 변경 경로(`routes_accounts`)의 잠금 순서를
  먼저 확인하고, 세 곳을 같이 바꿔야 패리티가 유지된다.
- 💡 **이미 켜진 생략의 재바인딩 한 번에** — 지금은 끄고 켠다(PATCH `skip_preview: true` 는 이미 켜진 생략이면 변경 없음 — dms-k8s 규칙).
  경로가 바뀐 생략을 PATCH 한 번으로 다시 묶게 하려면 `_skip_preview_change` 의 「켜짐」 판정에 바인딩 일치를 넣고 동의를 다시 받는다
  (dms-k8s 규칙과 갈라진다).
- 🔧 **「안전해진 변경」으로는 파괴적 스케줄을 멈추지 않기**(dms-k8s 와 같음) — 지금은 생략·자동 실행을 끄는 브레이크도 배치 지문
  (`batch_scheduler.batch_fingerprint`)을 바꿔 rm·delete-sync 스케줄이 다음 회차에 `batch_schedule_batch_changed` 로 일시정지한다(기존 「자동
  실행 끄기」와 같은 이유 — 화면이 미리 말한다). 처방: 지문 등식 비교를 「동의 ⊇ 지금」(실행 확인이 사람 쪽으로만 바뀌었으면 통과) 비교로 —
  지문 모양·무장 기록 변경이라 별도 작업.
- 🔧 **비파괴 sync 스케줄의 지문(자동 확인·생략 공통)** — `is_destructive` 가 아닌 sync 스케줄은 동의 지문을 남기지 않아 무장 뒤 설정·CSV·
  생략을 바꿔도 멈추지 않는다(`batch_scheduler.batch_hold` 는 파괴적 배치만 지문을 비교한다 — 자동 확인에도 이미 있는 성질; 생략이 더하는
  것은 dry-run 의 도구 검사를 잃는 것). 지금은 실행 설정 창이 「스케줄 회차도 미리보기 없이 실행됩니다」로 말한다. 경로는 스케줄 무장
  바인딩이 묶는다.
- 💡 **승인 감사 행** — 자식마다의 감사가 없다(근거는 `data_jobs.skip_preview_grant` + 전이 `Preflight→Executing`(actor stepper)). 운영이 감사
  화면에서 보고 싶어 하면 배치 요약 1행(회차별 승인 수)을 검토한다. 회차 보존 정리가 자식을 지우면 grant 도 사라진다(배치 쪽
  `batch/skip_preview_run`·`batch/skip_preview_items_queued` 는 남는다).
- 💡 **자동 확인 배치의 항목 추가·재실행 감사** — 진행 중 배치에 Queued 가 새로 생긴 사실은 생략 배치에만 `batch/skip_preview_items_queued`
  (actor = 그 사람, 같은 트랜잭션)로 남는다. 자동 확인 배치는 다음 `batch/confirm`(actor `system:auto-confirm`)이 덮지만 「누가 넣었나」는
  없다 — 대칭이 필요하면 같은 `queued_audit_actor` 를 자동 확인 배치로 넓힌다.
- 🧹 **브레이크 감사 actor 모양** — `:skip-preview-off` 는 `audit_actor(identity)`(공유 토큰이면 출처 표시), 기존 `:auto-confirm-off` 는
  `identity.actor` 그대로다(설계 D-9 — 기존 라우트 동작 불변). 감사 조회에서 같은 토큰 호출이 두 모양으로 보인다 — 맞추려면
  `:auto-confirm-off` 쪽을 `audit_actor` 로(감사 골든 시험 갱신).
- 📝 **포탈 단계 그림의 비 root LDAP 이벤트 표시** — 생략 자식은 preview 단계 이벤트가 없다(D2 보류 표시 자리 둘은 `confirmT ?? grantT` 로
  옮겼다 — `stageModel.ts`). 작업 상세 활동 목록이 어색하지 않은지 라이브 실증 L7 에서 보고 다듬는다.

### 배치 사유 분석·실패 사유 요약 후속 — 2026-12-09 (dms-k8s 7434e1c5 일부·6149d550~794cce70 이식)

CHANGELOG 「배치 사유 분석·실패 사유 요약 — …」. 원래 사고는 dms-ssc 프로덕션 배치 「gpu1 전체 sync」(1316 항목, Failed 237)다. 지금 동작은
`parsers.parse_dsync_abort`·`parsers` 「레코드 잇기」·`runner._derive_reason` docstring·`execution_manifests.summary_failure_reason`·
`stepper._run_failure_reason`·`execution_volcano.VolcanoExecutionAdapter._task_pod_deadline_exceeded`·`batch_reasons` 모듈 docstring·
`BatchesRepository.reason_overview`·`frontend/src/lib/toolSummary.writeBackState`. **d210 출하·실증 완료**(2026-12-10 — CHANGELOG 의 라이브 실증 줄:
쿼터 중단 root·LDAP, 혼합 배치 API·화면 1440/390, 임시 NFS 지연 쓰기·0 바이트·재복사). 아래는 남은 것.

- 📝 **다중 노드 NFS 목적지의 부정 조회 캐시 → 다른 노드 rank 의 ENOENT**(2026-12-10 d210 실증 L3a 에서 봄): 미리보기(dry-run)가 각 노드에서 아직 없는
  목적지 디렉터리·파일을 조회하면 NFS 클라이언트가 「없음」을 캐시하고(디렉터리 속성 캐시 창 30~60초), 실행이 그 창 안에 시작되면 rank 0 이 만든
  디렉터리·파일을 다른 노드의 rank 가 못 보고 mknod·open ENOENT 로 실패한다(L3a: 미리보기 → 실행 12초, rank 1·2 의 ENOENT 8줄 + rank 0 의 fsync
  ENOSPC — 판정은 `destination_full` 로 맞았지만 작은 파일이 만들어지지 않았다). `lookupcache=positive` 로 다시 붙인 뒤 같은 모양(L4)은 깨끗했다.
  재실행하면 풀린다(캐시가 식은 뒤). DMS 코드 결함이 아니라 NFS close-to-open 의 노드 간 성질이다 — 사이트에 NFS 목적지가 있으면 deploy/README 에
  마운트 옵션(`lookupcache=positive` 또는 짧은 `acdirmax`) 안내를 넣거나, 확인 → 실행 사이에 대기를 두는 것을 검토. 업스트림 dsync 도 같다.
- 📝 **포크가 아직 못 잡는 지연 쓰기 오류**(c9fa2d9 — 포크 `dsync.md` §6·§13): 작은 파일마다 fsync 하지 않으므로 close 에서 오류를 알리지 않는
  파일시스템(로컬 디스크·CephFS 커널 클라이언트)의 64 MiB 미만 run 은 rank 의 마지막 파일이 아니면 못 잡는다. NFSv4 쓰기 위임의 space limit
  이 0 이 아닌 서버(close 가 flush 를 건너뜀 — Linux knfsd 는 0)도 같다. 업스트림·nsync 도 같은 한계다. 문턱은 포크 상수 `MFU_COPY_SYNC_RUN_BYTES`.
- 🔧 **`dsync --contents` 의 비교·덮어쓰기 경로는 지연 쓰기 오류를 아직 버린다**(포크) — `mfu_compare_contents`(overwrite=1)가 다른 바이트 구간을
  자기 fd 로 쓰고 fsync 없이 검사 없는 close 를 한다. DMS 가 싣는 옵션이다(`execution_manifests._SYNC_BOOL_FLAGS` 「contents」). 처방: 그 close 를
  검사해 compare_rc 로(포크 작업 — 두 라인 공용).
- 📝 **메타데이터 단계의 chmod 는 symlink 를 따라간다**(업스트림 성질 — `mfu_copy_permissions`): 복사 뒤 목적지 이름을 링크로 바꾸면 그 대상의
  모드가 소스 모드로 바뀔 수 있다(소유자는 lchown, 시각은 AT_SYMLINK_NOFOLLOW 라 괜찮다). 포크의 0 바이트 자르기는 링크를 따라가지 않는다
  (lstat + O_NOFOLLOW + fstat 대조). §1 「경로 심링크(포크 보고 ④) — 포크 쪽 루트 고정(B)」·§4 「rm 대상 봉쇄의 남은 TOCTOU 창」과 같은 묶음.
- 📝 **지연 쓰기 「비웠다」 문구의 보수성**(두 라인 공용 후속): 포탈은 러너 줄 카운터가 확인할 때만 「0 바이트로 비웠다」고 말한다
  (`toolSummary.writeBackAllEmptied`). 실패 줄이 표본 상한(10)을 넘고 여러 rank 가 한 파일로 실패 줄을 여럿 내면 실제로 비웠어도 단정하지 않는
  문구다(정확히 하려면 러너가 실패 파일 수를 세야 한다). 더 둘(2026-12-09 ssc 리뷰): (a) 다른 rank 의 마지막 청크 크기 맞춤 ftruncate 실패 줄이
  지연 쓰기 실패 줄보다 늦게 찍히면(rank 사이 출력 순서 미정) 실제로 비운 파일도 「비우기도 실패」로 보인다(안전한 쪽 — 러너가 두 truncate 를
  가르면 풀린다), (b) 배리어 전 MPI 중단이면 「Truncated」·비우기 실패 줄이 stdout.log 에 없어 unknown 문구의 「stdout.log 에 있습니다」가 맞지
  않는다(중단 안내가 함께 뜬다 — 문구는 dms-k8s 와 같게 두었다). 이름에 심은 「Truncated」 줄은 그 이름을 지은 사람 자신의 잡 안내 문구만 바꾼다.
- 🧹 **dsync 결과 타일 「복사한 크기」는 실패 파일도 든다**(기존 성질): 값은 최종 블록 Data(목록 합계)라 데이터 복사에 실패한 파일·지연 쓰기로
  비운 파일도 들어 있다(「복사한 항목」은 「Failed to copy」 줄을 뺀다). copy_failed > 0 이면 라벨을 「대상 크기」로 바꾸거나 단서를 붙이는 것을 검토.
- 💡 **「실패분 재실행」 버튼 이름** — Failed + Rejected 를 다시 돌리지만 이름은 「실패분」이다(이번 「실패·거부」 이름 바꾸기 범위 밖 — 상세 머리·
  스케줄 회차 기록만 바꿨다). 바꾸려면 배치 상세·확인 창·e2e 문자열을 같이.
- 📝 **근거 컬럼을 옛 이미지로 되돌렸을 때**(d209 이하): 옛 이미지는 `batch_items.failure_evidence` 를 모르므로(SELECT 하지 않고 쓰지도 않는다)
  그동안 재실행돼 다시 Failed 가 된 항목은 이전 실패의 근거를 들고 있을 수 있다 — 새 이미지로 돌아오면 다음 종단(또는 Queued 되돌림)에서 고쳐진다.
  사유 요약은 Failed 항목의 근거만 읽으니 성공·취소로 끝난 항목의 옛 근거는 보이지 않는다. 컬럼 자체는 무해하다(채워 넣기 없음).
- 📝 **비 root(LDAP) 잡의 속성 EPERM**(2026-12-09 결정 — 지금 동작 유지): 실행 계정이 소유하지 않은 기존 목적지 항목의 utime·chmod 가 EPERM 으로만
  실패하면 사유 없음 → `execution_failed`(rc 1 — 도구 실패), 결과 카드 경고 줄이 「실행 계정이 소유하지 않은 기존 항목의 권한 문제라면 같은 계정으로
  다시 실행해도 맞춰지지 않습니다」라고 말한다(dms-k8s 의 「원인을 해결한 뒤 다시 실행하면 다시 맞춥니다」는 ssc 에서 거짓이라 쓰지 않는다). EPERM 과
  EDQUOT 이 섞이면 k8s 규칙대로 `destination_full_attributes`. lchown EPERM 은 포크가 오류 줄 없이 넘긴다(이식 프롬프트의 「--chown 이라 chown EPERM 은
  피한다」는 틀렸다 — 피하는 것이 아니라 보고하지 않는다). 전용 사유(예: 「목적지 기존 항목 권한」)가 필요하면 러너 TOOL_FAILURE_REASONS·제어면·포탈을
  같은 커밋으로.
- 🔒 **러너가 summary.json 을 O_NOFOLLOW 없이 root 로 쓴다**(기존 성질 — 2026-12-09 리뷰에서 봄): `runner._write_text` 가 실행 신원에 chown 된 phase
  디렉터리에 평범한 `open()` 으로 쓴다 — 그 신원이 미리 `summary.json` 을 심링크로 심어 두면 root 쓰기가 링크를 따라간다. 지금은 artifact base 가 root
  770 이라 비 root 신원이 phase 디렉터리 밖으로 나가는 경로가 막혀 있다(완화). 처방: `O_NOFOLLOW|O_CREAT|O_TRUNC` 로 열고 fstat 대조(두 라인 공용 —
  dms-k8s 는 모든 잡이 root 라 덜 급하다).
- 💡 **사유 요약 ④ legacy 분모의 비용**(2026-12-09 ssc PG16 EXPLAIN): 근거 없는 옛 항목 45000·잡 31만에서 EXISTS 가 Merge Semi Join 으로
  `idx_data_jobs_request` 를 일부 훑는다(Index Only, 52 ms) — 인덱스 크기에 비례한다(⑤ 는 조인을 없애 상한 × 탐침 셋으로 묶었다 — d5d316c3). 옛
  항목은 재실행·스케줄 회차마다 줄고 종단 배치는 한 번만 읽으니(폴링 멈춤) 지금은 그대로 둔다. 커지면 SELECT 목록의 상관 EXISTS 합(항목당 탐침)으로.
- 🔧 **e2e 03-layout 이 배치 상세(`/admin/batches/<id>`)를 보지 않는다**(2026-12-09 ssc 리뷰): 새 사유 카드·상태 타일·긴 코드 행·사유 칩의 390px
  배치는 vitest(구조)와 라이브 스크린샷으로만 확인했다. 실패 항목이 있는 배치를 하네스에 만들어 L2(table-cell)·가로 넘침 검사를 더한다. 03 시점엔
  배치가 없으니 07 같은 배치 spec 에 390 점검을 붙이는 안(2026-12-10 B75 항목 행 줄바꿈도 같은 자리에서 잴 수 있다).
  (7434e1c5 의 나머지 결함 넷은 2026-12-10 이식했다 — 아래 절.)
- 🧹 **벽시계 시험 흔들림**: `test_request_purger::test_waiting_backoff_is_capped`(299 vs 300)·`test_terminating_pods_block_files_and_surface_after_ten_
  minutes`(1초 경계)가 호스트 부하에서 흔들린다(Clock = 벽시계 + 오프셋). 파일 재실행은 통과. 처방: 고정 시계. 2026-12-10 전수 게이트에선
  같은 파일의 `test_a_row_that_queued_long_is_not_a_false_stall_on_its_first_sweep`(14 vs 15 — 다른 세션의 전수 pytest 와 겹친 부하)도 흔들렸다(파일
  재실행 62 passed).
- 📝 **SQLite(개발·e2e 하네스 전용)의 Failed CAS 읽기 먼저**: `finish_item_if_materialized(Failed)` 가 지연 트랜잭션 안에서 request_id·근거를 읽은 뒤
  쓴다 — 다른 프로세스가 RESERVED 를 쥐고 있으면 busy 대기 없이 곧바로 「database is locked」다(교착 회피). 운영 PostgreSQL 은 무관. 하네스가 흔들리면
  SQLite 연결만 `BEGIN IMMEDIATE` 를 검토(dms-k8s BACKLOG 「e2e 하네스(SQLite) 흔들림」과 같은 뿌리).

### 7434e1c5 나머지 넷 + 로그인 복귀·B75 후속 — 2026-12-10 (dms-k8s 7434e1c5 #1·#2·#3·#5 + 73d29c1e 일부 이식)

CHANGELOG 「7434e1c5 나머지 넷 + 로그인 복귀 + 배치 항목 행 줄바꿈」. 사용자 결정 「권고대로. #2 도 수행.」. 지금 동작은 `api/app._SpaFallbackRoute` docstring·
`stepper.PREFLIGHT_DEADLINE_SECONDS` 주석·`frontend/src/app/RequireRole.tsx`·`useAuth.meRetry`·`AuthContext.tsx`·`navigation.loginReturnPath`. **d211 출하·실증
완료**(2026-12-10 — CHANGELOG 의 라이브 실증 줄). 아래는 남은 것.

- 📝 **점검 파드의 waiting_reason 이 박제되지 않는다**(#5 후속): `read_log` 의 pod/pods 경로는 늘 `waiting_reason=None` 이고(vcjob 경로만 pod brief 의
  값을 돌려준다), 박제(`stepper` 의 `for pod, log, _wr in raw` → `_diag_entry`)는 어느 쪽이든 버린다 —
  잡 이미지 pull 실패(ImagePullBackOff·ErrImagePull)로 10분 뒤 `preflight_timed_out` 이 나도 진단에 원인이 남지 않는다(포탈 문구가 「잡 이미지 받기」를
  원인 후보로 말할 뿐). 레지스트리 장애·잘못된 `DMS_JOB_IMAGE` 면 릴리스 직후 대량으로 드러난다. 파드 `status.containerStatuses[].state.waiting.reason`
  을 pod 경로에서도 읽고 박제 항목에 실을지(두 라인 공용).
- 📝 **죽일 수 없는 D 상태 대기면 600 도 무효일 수 있다**(#5 후속, 미검증): kubelet 은 컨테이너가 실제로 멈춘 뒤에야 종단 phase 를 쓰는 것으로
  알려져 있어, 멈춘 마운트의 uninterruptible 대기면 파드가 Running 으로 남고 stepper 는 RUNNING 으로 본다. 파일시스템 종류에 따라 다르다. 스케줄 전
  (Pending) 점검 파드도 시한이 발화하지 않는다(종전과 같다 — `_raise_if_blocked` 만 본다).
- 🔧 **미리보기 생략 배치 자식의 exec_preflight 시한 초과 시험**(#5 리뷰): stepper 분기는 확인받은 자식과 같은 `_poll_or_submit_execution` 이라
  동작은 덮였지만 `tests/test_stepper_skip_preview.py`(h 픽스처)에 한 건 두면 좋다.
- 💡 **`deploy/README.md` §6 정책 예시의 `execution_timeout_seconds` 3600**(기존 값 — 이번 범위 밖): 시드는 86400 인데 예시는 1h 라 그대로 복사한
  사이트의 큰 sync·rm 이 TimedOut 으로 끊길 수 있다(주석 한 줄로 경고만 더했다). 86400 으로 바꿀지 사용자 확인.
- 💡 **정책 카드(`PoliciesList`)의 「미리보기 타임아웃」 칸이 scan 에도 보인다** — 정책 창 캡션이 「scan 은 쓰지 않음」을 말하니 필수는 아니다.
- 💡 **없는 /api 경로의 포탈 문구가 「Not Found」 원문**(#1 후속): 예전 SyntaxError 원문보다 낫고 dms-k8s 와 같다. 한국어 문구가 필요하면
  `http_404`·`http_405` 를 reasonCodes 양쪽에.
- 📝 **FastAPI 상한 없음**(#1): `_SpaFallbackRoute.matches` 는 Starlette 내부 모양(`child_scope["path_params"]`)에 기대고 `fastapi>=0.115` 는 상한이
  없다 — 모양이 바뀌면 예외 없이 제외가 꺼진다(옛 200 index 로 무해하게 무너진다, 307 은 redirect_slashes=False 라 없다). 회귀 시험 8개가 빌드 venv
  에서 잡지만 이미지 빌드는 시험을 돌리지 않는다 — 판 고정 또는 빌드 뒤 스모크(`/api/x` 가 JSON 404)를 검토.
- 💡 **73d29c1e 의 나머지 로그인 수정은 미이식**(#2 범위 밖): B01 아이디 trim, 로그인 오류 비우기, `account_disabled` 로그인 문구, fetch 거부의
  `network_error`(ApiError 0) 변환 — 가져오면 `useAuth.meRetry` 는 이미 status 0 을 네트워크로 재시도한다.
- 🔧 **배치 상세 항목 행이 640~1240 폭에서는 여전히 한 줄 말줄임**(B75 (b)안 범위 밖): sm 미만만 줄바꿈한다 — 라이브 d210 에서 768 은 147/546px,
  1024 는 403/546px. 후보: 줄바꿈 경계를 md/lg 로 넓히기, (a)안(접두 'sync · '·'scan · ' 제거 — 약 59px), sync 는 소스/목적지 두 줄.
- 🔧 **390 화면의 같은 종류 꺾임**(#3 조사에서 봄 — 범위 밖): 노드 상세 디스크 표의 「56.0 MiB」 값·단위가 두 줄, 「cephfs-secondary」 가 하이픈에서
  꺾임 / 릴리스 대상 표 「새 태그」 select 가 약 36px 로 눌려 「선」만 보임 / 관리자 사이드바(main top 약 1,170px)가 본문 위를 차지 — dms-k8s 73d29c1e 의
  모바일 「메뉴」 접기 미이식.
- 💡 **e2e 1024 폭 점검**(선택): 노드 표는 1240 미만 데스크톱에서도 꺾였다. 같은 nowrap 이 빠지면 375 가 먼저 무니 그물로는 지금도 충분하다.

### 배치 일시중단·같은 태그 재배포 후속 — 2026-12-12 (dms-k8s 29378462 이식)

- 📝 **레지스트리 장애 중에는 릴리스 화면에서 태그를 고를 수 없다** — 목록이 비어, 이력 digest 로 고정하는 되돌림
  (`routes_releases._digest_from_history`)은 API 직접 호출로만 쓰인다. 처방: 태그 목록이 None 인 리포는 이력의 Applied·digest 있는 태그를 내놓는다.
- 📝 **같은 태그 재빌드가 일부 이미지만 push 하고 실패한 뒤의 릴리스** — 활성 빌드가 아니라서 409 `release_tag_building` 이 걸리지 않고, 태그 하나에 새
  리포와 옛 리포가 섞인 채 릴리스가 통과한다(이미지마다 digest 로 고정되지만 소스가 다를 수 있다). 처방 후보: 그 태그의 마지막 빌드가 실패했으면
  릴리스 화면이 경고.
- 📝 **배치를 취소한 직후의 재실행은 파드 종료를 기다리지 않는다** — 일시중단은 끈 자식의 파드가 사라진 뒤에만 Paused 가 되지만
  (`batch_cancel.finish_pause`), 취소는 기존대로 자식이 모두 끝난 것으로 기록되면 Cancelled 다(`finish_cancel_if_settled` 는 파드를 보지 않는다).
  처방: 같은 확인(`execution.jobs_still_in_cluster`)을 `finish_cancel_if_settled` 앞에.
- 📝 **취소 커밋 뒤 회수(`api/cancel.sweep_after_cancel`)는 기록된 ref 만 본다** — ref 기록이 끊긴 작업을 취소에서도 곧바로 지우려면 라벨 조회
  (`unrecorded_refs`)를 더해야 한다(dms-k8s 의 B3). 일시중단은 유예 뒤 그물이 한다.
- 📝 **중단 → 취소 → 전체 재실행한 배치의 옛 자식은 다시 「Stopped」로 보인다** — 표기는 배치의 지금 상태에서 파생한다
  (`RequestsRepository.stopped_by_pause_ids`). 표기·안내뿐이고 DB 상태는 Cancelled 그대로다.
- 📝 **파드가 사라지지 않으면 일시중단이 Pausing 에 머문다**(의도) — 노드가 죽어 Terminating 에 걸린 파드는 실제로 쓰고 있을 수 있어 모름으로 둔다.
  그동안 재시작은 409 `batch_pausing` 이고 취소는 된다. 사람이 그 노드의 파드를 정리하면 다음 틱에 Paused 가 된다.
- 📝 **TLS 전용 레지스트리에서는 digest 고정이 되지 않는다** — 레지스트리 조회(`registry.py`·`pin-images.sh`·`verify.sh`)가 모두 `http://` 다(전부터). 응답하지
  않으면 새 태그 릴리스는 태그만으로 나가고(`release_unpinned`) 같은 태그 재배포는 늘 409 `release_digest_unavailable` 이다. 처방: 사이트 설정 하나로 https·사내 CA.
- 📝 **자동 실행만 켠 배치는 요청자가 강등돼도 보류되지 않는다** — 강등을 보류로 보는 것은 미리보기 생략뿐이다(`skip_preview_requester_not_privileged`). 자동 확인은 켠
  사람만 보고 자식은 요청자 LDAP 신원으로 돈다. 화면은 2026-12-13 부터 사실대로 말한다(`requester_problem`). 2026-12-13 사용자 결정: 이번에는 동작을 그대로 두고 여기 남긴다.
- 📝 **중단과 겹친 실행 제출의 응답이 끊기면 그 vcjob 은 재시작·취소 때까지 돈다**(2026-12-13 이식 검토, 스텁 재현; dms-k8s 는 해당 없음) — 배치 정지 확인을
  통과한 자식이 spec 을 만드는 사이 일시중단이 Paused 까지 끝나고, 이어진 create 가 만들어졌지만 응답을 못 받으면 ref 가 기록되지 않는다. 이 라인의
  `_finalize` 에는 라벨 회수가 없고 그물은 Paused 배치의 클러스터를 다시 보지 않는다. 재시작·취소·마지막 항목 삭제는 라벨로 다시 확인하므로 같은 목적지를
  겹쳐 쓰지는 않는다. 처방: `_submit_execution` 의 오류 분기에서 잡이 이미 종단이면 `unrecorded_refs` 로 한 번 찾아 지운다.
  같은 처방이 다음도 닫는다: 제출 한 번이 걸리는 사이(수 초) 일시중단과 **재시작까지** 끝났고 늦게 생긴 객체의 삭제도 실패하면, 배치가 이미 Running 이라 그물이
  그 객체를 찾지 않고 새 자식과 같은 목적지에서 겹친다(스텁 재현, dms-k8s 도 같다). 삭제가 성공하면 겹침은 파드 종료 유예(5초)뿐이다.
- 📝 **중단 직전에 진짜 실패로 끝난 자식의 파드는 기다리지 않는다**(같은 검토, dms-k8s 도 같다) — 항목은 Stopped 인데 잡 행은 Failed 라
  `stopped_job_ids` 에 없다. 겹치는 시간은 파드 종료 유예(5초) 정도다. 처방: 감시 대상에 Stopped 항목이 가리키는 요청의 잡을 합친다.
- 🔧 **배치 확인 창과 머리 배지가 요청자 자격과 무관하게 「관리자 특권(root)」이라고 말한다**(같은 검토, 전부터·이 라인만) — 강등된 요청자의 배치는 자식이 그
  사람의 LDAP 신원으로 도는데 확인 창(소유권 문장·rm 동의 문구 포함)은 root 로 단정한다. 재시작 창·자동 실행 배너는 이미 `requester_problem` 으로 가른다.
  처방: `ConfirmBatchBody` 와 배지도 같은 조건으로.
- 📝 **에이전트를 재배포한 직후 만든 작업이 거부될 수 있다**(기존 동작, dmsk8s 실증에서 관찰 — ssc d213 에서도 세 노드의 마운트가 0 이 됐다가 약 60초 뒤 돌아왔다) — 새로 뜬 에이전트의 첫 보고는 스토리지·신원 프로브 목록을
  받기 전이라 마운트와 신원이 비어 있고 다음 보고(60초)에서 채워진다. 세 노드의 마운트가 노드 화면에 다시 보인 뒤 새 작업을 낸다. 처방 후보: 첫 설정을
  받은 에이전트가 곧바로 한 번 더 보고한다.

### 정책 기본값·배치 지정 상한 후속 — 2026-12-15 (dms-k8s 740eb78f 이식)

CHANGELOG 「정책 기본값·배치 지정 상한 분리 + 줄어든 단계 표시」. 지금 동작은 `placement.resolve_fanout`·`placement.batch_limit` docstring 과
`repositories.control.ControlRepository.upsert_policy` docstring, 운영은 deploy/README §12h.

- 🔧 **정책 기본값 칸 자체의 변조 검증** — 배치 지정 상한은 계획 때 검사하지만(`placement.batch_limit` — int 아님·bool·1 미만·위생 상한 초과 → `invalid_policy`),
  기본값 칸(`max_nodes`·`procs_per_node`)은 지금도 읽은 그대로 쓴다. 저장 경로(`routes_policies.PolicyBody` — `max_nodes` ≥ 1, `procs_per_node` 1..1024)는 막지만
  DB 가 신뢰 경계다 — 행을 직접 고친 0·음수·1024 초과는 계획을 통과해 늦게(빌더 `ValueError` → `submit_failed`) 불투명하게 끝난다(코드 읽기). 처방: 같은 판정을
  기본값에도(`invalid_policy` 거부 — `is None`·bool 구분).
- 📝 **기존 정책 칸의 int4 상한·큐 이름 검증은 이식하지 않았다**(이식 범위 밖 — dms-k8s 2026-11-11 묶음) — 새 칸 `override_max_nodes` 만 1..2147483647 로 막는다.
  ssc 의 `max_nodes`·`preview_timeout_seconds`·`execution_timeout_seconds` 는 상한이 없어 2147483647 을 넘는 값이 검증을 통과한 뒤 PostgreSQL 22003 → 처리되지 않은 500
  이 되고(테스트 DB 는 SQLite 라 못 잡는다), `queue` 는 이름 규칙 밖 값도 저장된다(전부터). 처방: dms-k8s 의 `PolicyBody` 상한·`_QUEUE_RE` 를 따로 이식할지 결정.
- 🔧 **단건 `RequestBody`·`BatchExecutionBody` 가 모르는 키를 버린다** — pydantic 기본(extra 무시)이라 단건 제출에 `node_count`·`procs_per_node` 를 실어도 조용히
  빠지고(단건은 기본값 — 지정 칸이 없다는 것은 포탈 문구만 말한다), 실행 설정 PATCH 의 오타 키도 성공처럼 빠진다. 처방: `extra='forbid'`(422). 먼저 옛 포탈 탭·운영
  스크립트가 싣는 키가 있는지 본다(롤링 배포 중 옛 탭이 422 를 받는다).
- 🔒 **정책 기본값 올리기도 세션 전용?** — 배치 지정 상한 올리기 게이트(`PolicyRaiseForbidden`)는 상한 **칸**만 본다. 실효 상한이 max(기본값, 상한)이라
  공유 토큰이 기본값을 올리면 배치가 받을 수 있는 값도 함께 오르고, 기본값을 올렸다 내리며 상한 칸을 남기는 두 번의 PUT 도 통과한다(dms-k8s 2026-12-15 재검토 —
  기존 능력이라 문서를 그 범위로 썼다). 완전한 경계로 하려면 토큰이면 「새 실효 상한 max(새 기본값, 새 상한) > 옛 실효 상한」 을 403 으로 — 토큰의 기본값 올리기를
  막는 동작 변경이라 사용자 결정 필요(에이전트는 정책 경로를 부르지 않는다 — 운영 스크립트·deploy/README §6 시드는 공유 토큰으로 기본값을 쓴다).
- 🔧 **배치 자식 이벤트 양** — `fanout_clamped_to_policy` 는 계획마다 1건이라 같은 지정으로 잘리는 배치는 자식 수만큼 같은 info 이벤트가 쌓인다(배치 단위 삭제 상한
  5만 항목 배치면 5만 건 — `DMS_EVENT_RETENTION_DAYS` 기본 30일 보존, 요청 삭제가 함께 지워 고아는 없다). 같은 사실이 자식마다 worker_pool `fanout_limits` 에 이미 있다.
  처방 후보: 배치 자식은 배치·회차당 한 번만, 또는 배치 상세에 묶어 보이고 이벤트는 생략.
- ~~🔧 **`fanout_limits` 의 kind 어휘가 서버·포탈 공용 사례 밖이다**~~ — **해소**(2026-12-15 d215 — dms-k8s d66 2b9a444b 이식, CHANGELOG 「정책 기본값·배치 지정
  상한 후속」 ①): 공용 사례 `fanoutLimitCases.json` 에 면별 `kinds` 를 두고 pytest(`test_fanout_limit_contract.py` — `resolve_fanout` 이 갈래 격자에서 실제로 내는
  kind == 목록, planner 원인 문구가 kind 마다 따로)와 vitest(`jobTool.test.ts` 「kind 어휘」 — 목록의 kind 마다 단계 줄, 목록 밖은 줄을 지어내지 않음)가 함께 읽는다.
- ~~🔧 **CPU 상한 모름 노드와 아는 노드가 동점이면 모름 노드를 고른다**~~ — **해소**(d215 — 같은 이식 ②): `_pick_nodes` 집합 동점 규칙 — 기본값 위 지정에서
  잡 전체 값(고른 집합의 기대값 최솟값)이 같으면 상한을 아는 노드로 채운다(a(모름)·b(6)·c(6) 중 2대 → [b, c], 실효값 그대로).
  nsync 는 면마다 쓰고 조합을 잡 전체 값으로 고른다(d215 의 「양면 후보가 겹치면 끈다」 가드는 d216 에서 바꿈 — 아래 해소된 💡).
- ~~📝 **정책 창 「배치 지정 상한」 노드 칸의 접근 이름이 nsync 의 보이는 라벨 「노드(면당)」를 담지 않는다**~~ — **해소**(d215 — 같은 이식 ③): 접근 이름 =
  「배치 지정 상한: 」 + 보이는 라벨(dsync 「…: 노드」, nsync 「…: 노드(면당)」), 「최대」 뺌. ssc e2e 17 은 노드 칸을 찾지 않는다(노드당 프로세스 칸만).
- ~~💡 **양면 후보가 겹치는 nsync 의 집합 동점**(d215 에서 남김)~~ — **해소**(d216, 2026-12-16 — dms-k8s d67(37519960) 이식, k8s 사용자 결정 「nsync에 규칙
  적용해」를 ssc 에도(사용자 2026-12-16 「K8s d67을 ssc에도 이식해줘」) — 지금 동작은 `placement._pick_nsync` docstring): d215 는 양면 후보가 겹치면 집합 동점
  규칙을 껐다(`resolve_fanout` 의 `set_ties` 가드 — 규칙대로 아는 노드를 고르다 양면이 같은 노드를 뽑으면 그 상한을 나눠 잡 전체 값이 준다). 이제 겹침과 상관없이
  면마다 규칙을 쓴 선택·끈 선택의 조합 넷을 잡 전체 값(접기 + `node_cpu.per_node_limit`)으로 비교해 (값 큰 것 → 모름 워커 적은 것 → 규칙을 더 쓴 것)으로 고른다 —
  예전 탐욕 조합도 후보라 값·거부는 줄지 않고(실제로는 같다 — 증명·무작위 대조), 서로소면 d215 와 같다. 남는 한계(면을 넘어 다시 고르지 않아 모름 노드가 남는
  두 모양)는 그 docstring 「한계」와 아래 📝. 겹침은 드물다: 두 면을 다 담는 노드에 dsync 가 준비돼 있으면 `placement._select` 가 dsync 를 고르므로, dsync 만 준비
  안 된 그런 노드가 있을 때뿐이다.
- 📝 **기본 탐욕은 nsync 양면 겹침을 보지 않는다**(기존 성질 — dms-k8s d66 구현 중 발견, ssc 도 같다): 면마다 따로 고르므로 기본값 이하에서도 이름순 동점으로 양면에
  같은 노드를 뽑아 그 노드의 CPU 상한을 두 워커가 나눌 수 있다. 처방 후보: 목적지를 고를 때 소스가 고른 노드를 뒤로(면을 넘는 선택 — `resolve_fanout` 의 nsync 갈래).
  d216 조합 비교(`_pick_nsync`, 위 해소된 💡)로 줄어든 것은 기본값 위 지정의 **상한 모름 노드**뿐이다(겹치는 nsync 에서도 면별 규칙 선택이 잡 전체 값을 줄이지
  않으면 쓴다). 이 맹점(양면이 같은 노드를 뽑아 상한을 나눔) 자체는 그대로다: 조합은 strict 에서만 넷이고 그 넷 중에서만 고르며, 예전 탐욕 (G, G) 가 늘 후보라
  잡 전체 값은 탐욕과 같다(T 는 그 면 G 의 아는 노드를 모두 담으므로 탐욕이 양면에 뽑은 아는 노드는 네 조합 모두에서 양면에 남는다). 비 strict 는 T == G 라 조합
  하나 — 예전 그대로다. strict 도 넷 밖(면을 넘는 재선택)은 보지 않아 모름 노드가 남는 두 모양이 있다(그 docstring 「한계」 (1) 다른 면이 값을 정할 때, (2) 규칙
  선택이 양면 나누기로 빠질 때 — 시험 `test_nsync_known_limits_keep_an_unknown_node_that_a_cross_side_pick_would_drop`). 면을 넘는 선택이면 나누기와 이 둘을 함께
  줄일 수 있다.
- 📝 **ssc 6b(LDAP 신원 배치 자식의 신원 유예 목표 = min(지정, 배치 상한))는 라이브로 타지 않았다**(d214 실증) — 테스트베드 배치 자식은 특권
  요청자(mason)라 root 로 돌아 유예를 건너뛴다. 단위 시험(`test_planner.py::test_identity_grace_target_uses_the_batch_limit_for_batch_children`)이 목표 노드 수를 고정한다. 라이브로 보려면 자격 없는 요청자(alice 등)의 배치 자식이
  필요한데, 테스트베드 계정·자격은 사용자 관리값이라 바꾸지 않았다.
- ~~**정책 upsert 를 UPDATE 로**~~ — **해소**(같은 묶음) — 잠근 행 병합이 PostgreSQL 에서 직렬화되려면 DELETE+INSERT 로는 안 돼서 「잠근 행 전 칸 UPDATE, 없으면
  INSERT」 로 바꿨다(`ControlRepository.upsert_policy` docstring). 그래서 **다음에** 정책 칸을 더할 때부터는 그 칸을 모르는 옛 이미지가 저장해도 남는다(이번 두 칸은
  이 기능 전 이미지(d213 등)의 DELETE+INSERT 코드라 deploy/README §12h-5 의 롤백 노트 그대로).
- ~~**잠근 행 병합은 SQL 모양으로만 고정돼 있다**~~ — **해소**(ssc 이식 때) — 두 연결 PostgreSQL 경합 시험
  `tests/test_repo_control.py::test_pg_a_keep_save_waits_for_a_concurrent_raise_and_keeps_it`(PG 갈래 전용): 연결 A 가 상한 32 를 저장하다 행을 잠근 채 멈추고
  연결 B 의 「유지」 저장이 그 잠금을 기다렸다가 32 를 유지하는지 본다. FOR UPDATE 를 빼거나 DELETE+INSERT 로 되돌리면 빨갛다(변이 확인). dms-k8s 에는 아직 없다.

## 2. 의도적 보류 (결정 — "미구현"이 아님)

- ⏸ **회원가입 메일 인증** — 더미(email 기록만, 검증 없음, `routes_auth.py::signup`).
- ⏸ **Prometheus/Grafana** — 포탈 대시보드로 대체.
- ⏸ **롤백 버튼** — 이력에서 옛 태그 재선택으로 갈음.
- ⏸ **클러스터 내 registry** — 호스트 `pkg-01:5000` 사용(슬라이스 11 비목표: 독립 인프라 작업).
- ⏸ **레지스트리 경로 접두 미지원**(2026-10-21 테스트베드 분리 때 확인) — `DMS_BUILD_REGISTRY` 는 `host:port` 만 된다:
  `registry.py` 가 `http://{registry}/v2/{repo}/…` 로 URL 을 만들고(`pkg-01:5000/k8s` 면 `/k8s/v2/…` 로 깨진다)
  `manifest_tags.image_registry` 는 첫 경로 조각만 레지스트리로 봐 `site_image` 가 늘 None(배지 「모름」)이 된다. 그래서 두
  클러스터(ssc = 이 브랜치, k8s = dms-k8s)는 같은 VM 에 **포트(프로세스)를 나눴다**(ssc :5000, k8s :5001) — 레지스트리를 같이 쓰면 「사용 중」 보호
  (`routes_registry._in_use_refs`)가 자기 클러스터만 봐 상대의 라이브 태그를 지울 수 있고 태그 제안이 경합한다. 필요해지면
  고칠 곳: `registry.py` URL 분해, `manifest_tags.image_registry`, 빌드 스탬프 정규식, `_registry_host`.
- ⏸ **이미지 태그 동기화 템플릿 계층** — 5파일 수기(`deploy/README.md`). 슬라이스 16 이
  드리프트 배지 + initContainer/본체 이미지 계약 테스트로 완화. "매니페스트 안 고치고
  포탈 롤아웃만" 은 배지가 잡되 무시하면 다음 apply 가 되돌린다.
- ⏸ **빌드 레이어 캐시·멀티아치** — 슬라이스 11 비목표.
- ⏸ **`DMS_JOB_IMAGE` 포탈 롤아웃** — ConfigMap 갱신 + 소비자 재시작이라 슬라이스 13
  범위 밖. `20-config.yaml` 수기 편집.
- ⏸ **보조 그룹의 중첩 그룹 해석**(D10, 2026-10-07) — DMS 리졸버는 1단계 멤버십만 본다
  (`identity_ldap.py` 모듈 docstring). 노드 SSSD(`ldap_group_nesting_level` 기본 2)보다 덜 줄 수
  있다(안전한 방향 — "로그인 노드 `id` ⊋ DMS 그룹"). 필요해지면 깊이 상한·순환 방지와 함께.
- ⏸ **launcher /etc/group 대칭**(D12) — launcher 의 mpirun 은 보조 그룹 없이 hostfile 을 읽는다.
  대칭(launcher 에도 dmsg<gid> 물질화) 대신 base other-x 강제(제어면 `roundtrip_artifact_base` +
  preflight `_ARTIFACT_BASE_OTHER_X_CHECK`)로 막았다 — 그래서 750/710 base 는 거부된다.
- ⏸ **LDAP StartTLS 인증서 검증**(D16 — 안 함, 기록만) — 제어면 리졸버·에이전트 nslcd 모두 sssd
  `ldap_tls_reqcert = never` 미러(`identity_ldap.py` 모듈 docstring). 보조 그룹 이후엔 LDAP 중간자가
  그룹 멤버십까지 주입할 수 있고 제출 전 재확인도 같은 채널이다. 사내 CA 번들 + verify 옵션이 처방.
- ⏸ **요청 삭제의 옛 base 사본은 지우지 않는다**(사용자 결정 2026-10-09) — 삭제 시점 base 와 지금 base 가 다르거나
  (그 사이 force 변경) 잡의 `artifact_uri` 가 다른 base 를 가리키면 request-purge 는 그 경로를 열지도 지우지도 않고
  `artifact_left_at_old_base` 경고(옛 base·job_id·경로 표시용)만 남긴다 — DB 값(신뢰 경계)만 믿고 다른 경로를 지우지
  않는다. 테스트베드 실례: `5df671da…` 의 산출물이 `artifacts-slice18` 에 있다. 지우려면 운영자가 경고의 경로를
  확인하고 손으로.
- ⏸ **root 실행 잡의 삭제에 특권 세션을 더 요구하지 않는다**(사용자 결정 2026-10-09) — 요청 삭제는 세션 관리자
  (`require_session_admin`)면 되고 `can_run_as_root` 자격은 보지 않는다. admin 은 신뢰 앵커이고(ARCHITECTURE §7 규칙
  14), 감사 스냅숏(`audit_log` 'request'/'delete' before_state)이 run_as_root·실행 신원·전이 actor 를 보존한다.
- ⏸ **보호 계정의 셀프 비밀번호 변경 없음**(2026-10-12 root 자격 부여 리뷰) — 특권 목록(env ∪ 계정 화면 부여) 계정은
  메일 재설정이 막히고(`_refuse_privileged_reset`) 로그인 상태의 비밀번호 변경 라우트도 없다 — 바꾸려면 특권 관리자가
  지우고 다시 만든다(부여도 사라져 다시 줘야 한다). 그래서 부여 확인 창이 「비밀번호를 아는 사람은 모두 root」를 말한다.
  처방: 세션 인증 셀프 변경(현재 비밀번호 확인 + 봉인 통로 `postWithSealedPassword`/`_password_from`).
- ⏸ **자격을 잃은 생성자의 진행 중 배치는 남은 자식을 비 root 로 계획한다**(2026-10-12 리뷰, 종전 의미 유지) — 배치
  자식은 `PRIVILEGE_IF_ELIGIBLE`(생성자가 자격 있으면 root, 없으면 실행 신원의 LDAP uid/gid)이라, 「자격 빼기」·강등 뒤
  계획되는 자식은 거부되지 않고 비 root 로 돈다(권한은 줄어드는 방향). 한 배치 안에서 root·비 root 결과가 섞일 수 있다 —
  필요하면 그 배치를 취소한다. 세션으로 만든 배치 자식을 거부로 바꾸는 것은 옛(토큰·NULL) 배치의 동작까지 바꿔 보류.
- ⏸ **react-router 의존성 권고 보류**(`frontend/README.md`) — `GHSA-qwww-vcr4-c8h2` high,
  현재 어떤 `react-router-dom` 버전도 두 취약 범위를 동시에 못 피한다. 재검토 조건:
  `react-router-dom@8.3.0` 이상. **`npm audit fix --force` 금지.**

## 3. 외부 자원에 막힘

- 🔒 **LDAP 인증 바인드 전환** — 코드 강화는 슬라이스 28 이 끝냈다
  (`DMS_LDAP_REQUIRE_AUTH_BIND` fail-closed, 실 파드 env 발화 실증). **막는 것**: 실제
  전환은 ① OpenLDAP(10.10.10.30) 바인드 서비스 계정(DN+PW) 발급 ② `dms-secrets` 에 주입
  ③ 플래그 `"false"→"true"`(순서 엄수 — ③ 먼저면 CrashLoopBackOff). 절차는
  `deploy/k8s/20-config.yaml` 주석. **자격증명 준비되면 재개.**
- 🔒 **포탈 빌드는 이 테스트베드에서 구조적 미해결** — 빌드 파드가 빌드 노드(=dms 워커)
  위에서 인터넷 egress(GitHub·npm·PyPI·dl.k8s.io)를 써야 하는데 테스트베드는 "pkg-01 만
  인터넷". pkg-01 은 어느 클러스터에도 join 안 해 `build_node_name` 후보에 안 뜬다.
  실 빌드 경로는 pkg-01 podman(`deploy/docker/build-and-push.sh`) 또는 빌드 시점에
  워커 노드에 인터넷을 여는 것(슬라이스 21 실증). 슬라이스 24~30 배포는 후자 방식으로
  했다. 근본 해결은 인프라 작업.

## 4. 알려진 해석·잔여 리스크 (문서)

- 📝 **API 자체 artifact base 점검 후속**(2026-11-23 — ARCHITECTURE §7 불변식 16, deploy/README §12b). 남은 것:
  - ~~에이전트의 `artifact_base` 프로브에 fstype~~ — 2026-11-27 해소(dms-k8s d14ee402 이식): 프로브가 덮는 마운트 `mount_point`·
    `fstype` 을 싣고, 마운트 현황은 '/' 면 「로컬 디렉터리」(missing `artifact_base_local_dir`)로 본다. 남은 것:
    - 💡 **「다른 노드와 다름」 판정** — dms-k8s 는 신선한 정상 행들의 (mount_point, fstype) 엄격 과반과 다른 행을 `differs` 로 문제
      셈한다. 이 라인은 옮기지 않았다(덮는 마운트는 정보로만 보인다 — '/' 가 아닌 다른 로컬 마운트(예: 별도 디스크 /data)에 남은
      디렉터리는 아직 못 잡는다). 실사이트에서 base 를 노드마다 다른 마운트로 붙이는 구성이 있는지 보고 결정.
    - 💡 **purge 노드 선택에서 로컬 디렉터리 노드 빼기** — `request_purger._eligible_nodes` 는 exists∧writable 만 본다. 덮는 마운트가 '/'
      인 노드를 빼면 로컬 빈 디렉터리에서 삭제가 「성공」하는 거짓 정리를 막는다(dms-k8s 에도 없음, 별도 판단).
    - 📝 **base 가 정말 루트 fs 인 구성은 오탐** — 단일 노드 개발 설치처럼 아티팩트 경로를 일부러 루트 fs 디렉터리에 두면 모든 노드가
      「로컬 디렉터리」(문제)로 보인다. 공유 스토리지를 전제로 한 판정이다.
  - 미리보기 단계의 같은 굳음: `stepper._poll_preview` 의 summary None 은 지금도 즉시 `empty_preview`(Rejected)로 끝난다 — 실행 단계와
    같은 유한 지연(`_defer_summary`)을 걸지 결정. 실행 단계 지연은 컨트롤러 프로세스 메모리라 재시작마다 상한 한 번이 더 붙는다(TTL/2
    여유가 그 몫 — 재시작이 TTL 안에 여러 번이면 GC 뒤 FAILED 로 둔갑할 수 있다; 지속하려면 잡 행에 처음 미룬 시각).
  - 릴리스 실패 사유에 API 시작 게이트 정보: 게이트에 막힌 새 파드는 Running·unready 라 `rollout_failed:ProgressDeadlineExceeded…`
    만 남는다. rollout_watcher 가 `api_base_checks` 의 신선·waiting 행(「새 파드 X(노드 Y): 아티팩트 경로 점검 실패 — 사유」)을 덧붙이는
    것은 사유 문자열 형식(200자 절단·포탈 prefix 번역)과 맞물려 이번엔 뺐다 — 관리 화면의 API 파드 목록이 그 사실을 보인다.
  - ✅ (해소) 지연 중 잡이 클레임 앞자리를 차지한다: 요약을 미루는 잡은 2026-11-23 리뷰 뒤 `data_jobs.touch` 로 큐 뒤로 가고, 「장시간
    실행 잡 10건과 같은 기존 성질」(일반 폴링 선두 차단)은 2026-12-07 포화 틱 claim 순환이 닫았다(§1 「stepper claim 순환 후속 —
    2026-12-07」). 남은 것은 규모에서 지연 창 안 재시도 횟수가 스윕에 반비례한다는 점뿐이다(그 절 (vi)).

- 📝 **파일 크기 분포에 구간별 용량이 없다**(2026-10-21, d183). dscan(포크 1b93d54)의 `file_size_histogram` 은 구간별 **개수**만
  쓴다(시간 히스토그램만 bytes). 그래서 사용량 화면은 개수·비중만 보인다 — 「1 GiB 넘는 파일이 용량의 몇 %」는 못 말한다. 해법:
  포크 `acc_emit_entry` 에 `size_bytes[bin] += size` 와 JSON `"bytes"` 키 → 잡 이미지·에이전트 재빌드. 투영·캐시·CSV 는 bytes 를
  그대로 싣는다 — 화면은 2026-11-16 부터 `ScanHistograms.SizeHistogram`(개수 막대, 옛 `SizeDistribution` 삭제)이라 용량 축을 보이려면
  그 컴포넌트에 bytes 모드를 더해야 한다.
- 📝 **스토리지끼리 파일시스템을 공유하는지 모른다**(같은 날). 에이전트 statvfs 보고에 `f_fsid` 가 없어, 같은 Ceph 를 다른
  경로로 등록한 스토리지들의 df 가 같은 값으로 나란히 보인다(테스트베드 cephfs 셋). 그래서 스토리지별 비교는 df 를 더하지 않고
  각주로만 말한다. 해법: probes 가 fsid 를 함께 보내고 화면이 같은 fsid 를 묶어 표시.

- 📝 **비 UTF-8 이름은 broken 사유가 아니다 — 보이게 할지는 결정 대기**(2026-10-20, d182 러너 수정과 함께 조사).
  러너는 이제 그런 이름에 죽지 않지만(ARCHITECTURE 「파일 이름은 바이트다」), dscan(포크 1b93d54)에는 이름 인코딩 사유가
  없어 운영자가 그런 이름이 있는지 리포트로 알 수 없다(사고 경로가 broken 이었던 건 `abnormal_time` — 10년보다 오래된
  시각 — 때문이다). 선택지: 포크 `dscan.c` 에 `invalid_name_encoding`(d_name 만 엄격 UTF-8 검증 — 전체 경로를 보면
  그 아래 자손이 전부 걸린다) + 요약 카운터 `invalid_name_entries`, 리포트·`--print` 를 유효 UTF-8(U+FFFD)로 쓰고 원래
  바이트는 `path_hex` 로. 주의: 레거시 트리엔 그런 이름이 수천 개일 수 있어 `broken_paths_total` 의미가 커진다 —
  broken 에 넣을지, 카운터만 둘지가 사용자 결정. 잡 이미지·에이전트 재빌드 필요. **2026-10-26 포크 ae781bd(d188)가 카운터 쪽을 넣었다** —
  `summary.invalid_name_entries`(d_name 엄격 UTF-8, broken 사유 아님) + `summary.total_bytes`(S1 실증: 4·1075745949, DMS API 는 숫자 키라 이미
  통과). 남은 일: 스캔 결과 화면에 표시, `total_bytes` 를 히스토그램 재합산 대신 쓰기.
- 📝 **rm 대상 봉쇄의 남은 TOCTOU 창**(2026-10-21 배치 rm 리뷰). 「상위 경로에 심링크 성분 없음」은 preflight·exec_preflight
  (`_RM_CONTAINMENT_CHECK`)와 러너의 drm 직전 재확인(`runner.rm_target_redirected` — launcher 가 같은 스토리지 hostPath 를
  마운트하고 root 라 가능했다) 세 번 본다. 그래도 러너 확인 → mpirun → 워커 rank 의 drm 이 경로를 lstat·걷기 시작할 때까지
  (워커 기동·MPI 초기화, 보통 수 초)는 비어 있다 — 상위 디렉터리에 쓸 수 있는 사용자가 그 사이에 정확히 심링크로 바꾸면 root
  drm 이 링크를 따라간다(예전 창은 exec_preflight 파드 → Volcano 대기 → 실행으로 분 단위였다). 닫는 길은 포크 `drm.c` 가
  대상의 상위 경로를 성분마다 `openat(O_NOFOLLOW|O_DIRECTORY)`(또는 `openat2(RESOLVE_NO_SYMLINKS|RESOLVE_BENEATH)`, 기준
  fd = managed_root)로 열고 그 fd 기준으로 지우는 것 — 잡 이미지 재빌드가 필요해 보류. sync 소스·목적지도 d191 부터 같은
  봉쇄(워커 셸이 마지막)라 남는 창의 종류가 같다 — §1 「경로 심링크(포크 보고 ④) — 포크 쪽 루트 고정(B)」 한 항목으로 닫는다.
  d194: rm 대상 **자신**이 링크면 drm 이 링크만 지운다(봉쇄는 부모까지) — 그 성분의 교체는 미리보기 종류 묶기가 막는다. 대상
  **안쪽**(디렉터리 내용·하위 성분)의 교체는 어느 검사도 보지 않는다(검토 실측: 하위를 디렉터리↔링크로 뒤집으면 6~19/100 회 링크 너머
  파일이 지워짐) — 같은 B 로 닫는다(walk·unlink 를 fd 기준으로).
- 🔧 **등록된 스토리지 루트를 rm 대상으로 거부**(d194 검토, 낮음). 스토리지 A 아래 rm 이 다른 스토리지 B 의 managed_root(또는 그 조상)인
  디렉터리·링크를 지우면 B 의 모든 잡이 봉쇄 fail-closed 가 되거나 뿌리가 바뀐다(관리자 실수 경로 — 그 부모에 쓸 수 있는 사용자는 DMS
  없이도 할 수 있다). 처방: rm 대상이 등록된 어떤 스토리지의 managed_root·mount_path 와 같거나 그 조상이면 거부(글자·realpath 둘 다).
- 📝 **rm 미리보기 묶기는 종류까지다**(d194). 종류가 같은 교체(디렉터리 → 다른 내용의 디렉터리, rename 으로 남의 트리를 끼워 넣기)는
  묶지 않는다 — 미리보기 수·내용은 실행에 묶이지 않는다(오늘도 그렇다: 빈 디렉터리로 1개 미리보기 → 채운 뒤 실행). inode 묶기는 노드마다
  st_dev 가 달라 거짓 거부가 날 수 있어 보류.
- 📝 **제출 경계의 lone surrogate 는 422 가 아니라 500**(같은 조사). JSON 본문 `"target":"a/\udcb4x"` 는 파이썬 json·
  pydantic 을 통과해 DB INSERT 에서 UnicodeEncodeError → 500(요청 행은 안 생긴다). `domain.validate_relative_path` 에
  `path.encode("utf-8")` 실패 → `unsafe_path`(이미 양쪽 등록된 코드)를 넣으면 422 가 된다. 경로를 받는 다른 입력도 같다.

- 📝 **러너가 `<phase>` 의 `chown -R` 반환코드를 보지 않는다**(`src/dms_job_runner/runner.py`,
  2026-09-30 아티팩트 쓰기 감사). mkdir 은 되고 chown 만 거부되는 드문 FS(NFSv4 idmap 등)에서
  비 root scan 이 원인 표시 없이 dscan "Failed to write output file" 로 죽는다(root_squash 면 그
  전에 makedirs 가 실패). 진단성 문제 — 반환코드 검사 + 마커. 잡 이미지 재빌드가 필요해 보류.
- 📝 **root 실행(관리자 포탈 기본 — 실행 신원 미지정 시)은 기존 목적지의 소유·권한을 소스에
  맞춘다**(2026-09-30 사용자 결정 "관리자는 기본 root", 의도·경고됨). root preflight 는 소유
  검사를 하지 않고 dsync 는 소스 최상위 메타데이터를 기존 목적지에 적용한다 — 'root 권한으로
  실행' 체크박스(기본 켜짐)·확인 스텝·배치 캡션이 이를 경고한다. 실행 신원에 다른 사용자를
  적으면 기본은 그 사용자 권한이라 사고 경로(남의 700 목적지 소유 덮어쓰기)는 기본값이 아니다. 비 root 실행의
  자동 `--chown uid:gid` 는 본인 디렉터리의 그룹을 실행 신원의 주 gid 로 바꿀 수 있다(보조 그룹이
  실려도 자동은 주 gid — 프로젝트 그룹 소유는 명시 chown, 위 §1 포탈 chown 그룹 선택 항목).

- 📝 **에이전트↔API 채널이 클러스터 내부 평문 HTTP**(`http://dms-api:8080`, 2026-09-29 기록).
  관리자급 공유 토큰이 매 보고 주기마다, LDAP 검색 계정 비밀번호가 (`agent_directory` 해시
  게이트로 줄였지만) 노드마다 에이전트 (재)시작 시 1회·설정/session_secret 변경 시·적용이 계속
  실패하는 동안 매 주기 평문으로 지난다. 파드 네트워크 스니핑이 가능한 공격자는 이미 공유 토큰을
  얻으므로 방안 A 가 경계를 넓히진 않았지만, 채널 TLS(또는 CNI 암호화)는 둘 다에 대한 근본
  해법이다. 실패 지속 시 재전송을 줄이려면 에이전트가 받은 블록을 메모리에 들고 로컬 백오프로
  재시도하고 서버엔 "보류 해시" 만 알리는 방식이 있다(현재는 실패가 로그·directory.error 로
  즉시 보이는 쪽을 택함).
- 📝 **nslcd 그룹 멤버 속성 미러 안 함** — 에이전트 nslcd 는 기본(memberUid + member)으로
  그룹을 푼다. 제어면은 `DMS_LDAP_GROUP_MEMBER_ATTR`(기본 uniqueMember)로 푼다. 신원 준비
  판정은 **이름 해석만** 보고(`placement._identity_ready`), 잡 파드의 보조 그룹(2026-10-07~)은
  **플래너 리졸버의 posixGroup gidNumber 값**(계획 시점 스냅숏 → preflight supplementalGroups·
  워커 /etc/group `dmsg<gid>`)이라 노드 NSS 와 무관하다 — nslcd 불일치는 **노드 화면이 보여주는
  그룹 한정**(uniqueMember 전용 디렉터리에서 비어 보일 수 있다). 필요하면 `map group member
  uniqueMember` 를 렌더러·하달 블록에 함께 추가.
- 📝 **NFSv4/GPFS 고유 ACL 은 제어면 base 검사 밖**(보조 그룹 D6) — `artifact_base._posix_acl_problem`
  은 POSIX ACL xattr 만 읽는다. 그런 ACL 이 base **자체**에 쓰기를 주면 3홉은 초록이고, 보조 그룹이 실린
  잡만 preflight `test -w`(`_ARTIFACT_BASE_NOT_WRITABLE_CHECK`)가 base 자체의 쓰기를 잡 단위로 막는다.
  **상속**(NFSv4/GPFS inheritable ACE 가 `<job_id>/<phase>` 에 주는 쓰기)은 preflight `test -w` 도 컨트롤러
  관문(static_base_problem — POSIX xattr 만)도 보지 못한다 — 남는 위험(운영 base 는 root:root 755 에 상속 ACE
  없음을 직접 확인, `deploy/README.md` §2b-1). POSIX default ACL 도 그룹 없는 비 root 잡은 잡 단위로 보지 않는다.
- 📝 **nsync 복합 preflight 는 PENDING 을 보고하지 않는다**(`execution_volcano.poll` 의 `pods/a,b`
  결합 — 한쪽이 대기 중이면 RUNNING). 그래서 stepper 의 PENDING 분기(`_raise_if_blocked` — 계획 뒤
  배치 제외·cordon 된 노드의 대기 단계 종단)가 nsync preflight 파드 쌍에는 걸리지 않는다 — 스케줄 전
  파드는 activeDeadlineSeconds 도 발화하지 않아(스케줄 뒤에만) cordon 된 노드의 쪽은 그대로 멈춘다. 보조 그룹 큐 대기 재확인은 파드 단계를 의도적으로 제외하므로(바로 뒤 제출 재확인)
  지금은 영향이 없지만, 재확인을 파드 단계로 넓히면 같은 구멍에 빠진다. 처방: 복합 결합에
  "하나라도 PENDING 이면 PENDING"(RUNNING 보다 낮은 우선) 추가.

- 📝 **`by_storage` 가 `COALESCE(storage_name, destination_storage)`** — sync 를 도착지
  기준으로 센다. 설계가 기준을 명시하지 않은 침묵의 해석(`repositories/metrics.py`).
- 📝 **KPI 의미 변화** — 요청 50건 즉석 계산 → 창 내 잡 집계. 옛 화면과 숫자가 다르다.
- 📝 **CI 없음** — e2e(슬라이스 23)·전체 스위트는 **수기 게이트**다(`deploy/README` 의
  "이미지 빌드 전" 단계). 기술적 강제 수단 부재 — 러너 상주·브라우저 캐시·시크릿 관리가
  얽힌 별도 작업.
- 📝 **`imagePullPolicy: IfNotPresent` + 태그 재사용 = 노드 캐시 stale** — 2026-12-12 부터 **포탈 릴리스는 해소**(모든 릴리스를 digest 로
  고정, 같은 태그 재배포 허용). 남는 곳: 태그만 쓰는 첫 설치·오버레이 apply(라이브가 고정돼 있지 않을 때)·비상 빌드·digest 를 읽지 못했고
  이력에도 없는 릴리스(응답·이벤트 `release_unpinned`). 고유 태그 관례(dNN 단조 증가)는 그대로 권장이다.
- 📝 **`/cephfs` hostPath `type: Directory`** — 비-cephfs 노드가 스케줄 풀에 들어오면
  파드 admission 실패.
- 🔧 **러너 root 쓰기가 심링크를 따라간다**(`src/dms_job_runner/runner.py` `_write_text` → `open(path, "w")`; 2026-09-09 root
  전환 검토에서 확인, 전환과 무관한 기존 결함) — **2026-11-27 sync 진행률 이식(dms-k8s)으로 절반이 닫혔다**: mpirun 출력의
  `stdout.log`·`stderr.log` 와 `progress.json` 은 `stream.ArtifactWriter` 가 run_job 맨 앞(chown 전)에 연 phase dirfd +
  `O_CREAT|O_EXCL|O_NOFOLLOW` 로 쓴다(ARCHITECTURE §7 「root 제어면」 4). 남은 것은 chown -R **뒤의** 경로 쓰기 — mpirun 뒤
  `summary.json`, rm 대상 봉쇄(6c)·대상 종류 바뀜(6d) 조기 종료의 `stderr.log`·`summary.json`. 요청자가 chown 이후 자기 phase
  디렉터리에 그 이름의 심링크를 심으면 root 가 그 잡의 스토리지 마운트·artifact base 아래 임의 경로를 truncate/덮어쓴다(내용은
  summary JSON·사유 마커 줄). 이 라인은 비 root 잡의 랭크가 요청자로 돌아(mpirun 이 도는 동안 그 디렉터리를 요청자 프로세스가
  만진다) 모든 잡이 root 인 dms-k8s 보다 실제 위협이다. chown -R **전의** 경로 쓰기(`mpi-hostfile`·`rank.sh`·워커 미준비 조기
  종료)는 러너가 root 로 만든 디렉터리 안이다(파드 `restartPolicy: Never` — 같은 단계를 다시 돌지 않는다). 처방: 남은 쓰기도
  `ArtifactWriter` 의 dirfd 통로(이미 열려 있다)로 옮기고, 마지막 쓰기 뒤 결과 파일을 요청자로 chown(fd 로) — 그러면 API 소유자
  검사(`artifact_files.inode_allowed`, 현재 `{0, 요청자}`)를 `== 요청자` 로 좁힐 수 있다. **잡 이미지(dms-mpifileutils) 재빌드가
  필요**하다. 같은 계열: `parsers.py` 의 dscan-report.json following open(카운트만 파싱, fail-soft).
- 📝 **컨트롤러 롤아웃 겹침 창** — Deployment 롤아웃 직후 옛 파드가 종료 유예(30s) 안에
  마지막 틱을 마치며 옛 코드로 잡을 스텝할 수 있다(2026-09-09 d129 실증: 새 파드의
  preflight 파드 2초 뒤 옛 파드가 preview vcjob 을 구 마운트로 제출 → 그 잡만 실패,
  재실행 성공). 리스는 틱 시작에만 확인되고 TTL 30s 라 구조적으로 남는 창이다. 처방
  후보: 컨트롤러 preStop 에서 루프 중단 후 대기, 또는 리스 재확인 뒤 제출. 파드 스펙을
  바꾸는 릴리스 직후 첫 잡은 재실행이 필요할 수 있음을 운영 절차에 적어 둔다.
- 🔧 **securityContext 드리프트는 배지가 못 본다** — 포탈 롤아웃(`rollout_runner.
  image_patch_body`)은 name/image 만 patch 하고 드리프트 배지(`manifest_tags.manifest_images`
  ↔ `rollout_status._images`)도 이미지만 비교한다. 40/41 을 `kubectl apply` 하지 않은
  사이트는 d128 이미지를 65532 로 굴리게 되고(3홉 `artifact_base_not_writable` 로만 드러남)
  아무 배지도 안 뜬다. 처방: rollout_status 가 dms-api/dms-controller 의
  `containers[].securityContext.runAsUser` 를 관측해 매니페스트 값과 다르면 배지.
- 📝 **하드링크는 코드로 못 막는 부분이 있다** — `fs.protected_hardlinks=1`(+symlinks)은
  공유 FS 를 마운트하고 사용자가 link(2) 를 부를 수 있는 **모든** 호스트의 배포 전제
  (`deploy/README.md` §2b). 코드 측(nlink>1·남의 소유 거부)은 보완일 뿐이다.
- 📝 **아티팩트 소유자 검사의 `0` 허용** — 러너가 chown 뒤 root 로 쓰는 세 파일 때문.
  요청자가 w+x 를 가진 비-sticky 디렉터리의 **root 소유** 0600 파일을 `mv` 로 자기 phase
  디렉터리에 들여오면(드묾) 읽힌다. 위 러너 항목이 닫히면 함께 닫힌다.
- 📝 **pod GC 86400s** — 성공·진행 중 잡의 프리플라이트/실행 파드 로그 라이브 열람 창(2026-10-16 부터 종단 잡 중 성공이
  아닌 잡의 vcjob ref 도 max(이 창, DMS_VCJOB_TTL_SECONDS) 뒤에 지운다 -- Aborted vcjob 은 Volcano TTL 이 치우지 않았다.
  TTL 0 이면 vcjob 은 두고 Pod 만).
  실패 잡은 슬라이스 25 가 `diag_logs` 로 박제해 시한부가 아니다(부분 완화).
- 🔧 **빌드 파드 GC 도 200건 창 고착**(2026-10-16 검토 지적, 기존 결함) — 잡 파드는 `data_jobs.pods_gc_at` 완료 표시로
  고쳤지만 빌드 쪽(`pod_gc.py` 의 `builds.terminal_older_than`, seq 오래된 순 LIMIT 200)은 표시가 없어 종단 빌드가 200건을
  넘으면 같은 앞쪽 200건의 빌드·프로브 파드만 매 틱 다시 지우고 그 뒤 빌드의 파드는 남는다. 처방: builds 에도 완료 표시
  (CREATE + `_ensure_columns` + 부분 인덱스) 또는 seq 커서.
- 🔧 **빌드 삭제 docstring 의 거짓 전제** — `BuildsRepository.delete`(`repositories/builds.py` 156행)는 「파드는
  pod-gc 가 따로 수거하므로 DB 행만 지운다」고 하지만 pod-gc 는 `builds.terminal_older_than` 의 **행**으로 파드 이름을
  만든다(`pod_gc.py` 46-56행) — 행을 지우면 그 빌드·프로브 파드는 pod-gc 시야 밖으로 영영 남는다. 처방: 삭제
  라우트가 파드를 먼저 terminate(빌드 러너, 404 삼킴)하거나 빌드 삭제에도 아웃박스.
- 🔧 **배치 하나의 예외가 orchestrator 틱 전체를 멈춘다**(2026-12-10 dms-k8s 검토로 발견, 기존 구조 — ssc 도 같은 모양) —
  `BatchOrchestrator.run_once` 는 `for batch in list_active() + list_awaiting_confirm(): self._drive(batch)` 를 배치별로 감싸지
  않아(둘 다 created_at 순), 한 배치의 `_drive` 가 던지면 뒤 배치들이 그 틱에 돌지 않는다(`sweep_cancelled` — 취소·일시중단 그물 — 은
  2026-12-13 부터 `finally` 라 돈다) — 같은 배치가 매 틱 던지면 매 틱이다(사용자 배치·스케줄 회차가 미리보기 만료까지 멈춘다). 찾은 원인(미리보기
  files 합의 4300 자리 초과 → confirm 감사 행 dump_json ValueError)은 `preview_files` 가 `data_jobs._as_count` 상한을 쓰게 해
  막았다(d212). 처방 후보: stepper 의 행 단위 격리처럼 배치 단위 try + 이벤트(`_materialize` 주석이 이미 같은 필요 — 「예외를
  올리면 run_once 가 배치마다 돌다 멈춰 모든 배치가 매 틱」 — 를 적어 둠) — 같은 배치가 매 틱 던지는 것은 이벤트 소음 상한과
  함께 본다.
- 🔧 **접힌 summary 의 이벤트 두 가지 어긋남**(2026-12-10 d212 이식 검토, dms-k8s 579f0d55 와 같은 코드 — 그 라인에도 보고) —
  `stepper._read_summary` 가 쓸 수 없는 summary 를 None 으로 접으면 실행 성공 분기는 지금의 「요약 없음」 경로를 그대로 탄다. ① base 판정이
  실패하는 동안(`_defer_summary` — 이 잡의 summary.json 은 읽혔는데 base 표본 판정만 실패하는 드문 경우, 예 최근 잡 디렉터리 표본이 모두
  지워짐) 매 틱 다시 읽어 `summary_unstorable` 을 다시 남긴다(상한 `SUMMARY_DEFER_MAX_SECONDS` 20분 — 틱 5초면 잡 하나 최대 ~240건, 실측
  재현 10틱 10건; 잡은 멈추지 않는다). ② 확정 때 `summary_unreadable`(「컨트롤러가 base 를 못 읽는 배포 오구성」 뜻 — 포탈 안내도 그쪽)이
  `summary_unstorable` 뒤에 하나 더 남는다(시험이 지금 순서를 고정 — `test_a_lone_surrogate_in_the_summary_does_not_block_the_execution_terminal`
  ·`test_summary_unstorable_event_is_recorded_outside_any_open_transaction`). 처방 후보: `_read_summary` 가 접힘 표지를 함께 돌려주고
  `_poll_execution` 이 접혔으면 지연·`summary_unreadable` 을 건너뛴다(읽기는 성공했으니 base 는 보인다) — 두 라인을 같이 고친다.
- 🔧 **dscan 리포트 소비자의 상한 없는 정수**(2026-12-10 d212 이식 검토, 기존 결함, 같은 신뢰 계열 — API 500 경로, 잡·orchestrator 는 멈추지
  않는다) — `api/routes_scan_paths._is_number` 의 `math.isfinite` 는 float 최대(~1.8e308)를 넘는 정수에서 OverflowError, `_total_bytes` 의 버킷
  합이 4300 자리를 넘으면 JSONResponse 에서 ValueError 다(소비처: 요청 상세의 scan 리포트·스캔 경로 통계 `GET /api/user/scan-paths/{id}/stats`·사용량
  `routes_usage._project_report` — `_read_digest` 는 파싱 예외(ValueError·RecursionError)만 접고 투영의 OverflowError 는 접지 않는다). ssc 에선
  dscan-report.json 이 잡 실행 신원이 쓰는 phase 디렉터리에 있다. 처방: int 는 isfinite 를 건너뛰고 범위(0..2**63-1)로 보거나
  try 로 감싸고, 합에 `data_jobs._COUNT_MAX` 상한(넘으면 None).
- 🔧 **러너의 dscan-report.json 읽기는 봉쇄 사슬 밖**(2026-12-10 d212 이식 검토, 기존 구조) — `dms_job_runner.parsers.parse_scan_counts` 는 리포트를
  root 의 평범한 `open()` 으로 읽는다(심링크 따라감·소유자·nlink·크기 상한 없음 — FIFO 면 러너가 멈춘다). summary.json 리더(`artifact_files`
  사슬)와 다르다. 6b chown 뒤 phase 디렉터리에 닿는 손(§2b-3 를 어긴 사이트·호스트 root)은 이 이름에 심링크·쓰기 불가 파일을 심어 dscan 쓰기를
  실패시키고 러너가 그 파일의 수를 summary 에 옮기게 할 수 있다(summary·DB 쪽 피해는 `_as_count`·`_summary_store_problem` 이 막는다 — 리포트를
  직접 읽는 API 소비자는 위 항목). 처방
  후보: 러너도 O_NOFOLLOW·S_ISREG·크기 상한으로 연다.
- 🔧 **이식 전에 저장된 그릴 수 없는 summary 행**(2026-12-10 d212, 운영 메모) — d212 는 새 행만 막는다. 그 전에 NaN·Infinity·재귀 한도(~1000 단)
  근처 중첩 summary 가 저장된 잡이 있으면 그 요청의 잡 목록·배치 상세 응답은 여전히 500 이다(dms-k8s 와 같다). 테스트베드·프로덕션에서 의심되면
  점검 질의(`result_summary`·`preview_summary` 에 `NaN`·`Infinity` 글자, 깊은 중첩은 `[[[[[[[[[[`·`{"n": {"n":` 같은 반복 글자·길이)로 찾는다 —
  코드 변경은 하지 않았다.
- 🔧 **pod-gc·취소의 ref 미검증 terminate**(DB 신뢰 경계) — 요청 삭제 정리는 ref 가 **그 잡의 DMS 명명**일 때만
  지운다(`purge_runner.parse_ref` — `pod/dms-preflight-<job12>-…`·`vcjob/dms-<op>-<phase>-<job12>`, 거른 ref 는
  `purge_ref_rejected`). 그러나 pod-gc(`pod_gc.py` 34행)와 취소(`api/cancel.py` `terminate_job`)는 phase_refs 값을
  그대로 terminate 한다 — 변조 행이 `pod/dms-api-…` 를 가리키면 제어면 파드를 지운다(같은 네임스페이스 — api·
  컨트롤러 Role 둘 다 pods delete, `deploy/k8s/10-rbac.yaml`). 처방: 두 경로도 `parse_ref` 를 거치게(스텁 ref
  모양 포함 — `StubPurgeRunner.ref_belongs_to_job`).
- 📝 **요청 삭제의 잔여 위험**(2026-10-08, 수용·문서화) —
  (a) 노드가 분할된 채 운영자가 Terminating 파드를 `--force` 로 지우면, 그 노드에서 실제로 아직 도는 launcher 가
  정리 **뒤에** `<base>/<job_id>/<phase>` 를 다시 만들 수 있다. 정리가 끝나기 전이면 `artifact_reappeared` 로 k8s
  단계부터 다시 하지만, 끝난 뒤면 **행 없는 디렉터리**가 남고 DMS 는 그것을 지우지 않는다(「DB 에 없는 디렉터리 =
  고아」 추론 금지) — 운영자 판단(deploy/README §12). (b) 정리 대기 중 이미지를 이 기능 이전으로 롤백하면 옛 컨트롤러는
  아웃박스를 모른다 — 다시 올리면 재개. (c) 최종 scrub 뒤에 늦게 들어온 그 id 의 이벤트는 retention(30일)이 지운다.
  (d) `requests.commit_order` 는 현존 행 기준 단조라 최신 요청을 지우면 번호가 재사용된다(UNIQUE·커서 안전).
- 📝 **로그인 감속은 프로세스 메모리**(2026-09-07, `api/login_limiter.py`) — dms-api
  레플리카가 N 이면 실효 상한이 10×N/분, 파드 재시작이 창을 비운다. replicas 1 전제
  (40-api.yaml 의 빌드 락 제약과 같은 전제)라 지금은 정확하다. 레플리카를 늘리면
  DB 테이블(login_attempts) 기반으로 옮겨야 한다.
- 📝 **비밀번호 전송 봉인은 능동 MITM·replay 를 막지 않는다**(설계 전제,
  `api/password_transport.py` docstring) — 페이지 JS 를 바꿔치기할 수 있는 공격자는
  인증서 신뢰(사용자 CA 설치/공인 CA)로만 막는다. 봉인이 막는 것은 TLS 종단 이후
  클러스터 내부 평문·TLS 검사 프록시·프록시 본문 로그·인증서 경고 무시 접속의 수동
  도청이다. **x-admin-token 부트스트랩 경로는 평문 허용**(운영자 curl, 토큰 보유 =
  admin) — 봉인해 보내면 그대로 받으므로 스크립트가 `seal_with_info` 를 쓰면 닫힌다.
- 📝 **감속 IP 키는 프록시 헤더 신뢰에 기댄다** — ingress-nginx 뒤에서는 X-Real-IP
  가 정확하지만, 프록시 없이 직접 닿는 배치(port-forward)에선 클라이언트가 헤더를
  심어 IP 키를 피할 수 있다. 사용자명 키가 주 방어라 감속 자체는 유지된다.
- 📝 **인증번호 발급·비밀번호 변경 엔드포인트는 감속 밖** — 코드 추측은 코드당 5회
  상한으로 막히지만, 발급 요청 자체(메일 폭주)는 제한이 없다(메일러가 stub 인 동안
  실해가 없어 보류).
- 📝 **노드 CPU 상한은 다른 파드의 requests 를 보지 않는다**(2026-10-16, `src/dms/node_cpu.py`
  docstring). 상한 = floor((allocatable − launcher 100m − `DMS_NODE_CPU_RESERVE_MILLICORES`) / 1000)
  의 예비는 **설정값**이다 — 컨트롤러·에이전트는 DaemonSet·제어면·빌드 파드의 실제 requests 를 볼 수
  없다(클러스터 전역 pods list 권한이 필요해 보안 범위를 넓히는 결정이라 하지 않았다). 노드의 DMS
  외 requests 합이 예비 + 내림 여유를 넘으면 워커가 그 노드에 안 들어가 Volcano 대기(Pending 상한
  없음)에 머문다 — 운영자가 `kubectl describe node` 의 Allocated resources 를 보고 예비를 올린다.
  정확히 하려면 에이전트가 자기 노드의 파드 requests 합을 보고하는 경로(노드 범위 pods list)가 먼저다.
- 📝 **빌드 파드 memory limit 2Gi > ssc 테스트베드 워커 allocatable(약 1.32Gi)**(2026-11-27, dms-k8s 7953c78d 이식 — deploy/README §8 3c) — 그 노드에선 cgroup 상한이 노드 압박보다 늦어 「빌드가 먼저 혼자 죽는」 1차 방어가 없고 축출·커널 OOM 순위(여전히 빌드가 맨 앞)에 기댄다. 실 RSS 약 630MB 라 평시엔 닿지 않음 — 워커 메모리를 늘리거나 빌드 노드를 큰 노드로 고르면 해소(코드 상수는 k8s 와 같게 둔다).
- 📝 **워커 CPU 요청으로 배치 미리보기가 Volcano 에서 줄을 선다 — 먼저 끝난 형제의 미리보기 TTL(24h)
  위험**(2026-10-16). 예전엔 잡이 전부 BestEffort 라 Volcano 대기가 5~10초였다. 이제 노드 코어를 예약하므로
  배치의 미리보기 자식들이 노드 단위로 줄을 서고(테스트베드는 노드당 워커 1개), Previewing 배치는 미리보기
  단계 자식이 하나라도 남으면 PreviewReady 로 넘어가지 않는다(`batch_orchestrator.py` 미리보기 집계) —
  그동안 먼저 끝난 형제의 `preview_ttl`(24h, 미리보기 성공부터)이 흘러 `preview_expired` 로 Rejected 될 수
  있다. Running 배치에서 슬롯을 기다리는 확인된 자식도 같다. planner 는 자식을 DMS 예약이 적은 노드로 흩지만
  (2026-10-16 리뷰, `placement._pick_nodes` — 그 전엔 이름순 앞 N대 고정이라 max_concurrency 를 줄여도 자식이 같은
  노드에 줄을 섰다), 적격 노드들이 동시에 담는 자식 수(≈ 노드 수 × 노드 상한 ÷ (자식의 노드 수 × 노드당 프로세스))를
  넘는 max_concurrency 는 그만큼 줄을 세운다 — 큰 배치는 max_concurrency 를 그 수 이하로 두거나 나눠 내라(테스트베드:
  노드 3·상한 1·자식당 1노드×1프로세스면 3). 근본 해법(배치 안 TTL 시작을 「배치 PreviewReady」로 미루기 등)은 결정 대기.
  **미리보기 생략 배치(2026-12-09)는 해당 없음** — 확인 대기가 없다(생략이 보류돼 미리보기로 물러선 회차만 이 위험이 그대로다).

---

## 5. 프로세스 규약·기록 (지속)

- **파킹은 이 파일에** — SDD 레저(`.superpowers/sdd/`)는 `.gitignore = *` 라 git 에
  안 들어간다(슬라이스 11·12·13 레저 소실). 워크트리와 함께 사라지므로 파킹은 여기 적는다.
- **워크트리 공유 중 커밋은 pathspec 으로** — `git add` 로 인덱스를 거치면 같은 워크트리의
  다른 세션 커밋에 내 파일이 섞이거나 남의 파일을 삼킨다(2026-08-11 실제 발생: 슬라이스 20
  Task 2 의 5파일이 커밋 `6bc2ecb` 에 통째로 흡수 — 코드 손실 없이 히스토리만 섞임).
  **항상 `git commit -- <경로들>`.**
- **포탈 빌드는 빌드 노드의 체크아웃만 본다**(슬라이스 33~ 로컬 소스 빌드, `build_source_path` — 테스트베드는 호스트 cron 이
  origin/<브랜치> 를 ff 하는 전체 clone, `deploy/README.md` §8-1). 그래서 실질적으로 그 브랜치에 push 된 커밋만 빌드된다 —
  main 커밋은 dms-ssc 로 cherry-pick·push 해야 ssc 포탈이 빌드한다(2026-10-22 브랜치 분리).
- **각 항목은 근거를 `파일:줄`로** 남긴다. 의도적 보류는 "미구현"이 아니라 **결정**이므로
  ⏸ 로 표시한다.
