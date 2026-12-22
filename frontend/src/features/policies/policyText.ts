// 정책 화면들이 함께 쓰는 이름·용도·표기(2026-12-22 -- 한 화면이던 정책을 도구별 탭으로 가르며 PoliciesList 에서 옮겼다).

/** 정책 탭이 있는 도구(= 정책 키, placement.TOOL_TO_POLICY). 순서가 곧 탭 순서다: sync 둘 → scan → rm. */
export const POLICY_TOOLS = ["dsync", "nsync", "scan", "rm"] as const;
export type PolicyTool = (typeof POLICY_TOOLS)[number];

// 도구별 용도(2026-09-30 정책 화면 개선): 정책 키마다 무엇을 하는 도구인지 한 줄로 -- "scan / dsync / nsync / rm" 만으로는
// 운영자가 dsync 와 nsync 의 차이(같은 노드 공존 vs 노드 간)를 화면에서 알 수 없었다. 제목은 정책 키 그대로다(사용자 결정
// 2026-10-01: "동기화·노드 간 동기화 등의 이름 대신 dsync, nsync 등으로") -- 탭·크럼·수정 창 제목·감사 로그 대상과 같은 이름.
// 실행 도구 이름이 키와 다른 scan(dscan)·rm(drm)만 옆에 도구명을 단다.
export const TOOL_INFO: Record<PolicyTool, { binary: string; help: string }> = {
  scan: { binary: "dscan",
          help: "디렉토리를 훑어 파일 수·용량·데이터 온도 리포트를 만듭니다." },
  dsync: { binary: "dsync",
           help: "소스·목적지를 함께 마운트한 노드가 있을 때 쓰는 sync 입니다(기본)." },
  nsync: { binary: "nsync",
           help: "소스·목적지를 함께 마운트한 노드가 없을 때, 서로 다른 노드 사이로 옮기는 sync 입니다." },
  rm: { binary: "drm",
        // 단건은 늘 사람이 미리보기를 확인한다. 배치는 자동 실행(2026-10-21)·미리보기 생략(2026-12-08)을 켤 수 있어 나눠 말한다.
        help: "대상 디렉토리를 병렬로 지웁니다 — 단건은 미리보기를 확인한 뒤에만 실행되고, 배치는 자동 실행이나 미리보기 생략을 켤 수 있습니다." },
};

/** 초를 사람 단위로(「1일 2시간 3분 4초」, 0 인 단위는 뺀다). 1 미만은 「n초」 그대로 -- 저장 규칙(≥1) 밖의 값도 빈 글자가 되지
 *  않게. 수정 창의 입력 옆 보조 표기(PolicyDialog.secondsHint)와 같은 함수다. */
export function secondsText(n: number): string {
  if (n < 1) return `${n}초`;
  const d = Math.floor(n / 86400), h = Math.floor((n % 86400) / 3600), m = Math.floor((n % 3600) / 60);
  return [d ? `${d}일` : "", h ? `${h}시간` : "", m ? `${m}분` : "", n % 60 ? `${n % 60}초` : ""].filter(Boolean).join(" ");
}

export const numText = (n: number): string => n.toLocaleString("ko-KR");
