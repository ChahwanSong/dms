export const REASON_MESSAGES: Record<string, string> = {
  // planner / identity / placement
  identity_denied: "차단 목록에 있는 신원입니다",
  // 은퇴한 사유(2026-10-26 LDAP 정리 -- 이 라인은 k8s 신원 모드 전용이라 서버가 더 내지 않는다). reasonCodes.json 에서 지우지
  // 않는다: 옛 요청·잡 행이 이 코드를 그대로 들고 있어 화면이 원시 코드를 보이지 않게 「이전 버전…」 문구로 남긴다.
  ldap_not_configured: "이전 버전(LDAP 신원)에서 기록된 사유입니다 — 그때 LDAP 이 설정되지 않아 root 가 아닌 작업을 실행할 수 없었습니다. 지금은 모든 작업이 root 로 실행되니 다시 신청하세요",
  ldap_unavailable: "이전 버전(LDAP 신원)에서 기록된 사유입니다 — 그때 LDAP 조회(또는 보조 그룹 재확인)에 실패했습니다. 지금은 LDAP 을 쓰지 않으니 다시 신청하세요",
  ldap_identity_not_found: "이전 버전(LDAP 신원)에서 기록된 사유입니다 — 그때 LDAP 에서 실행 신원 계정을 찾지 못했습니다. 지금은 LDAP 을 쓰지 않으니 다시 신청하세요",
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
  // 점검 파드의 고정 시한(stepper.PREFLIGHT_DEADLINE_SECONDS -- 정책의 미리보기 타임아웃과 무관, 2026-11-04) 초과. 점검 스크립트는
  // 몇 초짜리라 넘겼다면 스토리지·노드 쪽 이상이 먼저다. 점검은 데이터를 바꾸지 않는다.
  preflight_timed_out: "사전 점검이 제한 시간을 넘겼습니다 — 스토리지 응답이 멈췄거나 노드에 이상이 있을 수 있습니다(데이터는 바뀌지 않았습니다). 잠시 뒤 다시 신청하세요",
  execution_recheck_timed_out: "실행 직전 재점검이 제한 시간을 넘겨 실행하지 않았습니다 — 스토리지 응답이 멈췄거나 노드에 이상이 있을 수 있습니다(데이터는 바뀌지 않았습니다)",
  // 실행 관문(stepper._leftover_hold, 2026-12-25): 앞서 취소·실패한 작업의 실행이 30분 넘게 클러스터에 남아 있다(죽은 노드·멈춘 마운트).
  previous_work_still_running: "같은 경로를 쓰던 앞선 작업이 클러스터에서 사라지지 않아 시작하지 않았습니다(데이터는 바뀌지 않았습니다) — 관리자가 남은 작업을 정리한 뒤 다시 신청하세요(어느 작업인지는 진단 이벤트에 있습니다)",
  // preflight 스크립트(execution_manifests._preflight_script)가 찍는 마커 사유 —
  // 스테퍼가 화이트리스트(PREFLIGHT_REASONS)로만 잡 사유로 승격한다. 승격이 없던
  // 동안 이 다섯은 전부 preflight_failed 로 뭉개져 화면에서 구분되지 않았다.
  source_not_readable: "원본 경로를 읽을 수 없습니다 — 경로와 권한을 확인하세요",
  destination_not_directory: "목적지에 이미 파일이 있습니다 — sync 목적지는 디렉토리여야 합니다",
  // 세 문구는 사용자·운영자 공용이다 -- "실행 신원"(운영자 전용 개념) 대신 실행하는 계정으로 쓴다(2026-10-01).
  destination_parent_not_writable: "목적지의 상위 디렉토리가 없거나 작업을 실행하는 계정(요청자 본인 또는 지정된 실행 신원)이 쓸 수 없습니다 — DMS 는 목적지가 이미 있어도 상위 디렉토리 쓰기 권한을 요구합니다(같은 노드 sync 도구 dsync 는 권한이 없으면 아무것도 복사하지 않습니다). root 실행이면 상위 디렉토리가 없다는 뜻입니다 — 먼저 만들어 두세요",
  destination_not_writable: "목적지 디렉토리에 쓸 수 없습니다 — 작업을 실행하는 계정(요청자 본인 또는 지정된 실행 신원)에게 목적지의 쓰기·진입 권한이 없습니다(uid·주 그룹 기준)",
  destination_not_owned: "목적지 디렉토리가 작업을 실행하는 계정(요청자 본인 또는 지정된 실행 신원)의 소유가 아닙니다 — sync 는 목적지 최상위의 소유·권한·시각을 맞추는데 남의 디렉토리에는 그럴 수 없어(dsync 는 부분 복사 뒤 실패) 미리 거부합니다. 그룹 쓰기 권한이 있어도 소유자가 아니면 거부합니다. 본인 소유 디렉토리나 새 경로를 지정하세요",
  artifact_base_not_traversable: "작업 기록(artifact) 저장소에 실행 신원이 들어갈 수 없습니다 — 관리자에게 문의하세요(artifact base 디렉토리에 다른 사용자 실행(x) 권한이 필요합니다: 711 또는 755)",
  parent_not_writable: "대상의 상위 디렉토리에 쓸 수 없습니다",
  // 경로 봉쇄(2026-10-21 rm → 2026-10-28 한 규칙으로 통일): preflight·exec_preflight 와 러너의 재확인(dsync·dscan·drm 런처, nsync rank)이
  // 같은 코드를 낸다. target 은 삭제·PV 스캔 대상 공용이고(2026-10-28 전 잡 이미지의 PV sync 도 이 코드였다) 문구도 넓게 둔다.
  target_path_redirected: "작업 대상 경로에 심볼릭 링크가 있어 작업하지 않았습니다(도구를 시작하기 전에 막았습니다) — 관리 디렉토리·PV 아래 경로의 중간 단계가 링크면 거부합니다. PV 스캔은 대상 자신이 링크여도 거부하고, 삭제는 대상 자신이 링크면 링크만 지웁니다(가리키는 곳은 그대로). 링크를 거치지 않는 경로로 다시 요청하세요",
  source_path_redirected: "원본 경로에 심볼릭 링크가 있어 sync 하지 않았습니다(도구를 시작하기 전에 막았습니다) — 관리 디렉토리·PV 아래 경로의 어느 단계든(원본 자신 포함) 링크면 거부합니다. 링크를 거치지 않는 경로로 다시 요청하세요",
  destination_path_redirected: "목적지 경로에 심볼릭 링크가 있어 sync 하지 않았습니다(도구를 시작하기 전에 막았습니다) — 관리 디렉토리·PV 아래 경로의 어느 단계든(목적지 자신 포함, 아직 없는 목적지는 있는 가장 깊은 상위까지) 링크면 거부합니다. 링크를 거치지 않는 경로로 다시 요청하세요",
  // d192(2026-10-28 dms-ssc 에서 이식): 도구가 0 이 아닌 코드로 끝났을 때 러너가 도구 출력(summary v2)에서 정한 사유
  // (DMS_EXEC_REASON 마커 → execution_manifests.EXECUTION_REASONS ⊇ TOOL_FAILURE_REASONS). 미리보기 실패에도 같은 코드가
  // 붙는다. 「실패 항목」은 결과 화면의 목록이다. 고정 문구라 「나머지는 반영됐습니다」류를 단정하지 않는다(전부 실패해 0개
  // 반영인 실행도 같은 코드다) -- 실제로 반영된 수는 실행 결과와 배너가 말한다. destination_* 도 「멈췄습니다」라 하지 않는다
  // (dsync 는 멈추지 않고 이어 간다).
  sync_items_failed: "일부 항목을 반영하지 못했습니다 — 반영된 수와 실패한 항목·이유는 실행 결과에, 전체 목록은 stdout.log 에 있습니다",
  sync_type_change_refused: "목적지의 비어 있지 않은 디렉토리를 소스의 파일·링크로 바꾸지 않았습니다(삭제 옵션 꺼짐) — 「삭제」를 켜고 다시 실행하면 바뀝니다. 그 디렉토리 안의 목적지 전용 항목도 함께 지워집니다",
  sync_stopped_max_errors: "실패가 허용 한도(nsync 기본 65,000건)에 닿아 중간에 멈췄습니다 — 남은 항목은 시도하지 않았습니다. 실패 원인을 고친 뒤 다시 실행하면 이어서 맞춥니다",
  // 2026-12-09 배치 사유 분석: 괄호의 「이미 반영된 항목은 다시 복사하지 않습니다」는 거짓일 때가 있었다(덜 쓴 파일·수정 시각을 못 맞춘
  // 파일은 다시 복사된다) -- 다시 실행하면 「소스와 다른 항목만」 맞춘다는 사실만 말한다. dsync 의 데이터 쓰기 ENOSPC 는 늘 MPI
  // 중단으로 끝나고(stderr 의 mfu_abort 레코드로 판정 -- 러너 parse_dsync_abort) 속성만 실패한 경우는 아래 코드로 따로 간다.
  destination_full: "목적지 공간 또는 쿼터가 가득 차 항목을 쓰거나 만들지 못했습니다 — 공간을 확보한 뒤 다시 실행하세요(다시 실행하면 소스와 다른 항목만 다시 맞춥니다)",
  // dsync 실행에서 ERROR 줄이 전부 속성(소유자·권한·시각) 적용 실패이고 복사·생성 실패가 없을 때(러너 _derive_reason 규칙 2a).
  // 비 0 종료는 이미 있던 항목의 속성 갱신 단계에서만 난다 -- 데이터 반영·다시 복사 어느 쪽도 단정하지 않는다(2026-12-09 반박 실험).
  destination_full_attributes: "목적지 공간 또는 쿼터가 가득 차 일부 항목의 속성(소유자·권한·시각)을 맞추지 못했습니다 — 도구가 보고한 복사·생성 실패는 없습니다. 공간을 확보한 뒤 다시 실행하면 속성을 다시 맞춥니다",
  destination_read_only: "목적지가 읽기 전용이라 항목을 쓰지 못했습니다 — 스토리지 마운트 상태를 관리자에게 확인하세요",
  source_scan_incomplete: "소스 일부를 읽지 못했습니다(권한 등) — 읽은 부분만 반영됐고, 안전을 위해 이번 실행에서는 삭제를 하지 않았습니다. 「실패 항목」의 스캔 줄이 읽지 못한 경로입니다",
  rm_items_failed: "지우지 못한 항목이 있습니다 — 지운 수와 실패한 항목·이유는 실행 결과에, 전체 목록은 stdout.log 에 있습니다",
  // 모든 도구(dscan·drm 포함)에 붙는다 -- 「복사 도구」라 하지 않는다. mfu_abort 와 mpirun 배너는 stderr 로만 나간다(stdout.log 가
  // 아니다 -- 러너는 두 흐름을 따로 담고, 실행 로그에 stderr 꼬리를 발췌한다).
  tool_aborted: "도구가 비정상 종료했습니다(MPI 중단) — 실행 로그의 stderr 발췌나 stderr.log 의 ABORT 줄에 원인이 있습니다. sync 에서 direct 를 켰다면 버퍼 크기 조합 문제일 수 있습니다",
  // 미리보기 전용(러너 _derive_reason, nsync 만): dry-run 이 일부를 읽지 못해 실패 -- 아무것도 바뀌지 않았다. nsync 의 스캔 오류
  // 수는 소스·목적지 합이라 어느 쪽인지 단정하지 않는다. dms-k8s 는 모든 잡이 root 라 「실행 계정 권한」이 아니라 스토리지 쪽
  // (NFS root_squash·끊긴 마운트 등)을 가리킨다.
  // 미리보기 전용(러너 _derive_reason, dsync 만 -- 2026-12-09): 목록을 만든 뒤 소스 링크를 readlink 하지 못했다(전부 ENOENT·ENOTDIR·
  // EINVAL, 목적지 쪽 실패 없음). 한 노드만 소스를 못 보는 경우도 같은 모양이라 「사라졌다」고 단정하지 않는다.
  preview_source_link_unreadable: "미리보기 목록을 만든 뒤 소스의 일부 심볼릭 링크를 읽을 수 없었습니다 — 그 사이 사라졌거나 바뀌었을 수 있습니다. 데이터는 바뀌지 않았습니다. 소스에 쓰기가 진행 중이면 끝난 뒤 다시 미리보기하세요(반복되면 작업 노드의 소스 마운트 상태를 확인하세요). 읽지 못한 링크는 결과의 「실패 항목」(링크 읽기) 줄에 있습니다",
  preview_scan_incomplete: "미리보기에서 소스 또는 목적지 일부를 읽지 못했습니다(권한·스토리지 상태 등) — 데이터는 바뀌지 않았습니다. 읽지 못한 경로는 결과의 「실패 항목」(스캔) 줄에 있습니다. 그 경로의 권한(예: NFS root_squash)·마운트 상태를 확인하거나 그 경로를 빼고 다시 요청하세요",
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
  invalid_storage: "스토리지 설정이 올바르지 않습니다 — 이름은 소문자·숫자·하이픈(63자), 경로는 절대 경로(루트 / 불가), 관리 루트는 마운트 경로 자신 또는 그 아래, 백엔드는 cephfs·gpfs·wekafs·lustre·purestorage·netapp·onefs·nfs 중 하나",
  invalid_node_name: "노드 이름이 올바르지 않습니다",
  agent_node_identity_mismatch: "에이전트 노드 신원이 일치하지 않습니다",
  terminate_failed: "종료 요청에 실패했습니다",
  invalid_job_id: "잡 ID가 올바르지 않습니다",
  invalid_batch: "배치 값이 올바르지 않습니다",
  invalid_credentials: "사용자명 또는 비밀번호가 올바르지 않습니다",
  // 웹 인증 하드닝(2026-09-07). 로그인 감속(아이디별 실패·총 시도 상한, 2026-11-03 IP 축 제거) 429 와
  // 비밀번호 전송 봉인(passwordTransport.ts ↔ api/password_transport.py) 422 들. 429·503 은 Retry-After 가 오면
  // 화면이 apiErrorText 로 「(다시 시도까지 약 N초)」를 붙인다 -- 문구에 「1분 뒤」 같은 고정 시간을 박지 않는다.
  login_rate_limited: "이 아이디의 로그인 시도가 너무 많습니다 — 잠시 뒤 다시 시도하세요",
  // 로그인 과부하(2026-11-03): scrypt 대기형 슬롯·대기형 전체 스위치가 기다리게 하다 넘친 경우의 503 -- 차단이 아니다.
  login_busy: "로그인 요청이 몰려 지금은 처리하지 못했습니다 — 잠시 뒤 다시 시도하세요",
  // 세션 세대(2026-11-03): 비밀번호가 바뀌면 그 계정의 모든 세션이 끝난다. request() 가 이 401 을 sessionStorage 에
  // 남기고 로그인 화면이 한 번 보여준다(AUTH_NOTICE_KEY).
  session_revoked: "비밀번호가 바뀌어 로그인이 끝났습니다 — 새 비밀번호로 다시 로그인하세요",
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
  // 2026-10-27 경로 겹침(planner 1b): 같은 스토리지에서 경로가 같거나 조상·자손이고 한쪽이 rm 인 진행 중 작업이 먼저 있다.
  // 어느 요청과 겹쳤는지는 요청 상세 전이 이력의 링크(RequestActivity — path_conflict 이벤트의 conflict_request_id).
  path_conflict: "진행 중인 다른 작업과 경로가 겹칩니다(한쪽이 rm) — 그 작업이 끝난 뒤 다시 제출하세요",
  no_eligible_nodes: "실행 가능한 노드가 없습니다",
  // sync 전용 -- "후보 0"의 이유가 다르다: 노드는 있는데 **한 노드가 소스와 목적지를
  // 동시에** 만족하지 못한 것이다(placement.select_tool_and_candidates). 두 코드에
  // 같은 문구를 쓰면 사용자가 두 상황을 구분할 수 없다.
  no_ready_sync_candidate: "소스와 목적지를 함께 다룰 수 있는 노드가 없습니다",
  storage_exists: "이미 존재하는 스토리지입니다",
  storage_in_use: "사용 중인 스토리지는 삭제할 수 없습니다 (비활성화하세요)",
  // 수정(PUT) 가드는 삭제와 다른 코드다(2026-11-11) -- 비활성화해도 진행 중 요청이 남아 있는 한 풀리지 않는다.
  storage_in_use_path_change: "진행 중인 작업이 쓰는 스토리지라 마운트 경로·관리 루트·백엔드를 바꿀 수 없습니다 — 작업이 끝난 뒤 다시 시도하세요. 일시중단된 배치가 쓰고 있으면 그 배치를 재시작해 끝내거나 취소하세요(사용 범위·종류·기본 소유는 지금도 바꿀 수 있습니다)",
  storage_not_found: "스토리지를 찾을 수 없습니다",
  // 제출만이 아니다 -- 작업 삭제·배치 생성/확인/취소·빌드·릴리스도 같은 503 을 받는다(reject_when_maintenance 호출처).
  maintenance_mode: "유지보수 중입니다 — 작업 제출·삭제·빌드 같은 변경이 일시 중단되었습니다",
  http_422: "입력값이 올바르지 않습니다",
  invalid_policy: "정책 값이 올바르지 않습니다",
  invalid_priority: "우선순위 값이 올바르지 않습니다",
  invalid_denylist_subject_type: "대상 유형이 올바르지 않습니다",
  denylist_subject_empty: "대상을 입력하세요 — 앞뒤 공백만으로는 등재할 수 없습니다",
  policy_not_found: "정책을 찾을 수 없습니다",
  policy_override_below_default: "배치 지정 상한은 기본값보다 작을 수 없습니다 — 비우면 기본값과 같습니다",
  artifact_not_found: "아티팩트를 찾을 수 없습니다",
  artifact_too_large: "파일이 다운로드 상한을 넘습니다 — 관리자에게 문의하세요",
  // 요청 본문 상한(2026-11-16 입구 교체 -- api/body_limit.py, DMS_MAX_REQUEST_BODY_BYTES 기본 20MiB): Envoy 입구의 비 JSON 413
  // 대신 앱이 JSON 413 으로 낸다. 위 artifact_too_large(다운로드 **응답** 상한)와 다른 코드다 -- 큰 배치 제출이 주로 닿는다.
  request_too_large: "요청 본문이 서버 상한(기본 20 MiB)을 넘습니다 — 배치는 여러 개로 나눠 제출하세요",
  // 결과 파일 자동 만료(2026-10-26, DMS_ARTIFACT_RETENTION_DAYS) -- 410. 요청·잡 기록과 결과 수치는 남는다.
  artifact_expired: "결과 파일이 보존 기간이 지나 만료(삭제)되었습니다 — 작업 기록과 결과 수치는 그대로 남아 있습니다",
  invalid_phase: "알 수 없는 실행 단계입니다",
  log_ref_not_found: "이 단계의 로그 참조가 없습니다",
  log_not_available: "이 단계는 파드 로그를 제공하지 않습니다 — 아티팩트를 확인하세요",
  unsafe_path: "경로가 올바르지 않습니다",
  operation_admin_only: "이 연산은 관리자만 가능합니다",
  // 로그인(비밀번호가 맞을 때)·셀프 비밀번호 재설정도 이 사유로 답한다(2026-11-11) -- 비밀번호가 아니라 활성화가 필요하다고 안내한다.
  account_disabled: "계정이 비활성화되었습니다 — 관리자에게 활성화를 요청하세요",
  // 사내 SSO(2026-11-18, api/oidc.py·routes_oidc.py) -- 콜백 실패는 /login?sso_error=<사유> 로 로그인 화면에 보인다.
  sso_not_configured: "사내 SSO 로그인이 설정되어 있지 않습니다 — 아이디·비밀번호로 로그인하세요",
  sso_denied: "SSO 로그인이 취소되었거나 거절되었습니다 — 다시 시도하세요",
  sso_state_invalid: "SSO 로그인 요청이 만료되었거나 올바르지 않습니다 — 로그인 화면에서 다시 시도하세요",
  sso_upstream_unreachable: "사내 SSO 서버에 연결할 수 없습니다 — 잠시 뒤 다시 시도하거나 아이디·비밀번호로 로그인하세요",
  sso_upstream_error: "사내 SSO 서버가 오류로 응답했습니다 — 잠시 뒤 다시 시도하세요(계속되면 관리자에게 알리세요)",
  sso_token_invalid: "SSO 로그인 정보를 확인하지 못했습니다 — 다시 시도하세요(계속되면 관리자에게 알리세요)",
  sso_email_missing: "SSO 계정에서 사내 이메일을 받지 못했습니다 — 관리자에게 알리세요",
  sso_email_domain_mismatch: "SSO 계정의 이메일 도메인이 이 포탈의 계정 도메인과 다릅니다",
  sso_email_unverified: "SSO 계정의 이메일이 사내 SSO 서버에서 확인(verified)되지 않았습니다 — 관리자에게 알리세요",
  sso_username_invalid: "SSO 계정의 아이디를 이 포탈의 계정으로 쓸 수 없습니다 — 관리자에게 문의하세요",
  sso_account_not_found: "이 포탈에 계정이 없습니다 — 관리자에게 계정 생성을 요청하세요",
  sso_privileged_account_missing: "운영자 계정은 SSO 로 처음 만들 수 없습니다 — 관리자가 먼저 계정을 만들어야 합니다",
  node_not_found: "노드를 찾을 수 없습니다",
  // 노드 기록 삭제(2026-11-25, DELETE /api/admin/nodes/{name} -- 리포트 지연 노드의 옛 행 정리). node_in_use 는 서버가
  // 「node_in_use:<build_node,k8s_primary,…>[;requests=<요청 id,…>]」 복합 코드로 보낸다 -- 기록 삭제 창(ForgetNodeDialog)이 근거를
  // 한국어로 옮기고 막는 요청은 요청 상세 링크로 그린다.
  node_fresh: "이 노드는 지금 정상 보고 중이라 기록을 지울 수 없습니다 — 지워도 다음 보고에 다시 생깁니다(리포트 지연 노드만 지울 수 있습니다)",
  node_in_use: "이 노드를 가리키는 설정이나 진행 중 작업이 있어 기록을 지울 수 없습니다 — 관리 → 컨트롤 상태의 빌드 노드, 스토리지 → k8s 연동의 호출 노드(주·보조)를 다른 노드로 바꾸고, 이 노드에 배치된 진행 중 작업·빌드가 끝나거나 취소된 뒤 다시 시도하세요",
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
  // 서버는 길이 초과와 제어문자(붙여 넣은 탭 포함)를 같은 코드로 거부한다(routes_nodes.exclude_node) -- 길이만 말하면 10자
  // 사유가 「500자 이하」로 거부돼 원인을 몰랐다(2026-11-11).
  invalid_exclusion_reason: "제외 사유는 500자 이하의 한 줄 글자여야 합니다(탭·제어문자 불가)",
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
  verification_locked: "인증번호를 여러 번 틀려 이 아이디의 인증이 잠겼습니다 — 첫 실패부터 24시간 뒤 다시 시도하거나 관리자에게 잠금 해제를 요청하세요(로그인은 그대로 됩니다)",
  workers_unreachable: "작업 노드(워커)가 제한 시간 안에 준비되지 않아 실행하지 못했습니다 — 워커 이름을 IP로 풀지 못했거나 ssh 접속이 되지 않았습니다. 대개 일시적이니 다시 실행하고, 반복되면 실행 로그의 DMS_JR_WORKER_UNREACHABLE 줄(호스트·단계)을 확인하세요",
  invalid_portal_subtitle: "서브네임은 40자 이하의 한 줄 문자열이어야 합니다(줄바꿈·탭·보이지 않는 문자 불가)",
  chown_name_not_supported: "chown 은 숫자 uid:gid 만 지정할 수 있습니다(예: 10003:10000) — 이름은 작업 컨테이너에서 해석되지 않습니다",
  // d192(포탈 괴리 [8]): dsync 는 O_DIRECT 로 4 MiB 단위를 나눠 읽는다 -- 버퍼가 그 약수가 아니면 큰 파일에서 MPI 중단.
  direct_bufsize_misaligned: "direct(O_DIRECT)를 켜면 버퍼 크기는 4 KiB~4 MiB 의 2의 거듭제곱(4096·8192·…·4194304)이어야 합니다 — dsync 는 4 MiB 단위로 나눠 읽는데 버퍼가 그 약수가 아니면 큰 파일에서 중단됩니다",
  // 인증번호 전체 오답 상한(2026-11-03 사용자 결정 1000회/1시간): 옛 접속 IP 별 잠금(verification_client_locked)을 대체한다
  // -- 그 코드는 HTTP 응답에만 쓰였고 DB 행에 남지 않아 지웠다. 구제는 관리자(계정 생성·비밀번호 재설정·보안 이벤트의 해제).
  verification_global_locked: "인증번호 오답이 전체적으로 너무 많아 계정 생성·비밀번호 변경이 잠시 중단됐습니다 — 잠시 후(최대 1시간) 다시 시도하세요. 급하면 관리자에게 요청하세요(관리자는 계정 화면에서 바로 계정을 만들거나 비밀번호를 재설정할 수 있습니다)",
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
  accounts_session_required: "계정 생성·삭제·역할·비활성화·비밀번호 재설정·인증 잠금 해제는 포탈에 로그인한 관리자만 할 수 있습니다(토큰 인증 불가)",
  privileged_account_protected: "특권 실행 목록에 있는 이름의 계정은 특권 실행 자격이 있는 관리자만 관리합니다(만들기·역할·비활성화·삭제·비밀번호 재설정·인증 잠금 해제) — 이 계정은 셀프 비밀번호 재설정도 쓸 수 없으니 특권 관리자에게 요청하세요",
  // 관리자 비밀번호 재설정(2026-11-03, POST /api/admin/accounts/{u}/password-reset)·보안 이벤트 화면(routes_security).
  cannot_reset_self: "자기 계정의 비밀번호는 여기서 재설정할 수 없습니다 — 로그인 화면의 「비밀번호 변경」(인증번호)으로 바꾸세요",
  account_username_mismatch: "요청한 계정과 본문의 아이디가 다릅니다 — 화면을 새로고침한 뒤 다시 시도하세요",
  invalid_event_filter: "이벤트 필터 값이 올바르지 않습니다 — 목록에 있는 종류·심각도만 고를 수 있습니다",
  confirm_session_required: "작업 실행 확인(컨펌)은 포탈에 로그인한 사용자만 할 수 있습니다(토큰 인증 불가)",
  admin_session_required: "빌드·릴리스·컨트롤 상태·레지스트리 삭제·결과 폴더(artifact base) 변경·배치 기록 삭제·노드 기록 삭제·작업 삭제·정책 배치 지정 상한 올리기·nsync Site 쌍 한도 변경·이미 적힌 스토리지 Site 변경은 포탈에 로그인한 관리자만 할 수 있습니다(토큰 인증 불가)",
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
  // 배치 미리보기 생략(2026-12-08 — skip_preview·routes_batches): 켜기 거부와 보류 사유. 보류 중에는 위 auto_confirm_* 사유도 재사용한다.
  batch_skip_preview_requires_auto_confirm: "미리보기 없이 실행은 「미리보기 후 자동 실행」을 켠 배치에서만 쓸 수 있습니다 — 자동 실행도 함께 켜세요",
  skip_preview_sync_rm_only: "미리보기 없이 실행은 sync·rm 배치만 지원합니다 — scan 은 원래 미리보기가 없습니다",
  batch_skip_preview_ack_required: "미리보기 없이 삭제(rm·미러 삭제)하려면 「미리보기·확인 없이 되돌릴 수 없음」 동의가 필요합니다 — 화면을 새로고침한 뒤 경고를 읽고 동의 체크를 켜세요",
  skip_preview_without_auto_confirm: "미리보기 생략과 자동 실행을 켠 사람이 맞지 않아 미리보기를 거칩니다 — 「미리보기 생략 끄기」 뒤 실행 설정에서 다시 켜 주세요",
  skip_preview_off: "미리보기 생략이 꺼져 있습니다",
  // 실행 설정 저장의 읽은 값 대조(2026-12-08 리뷰 — BatchesRepository.update_execution_settings expect): 화면을 연 뒤 자동 실행·생략·옵션이 바뀌었다.
  batch_settings_changed: "그 사이 이 배치의 자동 실행·미리보기 생략·연산 옵션이 바뀌어 저장하지 않았습니다 — 화면을 새로고침해 지금 설정을 확인한 뒤 다시 저장하세요",
  // 배치 스케줄러(2026-11-16 — batch_scheduler·routes_batch_schedules): 라우트 거부와 회차 결과(건너뜀·놓침·일시정지) 사유.
  // 이름·문구는 dms-ssc 라인과 같다(골라서 cherry-pick) — 요청자 자격만 k8s 문구(낮출 비 root 신원이 없어 자식이 거부된다).
  invalid_batch_schedule: "실행 주기 설정이 올바르지 않습니다 — 매일·매주(요일 1개 이상)·매월(1~31일)·N시간마다(1·2·3·4·6·8·12) 중 하나와 시각(KST)을 다시 고르세요",
  batch_schedule_not_found: "배치 스케줄을 찾을 수 없습니다 — 그 사이 삭제됐거나 배치와 함께 지워졌습니다(새로고침)",
  batch_schedule_exists: "이 배치에는 이미 스케줄이 있습니다 — 배치당 하나만 둘 수 있으니 기존 스케줄을 수정하세요",
  batch_schedule_ack_required: "삭제가 따르는 배치(rm·delete 를 켠 sync)의 스케줄은 「되돌릴 수 없음」 동의가 필요합니다 — 화면을 새로고침한 뒤 경고를 읽고 동의 체크를 켜세요",
  batch_schedule_unsupported_operation: "scan·sync·rm 배치만 스케줄로 실행할 수 있습니다 — 이 배치의 연산은 스케줄을 지원하지 않습니다",
  batch_schedule_drain: "컨트롤 상태가 drain(신규 실행 중단)이라 이번 회차를 건너뛰었습니다 — 다음 시각에 다시 판정합니다",
  batch_schedule_missed: "예정 시각을 크게 넘겨(컨트롤러 중단 등) 이번 회차를 놓쳤습니다 — 밀린 회차는 몰아서 실행하지 않고 다음 시각부터 이어집니다",
  batch_schedule_privileged_disabled: "이 사이트의 특권(root) 실행이 꺼져 있어 이번 회차를 건너뛰었습니다 — 배치는 root 로 실행되므로 특권 실행이 다시 켜지면 다음 시각부터 이어집니다",
  batch_schedule_owner_not_privileged: "스케줄을 켠 관리자가 지금 root 실행 자격이 없거나 비활성이라 스케줄이 일시정지됐습니다 — 자격 있는 관리자가 다시 켜면 그 사람이 새 주체가 됩니다",
  batch_schedule_requester_not_privileged: "배치를 만든 관리자(자식 작업의 실행 신원)가 지금 root 실행 자격이 없거나 비활성이거나, 배치가 로그인 세션으로 만들어지지 않아 회차의 항목이 모두 거부됩니다 — 스케줄로 돌릴 수 없어 멈췄습니다(자격 있는 관리자가 배치를 새로 만들어 스케줄을 거세요)",
  batch_schedule_empty: "배치에 항목이 없어 이번 회차를 건너뛰었습니다 — 항목을 추가하면 다음 시각부터 실행됩니다",
  batch_schedule_batch_changed: "동의한 뒤 배치 내용(항목·옵션·실행 신원·실행 확인 방식(자동 실행·미리보기 생략)) 또는 항목이 가리키는 스토리지의 경로(마운트·관리 루트)가 바뀌었거나, 동의 없이 만든 스케줄의 배치가 삭제를 따르게 바뀌어(sync 에 delete 켬) 스케줄이 일시정지됐습니다 — 바뀐 내용을 검토하고 다시 켜면서 동의하세요",
  batch_schedule_batch_running: "배치가 아직 실행(또는 미리보기) 중이라 이번 회차를 건너뛰었습니다 — 끝나면 다음 시각부터 다시 실행합니다",
  batch_schedule_awaiting_confirm: "배치가 확인 대기 중이라 이번 회차를 건너뛰었습니다 — 배치 상세에서 미리보기를 보고 「배치 확인」을 눌러 주세요(확인하지 않으면 미리보기 만료 시간(사이트 설정, 기본 24시간)이 지나 실패로 집계되고 그 뒤 시각부터 다시 실행합니다)",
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
  identity_missing_at_step: "잡의 실행 신원이 없거나 올바르지 않아 실행 전에 중단했습니다(root 가 아닌 신원·이전 버전의 보조 그룹 목록이 실린 잡 포함 — 지금은 모든 작업이 root 로 실행됩니다). 다시 신청하거나 관리자에게 문의하세요",
  privilege_not_requested: "root 로 계획됐지만 요청에 root 실행 근거가 없어 실행 전에 중단했습니다 — 규칙 변경 전에 계획된 잡일 수 있습니다. 다시 신청하세요(지금은 모든 단건 작업이 root 로 실행됩니다)",
  // 이하 다섯은 은퇴한 사유(2026-10-26 LDAP 정리 -- 위 ldap_* 와 같은 이유로 문구만 남긴다).
  identity_root_without_privilege: "이전 버전(LDAP 신원)에서 기록된 사유입니다 — 그때 디렉터리가 이 사용자에게 uid 0 을 줘 root 가 아닌 실행을 거부했습니다",
  identity_root_group_without_privilege: "이전 버전(LDAP 신원)에서 기록된 사유입니다 — 그때 실행 계정의 LDAP 주 그룹이 root(gid 0)라 root 가 아닌 실행을 거부했습니다",
  chown_group_not_member: "이전 버전(LDAP 보조 그룹)에서 기록된 사유입니다 — 그때 chown 의 그룹(gid)이 실행 계정에 적용된 그룹이 아니라 거부했습니다. 지금은 이 검사가 없습니다(chown 지정은 특권 운영자만)",
  identity_groups_not_applied: "이전 버전(LDAP 보조 그룹)에서 기록된 사유입니다 — 그때 작업 컨테이너의 그룹이 계획된 보조 그룹과 일치하지 않아 중단했습니다",
  identity_changed_at_step: "이전 버전(LDAP 신원)에서 기록된 사유입니다 — 그때 작업을 계획한 뒤 실행 계정의 LDAP 정보가 바뀌어 실행 전에 중단했습니다. 다시 신청하세요",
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
  // 입구 프록시가 백엔드 앞에서 만드는 비 JSON 오류(2026-11-11) -- 등록하지 않으면 화면에 「http_413」 원시 코드가 보였다.
  // 2026-11-16 입구 교체(Envoy → 클러스터의 Traefik)부터 본문 상한은 앱이 JSON 413 request_too_large 로 낸다 -- 비 JSON 413 은
  // 앱 앞의 다른 프록시(전환 중의 옛 Envoy 입구·사이트 프록시)가 낸 것뿐이라 상한 값을 단정하지 않는다.
  http_413: "요청 본문이 너무 큽니다(입구 프록시 상한) — 입력을 줄이거나 나눠서 보내세요",
  http_502: "게이트웨이가 서버 응답을 받지 못했습니다(502) — API 가 재시작 중일 수 있습니다. 잠시 뒤 다시 시도하세요",
  http_504: "게이트웨이가 서버 응답을 기다리다 시간이 초과됐습니다(504) — 잠시 뒤 다시 시도하세요(제출·변경이었다면 반영됐는지 먼저 확인하세요)",
  // 프론트 전용 코드다(registry_unreachable 과 같은 관례, 2026-11-11): request() 가 fetch 거부(네트워크 단절)·성공 응답의 비 JSON
  // 본문을 status 0 ApiError 로 바꿀 때 쓴다 -- 브라우저 영문 원문(「Failed to fetch」)·SyntaxError 문구를 보이지 않는다.
  network_error: "서버에 연결하지 못했습니다 — 네트워크 상태를 확인하고 잠시 뒤 다시 시도하세요",
  invalid_response: "서버 응답을 해석하지 못했습니다(배포 중이거나 프록시가 가로챈 응답일 수 있음) — 잠시 뒤 새로고침한 뒤 다시 시도하세요",
  build_node_not_set: "빌드 노드가 지정되지 않았습니다 — 컨트롤 상태에서 먼저 지정하세요",
  build_in_progress: "이미 진행 중인 빌드가 있습니다",
  unknown_image: "빌드할 이미지를 선택해 주세요",
  // 로컬 소스 빌드(슬라이스 33) 검증·프로브 4종. reasonCodes.json 과 같은 커밋.
  build_source_not_set: "빌드 소스 경로가 지정되지 않았습니다 — 컨트롤 상태에서 먼저 지정하세요",
  // 실제 거절 조건(routes_builds.validate_source_path) 전부를 말한다(2026-11-11) -- '/' 조건만 말하면 이미 '/' 로 시작하는
  // '/home/u/x/../dms' 를 넣은 운영자가 무엇을 고칠지 모른다.
  invalid_source_path: "소스 경로 형식이 올바르지 않습니다 — '/'로 시작하는 300자 이하 절대 경로여야 하고 '..'·제어 문자는 쓸 수 없습니다",
  invalid_build_tag: "태그 형식이 올바르지 않습니다 — 영숫자로 시작하는 64자 이하(영숫자·._-)여야 합니다",
  build_source_unavailable: "빌드 노드의 소스 경로에서 DMS 저장소를 찾을 수 없습니다 — 경로와 노드 마운트를 확인하세요(경로는 로그에 있습니다)",
  build_node_report_stale: "빌드 노드의 에이전트 리포트가 오래되었습니다 — 노드가 내려갔을 수 있습니다",
  build_not_found: "빌드를 찾을 수 없습니다",
  build_not_deletable: "진행 중인 빌드는 삭제할 수 없습니다 — 종료된 뒤에 삭제하세요",
  // 2026-10-26: 빌드 삭제는 빌드·프로브 파드를 먼저 지운다(행이 먼저 사라지면 pod-gc 시야 밖으로 누수) -- 실패면 행을 남긴다.
  build_pod_cleanup_failed: "빌드 파드를 정리하지 못해 기록을 지우지 않았습니다 — 잠시 뒤 다시 시도하세요",
  // 레지스트리 이미지 관리(슬라이스 34). reasonCodes.json 과 같은 커밋.
  unknown_registry_repo: "알 수 없는 이미지 저장소입니다",
  registry_tag_in_use: "지금 배포돼 사용 중인 태그는 삭제할 수 없습니다",
  // 2026-12-12 부터 배포가 digest 로 고정돼, 같은 digest 를 가리키는 「사용 중인 태그」가 남아 있지 않아도 이 사유가 난다.
  registry_digest_in_use: "이 태그의 이미지(digest)를 지금 배포본이 쓰고 있습니다 — 레지스트리는 이미지 단위로 지워 배포본이 쓰는 이미지까지 사라지므로 삭제하지 않았습니다",
  registry_tag_not_found: "레지스트리에서 해당 태그를 찾을 수 없습니다",
  registry_delete_disabled: "레지스트리가 지금 삭제를 받지 않습니다(삭제 비활성 또는 정리(GC) 중 읽기 전용) — 잠시 뒤 다시 시도하세요",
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
  // registry_ok=false 는 리포 **하나라도** 태그 조회가 실패하면 선다(routes_releases.release_targets) -- 전체 연결 실패로
  // 단정하지 않는다(2026-11-11: 한 리포만 타임아웃이어도 「연결할 수 없음」이라 했다). 실패한 리포의 행만 목록이 빈다.
  registry_unreachable: "레지스트리에서 태그 목록을 읽지 못한 리포가 있습니다 — 그 행은 태그 목록이 비어 있습니다. 레지스트리 주소(DMS_BUILD_REGISTRY)·네트워크를 확인하세요 (리포가 아직 없는 신규 사이트는 이 오류가 아니라 빈 목록으로 보입니다)",
  // 프론트 전용 코드다(registry_unreachable 과 같은 관례) -- 백엔드는 detail 이
  // 아니라 제출 202 응답의 tag_verified:false 필드로 알린다(슬라이스 28). 미검증 사유는 둘이다(routes_releases._unverifiable
  // -- 레지스트리 무응답, 또는 잘린 태그 목록에 없음) -- 응답이 사유를 싣지 않으므로 둘 다 말한다(2026-11-11: 잘림인데도
  // 「레지스트리가 응답하지 않아」라고 했다).
  tag_unverified: "레지스트리가 응답하지 않았거나 태그 목록이 잘려(태그가 많은 리포) 태그 존재를 확인하지 못한 채 접수되었습니다 — 태그가 틀리면 ImagePullBackOff 로 드러납니다",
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
  // g+w·ACL 쓰기 항목은 world-writable 과 같은 위험이다(그 그룹 사용자가 다른 작업의 기록을 바꿔치기 -- 2026-10-07 D6). 3홉
  // 검증·저장에서 나온다(옛 보조 그룹 잡의 preflight 마커도 같은 코드). 고칠 사람은 관리자라 처방을 관리자 몫으로 적는다.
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
  // 배치 기록 삭제의 CAS 패배(2026-10-26) -- 화면이 종단을 본 뒤 그 사이 재실행·항목 추가로 배치가 다시 돌기 시작했다.
  batch_record_changed: "그 사이 배치가 다시 실행돼 기록을 지우지 않았습니다 — 화면을 새로 고친 뒤 끝나면 다시 삭제하세요",
  // 배치 CSV 해석(2026-10-26, POST /api/admin/batches:parse-csv -- 서버 batch_csv). 줄 오류는 「N번째 줄: …」로 붙는다.
  batch_csv_too_large: "CSV 가 너무 큽니다(최대 2 MiB) — 나눠서 올리세요",
  batch_csv_too_many_rows: "CSV 행이 너무 많습니다(최대 10000행 — 배치 단위 삭제의 항목 상한) — 나눠서 올리세요",
  batch_csv_malformed: "CSV 를 읽을 수 없습니다 — 따옴표(\")가 닫히지 않았는지 확인하세요",
  batch_csv_bad_row: "열 수가 맞지 않거나 경로 칸이 비었습니다 — scan·rm 은 경로 1열(target), sync 는 source,destination 2열입니다(콤마가 든 경로는 \"…\" 로 감싸세요)",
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
  // 결과 파일 만료 정리(kind expiry) 행의 안전 확인 실패 -- 잡 기록이 사라졌거나 만료 표시가 없다(DB 복원 등). 파일은 무접촉.
  artifact_expiry_target_invalid: "만료 대상 작업의 기록이 바뀌어(만료 표시 없음·작업 없음) 결과 파일 정리를 멈췄습니다 — 운영자 확인이 필요합니다",
  purge_failed: "결과 정리 중 예기치 못한 오류가 났습니다 — 자동으로 다시 시도합니다",
  // k8s 연동(2026-10-25 dms-k8s 설계 §4.2): 동기화 실패 사유(에이전트가 보고 -- 동기화 이력·클러스터 카드)·상태 사유와
  // 관리 라우트(/api/admin/k8s/*)의 거절 사유. storage_has_sc_mappings(스토리지 종류 변경)·denylist_group_unsupported(그룹
  // 규칙)는 슬라이스 2 가 낸다. reasonCodes.json 과 같은 커밋.
  k8s_sync_dns_failed: "API 서버 이름을 찾지 못했습니다(DNS) — 에이전트 파드는 노드의 /etc/hosts 를 보지 못합니다. API 서버 주소를 IP 로 넣고 「TLS 서버 이름」에 인증서의 도메인을 적으세요",
  k8s_sync_unreachable: "호출 노드에서 API 서버에 연결하지 못했습니다 — 대상 API 서버 방화벽에 호출 노드 IP 가 허용됐는지, 주소·포트가 맞는지 확인하세요",
  k8s_sync_tls_failed: "API 서버 인증서를 검증하지 못했습니다 — 클러스터 CA(PEM)를 붙여 넣거나, IP 로 접속한다면 「TLS 서버 이름」에 인증서의 이름을 적으세요(「검증 안 함」은 마지막 수단)",
  k8s_sync_unauthorized: "API 서버가 토큰을 거부했습니다(401) — 토큰이 만료됐거나 지워졌습니다. 장기 토큰을 다시 발급해 클러스터 편집에서 넣으세요",
  k8s_sync_forbidden: "토큰에 목록 조회 권한이 없습니다(403) — 대상 클러스터의 읽기 전용 ClusterRole(rolebindings·persistentvolumeclaims·persistentvolumes·storageclasses list)과 그 바인딩을 확인하세요",
  k8s_sync_timeout: "동기화가 제한 시간 안에 끝나지 않았습니다 — API 서버 응답이 느리거나 목록이 너무 큽니다. 잠시 뒤 다시 시도하고, 계속되면 API 서버 상태를 확인하세요",
  k8s_sync_list_expired: "목록을 받는 동안 API 서버의 이어받기 토큰이 만료됐습니다(410) — 다음 주기에 자동으로 다시 받습니다. 계속되면 API 서버(etcd) 부하를 확인하세요",
  k8s_sync_too_large: "가져온 인벤토리가 크기 상한을 넘었습니다 — 운영자가 DMS_K8S_SYNC_MAX_BYTES(기본 32MiB)를 늘려야 합니다",
  k8s_sync_bad_response: "API 서버 응답을 해석하지 못했습니다 — 주소가 k8s API 서버인지(프록시·로그인 페이지가 아닌지) 확인하세요",
  k8s_sync_expired: "호출 노드가 기한 안에 결과를 올리지 못했습니다 — 그 노드의 DMS 에이전트 상태를 확인하세요(primary 였다면 secondary 가 대신 시도합니다)",
  k8s_sync_no_node: "k8s API 를 부를 호출 노드가 지정되지 않았습니다 — k8s 연동 → 개요에서 primary·secondary 노드를 고르세요",
  k8s_sync_token_missing: "API 토큰이 없습니다 — 클러스터 편집에서 토큰을 넣으세요",
  k8s_sync_token_unreadable: "저장된 토큰을 열 수 없습니다(세션 시크릿이 바뀜) — 클러스터 편집에서 토큰을 다시 넣으세요",
  k8s_sync_apply_failed: "가져온 인벤토리를 저장하지 못했습니다 — 이전 정보가 그대로 쓰입니다. 다음 주기에 다시 시도하며, 계속되면 컨트롤러 로그를 확인하세요",
  k8s_cluster_exists: "같은 이름의 클러스터가 이미 있습니다 — 다른 이름을 쓰세요",
  k8s_cluster_not_found: "클러스터를 찾을 수 없습니다 — 목록을 새로 고친 뒤 다시 시도하세요",
  invalid_k8s_cluster_name: "클러스터 이름은 영문 소문자·숫자·하이픈 1~63자여야 합니다(처음과 끝은 영문 소문자·숫자)",
  invalid_k8s_api_server: "API 서버 주소는 https://호스트[:포트] 꼴이어야 합니다(경로·쿼리 없이) — 「TLS 서버 이름」도 도메인 또는 IP 만 적으세요",
  k8s_ca_invalid: "CA 인증서를 읽을 수 없습니다 — PEM(-----BEGIN CERTIFICATE-----) 또는 kubeconfig 의 certificate-authority-data(base64) 값을 그대로 붙여 넣으세요",
  k8s_token_required: "API 토큰을 입력하세요 — API 서버 주소를 바꿀 때도 토큰을 다시 넣어야 합니다(공백·줄바꿈이 섞인 값은 받지 않습니다)",
  invalid_k8s_sync_settings: "호출 노드·주기 설정이 올바르지 않습니다 — 주기는 60초 이상이고, primary 와 secondary 는 서로 다른 노드여야 합니다",
  k8s_node_unknown: "보고된 적 없는 노드입니다 — 그 노드의 DMS 에이전트가 동작하는지 노드 화면에서 확인한 뒤 고르세요",
  // 보조 연결 확인(2026-10-28, routes_k8s.check_secondary). reasonCodes.json 과 같은 커밋.
  k8s_sync_no_secondary: "보조(secondary) 호출 노드가 지정되지 않았습니다 — 위 「호출 노드와 주기」에서 보조 노드를 먼저 고르세요",
  k8s_sync_nothing_to_check: "확인할 클러스터가 없습니다 — 동기화가 켜져 있고 토큰을 열 수 있는 클러스터만 확인합니다",
  k8s_sync_no_primary: "주(primary) 호출 노드가 지정되지 않았습니다 — 지금은 보조 노드가 정규 동기화를 맡고 있어 정규 동기화가 곧 연결 확인입니다",
  k8s_sync_secondary_not_ready: "보조 노드의 에이전트가 보고하지 않거나(보고 지연) k8s 동기화를 지원하지 않아 확인 요청을 가져갈 수 없습니다 — 노드 화면에서 에이전트를 확인하세요",
  storage_class_not_found: "가져온 인벤토리에 없는 StorageClass 입니다 — 클러스터를 동기화한 뒤 다시 시도하세요",
  storage_not_pv_capable: "이 스토리지는 PV 를 담는 종류(PV·둘 다)가 아닙니다 — 스토리지 화면에서 종류를 바꾸거나 다른 스토리지를 고르세요",
  invalid_pv_path_template: "경로 템플릿이 올바르지 않습니다 — managed_root 기준 상대 경로에 {volume}·{pvc}·{namespace}·{storageclass}·{subdir}·{attr:키}·{handle:구분자:번호} 중 하나 이상을 쓰세요(백엔드에 기본 템플릿이 없으면 꼭 적어야 합니다)",
  storage_has_sc_mappings: "이 스토리지에 StorageClass 가 매핑돼 있어 파일시스템 전용으로 바꿀 수 없습니다 — k8s 연동 → StorageClass 에서 매핑을 먼저 해제하세요",
  denylist_group_unsupported: "그룹 규칙은 쓸 수 없습니다(LDAP 그룹이 없습니다) — requester·owner(사용자 이름) 규칙을 쓰세요",
  // 제출·권한(2026-10-25 dms-k8s 설계 §6·D11~D13): PV 주소 해석·맵핑 판정(제출), 계획·컨펌 재확인(요청 결과 사유),
  // 스토리지 종류. 문구는 사용자가 다음에 할 일까지. reasonCodes.json 과 같은 커밋.
  invalid_storage_kind: "스토리지 종류는 파일시스템·PV·둘 다 중 하나여야 합니다 — 등록 화면에서 종류를 다시 고르세요",
  run_as_root_required: "이 시스템에서는 모든 작업이 root 로 실행됩니다 — 화면을 새로 고친 뒤 다시 제출하세요(「root 아님」으로는 보낼 수 없습니다)",
  pv_and_storage_conflict: "한 쪽에 PV 와 직접 경로(스토리지)를 함께 지정했습니다 — 둘 중 하나만 고르세요",
  k8s_mapping_unknown: "이 클러스터의 k8s 권한 정보가 아직 없습니다(등록되지 않았거나 한 번도 동기화되지 않음) — 잠시 뒤 다시 시도하고, 계속되면 관리자에게 k8s 연동 → 클러스터의 동기화 상태 확인을 요청하세요",
  pv_not_found: "그 PV 를 찾을 수 없습니다 — 삭제됐거나 이름이 바뀌었을 수 있습니다. 목록을 새로 고쳐 다시 고르세요(새로 만든 PV 는 다음 동기화 뒤에 보입니다)",
  pv_not_bound: "PV 가 아직 볼륨에 연결(Bound)되지 않았습니다 — 연결된 뒤(다음 동기화 이후) 다시 시도하거나 다른 PV 를 고르세요",
  pv_storageclass_unmapped: "이 PV 의 StorageClass 가 DMS 스토리지에 매핑돼 있지 않습니다 — 관리자에게 k8s 연동 → StorageClass 에서 매핑을 요청하세요",
  pv_path_unresolved: "이 PV 의 실제 경로를 계산할 수 없습니다(경로 템플릿·PV 정보 부족) — 관리자에게 k8s 연동 → StorageClass 의 경로 템플릿 확인을 요청하세요",
  pv_root_rm_forbidden: "PV 전체(루트)는 삭제할 수 없습니다 — PV 안의 하위 경로를 지정하세요",
  // 2026-10-26 가드를 풀어(dms-mpifileutils 2a10a18) 더 이상 내지 않는다 -- 그 전에 거부된 요청 행을 읽히게 남긴다.
  pv_sync_needs_shared_node: "이 sync 는 예전 버전에서 막혔습니다(노드를 나눠 쓰는 nsync 가 목적지 PV 안의 심볼릭 링크를 따라갈 수 있었음) — 도구를 고쳐 지금은 허용되니 같은 내용으로 다시 제출하세요",
  // 2026-10-26 결과 소유 규칙: 기본은 목적지 스토리지 기본 소유자, PV 루트 소유자(점검이 재는 값)는 운영자 옵션 -- 아래 둘은 그 옵션을
  // 고른 sync(와 규칙 전에 제출된 옛 행)에서만 난다.
  pv_owner_unknown: "목적지 PV 의 소유자(uid:gid)를 확인하지 못했습니다 — 결과 소유를 PV 루트 소유자로 고른 sync 라 진행하지 않았습니다. PV 루트가 디렉터리인지 확인한 뒤 다시 제출하세요(계속되면 관리자에게 점검 로그 확인을 요청하세요)",
  pv_owner_changed: "미리보기 뒤에 목적지 PV 의 소유자(uid:gid)가 바뀌었습니다 — 결과 소유를 PV 루트 소유자로 고른 sync 라 확인 창에 보인 소유자와 실행이 달라지지 않도록 멈췄습니다. 다시 제출하세요",
  // 스토리지 기본 소유(2026-10-26): 등록·수정 422(범위 밖)와 제출 409(저장값이 올바르지 않음)가 같은 코드다.
  invalid_storage_owner: "스토리지 기본 소유 uid·gid 는 0~4294967294 정수여야 합니다 — 목적지 스토리지에 저장된 값이 올바르지 않으면 그 스토리지로의 sync(PV 목적지, 그 스토리지가 PV 를 담는 직접 경로 목적지)를 받지 않으니, 관리자에게 스토리지 화면에서 기본 소유를 다시 저장하도록 요청하세요",
  // 스토리지 Site·nsync Site 쌍 한도(2026-12-22).
  storage_site_required: "Site(위치)를 입력하세요 — 스토리지가 있는 곳의 이름입니다(예: 본사, DC1)",
  invalid_storage_site: "Site(위치)는 줄바꿈 같은 제어 문자 없이 64자 이하여야 합니다",
  unknown_site: "그 Site(위치)를 쓰는 스토리지가 없습니다 — 스토리지 화면에 등록된 Site 중에서 고르세요",
  site_limit_empty: "노드 수와 노드당 프로세스 중 하나는 입력하세요 — 둘 다 비우면 걸리는 한도가 없습니다",
  site_limit_not_found: "등록되지 않은 Site 쌍 한도입니다 — 이미 지워졌을 수 있으니 목록을 새로 고치세요",
  pv_owner_not_applicable: "결과 소유 선택은 목적지가 PV 인 sync 에만, chown 을 지정하지 않았을 때만 쓸 수 있습니다(요청 기록의 결과 소유 규칙·직접 경로 목적지 소유 기록이 올바르지 않아도 이 사유로 멈춥니다) — 화면을 새로 고친 뒤 다시 제출하세요",
  pv_owner_root_not_allowed: "결과 소유를 PV 루트 소유자로 고르는 것은 특권 운영자만 할 수 있습니다 — 기본(목적지 스토리지 기본 소유자)으로 다시 제출하세요",
  storage_owner_changed: "제출 뒤 목적지 스토리지의 기본 소유자(uid:gid)나 그 적용 여부(스토리지 종류·직접 경로를 덮는 PV)가 바뀌어 멈췄습니다 — 다시 제출하면 지금 규칙으로 맞춰집니다",
  scan_unrestricted_only: "scan(용량 분석)은 특권 운영자만 실행할 수 있습니다 — 필요하면 관리자에게 요청하세요",
  username_reserved: "시스템 계정 이름(daemon·nobody·sys 등)은 아이디로 쓸 수 없습니다 — 작업 실행 환경의 같은 이름 계정과 충돌합니다",
  username_numeric_only: "숫자만으로 된 아이디는 쓸 수 없습니다 — 영문 소문자를 하나 이상 넣어 주세요(작업 실행 시 숫자 아이디는 사용자 번호로 잘못 읽힙니다)",
  chmod_not_allowed: "권한 비트 지정(chmod)은 특권 운영자만 할 수 있습니다 — 결과의 권한 비트는 소스 그대로 적용됩니다",
  chown_not_allowed: "결과 소유자 지정(chown)은 특권 운영자만 할 수 있습니다 — 결과는 목적지 스토리지 기본 소유자(uid:gid)로 자동으로 맞춰집니다",
  raw_path_not_allowed: "직접 경로로는 작업할 수 없습니다 — PV 를 골라 그 안의 경로를 지정하세요(직접 경로는 「전체 PV·직접 경로 권한」이 있는 관리자만 씁니다)",
  k8s_access_denied: "이 PV 의 namespace 에 권한이 없습니다 — 그 namespace 에 rolebinding <아이디>-clusterrole-edit(또는 -admin)이 있어야 합니다. 관리자에게 요청하세요(권한 변경은 다음 동기화 뒤 반영됩니다)",
  pv_moved: "제출한 뒤 PV 의 실제 경로가 바뀌었습니다(PVC 를 다시 만들었거나 StorageClass 매핑·경로 템플릿이 바뀜) — 작업을 다시 제출하세요",
  pv_target_outside: "작업 경로가 PV 바깥을 가리킵니다 — PV 를 다시 골라 새로 제출하세요",
  scan_path_unrestricted_only: "스캔 경로 등록·통계는 「전체 PV·직접 경로 권한」이 있는 관리자만 씁니다 — PV 는 단일 작업의 scan 으로 확인하세요",
  storage_overlaps_dms_state: "DMS 상태 디렉터리(공용 디렉터리의 dms — 결과 파일·DB·레지스트리·백업)와 겹치는 경로는 스토리지로 등록할 수 없습니다 — 마운트 경로·관리 루트가 그 디렉터리 자신·상위(공용 디렉터리 포함)·하위가 아니어야 합니다. 금지 경로는 「아티팩트 경로」 화면의 「DMS 상태 디렉터리」에 있습니다",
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

// retryAfter(2026-11-03): 429·503 응답의 Retry-After(정수 초). 없거나 HTTP-date 형식이면 null(모름) -- 0 과 섞지 않는다.
export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string,
              public retryAfter: number | null = null) {
    super(message);
  }
}

/** 로그인 화면에 한 번 보일 인증 안내(지금은 session_revoked 하나)를 넘기는 sessionStorage 키(2026-11-03). request() 가
 *  401 session_revoked 를 받으면 여기에 코드를 남기고, 로그인 화면이 마운트할 때 읽고 지운다 -- 401 뒤 me 무효화 →
 *  RequireRole 이 /login 으로 보내는 사이에 「왜 로그아웃됐는지」가 사라지지 않게. */
export const AUTH_NOTICE_KEY = "dms.authNotice";

// Retry-After 는 정수 초만 읽는다(서버는 늘 정수 초를 보낸다). HTTP-date·음수·소수는 null(모름).
function parseRetryAfter(raw: string | null): number | null {
  if (raw === null) return null;
  const t = raw.trim();
  return /^\d+$/.test(t) ? Number(t) : null;
}

/** 남은 시간(초) → 「약 N초/분/시간」. 분·시간은 올림(기다릴 시간을 짧게 말하지 않는다), 0 이하는 「약 1초」. */
export function retryAfterText(seconds: number): string {
  if (seconds < 60) return `약 ${Math.max(1, Math.ceil(seconds))}초`;
  if (seconds < 3600) return `약 ${Math.ceil(seconds / 60)}분`;
  return `약 ${Math.ceil(seconds / 3600)}시간`;
}

/** 오류 문구 + (429·503 이고 Retry-After 를 알면) 「(다시 시도까지 약 N초)」. 로그인·인증번호 화면이 쓴다. */
export function apiErrorText(e: ApiError): string {
  if ((e.status === 429 || e.status === 503) && e.retryAfter !== null)
    return `${e.message} (다시 시도까지 ${retryAfterText(e.retryAfter)})`;
  return e.message;
}

// status 0 = 쓸 수 있는 HTTP 응답이 없다(프런트 합성, 2026-11-11). fetch 거부(VPN 단절·api 재시작·TLS 리셋)는 브라우저마다 영문
// TypeError(「Failed to fetch」·「Load failed」 …)라, 그대로 올리면 `(x.error as ApiError).message` 로 그리는 화면마다 영문 원문이
// 보였다 -- 여기서 한국어 사유(network_error)로 바꾼다. 성공 응답 본문이 JSON 이 아닌 경우(배포 틈의 SPA index.html·프록시
// 로그인 페이지)도 SyntaxError 원문 대신 invalid_response 다. 직렬화(JSON.stringify) 오류는 네트워크가 아니라 try 밖에서 난다.
async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const payload = body !== undefined ? JSON.stringify(body) : undefined;
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      credentials: "include",
      headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: payload,
    });
  } catch {
    throw new ApiError(0, "network_error", reasonText("network_error"));
  }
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
    if (res.status === 401) {
      // 비밀번호 변경으로 끝난 세션(2026-11-03): 다음 401(not_authenticated)이 덮기 전에 남긴다 -- 로그인 화면이 읽고 지운다.
      // 저장소를 못 쓰는 브라우저(사생활 모드 등)면 안내만 빠진다(로그인 이동은 그대로).
      if (code === "session_revoked") {
        try { sessionStorage.setItem(AUTH_NOTICE_KEY, code); } catch { /* noop */ }
      }
      window.dispatchEvent(new CustomEvent("dms:unauthorized"));
    }
    throw new ApiError(res.status, code, reasonText(code), parseRetryAfter(res.headers.get("Retry-After")));
  }
  if (res.status === 204) return undefined as T;
  try {
    return (await res.json()) as T;
  } catch (e) {
    // 본문을 받다 연결이 끊기면 TypeError(네트워크), 받았는데 JSON 이 아니면 SyntaxError(응답 모양).
    if (e instanceof SyntaxError) throw new ApiError(0, "invalid_response", reasonText("invalid_response"));
    throw new ApiError(0, "network_error", reasonText("network_error"));
  }
}

export const apiGet = <T>(path: string) => request<T>("GET", path);
export const apiSend = <T>(method: string, path: string, body?: unknown) =>
  request<T>(method, path, body);
