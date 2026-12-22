import { expect, test } from "vitest";
import { revealActiveTab, tabLinkCls } from "./tabNav";

// 스크롤 기하는 jsdom 이 재지 않는다 -- 여기서는 계산만(실제 폭에서의 결과는 e2e 03-layout 이 본다).
function nav(opts: { left: number; width: number; clientWidth: number; scrollLeft?: number; current?: boolean }) {
  const n = document.createElement("nav");
  const a = document.createElement("a");
  if (opts.current !== false) a.setAttribute("aria-current", "page");
  n.append(a);
  Object.defineProperty(a, "offsetLeft", { value: opts.left });
  Object.defineProperty(a, "offsetWidth", { value: opts.width });
  Object.defineProperty(n, "clientWidth", { value: opts.clientWidth });
  n.scrollLeft = opts.scrollLeft ?? 0;
  return n;
}

test("켜진 탭이 오른쪽으로 넘쳐 있으면 왼쪽에 16px 를 두고 드러낸다", () => {
  const n = nav({ left: 300, width: 140, clientWidth: 335 });
  revealActiveTab(n);
  expect(n.scrollLeft).toBe(284);
});

test("왼쪽으로 밀려 가려진 첫 탭은 0 으로 되돌린다(음수가 되지 않는다)", () => {
  const n = nav({ left: 0, width: 60, clientWidth: 335, scrollLeft: 120 });
  revealActiveTab(n);
  expect(n.scrollLeft).toBe(0);
});

test("이미 다 보이거나 켜진 탭이 없으면 건드리지 않는다", () => {
  const seen = nav({ left: 150, width: 60, clientWidth: 335, scrollLeft: 100 });
  revealActiveTab(seen);
  expect(seen.scrollLeft).toBe(100);
  const none = nav({ left: 900, width: 60, clientWidth: 335, current: false });
  revealActiveTab(none);
  expect(none.scrollLeft).toBe(0);
  expect(() => revealActiveTab(null)).not.toThrow();
});

test("켜진 탭과 꺼진 탭은 밑줄과 글자색으로 갈린다", () => {
  expect(tabLinkCls({ isActive: true })).toContain("border-accent");
  expect(tabLinkCls({ isActive: false })).toContain("border-transparent");
});
