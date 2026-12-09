// 미리보기 생략(2026-12-08 dms-k8s, 2026-12-09 ssc 이식)의 동의·안내 문장 -- 생성 위저드 ④(BatchCreate)와 실행 설정 창
// (BatchExecutionSettingsDialog)이 같은 문장을 쓴다(같은 동의 = 같은 문구 -- 시험·e2e 가 동의 칸을 「되돌릴 수 없다는 것을
// 이해했습니다」 꼬리로 찾는다).

// 동의 문장 -- rm 은 체크 하나가 acknowledge_irreversible·acknowledge_skip_preview 를 함께 싣는다(문장이 두 사실을 다 말한다).
export const SKIP_ACK_TEXT_RM =
  "미리보기·확인 없이 root 로 삭제되며, 지울 대상을 미리 볼 수 없고 되돌릴 수 없다는 것을 이해했습니다(필수)";
export const SKIP_ACK_TEXT_SYNC = "미리보기·확인 없이 root 로 미러 삭제(목적지에만 있는 파일 삭제)가 실행되며 되돌릴 수 없다는 것을 "
  + "이해했습니다(필수)";

// ssc 고유(설계 §2-4): 2026-10-28 의 rm 미리보기 종류 묶기(실행 단계 expect_target_kind -- preview_summary.target_kind 가 있을 때만)는
// 미리보기가 없는 생략 자식엔 없다 -- 대상이 실행 때 무엇이든(링크면 링크만, 디렉터리면 재귀) 지운다. 켤 때 동의 상자에서 말한다.
export const SKIP_RM_KIND_NOTE = "미리보기가 없어 실행 직전 대상 종류(링크·디렉터리·파일)를 미리보기와 대조하지 않습니다.";

// ssc 고유(설계 §2-7): 생략을 켜는 순간(생성·실행 설정의 켜기·넘겨받기)의 스토리지 경로가 batches.skip_preview_binding 에 찍히고,
// 지금 경로와 다르면 생략도 자동 확인도 보류된다(auto_confirm_storage_changed) -- 사람이 새 경로의 미리보기를 보고 「배치 확인」.
export const SKIP_BINDING_NOTE = "생략은 켜는 순간의 스토리지 경로에 묶입니다 — 경로가 바뀌면 미리보기를 거쳐 사람이 확인합니다.";

// ssc 고유 두 보류(배치 요청자 자격 skip_preview_requester_not_privileged · 경로 바인딩 auto_confirm_storage_changed)를 켜기 전에
// 한 문장으로 -- 두 경우 모두 거부가 아니라 그 회차가 미리보기를 거치는 물러섬이다.
export const SKIP_HOLD_NOTE = "배치 요청자(실행 신원)가 그 순간 root 자격이 없거나, 스토리지 경로가 생략을 켤 때와 달라졌으면 그 회차는 "
  + "미리보기를 거칩니다.";
