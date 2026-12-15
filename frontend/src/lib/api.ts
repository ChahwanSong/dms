export const REASON_MESSAGES: Record<string, string> = {
  // planner / identity / placement
  identity_denied: "차단 목록에 있는 신원입니다",
  ldap_not_configured: "LDAP이 설정되지 않았습니다",
  // 보조 그룹 재확인(2026-10-07 D2): 제출 직전·큐 대기 재확인의 LDAP 장애는 상태를 바꾸지 않고 보류한 뒤 60초 이상
  // 간격으로 3번 더 시도하고, 그래도 안 되면 이 사유로 끝난다(stepper). 계획 단계 거부도 같은 코드라 괄호로만 덧붙인다.
  // '연결 불가' 만이 아니다(2026-10-08 리뷰): 같은 코드로 접히는 이 계정의 디렉터리 문제(같은 uid 엔트리 중복·결과 코드
  // sizeLimit/adminLimit·그룹 페이지 상한 -- identity_ldap 의 IdentityLookupInvalid)는 LDAP 가 멀쩡해도 결정적으로
  // 반복된다 -- 재신청으로 풀리지 않으니 관리자에게 보내야 한다. 원인 원문은 컨트롤러 stderr 에만 남는다(README §2c).
  ldap_unavailable: "LDAP 조회에 실패했습니다 — 연결 불가, 또는 이 계정의 디렉터리 문제(같은 uid 항목 중복·조회 한도 초과·그룹 1만 개 초과 등 — 다시 신청해도 풀리지 않으니 관리자에게 문의하세요). 보조 그룹 재확인은 약 3분간 3번 재시도 뒤 중단",
  // 이 셋은 계획 단계 거부라 잡이 없다 -- 요청 상세의 「사유」가 생기기 전엔 화면
  // 어디에도 안 나왔다(2026-08-16). 이제 사용자가 직접 읽으므로 "무엇을 하면 되는가"
  // 까지 말한다: 코드 이름을 한국어로 옮기기만 한 문구는 운영자에게만 통한다.
  ldap_identity_not_found: "LDAP에서 실행 신원 계정을 찾을 수 없습니다 — 노드에 그 계정이 없어 실행할 수 없습니다(LDAP 에 없는 관리자 계정이면 '실행 신원'을 지정하거나 'root 권한으로 실행'을 선택하세요)",
  missing_policy: "해당 도구의 정책이 없습니다",
  policy_disabled: "해당 도구의 정책이 비활성 상태입니다",
  // stepper / controller
  orphan_recovery: "컨트롤러 재시작으로 상태를 복구했습니다",
  // 마커 승격(d66)이 못 알아본 나머지만 여기로 접힌다 -- 이 문구만 보이면 사용자는
  // 다음에 무엇을 볼지 모른다("이렇게만 나온다"는 사용자 보고 2026-08-16).
  preflight_failed: "사전 점검에 실패했습니다 — 사전 점검 로그에서 자세한 사유를 확인하세요",
  execution_failed: "실행에 실패했습니다",
  empty_preview: "대상이 없습니다",
  preview_timed_out: "미리보기가 제한 시간을 넘겼습니다",
  preview_failed: "미리보기에 실패했습니다",
  execution_recheck_failed: "실행 직전 재점검에 실패했습니다",
  // 점검 파드의 고정 시한(stepper.PREFLIGHT_DEADLINE_SECONDS -- 정책의 미리보기 타임아웃과 무관, 2026-12-10 dms-k8s 7434e1c5 #5
  // 이식) 초과. 점검 스크립트는 몇 초짜리라 넘겼다면 검사 바깥이 먼저다. ssc 문구는 잡 이미지 받기도 든다 -- 시한
  // (activeDeadlineSeconds)은 파드 startTime 부터라 레지스트리 장애·잘못된 잡 이미지(DMS_JOB_IMAGE)도 같은 사유로 끝난다. 점검은
  // 데이터를 바꾸지 않는다. requestOutcome 의 CHECK_TIMED_OUT_NEXT 와 같은 뜻.
  preflight_timed_out: "사전 점검이 제한 시간을 넘겼습니다 — 잡 이미지를 받지 못했거나(레지스트리) 스토리지 응답이 멈췄거나 노드에 이상이 있을 수 있습니다(데이터는 바뀌지 않았습니다). 잠시 뒤 다시 신청하고, 되풀이되면 관리자에게 알리세요",
  execution_recheck_timed_out: "실행 직전 재점검이 제한 시간을 넘겨 실행하지 않았습니다 — 잡 이미지를 받지 못했거나(레지스트리) 스토리지 응답이 멈췄거나 노드에 이상이 있을 수 있습니다(데이터는 바뀌지 않았습니다)",
  // preflight 스크립트(execution_manifests._preflight_script)가 찍는 마커 사유 —
  // 스테퍼가 화이트리스트(PREFLIGHT_REASONS)로만 잡 사유로 승격한다. 승격이 없던
  // 동안 이 다섯은 전부 preflight_failed 로 뭉개져 화면에서 구분되지 않았다.
  source_not_readable: "원본 경로를 읽을 수 없습니다 — 경로와 권한을 확인하세요",
  destination_not_directory: "목적지에 이미 파일이 있습니다 — sync 목적지는 디렉토리여야 합니다",
  // 세 문구는 사용자·운영자 공용이다 -- "실행 신원"(운영자 전용 개념) 대신 실행하는 계정으로 쓴다(2026-10-01).
  destination_parent_not_writable: "목적지의 상위 디렉토리가 없거나 작업을 실행하는 계정(요청자 본인 또는 지정된 실행 신원)이 쓸 수 없습니다 — DMS 는 목적지가 이미 있어도 상위 디렉토리 쓰기 권한을 요구합니다(같은 노드 sync 도구 dsync 는 권한이 없으면 아무것도 복사하지 않습니다). 권한은 실행 계정의 uid·주 그룹·이 작업에 적용된 LDAP 보조 그룹(작업 계획 시점 기준 — 운영자가 기능을 껐거나 그룹이 256개를 넘으면 주 그룹만, 요청 상세의 '보조 그룹(gid)' 참고)으로 판정하며, 스토리지 설정에 따라 보조 그룹이 인정되지 않을 수 있습니다",
  destination_not_writable: "목적지 디렉토리에 쓸 수 없습니다 — 작업을 실행하는 계정(요청자 본인 또는 지정된 실행 신원)에게 목적지의 쓰기·진입 권한이 없습니다(uid·주 그룹·이 작업에 적용된 계획 시점 LDAP 보조 그룹 기준 — 기능 off·그룹 256개 초과면 주 그룹만, 요청 상세의 '보조 그룹(gid)' 참고. 스토리지에 따라 보조 그룹이 인정되지 않을 수 있음)",
  destination_not_owned: "목적지 디렉토리가 작업을 실행하는 계정(요청자 본인 또는 지정된 실행 신원)의 소유가 아닙니다 — sync 는 목적지 최상위의 소유·권한·시각을 맞추는데 남의 디렉토리에는 그럴 수 없어(dsync 는 부분 복사 뒤 실패) 미리 거부합니다. 그룹 쓰기 권한이 있어도 소유자가 아니면 거부합니다. 본인 소유 디렉토리나 새 경로를 지정하세요",
  artifact_base_not_traversable: "작업 기록(artifact) 저장소에 실행 신원이 들어갈 수 없습니다 — 관리자에게 문의하세요(artifact base 디렉토리에 다른 사용자 실행(x) 권한이 필요합니다: 711 또는 755)",
  parent_not_writable: "대상의 상위 디렉토리에 쓸 수 없습니다",
  // rm 대상 봉쇄(2026-10-21): preflight·exec_preflight 와 러너의 drm 직전 재확인이 같은 코드를 낸다.
  // 2026-10-27 d192(포탈 괴리 [27]·[C2]): 「실제 경로로 다시 요청하세요」는 링크가 가리키는 곳으로 다시 내라는 뜻으로
  // 읽혔다 -- rm 은 링크 너머를 지우게, sync 는 남이 심은 링크의 대상으로 보내게 이끈다. 링크를 거치지 않는 경로를 말한다.
  // 2026-10-28 d194(사용자 결정 -- 10-27 「rm 도 똑같이 거부」를 뒤집음): rm 은 대상 자신(마지막 이름)이 링크면 거부하지 않고
  // 링크만 지운다(drm 이 대상을 lstat). 이 코드는 이제 중간 단계의 링크(그리고 관리 디렉토리 자신·형식이 틀린 대상)에만 난다.
  target_path_redirected: "삭제 대상 경로의 중간 단계에 심볼릭 링크가 있어 삭제하지 않았습니다(도구는 시작되지 않았습니다) — 관리 디렉토리 아래 경로의 중간 단계가 링크면 거부합니다(대상 자신이 링크면 링크만 지웁니다). 링크를 거치지 않는 경로로 다시 요청하세요",
  // d194 미리보기-실행 종류 묶기: 러너가 drm 직전에 대상 종류(lstat)를 미리보기 때와 대조해 다르면(또는 대상이 없어지면) mpirun
  // 전에 거부한다 -- 링크만 지운다던 컨펌이 디렉토리 통째 삭제로 바뀌지 않게. 도구가 돌지 않아 데이터는 그대로다(PRE_TOOL_REASONS).
  target_changed_since_preview: "미리보기 이후 삭제 대상의 종류가 바뀌었거나 대상이 없어져 실행하지 않았습니다(예: 링크였던 경로가 디렉토리로 바뀜) — 데이터는 바뀌지 않았습니다. 지금 경로를 확인하고 다시 요청해 새 미리보기를 보세요",
  source_path_redirected: "원본 경로에 심볼릭 링크가 있어 sync 하지 않았습니다(도구는 시작되지 않았습니다) — 관리 디렉토리 아래 경로의 어느 단계든 링크면 거부합니다. 링크를 거치지 않는 경로로 다시 요청하세요",
  destination_path_redirected: "목적지 경로에 심볼릭 링크가 있어 sync 하지 않았습니다(도구는 시작되지 않았습니다) — 관리 디렉토리 아래 경로의 어느 단계든 링크면 거부합니다. 링크를 거치지 않는 경로로 다시 요청하세요",
  // d192: 도구가 0 이 아닌 코드로 끝났을 때 러너가 도구 출력(summary v2)에서 정한 사유(DMS_EXEC_REASON 마커 →
  // execution_manifests.EXECUTION_REASONS). 미리보기 실패에도 같은 코드가 붙는다. 「실패 항목」은 결과 화면의 목록이다.
  // 고정 문구라 「나머지는 반영됐습니다」류를 단정하지 않는다(d192 리뷰 contract-32 -- 전부 실패해 0개 반영인 실행도 같은 코드다):
  // 실제로 반영된 수는 실행 결과와 배너가 말한다. destination_* 도 「멈췄습니다」라 하지 않는다(dsync 는 멈추지 않고 이어 간다).
  sync_items_failed: "일부 항목을 반영하지 못했습니다 — 반영된 수와 실패한 항목·이유는 실행 결과에, 전체 목록은 stdout.log 에 있습니다",
  sync_type_change_refused: "목적지의 비어 있지 않은 디렉토리를 소스의 파일·링크로 바꾸지 않았습니다(삭제 옵션 꺼짐) — 「삭제」를 켜고 다시 실행하면 바뀝니다. 그 디렉토리 안의 목적지 전용 항목도 함께 지워집니다",
  sync_stopped_max_errors: "실패가 허용 한도(nsync 기본 65,000건)에 닿아 중간에 멈췄습니다 — 남은 항목은 시도하지 않았습니다. 실패 원인을 고친 뒤 다시 실행하면 이어서 맞춥니다",
  // 2026-12-09 배치 사유 분석(dms-k8s 6149d550 이식): 괄호의 「이미 반영된 항목은 다시 복사하지 않습니다」는 거짓일 때가 있었다(덜 쓴
  // 파일·수정 시각을 못 맞춘 파일은 다시 복사된다) -- 다시 실행하면 「소스와 다른 항목만」 맞춘다는 사실만 말한다. dsync 의 데이터 쓰기
  // ENOSPC 는 늘 MPI 중단으로 끝나고(stderr 의 mfu_abort 레코드로 판정 -- 러너 parse_dsync_abort) 속성만 실패한 경우는 아래 코드로 따로 간다.
  destination_full: "목적지 공간 또는 쿼터가 가득 차 항목을 쓰거나 만들지 못했습니다 — 공간을 확보한 뒤 다시 실행하세요(다시 실행하면 소스와 다른 항목만 다시 맞춥니다)",
  // dsync 실행에서 ERROR 줄이 전부 속성(소유자·권한·시각) 적용 실패이고 복사·생성 실패가 없을 때(러너 _derive_reason 규칙 2a -- 표본
  // errno 에 ENOSPC·EDQUOT 가 있어야 한다). 비 0 종료는 이미 있던 항목의 속성 갱신 단계에서만 난다 -- 데이터 반영·다시 복사 어느 쪽도
  // 단정하지 않는다(2026-12-09 반박 실험). 공간 errno 가 없는 속성만 실패(예: 비 root 잡의 남의 소유 항목 EPERM)는 이 코드가 아니다.
  // 끝 문장은 dms-ssc 고유다: 규칙 2a 는 표본에 공간 errno 가 「하나라도」 있으면 맞으므로, 비 root(LDAP) 잡에서는 실행 계정이 소유하지
  // 않은 기존 항목의 utime·chmod EPERM 이 같은 실행에 섞여도 이 코드가 된다. 그 줄은 공간을 확보하고 같은 계정으로 다시 실행해도
  // 맞춰지지 않으니, 다시 맞춘다는 약속은 공간 때문에 못 맞춘 속성으로 좁힌다(결과 카드의 속성 경고 줄과 같은 결정).
  destination_full_attributes: "목적지 공간 또는 쿼터가 가득 차 일부 항목의 속성(소유자·권한·시각)을 맞추지 못했습니다 — 도구가 보고한 복사·생성 실패는 없습니다. 공간을 확보한 뒤 다시 실행하면 공간 때문에 못 맞춘 속성을 다시 맞춥니다. 실행 계정이 소유하지 않은 기존 항목의 권한 오류(허용되지 않음)가 섞였다면 그 항목은 같은 계정으로 다시 실행해도 맞춰지지 않습니다 — 실패한 줄의 이유는 실행 결과에, 전체 목록은 stdout.log 에 있습니다",
  destination_read_only: "목적지가 읽기 전용이라 항목을 쓰지 못했습니다 — 스토리지 마운트 상태를 관리자에게 확인하세요",
  source_scan_incomplete: "소스 일부를 읽지 못했습니다(권한 등) — 읽은 부분만 반영됐고, 안전을 위해 이번 실행에서는 삭제를 하지 않았습니다. 「실패 항목」의 스캔 줄이 읽지 못한 경로입니다",
  rm_items_failed: "지우지 못한 항목이 있습니다 — 지운 수와 실패한 항목·이유는 실행 결과에, 전체 목록은 stdout.log 에 있습니다",
  // 모든 도구(dscan·drm 포함)에 붙는다 -- 「복사 도구」라 하지 않는다. mfu_abort 와 mpirun 배너는 stderr 로만 나간다(stdout.log 가
  // 아니다 -- 러너는 두 흐름을 따로 담고, 실행 로그에 stderr 꼬리를 발췌한다).
  tool_aborted: "도구가 비정상 종료했습니다(MPI 중단) — 실행 로그의 stderr 발췌나 stderr.log 의 ABORT 줄에 원인이 있습니다. sync 에서 direct 를 켰다면 버퍼 크기 조합 문제일 수 있습니다",
  // 미리보기 전용(러너 _derive_reason, dsync 만 -- 2026-12-09 dms-k8s 6149d550 이식): 목록을 만든 뒤 소스 링크를 readlink 하지
  // 못했다(전부 ENOENT·ENOTDIR·EINVAL, 목적지 쪽 실패 없음 -- 권한 errno 는 이 코드가 아니다). 한 노드만 소스를 못 보는 경우도 같은
  // 모양이라 「사라졌다」고 단정하지 않는다.
  preview_source_link_unreadable: "미리보기 목록을 만든 뒤 소스의 일부 심볼릭 링크를 읽을 수 없었습니다 — 그 사이 사라졌거나 바뀌었을 수 있습니다. 데이터는 바뀌지 않았습니다. 소스에 쓰기가 진행 중이면 끝난 뒤 다시 미리보기하세요(반복되면 작업 노드의 소스 마운트 상태를 확인하세요). 읽지 못한 링크는 결과의 「실패 항목」(링크 읽기) 줄에 있습니다",
  // 미리보기 전용(러너 _derive_reason, nsync 만): dry-run 이 일부를 읽지 못해 실패 -- 아무것도 바뀌지 않았다. nsync 의 스캔 오류
  // 수는 소스·목적지 합이라 어느 쪽인지 단정하지 않는다.
  preview_scan_incomplete: "미리보기에서 소스 또는 목적지 일부를 읽지 못했습니다(권한 등) — 데이터는 바뀌지 않았습니다. 읽지 못한 경로는 결과의 「실패 항목」(스캔) 줄에 있습니다. 실행 계정이 읽을 수 있게 권한을 고치거나 그 경로를 빼고 다시 요청하세요",
  target_not_readable: "대상 경로를 읽을 수 없습니다 — 경로와 권한을 확인하세요",
  // 복합 접두 (stepper.py 가 f"{prefix}:{ExecutionError.reason_code}" 형태로 발생시킨다)
  preflight_submit_failed: "사전 점검을 시작하지 못했습니다",
  execution_submit_failed: "실행을 시작하지 못했습니다",
  preview_submit_failed: "미리보기를 시작하지 못했습니다",
  execution_recheck_submit_failed: "실행 직전 재점검을 시작하지 못했습니다",
  // 인증/계정
  not_authenticated: "로그인이 필요합니다",
  admin_required: "관리자 권한이 필요합니다",
  admin_token_required: "관리자 토큰이 필요합니다",
  invalid_token: "토큰이 올바르지 않습니다",
  invalid_actor: "요청자 표기(x-dms-actor)가 올바르지 않습니다",
  account_exists: "이미 존재하는 계정입니다",
  invalid_username: "사용자명이 올바르지 않습니다",
  verification_required: "인증번호가 필요합니다 — 먼저 인증번호를 받으세요",
  invalid_verification_purpose: "인증 목적이 올바르지 않습니다",
  verification_not_found: "발급된 인증번호가 없습니다 — 인증번호를 다시 받으세요",
  verification_expired: "인증번호가 만료됐습니다(유효 5분) — 다시 받으세요",
  verification_invalid: "인증번호가 일치하지 않습니다",
  verification_too_many_attempts: "시도 횟수를 초과했습니다 — 인증번호를 다시 받으세요",
  // job / batch
  job_not_found: "잡을 찾을 수 없습니다 — 삭제됐거나 볼 수 없는 잡입니다",
  batch_not_found: "배치를 찾을 수 없습니다",
  batch_not_confirmable: "확인할 수 없는 상태의 배치입니다 — 그 사이 항목이 바뀌어 다시 미리보기 중일 수 있습니다(새로고침 후 확인)",
  batch_child_confirm_via_batch: "배치 항목은 따로 확인할 수 없습니다 — 배치 상세에서 「배치 확인」으로 실행하세요",
  no_failed_items: "실패한 항목이 없습니다",
  no_preview_fingerprint: "아직 미리보기가 준비되지 않았습니다",
  empty_batch: "배치에 항목이 없습니다",
  invalid_batch_operation: "배치로 지원하지 않는 연산입니다",
  invalid_max_concurrency: "동시 실행 수 값이 올바르지 않습니다",
  batch_storage_mixed: "배치의 스토리지가 섞여 있습니다 — 한 배치는 하나의 스토리지만",
  // rm 배치(2026-10-21): 한 배치 안의 같은 경로 두 번·조상과 자손(domain._reject_overlapping_rm_targets).
  batch_rm_targets_overlap: "한 rm 배치에 같은 경로가 두 번 있거나 한 경로가 다른 경로를 포함합니다 — 상위 경로 하나만 남기세요",
  invalid_node_count: "노드 수 값이 올바르지 않습니다",
  invalid_procs_per_node: "노드당 프로세스 수 값이 올바르지 않습니다",
  batch_not_rescannable: "재실행할 수 없는 상태의 배치입니다 — 완료·취소된 배치만 가능합니다",
  // 항목 편집(수정·삭제·추가). reasonCodes.json 과 같은 커밋 — 양방향 계약
  // (reasonCodes.test.ts / test_reason_codes_coverage.py) 조건이다.
  batch_item_not_found: "배치 항목을 찾을 수 없습니다",
  // 대기(Queued)·일시중단으로 멈춘(Stopped, 2026-12-12) 항목만 고친다 -- 둘 다 아니면 이미 자식이 돌았거나 도는 중이다.
  batch_item_not_editable: "수정할 수 없는 항목입니다 — 이미 실행됐거나 실행 중입니다(대기·중단 항목만 고칠 수 있습니다)",
  batch_not_deletable: "진행 중인 배치는 삭제할 수 없습니다 — 끝난 뒤에(필요하면 배치 상세에서 먼저 취소) 삭제하세요",
  batch_items_not_replaceable: "항목을 교체할 수 없는 상태의 배치입니다 — 완료·취소된 배치만 가능합니다",
  batch_settings_locked: "실행 설정을 바꿀 수 없는 상태의 배치입니다 — 완료·취소된 배치만 가능합니다(진행 중이면 먼저 취소하세요)",
  // 선택 재실행. batch_item_not_rerunnable 은 오류 detail 이 아니라 **부분 성공
  // 응답 본문**의 skipped 사유다(전체가 실패한 게 아니다) — 화면이 항목별로
  // reasonText 를 태워 그대로 보여준다.
  batch_item_not_rerunnable: "재실행할 수 없는 항목입니다 — 완료·실패·취소된 항목만 가능합니다",
  empty_selection: "선택된 항목이 없습니다",
  invalid_batch_name: "배치 이름이 올바르지 않습니다 — 120자 이하로 입력하세요",
  invalid_storage: "스토리지 설정이 올바르지 않습니다 — 이름은 소문자·숫자·하이픈(63자), 경로는 절대 경로(루트 / 불가), 관리 루트는 마운트 경로 자신 또는 그 아래, 백엔드는 cephfs·gpfs·wekafs·lustre·purestorage·netapp 중 하나",
  invalid_node_name: "노드 이름이 올바르지 않습니다",
  agent_node_identity_mismatch: "에이전트 노드 신원이 일치하지 않습니다",
  terminate_failed: "종료 요청에 실패했습니다",
  invalid_job_id: "잡 ID가 올바르지 않습니다",
  invalid_batch: "배치 값이 올바르지 않습니다",
  invalid_credentials: "사용자명 또는 비밀번호가 올바르지 않습니다",
  // 웹 인증 하드닝(2026-09-07). 로그인 감속(사용자명·IP 별 1분 10회 실패) 429 와
  // 비밀번호 전송 봉인(passwordTransport.ts ↔ api/password_transport.py) 422 들.
  login_rate_limited: "로그인 시도가 너무 많습니다 — 1분 뒤 다시 시도하세요",
  password_missing: "비밀번호가 없습니다",
  password_encryption_required: "이 서버는 봉인되지 않은 비밀번호를 받지 않습니다 — HTTPS 로 접속한 포탈에서 다시 시도하세요",
  password_encryption_invalid: "비밀번호 봉인을 열 수 없습니다 — 페이지를 새로고침한 뒤 다시 시도하세요",
  password_encryption_key_mismatch: "서버 키가 바뀌었습니다 — 페이지를 새로고침한 뒤 다시 시도하세요",
  // 프론트 전용 코드다(registry_unreachable 과 같은 관례): 브라우저에 WebCrypto 가
  // 없으면(HTTPS/localhost 가 아닌 평문 접속) 포탈은 평문을 보내는 대신 여기서 멈춘다.
  password_encryption_unavailable: "이 연결에서는 비밀번호를 암호화할 수 없습니다 — HTTPS 주소로 접속하세요",
  fingerprint_mismatch: "미리보기가 변경되었습니다. 다시 확인해 주세요",
  preview_expired: "미리보기가 만료되었습니다. 다시 제출해 주세요",
  not_confirmable: "이미 처리된 작업입니다",
  already_terminal: "이미 처리된 작업입니다",
  privileged_not_authorized: "권한 있는 요청자가 아닙니다",
  resource_conflict: "동일 대상에 진행 중인 작업이 있습니다",
  no_eligible_nodes: "실행 가능한 노드가 없습니다",
  // sync 전용 -- "후보 0"의 이유가 다르다: 노드는 있는데 **한 노드가 소스와 목적지를
  // 동시에** 만족하지 못한 것이다(placement.select_tool_and_candidates). 두 코드에
  // 같은 문구를 쓰면 사용자가 두 상황을 구분할 수 없다.
  no_ready_sync_candidate: "소스와 목적지를 함께 다룰 수 있는 노드가 없습니다",
  storage_exists: "이미 존재하는 스토리지입니다",
  // 경로 변경(PUT)·삭제 한 코드(ssc -- dms-k8s 는 수정 가드가 storage_in_use_path_change 로 따로다). 비종단 배치에는 일시중단된 배치
  // (Pausing·Paused, 2026-12-12)도 든다 -- 「끝나거나」를 기다려도 사람이 누르기 전엔 끝나지 않으므로 푸는 길을 같이 말한다.
  storage_in_use: "진행 중인 작업(요청·배치)이 쓰는 스토리지는 경로를 바꾸거나 삭제할 수 없습니다 — 끝나거나 취소한 뒤 다시 하세요(급하면 비활성화). 일시중단된 배치가 쓰고 있으면 그 배치를 재시작해 끝내거나 취소하세요",
  storage_not_found: "스토리지를 찾을 수 없습니다",
  // 제출만이 아니다 -- 작업 삭제·배치 생성/확인/취소·빌드·릴리스도 같은 503 을 받는다(reject_when_maintenance 호출처).
  maintenance_mode: "유지보수 중입니다 — 작업 제출·삭제·빌드 같은 변경이 일시 중단되었습니다",
  http_422: "입력값이 올바르지 않습니다",
  invalid_policy: "정책 값이 올바르지 않습니다",
  invalid_priority: "우선순위 값이 올바르지 않습니다",
  invalid_denylist_subject_type: "대상 유형이 올바르지 않습니다",
  policy_not_found: "정책을 찾을 수 없습니다",
  policy_override_below_default: "배치 지정 상한은 기본값보다 작을 수 없습니다 — 비우면 기본값과 같습니다",
  artifact_not_found: "아티팩트를 찾을 수 없습니다",
  artifact_too_large: "파일이 다운로드 상한을 넘습니다 — 관리자에게 문의하세요",
  invalid_phase: "알 수 없는 실행 단계입니다",
  log_ref_not_found: "이 단계의 로그 참조가 없습니다",
  log_not_available: "이 단계는 파드 로그를 제공하지 않습니다 — 아티팩트를 확인하세요",
  unsafe_path: "경로가 올바르지 않습니다",
  operation_admin_only: "이 연산은 관리자만 가능합니다",
  account_disabled: "계정이 비활성화되었습니다",
  node_not_found: "노드를 찾을 수 없습니다",
  // 노드 기록 삭제(2026-11-25, DELETE /api/admin/nodes/{name} -- 리포트 지연 노드의 옛 행 정리). node_in_use 는 서버가
  // 「node_in_use:<build_node,active_build,active_jobs 중>[;requests=<요청 id,…>]」 복합 코드로 보낸다 -- 기록 삭제 창
  // (ForgetNodeDialog)이 근거를 한국어로 옮기고 막는 요청은 요청 상세 링크로 그린다.
  node_fresh: "이 노드는 지금 정상 보고 중이라 기록을 지울 수 없습니다 — 지워도 다음 보고에 다시 생깁니다(리포트 지연 노드만 지울 수 있습니다)",
  node_in_use: "이 노드를 가리키는 설정이나 진행 중 작업이 있어 기록을 지울 수 없습니다 — 관리 → 컨트롤 상태의 빌드 노드를 다른 노드로 바꾸고, 이 노드에 배치된 진행 중 작업·빌드가 끝나거나 취소된 뒤 다시 시도하세요",
  // 노드 배치 제외(2026-10-02, repositories/node_exclusions.py). nodes_excluded = 계획 거부(쓸 수 있는 노드가 전부
  // 막힘), node_excluded_at_step = 계획 뒤 배정 노드가 막혀 종단, node_excluded = 컨펌 시점에 같은 이유로 종단.
  nodes_excluded: "실행할 수 있는 노드가 모두 배치에서 제외(또는 cordon)되어 있습니다 — 관리자에게 노드 상태를 확인하세요",
  node_excluded_at_step: "이 작업이 배정된 노드가 배치에서 제외(또는 cordon)되어 종료했습니다 — 다시 제출하면 남은 노드로 실행됩니다",
  node_excluded: "이 작업이 배정된 노드가 배치에서 제외(또는 cordon)되어 실행할 수 없어 종료했습니다 — 다시 제출하세요",
  node_exclusion_not_found: "배치에서 제외된 노드가 아닙니다",
  // 노드 CPU 상한(2026-10-16, src/dms/node_cpu.py): 워커는 노드당 프로세스 수만큼 CPU 코어를 요청한다. node_cpu_insufficient
  // = 계획 거부(쓸 수 있는 노드가 전부 워커 1개도 못 담음), node_cpu_insufficient_at_step = 계획 뒤 배정 노드의 상한이 이 잡의
  // 노드당 프로세스보다 작아 종단(제출 직전 재클램프의 상한 0, 또는 Volcano 대기 중 재검사 stepper._raise_if_cpu_short).
  node_cpu_insufficient: "실행할 수 있는 노드에 CPU 가 부족합니다 — 워커 1개(1코어)도 담을 수 있는 노드가 없습니다. 관리자에게 노드 CPU 를 확인하세요",
  node_cpu_insufficient_at_step: "배정된 노드의 CPU 상한이 이 작업의 노드당 프로세스 수보다 작아(워커가 노드에 들어가지 않아) 종료했습니다 — 다시 제출하면 노드 CPU 상한에 맞춰 계획됩니다",
  invalid_exclusion_reason: "제외 사유는 500자 이하여야 합니다",
  requester_disabled: "요청자 계정이 비활성화되었습니다",
  // 브리프 BACKEND_CODES 목록에는 없지만 src/dms/ grep으로 확인한, 현재도 실제로
  // 발생하는 코드들 -- 삭제하면 AccountsList.test.tsx 가
  // 깨진다(no_covering_scan, cannot_lock_self는 기존 테스트가 한국어 문구를 직접
  // 단언하고 있었다). 브리프의 목록이 백엔드 실제 코드 전수조사와 어긋나 있어
  // "죽은 키" 판정에서 제외했다 -- task-1-report.md 참고.
  artifact_forbidden: "허용되지 않은 아티팩트 경로입니다",
  invalid_artifact_name: "아티팩트 이름이 올바르지 않습니다",
  rm_recursive_required: "삭제는 재귀 옵션이 필요합니다",
  rm_root_forbidden: "관리 루트 자체는 삭제할 수 없습니다",
  unknown_option: "지원하지 않는 옵션입니다",
  invalid_option: "옵션 값이 올바르지 않습니다",
  storage_missing: "등록되지 않은 스토리지입니다",
  storage_disabled: "비활성 스토리지입니다",
  storage_admin_only: "관리자 전용 스토리지입니다 — 사용자 작업에는 쓸 수 없습니다(관리자에게 사용 범위를 문의하세요)",
  sync_pair_not_allowed: "허용되지 않은 스토리지 조합입니다 — 관리자가 허용한 소스→목적지 쌍만 sync 할 수 있습니다(관리자에게 요청하세요)",
  sync_pair_not_found: "등록되지 않은 허용 쌍입니다",
  // 인증 메일(Knox 릴레이, 2026-10-01 routes_auth.request_verification_code).
  mailer_misconfigured: "인증 메일 발송 설정이 잘못되어 인증번호를 보낼 수 없습니다 — 관리자에게 문의하세요",
  verification_rate_limited: "인증 메일 요청이 너무 잦거나 발송이 몰렸습니다 — 잠시 후 다시 시도하세요(이미 받은 인증번호가 있으면 그대로 입력하세요)",
  verification_locked: "인증번호를 여러 번 틀려 이 아이디의 인증이 잠겼습니다 — 첫 실패부터 24시간 뒤 다시 시도하세요(로그인은 그대로 됩니다)",
  workers_unreachable: "작업 노드(워커)가 제한 시간 안에 준비되지 않아 실행하지 못했습니다 — 워커 이름을 IP로 풀지 못했거나 ssh 접속이 되지 않았습니다. 대개 일시적이니 다시 실행하고, 반복되면 실행 로그의 DMS_JR_WORKER_UNREACHABLE 줄(호스트·단계)을 확인하세요",
  invalid_portal_subtitle: "서브네임은 40자 이하의 한 줄 문자열이어야 합니다(줄바꿈·탭·보이지 않는 문자 불가)",
  chown_name_not_supported: "chown 은 숫자 uid:gid 만 지정할 수 있습니다(예: 10003:10000) — 이름은 작업 컨테이너에서 해석되지 않습니다",
  // d192(포탈 괴리 [8]): dsync 는 O_DIRECT 로 4 MiB 단위를 나눠 읽는다 -- 버퍼가 그 약수가 아니면 큰 파일에서 MPI 중단.
  direct_bufsize_misaligned: "direct(O_DIRECT)를 켜면 버퍼 크기는 4 KiB~4 MiB 의 2의 거듭제곱(4096·8192·…·4194304)이어야 합니다 — dsync 는 4 MiB 단위로 나눠 읽는데 버퍼가 그 약수가 아니면 큰 파일에서 중단됩니다",
  verification_client_locked: "이 접속 위치에서 인증번호를 너무 여러 번 틀렸습니다 — 잠시 후(최대 24시간) 다시 시도하거나 관리자에게 문의하세요",
  mail_settings_changed: "그 사이 다른 관리자가 릴레이 주소를 바꿔 설정을 다시 불러왔습니다 — 바뀐 주소를 확인한 뒤 다시 저장하세요(입력한 인증 키는 칸에 남아 있습니다)",
  verification_email_failed: "인증 메일을 보내지 못했습니다 — 잠시 후 다시 시도하고, 계속되면 관리자에게 문의하세요",
  // 포탈 메일 설정(관리 → 메일 설정, 2026-10-01 routes_mail_settings).
  invalid_mail_backend: "발송 방식은 stub 또는 knox_relay 만 가능합니다",
  invalid_mail_relay_scheme: "릴레이 프로토콜은 http 또는 https 만 가능합니다",
  invalid_mail_relay_host: "릴레이 서버 주소가 올바르지 않습니다 — IP 또는 호스트명만 입력하세요(http:// 와 포트는 빼고)",
  invalid_mail_relay_port: "릴레이 포트는 1~65535 사이의 정수여야 합니다",
  invalid_mail_timeout: "타임아웃은 1~120초여야 합니다",
  invalid_mail_service_name: "서비스명은 1~60자의 표시 가능한 문자여야 합니다",
  invalid_mail_relay_token: "인증 키 형식이 올바르지 않습니다 — 공백 없는 ASCII 문자여야 합니다",
  mail_relay_token_conflict: "인증 키를 바꾸면서 동시에 지울 수는 없습니다",
  invalid_mail_recipient: "받는 사람 메일 주소 형식이 올바르지 않습니다",
  mail_settings_session_required: "메일 설정 변경·연결 확인·테스트 메일은 포탈에 로그인한 관리자만 할 수 있습니다(토큰 인증 불가)",
  accounts_session_required: "계정 생성·삭제·역할·비활성화 변경은 포탈에 로그인한 관리자만 할 수 있습니다(토큰 인증 불가)",
  privileged_account_protected: "특권 실행 목록에 있는 이름의 계정은 특권 실행 자격이 있는 관리자만 관리합니다(만들기·역할·비활성화·삭제) — 이 계정은 셀프 비밀번호 재설정도 쓸 수 없으니 특권 관리자에게 요청하세요",
  admin_session_required: "빌드·릴리스·컨트롤 상태·레지스트리 삭제·결과 폴더(artifact base) 변경·노드 기록 삭제·작업 삭제·정책 배치 지정 상한 올리기는 포탈에 로그인한 관리자만 할 수 있습니다(토큰 인증 불가)",
  preview_round_required: "배치 확인에는 확인한 미리보기 회차가 필요합니다 — 화면을 새로고침한 뒤 「배치 확인」을 다시 여세요",
  batch_preview_changed: "확인 대화상자를 연 뒤 배치 내용이 바뀌었습니다(항목 추가·재실행으로 다시 미리보기됨) — 대화상자를 닫고 다시 열어 바뀐 내용을 검토하세요",
  // rm 배치 확인은 「되돌릴 수 없음」 동의를 본문에 실어야 한다(2026-10-21 -- 그 체크가 없는 옛 포탈 탭의 확인을 막는다).
  batch_rm_confirm_ack_required: "삭제 배치 확인에는 「되돌릴 수 없음」 확인이 필요합니다 — 화면을 새로고침한 뒤 「배치 확인」을 다시 열어 삭제 대상을 검토하세요",
  // 이름은 rm 추가(2026-10-21) 전의 것이다(옛 탭·스크립트 계약이라 유지) — 지금 뜻은 「sync·rm 배치만」.
  auto_confirm_sync_only: "자동 실행(미리보기 후 확인 생략)은 sync·rm 배치에만 있습니다 — scan 은 확인 단계가 없습니다",
  // rm 배치의 자동 실행은 켤 때 「되돌릴 수 없음」 동의를 본문에 실어야 한다(2026-10-21 — 체크가 없는 옛 포탈 탭·스크립트를 막는다).
  batch_rm_auto_confirm_ack_required: "rm 배치의 자동 실행을 켜려면 「사람 확인 없이 삭제됨」 동의가 필요합니다 — 화면을 새로고침한 뒤 경고를 읽고 동의 체크를 켜세요",
  auto_confirm_not_privileged: "자동 실행을 켠 관리자가 지금 특권 실행 목록에 없어 자동 실행이 보류됐습니다 — 미리보기를 보고 「배치 확인」을 눌러 주세요",
  auto_confirm_not_admin: "자동 실행을 켠 계정이 지금 관리자가 아니거나 비활성이라 자동 실행이 보류됐습니다 — 미리보기를 보고 「배치 확인」을 눌러 주세요",
  auto_confirm_privileged_disabled: "이 사이트의 특권(root) 실행이 꺼져 있어 자동 실행이 보류됐습니다 — 배치는 root 로 실행되므로 특권 실행을 다시 켜기 전에는 「배치 확인」을 눌러도 항목이 실행되지 않을 수 있습니다",
  // 배치 미리보기 생략(2026-12-09 dms-k8s 이식 — skip_preview·routes_batches): 켜기 거부와 보류 사유. 보류 중에는 위 auto_confirm_* 사유도
  // 재사용한다(생략 hold 가 자동 확인 보류를 물려받는다).
  batch_skip_preview_requires_auto_confirm: "미리보기 없이 실행은 「미리보기 후 자동 실행」을 켠 배치에서만 쓸 수 있습니다 — 자동 실행도 함께 켜세요",
  skip_preview_sync_rm_only: "미리보기 없이 실행은 sync·rm 배치만 지원합니다 — scan 은 원래 미리보기가 없습니다",
  batch_skip_preview_ack_required: "미리보기 없이 삭제(rm·미러 삭제)하려면 「미리보기·확인 없이 되돌릴 수 없음」 동의가 필요합니다 — 화면을 새로고침한 뒤 경고를 읽고 동의 체크를 켜세요",
  skip_preview_without_auto_confirm: "미리보기 생략과 자동 실행을 켠 사람이 맞지 않아 미리보기를 거칩니다 — 「미리보기 생략 끄기」 뒤 실행 설정에서 다시 켜 주세요",
  skip_preview_off: "미리보기 생략이 꺼져 있습니다",
  // ssc 고유(요청자 자격 단계 — privileged.batch_requester_problem, 스케줄 arm_problem 과 같은 술어): 자격을 잃은 요청자의 배치 자식은
  // 조용히 비 root(요청자 LDAP 신원)로 계획되므로 생략하지 않고 미리보기로 권한 문제를 먼저 드러낸다.
  skip_preview_requester_not_privileged: "배치 요청자(실행 신원)가 지금 root 자격이 없어, 자식이 요청자 LDAP 신원으로 돕니다 — 이번 회차는 미리보기를 거칩니다",
  // ssc 고유(스토리지 경로 바인딩 — batches.skip_preview_binding): auto_confirm_hold 의 사유라 생략 hold 도 물려받는다(자동 확인도 보류).
  auto_confirm_storage_changed: "미리보기 생략을 켠 뒤 스토리지 경로가 바뀌었습니다 — 미리보기를 거치고 사람의 「배치 확인」을 기다립니다(미리보기 생략을 끄고 다시 켜면 지금 경로로 묶입니다)",
  // ssc 고유: 생략 배치의 항목 추가·수정·교체가 바인딩 밖 스토리지를 가리키면 422.
  batch_skip_preview_storage_mismatch: "미리보기 생략이 켜진 배치는 생략을 켤 때의 스토리지만 쓸 수 있습니다 — 미리보기 생략을 끄고 바꾼 뒤 다시 켜세요",
  // 실행 설정 저장의 읽은 값 대조(BatchesRepository.update_execution_settings expect): 화면을 연 뒤 자동 실행·생략·옵션이 바뀌었다.
  batch_settings_changed: "그 사이 이 배치의 자동 실행·미리보기 생략·연산 옵션이 바뀌어 저장하지 않았습니다 — 화면을 새로고침해 지금 설정을 확인한 뒤 다시 저장하세요",
  // 배치 스케줄러(2026-11-16 — batch_scheduler·routes_batch_schedules): 라우트 거부와 회차 결과(건너뜀·놓침·일시정지) 사유.
  invalid_batch_schedule: "실행 주기 설정이 올바르지 않습니다 — 매일·매주(요일 1개 이상)·매월(1~31일)·N시간마다(1·2·3·4·6·8·12) 중 하나와 시각(KST)을 다시 고르세요",
  batch_schedule_not_found: "배치 스케줄을 찾을 수 없습니다 — 그 사이 삭제됐거나 배치와 함께 지워졌습니다(새로고침)",
  batch_schedule_exists: "이 배치에는 이미 스케줄이 있습니다 — 배치당 하나만 둘 수 있으니 기존 스케줄을 수정하세요",
  batch_schedule_ack_required: "삭제가 따르는 배치(rm·delete 를 켠 sync)의 스케줄은 「되돌릴 수 없음」 동의가 필요합니다 — 화면을 새로고침한 뒤 경고를 읽고 동의 체크를 켜세요",
  batch_schedule_unsupported_operation: "scan·sync·rm 배치만 스케줄로 실행할 수 있습니다 — 이 배치의 연산은 스케줄을 지원하지 않습니다",
  batch_schedule_drain: "컨트롤 상태가 drain(신규 실행 중단)이라 이번 회차를 건너뛰었습니다 — 다음 시각에 다시 판정합니다",
  batch_schedule_missed: "예정 시각을 크게 넘겨(컨트롤러 중단 등) 이번 회차를 놓쳤습니다 — 밀린 회차는 몰아서 실행하지 않고 다음 시각부터 이어집니다",
  batch_schedule_privileged_disabled: "이 사이트의 특권(root) 실행이 꺼져 있어 이번 회차를 건너뛰었습니다 — 배치는 root 로 실행되므로 특권 실행이 다시 켜지면 다음 시각부터 이어집니다",
  batch_schedule_owner_not_privileged: "스케줄을 켠 관리자가 지금 특권 실행 자격이 없거나 비활성이라 스케줄이 일시정지됐습니다 — 자격 있는 관리자가 다시 켜면 그 사람이 새 주체가 됩니다",
  batch_schedule_requester_not_privileged: "배치를 만든 관리자(자식 작업의 실행 신원)가 지금 특권 실행 자격이 없거나 비활성이거나, 배치가 로그인 세션으로 만들어지지 않았습니다 — 스케줄로 돌릴 수 없어 자격 있는 관리자가 배치를 새로 만들어야 합니다",
  batch_schedule_empty: "배치에 항목이 없어 이번 회차를 건너뛰었습니다 — 항목을 추가하면 다음 시각부터 실행됩니다",
  batch_schedule_batch_changed: "동의한 뒤 배치 내용(항목·옵션·실행 신원·실행 확인 방식(자동 실행·미리보기 생략)) 또는 항목이 가리키는 스토리지의 경로(마운트·관리 루트)가 바뀌어 삭제가 따르는 스케줄이 일시정지됐습니다 — 바뀐 내용을 검토하고 다시 켜면서 동의하세요",
  batch_schedule_storage_changed: "스케줄을 켠 뒤 배치 항목이 가리키는 스토리지의 경로(마운트·관리 루트)가 바뀌어 스케줄이 일시정지됐습니다 — 켠 사람이 본 경로가 아니므로, 스토리지 설정을 확인하고 다시 켜세요",
  batch_schedule_batch_running: "배치가 아직 실행(또는 미리보기) 중이라 이번 회차를 건너뛰었습니다 — 끝나면 다음 시각부터 다시 실행합니다",
  batch_schedule_awaiting_confirm: "배치가 확인 대기 중이라 이번 회차를 건너뛰었습니다 — 배치 상세에서 미리보기를 보고 「배치 확인」을 눌러 주세요(확인하지 않으면 미리보기 만료 시간(사이트 설정, 기본 24시간)이 지나 실패로 집계됩니다)",
  batch_schedule_batch_cancelling: "배치가 취소 중이라 이번 회차를 건너뛰었습니다 — 취소가 끝나면 다음 시각부터 다시 실행합니다(멈추려면 스케줄을 끄세요)",
  batch_schedule_batch_paused: "배치가 일시중단돼 있어 이번 회차를 건너뛰었습니다 — 배치 상세에서 재시작하거나 취소하면 끝난 뒤 시각부터 다시 실행합니다",
  batch_schedule_batch_unreadable: "배치의 옵션이나 항목 기록을 읽을 수 없어(손상된 데이터) 스케줄이 일시정지됐습니다 — 배치 상세에서 항목을 확인하고, 고칠 수 없으면 배치를 새로 만들어 스케줄을 다시 거세요",
  mail_relay_token_required: "릴레이 주소를 바꾸려면 인증 키도 함께 다시 입력해야 합니다(저장된 키가 새 주소로 새지 않게)",
  storage_not_ready: "스토리지가 준비되지 않았습니다",
  missing_storage: "스토리지를 선택하세요",
  missing_source_storage: "소스 스토리지를 선택하세요",
  missing_destination_storage: "목적지 스토리지를 선택하세요",
  sync_destination_inside_source: "목적지가 소스와 같거나 그 하위 경로일 수 없습니다(스토리지 경로를 붙인 실제 경로 기준)",
  invalid_owner_username: "사용자명이 올바르지 않습니다",
  invalid_operation: "지원하지 않는 연산입니다",
  // 슬라이스 24 파괴적 경로 fail-closed. reasonCodes.json 과 같은 커밋 -- 양방향
  // 계약(reasonCodes.test.ts / test_reason_codes_coverage.py) 조건이다.
  unknown_tool: "허용되지 않은 도구입니다 — 관리자에게 문의하세요",
  storage_missing_at_step: "잡 진행 중 스토리지 정의가 사라졌습니다 — 관리자에게 문의하세요",
  identity_missing_at_step: "잡의 실행 신원(uid/gid/보조 그룹)이 없거나 올바르지 않습니다 — 관리자에게 문의하세요",
  privilege_not_requested: "root 로 계획됐지만 요청에 root 실행 근거가 없어 실행 전에 중단했습니다 — 규칙 변경 전에 계획된 잡일 수 있습니다. 필요하면 'root 권한으로 실행'을 명시해 다시 신청하세요",
  identity_root_without_privilege: "디렉터리가 이 사용자에게 uid 0 을 줍니다 — root 실행은 특권 요청자만 가능합니다",
  // 보조 그룹 인정(2026-10-07, identity.resolve_job_identity·check_chown_group). reasonCodes.json 과 같은 커밋.
  identity_root_group_without_privilege: "실행 계정의 LDAP 주 그룹이 root(gid 0)라 root 가 아닌 실행을 할 수 없습니다 — 관리자에게 문의하세요",
  // 허용 집합은 '소속' 이 아니라 '이 작업에 적용된' 그룹이다(identity.check_chown_group: 주 gid ∪ 스냅숏의 적용 목록) --
  // 운영자가 기능을 껐거나(disabled) 그룹이 256개를 넘으면(over_limit) 실제 멤버여도 주 그룹만 통과한다(2026-10-08 리뷰).
  chown_group_not_member: "chown 의 그룹(gid)이 이 작업에 적용된 그룹이 아닙니다 — 실행 계정의 주 그룹 또는 작업 계획 시점에 이 작업에 실제로 적용된 LDAP 보조 그룹의 gid 만 지정할 수 있습니다(프로젝트 그룹 소유로 남기려면 그 그룹에 속한 계정으로 uid:<프로젝트 gid>). 보조 그룹이 적용되지 않은 경우(운영자가 기능을 꺼 두었거나 그룹이 256개를 넘음)에는 주 그룹만 가능합니다 — 관리자에게 확인하세요",
  // 보조 그룹 적용 지점(2026-10-07): preflight·워커 셸의 그룹 자기검증 마커(execution_manifests PREFLIGHT_REASONS·
  // EXECUTION_REASONS)와 stepper 의 제출 직전·큐 대기 LDAP 재확인. reasonCodes.json 과 같은 커밋.
  identity_groups_not_applied: "작업 컨테이너의 그룹이 계획된 보조 그룹과 일치하지 않아 중단했습니다(클러스터 정책이 그룹을 바꾸거나 무시함, 또는 작업 컨테이너의 그룹 물질화 실패·값 변조) — 관리자에게 문의하세요",
  identity_changed_at_step: "작업을 계획한 뒤 실행 계정의 LDAP 정보(uid·주 그룹 또는 보조 그룹 소속)가 바뀌어 실행 전에 중단했습니다 — 다시 신청하세요(새로 들어간 그룹도 다시 신청해야 반영됩니다)",
  cancel_failed: "취소에 실패했습니다 — 실행 중인 작업을 종료하지 못했습니다",
  batch_not_cancelable: "취소할 수 없는 상태의 배치입니다",
  // 남의 요청에도 쓰이는 404 라 「삭제됐거나 볼 수 없는」 둘 다 말한다 — 두 경우 문구가 같아 존재 오라클이 없다.
  request_not_found: "요청을 찾을 수 없습니다 — 삭제됐거나 볼 수 없는 요청입니다",
  cancelled_by_user: "사용자가 취소했습니다",
  cancelled_by_batch: "배치 취소로 종료되었습니다",
  // 배치 일시중단·재시작(2026-12-12). stopped_by_batch_pause 는 자식 요청·잡의 사유(DB 상태는 Cancelled, 화면은 「Stopped」).
  stopped_by_batch_pause: "배치를 일시중단해 멈췄습니다",
  batch_not_pausable: "일시중단할 수 없는 상태의 배치입니다 — 미리보기·확인 대기·실행 중인 배치만 가능합니다(새로고침 후 확인)",
  batch_not_resumable: "재시작할 수 없는 상태의 배치입니다 — 일시중단된 배치만 가능합니다(새로고침 후 확인)",
  batch_pausing: "일시중단으로 멈춘 작업이 아직 다 꺼지지 않았습니다 — 잠시 뒤 다시 시도하세요",
  batch_paused: "일시중단된 배치입니다 — 먼저 「재시작」하거나 취소하세요. 실패·선택 항목 재실행은 배치가 끝난 뒤에 할 수 있습니다",
  scan_path_exists: "이미 등록된 경로입니다",
  scan_path_not_found: "등록된 경로를 찾을 수 없습니다",
  no_covering_scan: "아직 이 경로를 커버하는 scan 결과가 없습니다",
  scan_report_too_large: "scan 리포트가 너무 커서 통계를 읽을 수 없습니다 — 관리자에게 문의하세요",
  // 요청 단위 scan-stats(항목별 데이터 온도). reasonCodes.json 과 같은 커밋 --
  // 양방향 계약(reasonCodes.test.ts / test_reason_codes_coverage.py) 조건이다.
  no_scan_report: "이 요청의 scan 리포트가 없습니다",
  account_not_found: "계정을 찾을 수 없습니다",
  invalid_role: "역할 값이 올바르지 않습니다",
  cannot_lock_self: "자기 계정의 역할 변경·비활성화는 할 수 없습니다",
  // 계정 위생(슬라이스 19) 안전장치 3종. reasonCodes.json 과 함께 갱신해야 양방향
  // 커버리지 테스트가 초록이다.
  cannot_delete_self: "자기 계정은 삭제할 수 없습니다",
  last_active_admin: "마지막 관리자는 삭제할 수 없습니다",
  account_has_active_requests: "진행 중인 요청이나 일시중단된 배치가 있어 삭제할 수 없습니다",
  // 인그레스/프록시가 만든 401(백엔드까지 못 간 경우)은 본문이 JSON이 아니라서
  // detail을 못 읽는다 -- request()가 이때 http_401을 합성한다.
  http_401: "인증이 필요합니다",
  http_500: "서버 오류가 발생했습니다",
  http_503: "서비스를 일시적으로 사용할 수 없습니다",
  build_node_not_set: "빌드 노드가 지정되지 않았습니다 — 컨트롤 상태에서 먼저 지정하세요",
  build_in_progress: "이미 진행 중인 빌드가 있습니다",
  unknown_image: "빌드할 이미지를 선택해 주세요",
  // 로컬 소스 빌드(슬라이스 33) 검증·프로브 4종. reasonCodes.json 과 같은 커밋.
  build_source_not_set: "빌드 소스 경로가 지정되지 않았습니다 — 컨트롤 상태에서 먼저 지정하세요",
  invalid_source_path: "소스 경로 형식이 올바르지 않습니다 — '/'로 시작하는 절대 경로여야 합니다",
  invalid_build_tag: "태그 형식이 올바르지 않습니다 — 영숫자로 시작하는 64자 이하(영숫자·._-)여야 합니다",
  build_source_unavailable: "빌드 노드의 소스 경로에서 DMS 저장소를 찾을 수 없습니다 — 경로와 노드 마운트를 확인하세요(경로는 로그에 있습니다)",
  build_node_report_stale: "빌드 노드의 에이전트 리포트가 오래되었습니다 — 노드가 내려갔을 수 있습니다",
  build_not_found: "빌드를 찾을 수 없습니다",
  build_not_deletable: "진행 중인 빌드는 삭제할 수 없습니다 — 종료된 뒤에 삭제하세요",
  // 레지스트리 이미지 관리(슬라이스 34). reasonCodes.json 과 같은 커밋.
  unknown_registry_repo: "알 수 없는 이미지 저장소입니다",
  registry_tag_in_use: "지금 배포돼 사용 중인 태그는 삭제할 수 없습니다",
  // 2026-12-12 부터 배포가 digest 로 고정돼, 같은 digest 를 가리키는 「사용 중인 태그」가 남아 있지 않아도 이 사유가 난다.
  registry_digest_in_use: "이 태그의 이미지(digest)를 지금 배포본이 쓰고 있습니다 — 레지스트리는 이미지 단위로 지워 배포본이 쓰는 이미지까지 사라지므로 삭제하지 않았습니다",
  registry_tag_not_found: "레지스트리에서 해당 태그를 찾을 수 없습니다",
  registry_delete_disabled: "레지스트리 삭제가 비활성화되어 있습니다 — 레지스트리에 삭제를 활성화하세요",
  registry_error: "레지스트리 응답에 문제가 있습니다 — 잠시 후 다시 시도하세요",
  registry_usage_unknown: "지금 쓰고 있는 이미지를 확인하지 못해 지우지 않았습니다 — 잠시 후 다시 시도하세요",
  build_failed: "빌드가 실패했습니다 — 로그를 확인하세요",
  submit_failed: "빌드 파드를 만들지 못했습니다",
  // 빌드 폴링과 잡 로그 조회 409(슬라이스 25 재사용)가 같은 코드를 낸다 --
  // 공유 코드의 문구는 문맥 중립이어야 한다("빌드" 금지, §2.2).
  poll_failed: "상태를 확인하지 못했습니다",
  unknown_build_node: "등록된 에이전트 노드 중에서 선택해 주세요",
  build_timeout: "빌드가 제한 시간을 넘겨 중단되었습니다",
  // 슬라이스 21 빌드 프리플라이트/회수 세분화. reasonCodes.json 과 같은 커밋 --
  // 양방향 계약(reasonCodes.test.ts / test_reason_codes_coverage.py) 조건이다.
  build_stuck_pending: "빌드 파드가 스케줄되지 못한 채 제한 시간을 넘겼습니다 — 빌드 노드 상태·여유를 확인하세요",
  // 소스 경로 오타의 부모가 읽기 전용(예: ro NFS)이면 hostPath 자동 생성이 실패해
  // 프로브가 못 뜨고 여기로 접힌다(실측: mkdir read-only file system) -- 문구가 그
  // 경우를 함께 가리켜야 운영자가 컨트롤 상태를 의심할 수 있다.
  build_preflight_timeout: "빌드 적합성 확인이 제한 시간을 넘겼습니다 — 빌드 노드가 내려갔거나, 프로브가 스케줄되지 못했거나, 소스 경로 마운트가 실패했을 수 있습니다(컨트롤 상태의 경로 확인)",
  build_preflight_failed: "빌드 적합성 확인에 실패했습니다 — 로그를 확인하세요",
  build_node_no_egress: "빌드 노드에서 인터넷으로 나갈 수 없습니다 — 운영자가 인터넷을 아직 열지 않았을 수 있습니다",
  // 이 둘은 목록의 「사유」 열에서 그대로 읽히는 문구다 — 상세·로그로 한 번 더
  // 들어가지 않고도 **무엇을 하면 되는지**까지 말한다(실측 수치는 로그에 남는다:
  // build_manifests.py 프로브가 unreachable_registry=/avail_bytes= 를 찍는다).
  build_registry_unreachable: "빌드 노드에서 이미지 레지스트리에 연결할 수 없습니다 — 레지스트리 주소·포트와 노드 방화벽을 확인하세요(대상은 로그에 있습니다)",
  build_node_disk_low: "빌드 노드의 디스크 여유가 부족합니다 — 노드의 옛 이미지·임시 파일을 정리하거나 빌드 노드를 바꾸세요(여유/필요 바이트는 로그에 있습니다)",
  invalid_build_ref: "빌드 참조가 올바르지 않습니다 — 관리자에게 문의하세요",
  rollout_in_progress: "이미 진행 중인 롤아웃이 있습니다",
  patch_failed: "워크로드 패치에 실패했습니다 — 컨트롤러 RBAC/로그를 확인하세요",
  observe_failed: "워크로드 상태를 읽지 못했습니다",
  rollout_failed: "롤아웃이 실패했습니다",
  rollout_timeout: "롤아웃이 제한 시간을 넘겨 실패했습니다",
  rollout_aborted: "앞 컴포넌트 실패로 롤아웃이 중단되었습니다",
  workload_not_found: "대상 워크로드를 찾을 수 없습니다",
  // 두 곳에서 난다: 롤아웃 컨트롤러가 모르는 component 행을 만났을 때(내부 오류)와
  // 릴리스 제출 폼이 빈 선택/중복 선택을 보냈을 때 -- 양쪽에서 읽히는 문구를 쓴다.
  unknown_component: "알 수 없는 컴포넌트이거나 중복 선택입니다",
  unknown_tag: "레지스트리에 없는 태그입니다",
  // 같은 태그 재배포(2026-12-12 -- 옛 same_tag 거부를 대신한다): 릴리스를 digest 로 고정하므로 digest 를 못 읽으면 거부한다.
  release_digest_unavailable: "레지스트리에서 이 태그의 이미지 정보(digest)를 읽지 못해 배포하지 않았습니다 — 지금 배포된 것과 같은 태그이거나, 배포된 태그를 확인하지 못한 경우입니다. 레지스트리 상태를 확인하고 다시 시도하세요",
  // 프론트 전용 코드다(tag_unverified 와 같은 관례) -- 제출 202 응답의 unpinned 목록(digest 를 못 읽어 태그만으로 낸 컴포넌트)을 말한다.
  release_unpinned: "레지스트리에서 이미지 정보(digest)를 읽지 못해 태그만으로 배포합니다 — 레지스트리가 회복되면 같은 태그를 다시 배포해 이미지를 고정하세요",
  release_tag_building: "이 태그를 지금 빌드하고 있습니다 — 빌드가 끝난 뒤 다시 배포하세요(지금 고정하면 옛 이미지가 배포됩니다)",
  // 프론트 전용 코드다 -- 백엔드는 이걸 detail로 내지 않고 targets 응답의
  // registry_ok=false 로만 알린다(태그 목록은 빈 배열이 되고 존재 검증이 꺼진다).
  // 그래도 문구를 여기에 두는 이유: 화면이 한국어를 하드코딩하지 않는다는 규칙을
  // 릴리스 화면만 예외로 두면 문구가 두 곳으로 갈라진다.
  registry_unreachable: "레지스트리에 연결할 수 없어 태그 목록이 비어 있습니다 — 레지스트리 주소(DMS_BUILD_REGISTRY)·네트워크를 확인하세요 (리포가 아직 없는 신규 사이트는 이 오류가 아니라 빈 목록으로 보입니다)",
  // 프론트 전용 코드다(registry_unreachable 과 같은 관례) -- 백엔드는 detail 이
  // 아니라 제출 202 응답의 tag_verified:false 필드로 알린다(슬라이스 28).
  tag_unverified: "레지스트리가 응답하지 않아 태그 존재를 확인하지 못한 채 접수되었습니다 — 태그가 틀리면 ImagePullBackOff 로 드러납니다",
  // 아티팩트 base 설정(슬라이스 18). 정규화 3종 + 즉석 검증 3종 + 잠금 1종 --
  // reasonCodes.json 과 함께 갱신해야 양방향 커버리지 테스트가 초록이다.
  artifact_base_not_absolute: "아티팩트 경로는 절대 경로여야 합니다",
  artifact_base_traversal: "아티팩트 경로에 .. 세그먼트를 쓸 수 없습니다",
  artifact_base_scheme_in_path: "경로 중간에 file:// 를 쓸 수 없습니다",
  artifact_base_missing: "경로가 존재하지 않습니다",
  artifact_base_not_directory: "경로가 디렉터리가 아닙니다",
  artifact_base_not_writable: "경로에 쓸 수 없습니다",
  artifact_base_locked: "잡 이력이 있어 아티팩트 경로를 바꿀 수 없습니다",
  artifact_base_outside_allowlist: "허용된 공유 FS 경로(DMS_ARTIFACT_BASE_ALLOWED_PREFIXES) 밖입니다",
  artifact_base_not_owned: "아티팩트 경로의 소유자가 제어면 프로세스(root)가 아닙니다 — chown root:root",
  artifact_base_world_writable: "아티팩트 경로가 world-writable 입니다 — chmod 755 (요청자가 잡 디렉터리를 바꿔치기할 수 있음)",
  // 보조 그룹(2026-10-07 D6): 잡이 LDAP 보조 그룹을 달고 돌므로 g+w·ACL 쓰기 항목은 world-writable 과
  // 같은 위험이다(gid 와 무관 -- 보조 gid 0 도 인정). 3홉 검증·저장, 그리고 그룹이 실린 잡의 preflight(base 를 실행
  // 계정이 쓸 수 있음 -- NFSv4/GPFS ACL 포함)에서 나온다. 어느 쪽이든 고칠 사람은 관리자라 처방을 관리자 몫으로 적는다.
  artifact_base_group_writable: "아티팩트 경로(base)에 그룹 쓰기 권한(또는 ACL 쓰기 항목·기본 ACL)이 있어 작업 계정이 쓸 수 있습니다 — 관리자: chmod g-w, setfacl -b -k (root:root 755 또는 711)",
  // API 파드 자체 점검(2026-11-23 사고 — dms-api 가 CephFS 미마운트 노드에 떠 아티팩트를 못 읽었는데 「없음」으로만
  // 보였다). unavailable 은 아티팩트·리포트 읽기 응답(503)의 공개 코드 — base 수준 점검(모든 잡에 공통)으로만 판정한다.
  // 나머지 셋은 점검 사유(관리 화면·이벤트)다.
  artifact_base_unavailable: "작업 기록이 저장된 공유 스토리지에 지금 접근할 수 없습니다 — 잠시 뒤 다시 시도하고, 계속되면 관리자에게 문의하세요",
  artifact_base_unreadable: "경로를 읽을 수 없습니다(입출력 오류·끊긴 마운트)",
  artifact_base_check_timeout: "경로 점검이 10초 안에 끝나지 않았습니다 — 마운트가 멈췄을 수 있습니다",
  artifact_base_jobs_missing: "최근 작업의 기록 디렉터리가 이 경로에 없습니다 — 이 노드에 공유 스토리지가 마운트되지 않았을 수 있습니다",
  // 빌드 실패 세분화(슬라이스 21 잔여). 지금까지 전부 build_failed 로 뭉개져
  // 운영자가 로그 단절만 보고 OOM 을 추측해야 했다 — 대응이 서로 다르다.
  build_oom_killed: "빌드가 메모리 한도를 넘어 종료됐습니다 — 빌드 봉투를 늘리거나 빌드를 줄이세요",
  // 빌드 노드 프록시(2026-09-08): 컨트롤 상태 저장 검증 2종 + 프리플라이트 사유 1종.
  invalid_proxy_url: "프록시 주소는 http(s)://호스트[:포트] 형식이어야 합니다 — 사용자명·비밀번호·경로는 넣을 수 없습니다",
  invalid_no_proxy: "프록시 제외 목록은 쉼표로 구분한 호스트·도메인·IP·CIDR 이어야 합니다",
  build_proxy_unreachable: "빌드 노드에서 프록시에 연결할 수 없습니다 — 컨트롤 상태의 프록시 주소와 노드→프록시 경로를 확인하세요",
  // 사내 프록시 CA(2026-09-09)
  invalid_proxy_ca_path: "프록시 CA 경로는 빌드 노드 위 PEM 파일의 절대 경로여야 합니다",
  build_proxy_ca_missing: "빌드 노드에서 프록시 CA 파일을 읽을 수 없거나 PEM 이 아닙니다 — 컨트롤 상태의 CA 경로와 파일을 확인하세요",
  build_proxy_tls_failed: "프록시 너머 TLS 검증에 실패했습니다 — 가로채기 프록시의 CA 가 맞는지(컨트롤 상태의 프록시 CA 경로) 확인하세요",
  build_evicted: "빌드가 노드에서 축출됐습니다 — 빌드 노드의 디스크·메모리를 확인하세요",
  // 작업(요청) 선택 삭제(2026-10-08). 앞 다섯은 POST /api/admin/requests:delete 의 **부분 성공 본문** skipped 사유
  // (items:rerun 관례 — 전체 실패가 아니다), 다음 하나는 422, purge_* 와 artifact_dir_unexpected 는 정리 상태(GET
  // /api/admin/request-purges 의 last_error) — 컨트롤러 request-purge 루프가 낸다. reasonCodes.json 과 같은 커밋.
  // request_recently_finished 에 숫자를 쓰지 않는다 — 조용한 창은 DMS_REQUEST_DELETE_QUIET_SECONDS 로 바뀐다.
  // batch_child_not_deletable 은 「배치 화면에서 관리」로 보내지 않는다 — 배치 화면의 「배치 삭제」는 배치 기록만 지우고
  // 작업은 남긴다. 배치의 작업은 전체 작업에서 **배치 단위**로 지운다(2026-10-10, request_purges.delete_batch — 배치
  // 기록만 지워진 묶음도 배치 칸 「기록 없음 xxxxxxxxxxxx」 묶음으로 배치 단위 삭제된다). 배치 단위 삭제(본문 batches)의
  // skipped_batches 사유는
  // batch_* 넷과 위 자식 사유(request_*)를 재사용한다 — 자식 사유엔 화면이 「배치 X: …(작업 abc…)」를 붙인다.
  request_not_deletable: "끝나지 않은 작업은 삭제할 수 없습니다 — 끝난 뒤에 삭제하세요(필요하면 상세에서 먼저 취소)",
  request_job_active: "요청은 끝났지만 아직 끝나지 않은 잡이 있어 삭제할 수 없습니다 — 잠시 뒤 다시 시도하세요",
  request_recently_finished: "방금 끝난 작업입니다 — 잠시 뒤에 삭제할 수 있습니다",
  batch_child_not_deletable: "배치 항목의 작업은 개별 삭제할 수 없습니다 — 배치 단위로 선택해 삭제하세요",
  request_delete_failed: "삭제 중 오류가 나 이 작업은 지우지 못했습니다(변경 없음) — 다시 시도하세요",
  delete_selection_too_large: "한 번에 200개까지 삭제할 수 있습니다",
  // 상한 숫자는 문구에 박지 않는다(2026-11-19 -- 상한은 설정 DMS_BATCH_DELETE_MAX_CHILDREN 이라 사이트마다 다르다). 숫자는 서버가
  // 거부 줄·미리보기·정리 현황에 싣는 limit·count 로 lib/deleteLimits.ts blockText 가 끼운다(「삭제 불가 — 작업 N개가 한 번에
  // 지울 수 있는 상한 M개를 넘습니다」). 아래는 숫자를 모를 때(옛 서버)의 정적 대체 문구다.
  batch_delete_too_large: "작업 수가 배치 단위 삭제 상한을 넘는 배치는 삭제할 수 없습니다 — 상한은 삭제 화면에 보입니다",
  // 항목 상한 초과(2026-11-19 사유를 갈랐다 -- 큰 CSV 배치를 일찍 취소하면 작업은 적고 항목만 많다).
  batch_delete_too_many_items: "항목 수가 배치 단위 삭제 상한을 넘는 배치는 삭제할 수 없습니다 — 상한은 삭제 화면에 보입니다",
  // 호출당 작업 합 예산(서버 MAX_DELETE_CALL_CHILDREN) -- 넘는 배치는 그 호출에서 시도하지 않았다(변경 없음). 숫자는 포매터.
  batch_delete_call_budget: "한 번에 지울 수 있는 작업 합계를 넘어 이 배치는 이번에 지우지 않았습니다(변경 없음) — 다시 삭제하세요",
  // 백그라운드 배치 단위 삭제 중(2026-11-19, 묘비 Deleting) -- 그 배치를 바꾸는 요청은 409.
  batch_deleting: "배치를 삭제하는 중입니다 — 끝나면 배치가 사라집니다(되돌릴 수 없음). 그동안 실행·항목·스케줄을 바꿀 수 없습니다",
  batch_changed: "확인 창을 연 뒤 배치의 작업이 바뀌었습니다(재실행 등) — 목록을 다시 보고 다시 시도하세요",
  batch_delete_failed: "삭제 중 오류가 나 이 배치는 지우지 못했습니다(변경 없음) — 다시 시도하세요",
  delete_batch_selection_too_large: "한 번에 배치 10개까지 삭제할 수 있습니다",
  // 배치 단위 삭제에서 자식을 **다른** 배치의 항목이 가리킨다(비정상 DB). batch_child_not_deletable(「배치 단위로 선택해
  // 삭제하세요」)은 이미 배치 단위로 고른 사람에게 같은 말을 돌려줬다(2026-10-11 검증 지적) -- 처방(그 배치 먼저)을 말한다.
  // 그 배치를 같은 호출에서 함께 골랐으면 서버가 그 배치를 지운 뒤 이 배치를 한 번 더 시도한다(routes_request_purge) --
  // 그래서 이 사유가 보이는 것은 그 배치를 고르지 않았거나 그 배치도 지워지지 않은 경우다.
  batch_child_shared: "이 배치의 작업을 다른 배치의 항목도 가리키고 있어 삭제할 수 없습니다(비정상 데이터) — 그 항목을 가진 배치를 먼저(또는 함께 골라) 삭제해야 합니다",
  // 사용량 분석 「미등록 스토리지 기록 정리」(2026-10-12, POST /api/admin/usage/unregistered-storages:purge). storage_registered 는
  // 409(빠른 거절)이자 회차 안의 항목 사유(정리 대상을 고른 뒤 같은 이름으로 다시 등록됨 -- 트랜잭션 안 재판정). 나머지 둘은
  // 부분 성공 본문의 skipped 사유. 같은 회차의 다른 사유는 작업 삭제(request_*·batch_*)를 그대로 쓴다.
  storage_registered: "이 스토리지는 지금 등록돼 있어 여기서 기록을 정리하지 않습니다 — 등록된 스토리지의 기록은 전체 작업에서 지우세요",
  storage_history_mismatch: "이 스토리지의 scan 이 아닌 작업이 섞여 있어 건너뛰었습니다 — 전체 작업에서 확인한 뒤 지우세요",
  storage_history_batch_mixed: "다른 스토리지 항목이나 다른 작업이 섞인 배치라 배치째 지우지 않았습니다 — 배치 상세에서 확인한 뒤 전체 작업에서 배치 단위로 지우세요",
  // root 실행 자격 부여(2026-10-12, PUT /api/admin/accounts/{u}/root -- 계정 화면). 자격은 관리자 사이의 경계라 이미 root
  // 자격이 있는 세션 관리자만 줄 수 있다. env 목록(DMS_PRIVILEGED_REQUESTERS) 이름은 배포 설정으로만 바뀐다.
  root_grant_privileged_only: "root 실행 자격은 이미 root 실행 자격이 있는 관리자만 주거나 뺄 수 있습니다",
  root_grant_config_managed: "이 계정의 root 실행 자격은 배포 설정(DMS_PRIVILEGED_REQUESTERS)으로 정해져 화면에서 바꿀 수 없습니다",
  root_grant_requires_admin: "root 실행 자격은 관리자(admin) 역할 계정에만 줄 수 있습니다 — 먼저 역할을 admin 으로 바꾸세요",
  root_grant_reserved_name: "이 이름은 공유 토큰이 쓰는 이름이라 root 실행 자격을 줄 수 없습니다",
  // 배치 취소 중(Cancelling, 2026-10-16): 항목 추가·재실행은 취소가 끝난 뒤에(취소 중엔 그 항목이 돌지 않는다).
  batch_cancelling: "배치를 취소하는 중입니다 — 남은 작업 종료가 끝난 뒤(취소됨) 다시 시도하세요",
  purge_k8s_failed: "남은 파드·잡 정리에 실패했습니다 — 자동으로 다시 시도합니다",
  purge_waiting_pods: "잡 파드가 아직 종료 중입니다 — 종료되면 결과 파일을 정리합니다(오래 걸리면 노드 상태를 확인하세요)",
  purge_base_unavailable: "결과 폴더를 열 수 없습니다 — 결과 폴더 설정·마운트를 확인하세요",
  purge_base_unsafe: "결과 폴더(또는 정리 폴더)의 소유자·권한이 안전하지 않아 정리를 멈췄습니다 — 운영자 확인이 필요합니다",
  artifact_dir_unexpected: "결과 폴더 모양이 예상과 달라 정리하지 않았습니다 — 운영자 확인이 필요합니다",
  purge_detach_failed: "결과 폴더를 정리 폴더로 옮기지 못했습니다 — 자동으로 다시 시도합니다",
  purge_no_node: "결과 파일을 지울 노드가 없습니다 — 에이전트 보고·결과 폴더 마운트를 확인하세요",
  purge_pod_failed: "결과 파일 정리 파드가 실패했거나 파일이 남았습니다 — 자동으로 다시 시도합니다",
  purge_entry_failed: "한 요청의 결과 파일이 지워지지 않고 남았습니다 — 그 요청만 따로 다시 시도합니다(계속되면 정리 폴더의 그 항목을 확인하세요)",
  purge_pod_stuck: "결과 파일 정리 파드가 끝나지 않고 있습니다 — 그 파드의 노드 상태를 확인하세요",
  purge_target_still_present: "삭제한 요청의 기록이 DB 에 다시 있어 정리를 멈췄습니다 — 운영자 확인이 필요합니다",
  purge_row_invalid: "정리 대기 기록의 내용이 올바르지 않아 정리를 멈췄습니다 — 운영자 확인이 필요합니다",
  purge_failed: "결과 정리 중 예기치 못한 오류가 났습니다 — 자동으로 다시 시도합니다",
};

/** 사유 코드를 사용자에게 보일 문구로. 매핑이 없으면 원시 코드를 그대로 돌려준다
 *  -- 영문 코드라도 보이는 편이 "알 수 없는 오류"보다 진단에 쓸모 있다.
 *  stepper 는 f"{prefix}:{ExecutionError.reason_code}" 형태의 복합 코드를 만들므로
 *  정확 일치 조회만으로는 영원히 매핑되지 않는다 -- 접두를 번역하고 접미를 병기한다. */
export function reasonText(code: string | null | undefined): string {
  if (!code) return "";
  const direct = REASON_MESSAGES[code];
  if (direct) return direct;
  const sep = code.indexOf(":");
  if (sep > 0) {
    const prefix = REASON_MESSAGES[code.slice(0, sep)];
    if (prefix) return `${prefix} (${code.slice(sep + 1)})`;
  }
  return code;
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    credentials: "include",
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    // 파싱은 한 벌이어야 한다 -- 과거 401 전용 분기가 같은 파싱을 복제해
    // 폴백·문구가 구조적으로 갈라질 수 있었다. 비 JSON 본문(인그레스/프록시가
    // 백엔드 앞에서 만든 401 등)은 detail 이 없으므로 http_<status> 를 합성한다.
    let code = `http_${res.status}`;
    try {
      const detail = (await res.json()).detail;
      code = typeof detail === "string" ? detail : `http_${res.status}`;
    } catch { /* noop */ }
    // dms:unauthorized 는 401 전용 계약이다 -- AuthContext 가 me 쿼리를 무효화하는
    // 소비자라, 403 등에서도 발화하면 권한 없는 화면마다 로그인으로 튕긴다.
    if (res.status === 401) window.dispatchEvent(new CustomEvent("dms:unauthorized"));
    throw new ApiError(res.status, code, reasonText(code));
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export const apiGet = <T>(path: string) => request<T>("GET", path);
export const apiSend = <T>(method: string, path: string, body?: unknown) =>
  request<T>(method, path, body);
