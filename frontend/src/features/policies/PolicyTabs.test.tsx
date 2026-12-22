import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { POLICY_TABS, PolicyTabs } from "./PolicyTabs";
import { DETAIL_ROUTES } from "../../app/navigation";

const server = setupServer(http.get("/api/admin/policies", () => HttpResponse.json([])));
beforeAll(() => server.listen()); afterEach(() => server.resetHandlers()); afterAll(() => server.close());

const at = (path: string) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[path]}><PolicyTabs /></MemoryRouter>
  </QueryClientProvider>);
const tab = (name: string | RegExp) => screen.getByRole("link", { name });

describe("PolicyTabs", () => {
  it("도구 넷과 허용 쌍을 잇고 nav 라벨은 「정책 하위 메뉴」 하나", () => {
    at("/admin/policies/dsync");
    const nav = screen.getByRole("navigation", { name: "정책 하위 메뉴" });
    expect(within(nav).getAllByRole("link").map((a) => [a.textContent, a.getAttribute("href")])).toEqual([
      ["dsync", "/admin/policies/dsync"], ["nsync", "/admin/policies/nsync"], ["scan", "/admin/policies/scan"],
      ["rm", "/admin/policies/rm"], ["사용자 Sync 허용 쌍", "/admin/policies/sync-pairs"]]);
  });

  it("현재 위치는 aria-current 이고, 누르면 그 탭 하나만 켜진다", async () => {
    at("/admin/policies/dsync");
    expect(tab("dsync")).toHaveAttribute("aria-current", "page");
    await userEvent.click(tab("사용자 Sync 허용 쌍"));
    expect(tab("사용자 Sync 허용 쌍")).toHaveAttribute("aria-current", "page");
    expect(screen.getAllByRole("link").filter((a) => a.hasAttribute("aria-current"))).toHaveLength(1);
  });

  it("꺼진 도구의 탭에만 「비활성」을 단다(글자 -- 색만으로 말하지 않는다)", async () => {
    server.use(http.get("/api/admin/policies", () => HttpResponse.json([
      { tool: "dsync", enabled: 1 }, { tool: "nsync", enabled: 0 }, { tool: "scan", enabled: 1 }, { tool: "rm", enabled: 0 }])));
    at("/admin/policies/scan");
    expect(await screen.findAllByText("비활성")).toHaveLength(2);
    expect(tab(/^nsync/)).toHaveTextContent("비활성");
    expect(tab(/^rm/)).toHaveTextContent("비활성");
    expect(tab("dsync")).not.toHaveTextContent("비활성");
    expect(tab("scan")).not.toHaveTextContent("비활성");
  });

  it("정책을 못 읽으면 달지 않는다(모름을 「비활성」으로 말하지 않는다)", async () => {
    const asked = vi.fn();
    server.use(http.get("/api/admin/policies", () => { asked(); return HttpResponse.json({ detail: "boom" }, { status: 500 }); }));
    at("/admin/policies/scan");
    await vi.waitFor(() => expect(asked).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText("비활성")).toBeNull();
  });

  it("탭 라벨 = 브레드크럼 라벨(navigation DETAIL_ROUTES)", () => {
    for (const t of POLICY_TABS) {
      const d = DETAIL_ROUTES.find((r) => r.pattern === t.to);
      expect(d?.label, t.to).toBe(t.label);
      expect(d?.parent).toBe("/admin/policies");
    }
  });

  it("탭 라벨끼리 부분 문자열이 아니다(Playwright 부분 일치 사고 예방)", () => {
    const labels = POLICY_TABS.map((t) => t.label);
    for (const a of labels) for (const b of labels) if (a !== b) expect(b.includes(a), `${a} ⊂ ${b}`).toBe(false);
  });
});
