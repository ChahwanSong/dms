import { NavLink } from "react-router-dom";
import { tabLinkCls, useRevealActiveTab } from "../../components/ui/tabNav";
import { POLICY_TOOLS } from "./policyText";
import { usePolicies } from "./usePolicies";

// 정책의 하위 내비게이션(2026-12-22 사용자 요청: 「각 도구별 실행 한도를 개별적인 탭이나 페이지로 만들고, 사용자 sync 허용 쌍도
// 개별로」 -- K8sTabs·BuildTabs 선례). 사이드바 항목은 「정책」 하나(navigation.ts)이고 다섯 화면은 여기 탭으로 가른다.
// 개요가 없다: 「정책」으로 들어오면 첫 도구(dsync)로 옮긴다(router.tsx). 그래서 h1 은 다섯 화면 모두 사이드바 라벨 「정책」이고 도구
// 이름은 그 아래 h2 다(k8s 연동은 하위 화면마다 h1 이 다르다 -- 거기는 「개요」가 부모 이름을 갖는다). 크럼 끝 라벨 = 탭 라벨.
// nav 라벨은 이 하나뿐(고유) -- 화면의 다른 nav·구획에는 같은 말을 달지 않는다(Playwright getByLabel 부분 일치 사고 예방).
export const POLICY_BASE_PATH = "/admin/policies";
export const policyToolPath = (tool: string): string => `${POLICY_BASE_PATH}/${tool}`;
export const SYNC_PAIRS_PATH = `${POLICY_BASE_PATH}/sync-pairs`;

export const POLICY_TABS: readonly { to: string; label: string }[] = [
  ...POLICY_TOOLS.map((t) => ({ to: policyToolPath(t), label: t as string })),
  { to: SYNC_PAIRS_PATH, label: "사용자 Sync 허용 쌍" },
];

// 탭 줄은 가로로 스크롤되는 상자라 바깥으로 그리는 기본 포커스 테두리가 위·왼쪽에서 잘린다 -- 안쪽 링으로 보인다.
const FOCUS = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent";

/** 도구 탭 넷 | 허용 쌍 탭. 도구는 「작업 하나가 얼마나 쓰나」, 허용 쌍은 「누가 어디로 보낼 수 있나」라 성격이 달라 사이에 선을 둔다.
 *  꺼진 도구(enabled 0)는 탭에서 바로 보이게 「비활성」을 단다(글자 -- 색만으로 말하지 않는다). 정책을 아직 못 읽었으면 달지
 *  않는다(모름을 「활성」으로도 「비활성」으로도 말하지 않는다 -- 화면 본문이 읽기 실패를 말한다). */
export function PolicyTabs() {
  const off = new Set((usePolicies().data ?? []).filter((p) => p.enabled !== 1).map((p) => p.tool));
  const ref = useRevealActiveTab([...off].join(","));
  return (
    <nav ref={ref} aria-label="정책 하위 메뉴" className="relative flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line">
      {POLICY_TABS.map((t) => (
        <NavLink key={t.to} to={t.to}
                 className={(s) => `${tabLinkCls(s)} ${FOCUS} ${t.to === SYNC_PAIRS_PATH
                   // 구분선: 탭 사이 여백 가운데의 세로 선(의사 요소 -- 탭 목록에 글자·요소를 더하지 않는다)
                   ? "relative ml-6 before:absolute before:inset-y-3 before:-left-3.5 before:w-px before:bg-line before:content-['']" : ""}`}>
          {t.label}
          {off.has(t.label) && (
            <span className="ml-1.5 rounded bg-badbg px-1.5 py-0.5 text-[11px] font-medium leading-none text-bad">비활성</span>
          )}
        </NavLink>
      ))}
    </nav>
  );
}

/** 다섯 화면 공용 머리(h1 + 한 줄 + 탭). 설명은 한 줄만 -- 긴 설명(적용 시점·노드 CPU 상한)은 도구 화면의 안내 칸이 말한다. */
export function PolicyHeader() {
  return (
    <>
      <div className="min-w-0">
        <h1 className="text-2xl font-bold">정책</h1>
        <p className="mt-1 max-w-3xl break-keep text-sm text-ink/70">
          도구마다 작업 하나가 쓸 수 있는 자원과 시간을 정하고, 일반 사용자가 sync 할 수 있는 스토리지 조합을 정합니다.
        </p>
      </div>
      <PolicyTabs />
    </>
  );
}
