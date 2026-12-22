import { useLayoutEffect, useRef } from "react";
import { useLocation } from "react-router-dom";

// 화면을 가르는 하위 탭 줄(NavLink)의 공용 조각(2026-12-22 -- 정책 화면이 다섯 탭으로 갈리며 K8sTabs 에서 옮겼다, 동작 그대로).
// 컴포넌트가 아니라 훅 + 클래스인 이유: 탭 줄마다 nav 라벨·탭 목록·탭 안 표시(정책의 「비활성」)·구분선이 달라, 감싸는 컴포넌트를
// 만들면 그 차이만큼 인자가 는다. 같은 것은 「켜진 탭의 모양」과 「넘칠 때 켜진 탭을 보이는 곳으로」 둘뿐이다.

/** 탭 링크 한 칸. 현재 위치는 NavLink 의 aria-current="page" 가 알리고(색만으로 말하지 않는다) 모양은 밑줄 + 강조색이다. */
export const tabLinkCls = ({ isActive }: { isActive: boolean }) =>
  `-mb-px whitespace-nowrap border-b-2 px-3 py-2 text-sm leading-6 ${
    isActive ? "border-accent font-medium text-accent" : "border-transparent text-ink/70 hover:text-ink"}`;

/** 탭 줄이 넘칠 때 켜진 탭이 보이는 곳에 있게 탭 줄만 가로로 옮긴다. scrollIntoView 는 쓰지 않는다(페이지 세로 스크롤까지
 *  움직인다). offsetLeft 는 nav(relative = offsetParent) 기준이다. 이미 다 보이면 건드리지 않는다. */
export function revealActiveTab(nav: HTMLElement | null): void {
  const a = nav?.querySelector<HTMLElement>('[aria-current="page"]');
  if (!nav || !a) return;
  const left = a.offsetLeft;
  const right = left + a.offsetWidth;
  if (left < nav.scrollLeft || right > nav.scrollLeft + nav.clientWidth) nav.scrollLeft = Math.max(0, left - 16);
}

/** 탭 줄 nav 에 다는 ref -- 주소가 바뀔 때마다, 그리고 웹폰트가 늦게 들어와 탭 폭이 바뀌면 한 번 더 맞춘다. nav 는 `relative
 *  overflow-x-auto overflow-y-hidden` 여야 한다: 탭의 -mb-px(켜진 밑줄이 nav 의 선을 덮는다)가 세로로 1px 넘치는데 가로 auto 는 세로도 auto 로
 *  만들어, 스크롤바가 자리를 차지하는 브라우저(Windows·Linux)에서 줄 끝에 세로 스크롤바가 떴다(2026-12-22 리뷰). widthKey: 주소 말고 탭 폭을 바꾸는 값(정책의 「비활성」 표시처럼 조회 뒤에 붙는 글자)이 있으면 그
 *  값을 문자열로 준다. */
export function useRevealActiveTab(widthKey = "") {
  const ref = useRef<HTMLElement>(null);
  const { pathname } = useLocation();
  useLayoutEffect(() => {
    revealActiveTab(ref.current);
    let live = true;
    void document.fonts?.ready.then(() => { if (live) revealActiveTab(ref.current); });
    return () => { live = false; };
  }, [pathname, widthKey]);
  return ref;
}
