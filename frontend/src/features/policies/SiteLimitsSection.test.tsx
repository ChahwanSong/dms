import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, expect, test, vi } from "vitest";
import { SiteLimitsSection } from "./SiteLimitsSection";
import type { NsyncSiteLimit } from "./useSiteLimits";
import type { Policy, Storage } from "../../lib/types";

// nsync Site 쌍별 추가 한도 카드(2026-12-22): 표·추가·수정·삭제와, 한도를 걸어 두고도 안 걸리는 세 경우를 화면이 말하는지.

const POLICY = { tool: "nsync", max_nodes: 8, procs_per_node: 8, queue: "dms-data", default_priority: "mid",
  max_priority: "high", preview_timeout_seconds: 3600, execution_timeout_seconds: 3600, enabled: 1,
  updated_at: "2026-12-15T04:12:00Z", updated_by: "admin", override_max_nodes: null, override_max_procs_per_node: 32 } as Policy;

const st = (storage_name: string, site: string | null): Storage => ({
  storage_name, site, mount_path: `/mnt/${storage_name}`, managed_root: `/mnt/${storage_name}/dms`,
  backend_type: "cephfs", enabled: 1, user_enabled: 1, status: "Ready", status_detail: null }) as Storage;
const row = (source_site: string, destination_site: string, max_nodes: number | null, procs_per_node: number | null): NsyncSiteLimit => ({
  source_site, destination_site, max_nodes, procs_per_node, created_at: "2026-12-21T06:30:00Z", created_by: "admin",
  updated_at: "2026-12-21T06:30:00Z", updated_by: "admin" });

const STORAGES = [st("ceph-a", "본사"), st("ceph-b", "본사"), st("nfs-1", "DC2")];
let storages: Storage[];
let limits: NsyncSiteLimit[];
let puts: Record<string, unknown>[];
const server = setupServer();
beforeAll(() => server.listen());
beforeEach(() => {
  storages = STORAGES; limits = []; puts = [];
  server.use(
    http.get("/api/admin/storages", () => HttpResponse.json(storages)),
    http.get("/api/admin/nsync-site-limits", () => HttpResponse.json(limits)),
    http.put("/api/admin/nsync-site-limits", async ({ request }) => {
      const b = await request.json() as NsyncSiteLimit;
      puts.push({ ...b });
      const saved = row(b.source_site, b.destination_site, b.max_nodes, b.procs_per_node);
      limits = [...limits.filter((l) => l.source_site !== b.source_site || l.destination_site !== b.destination_site), saved];
      return HttpResponse.json(saved);
    }));
});
afterEach(() => { server.resetHandlers(); vi.unstubAllGlobals(); });
afterAll(() => server.close());

function wrap(policy: Policy | undefined = POLICY) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}><MemoryRouter><SiteLimitsSection policy={policy} /></MemoryRouter></QueryClientProvider>);
}

const card = () => screen.getByRole("region", { name: "Site 쌍별 추가 한도" });
const rowOf = async (pair: string) => (await screen.findByRole("rowheader", { name: new RegExp(`^${pair}`) })).closest("tr")!;
const cells = (tr: HTMLElement) => within(tr).getAllByRole("cell").map((c) => c.textContent);
/** 「실제 적용」 열의 두 줄 */
const applied = (tr: HTMLElement) => Array.from(tr.querySelectorAll("dl dd")).map((d) => d.textContent);
const openAdd = async () => {
  await userEvent.click(await screen.findByRole("button", { name: "쌍 추가" }));
  return screen.findByRole("dialog", { name: "Site 쌍 한도 추가" });
};
const saveBtn = (dlg: HTMLElement) => within(dlg).getByRole("button", { name: "저장" });

test("표: 쌍·한도·실제 적용·마지막 수정 -- 비운 칸은 「한도 없음」이지 0 이 아니다", async () => {
  limits = [row("본사", "DC2", 2, null), row("DC2", "본사", null, 4)];
  wrap();
  const ab = await rowOf("본사 → DC2");
  expect(screen.getAllByRole("columnheader").map((h) => h.textContent)).toEqual(
    ["소스 Site → 목적지 Site", "노드(면당)", "노드당 프로세스", "실제 적용(면당)", "마지막 수정(KST)", "작업"]);
  expect(cells(ab).slice(0, 2)).toEqual(["2", "한도 없음"]);
  // 정책 기본 8 × 8, 배치 지정 상한 8 × 32 뒤에 min 으로 걸린다
  expect(applied(ab)).toEqual(["2노드 × 8프로세스", "2노드 × 32프로세스"]);
  expect(cells(ab)[3]).toBe("2026-12-21 15:30:00admin");
  const ba = await rowOf("DC2 → 본사");                      // 방향이 다르면 다른 행이다
  expect(cells(ba).slice(0, 2)).toEqual(["한도 없음", "4"]);
  expect(applied(ba)).toEqual(["8노드 × 4프로세스", "8노드 × 4프로세스"]);
});

test("정책이 이미 더 작은 칸은 효과가 없다고, 배치 지정에만 걸리는 칸은 그렇다고 말한다", async () => {
  limits = [row("본사", "DC2", 8, 16), row("본사", "본사", 9, null)];
  wrap();
  const ab = await rowOf("본사 → DC2");
  expect(within(ab).getByText("정책(8)보다 크거나 같아 지금은 효과 없음")).toBeInTheDocument();
  expect(within(ab).getByText("배치가 16보다 크게 지정할 때만 줄어듦")).toBeInTheDocument();
  expect(applied(ab)).toEqual(["8노드 × 8프로세스", "8노드 × 16프로세스"]);
  // 줄이는 칸이 하나도 없으면 숫자를 되풀이하지 않고 그 사실만
  const aa = await rowOf("본사 → 본사");
  expect(within(aa).getByText("정책 그대로 — 지금은 줄이는 값 없음")).toBeInTheDocument();
  expect(applied(aa)).toEqual([]);
});

test("정책을 못 읽었으면 견줄 수 없다고 말하고 한도는 그대로 보인다", async () => {
  limits = [row("본사", "DC2", 2, 4)];
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><MemoryRouter><SiteLimitsSection policy={undefined} /></MemoryRouter></QueryClientProvider>);
  const ab = await rowOf("본사 → DC2");
  expect(cells(ab).slice(0, 3)).toEqual(["2", "4", "정책을 읽지 못해 견줄 수 없음"]);
});

test("좁은 폭(1280 미만)은 표 대신 쌍마다 한 칸이다 -- 쌍 이름·값·수정·삭제가 가로로 밀지 않고 함께 보인다", async () => {
  // 768 에서 표가 「노드당 프로세스」 열 끝에서 끊겨 실제 적용·수정·삭제가 숨고, 밀면 쌍 이름이 사라졌다(2026-12-22 리뷰).
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === "(max-width: 1279.98px)", media: query,
    addEventListener: () => {}, removeEventListener: () => {} }));
  limits = [row("본사", "DC2", 2, null), row("본사", "DC9", 8, null)];
  wrap();
  const items = within(await screen.findByRole("list", { name: "Site 쌍 한도 목록" })).getAllByRole("listitem");
  expect(screen.queryByRole("table")).toBeNull();
  expect(items.map((li) => within(li).getByRole("heading", { level: 3 }).textContent)).toEqual(["본사 → DC2", "본사 → DC9"]);
  const pairs = (li: HTMLElement) => Array.from(li.querySelectorAll(":scope > dl > div"))
    .map((d) => [d.querySelector("dt")!.textContent, d.querySelector("dd")!.textContent]);
  expect(pairs(items[0])).toEqual([["노드(면당)", "2"], ["노드당 프로세스", "한도 없음"],
    ["실제 적용(면당)", "기본2노드 × 8프로세스배치 최대2노드 × 32프로세스"]]);
  expect(items[0]).toHaveTextContent("마지막 수정 2026-12-21 15:30:00 KST · admin");
  expect(items[1]).toHaveTextContent("DC9 — 이 Site 를 쓰는 스토리지가 없어 지금은 걸리는 작업이 없음");
  expect(items[1]).toHaveTextContent("정책(8)보다 크거나 같아 지금은 효과 없음");
  // 버튼의 접근 이름과 창은 표와 같다
  await userEvent.click(within(items[0]).getByRole("button", { name: "본사 → DC2 한도 수정" }));
  expect(await screen.findByRole("dialog", { name: "Site 쌍 한도 수정" })).toBeInTheDocument();
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await userEvent.click(within(items[0]).getByRole("button", { name: "본사 → DC2 한도 삭제" }));
  expect(await screen.findByRole("dialog", { name: "Site 쌍 한도 삭제" })).toBeInTheDocument();
});

test("정책은 읽었는데 nsync 행이 없으면 「읽지 못해」가 아니라 「없어」라고 말한다", async () => {
  limits = [row("본사", "DC2", 2, 4)];
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><MemoryRouter><SiteLimitsSection policy={undefined} policyMissing /></MemoryRouter></QueryClientProvider>);
  expect(cells(await rowOf("본사 → DC2")).slice(0, 3)).toEqual(["2", "4", "nsync 정책이 없어 견줄 수 없음"]);
});

test("추가: 등록된 Site 에서 고르고(이름순), 저장하면 네 키를 보내 표에 나타난다", async () => {
  storages = [...STORAGES, st("old", null)];
  wrap();
  const dlg = await openAdd();
  const src = within(dlg).getByRole("combobox", { name: "소스 Site" });
  expect(within(src).getAllByRole("option").map((o) => o.textContent).sort()).toEqual(["DC2", "본사", "선택하세요"]);
  expect(saveBtn(dlg)).toBeDisabled();
  await userEvent.selectOptions(src, "본사");
  expect(within(dlg).getByText("스토리지 ceph-a, ceph-b")).toBeInTheDocument();      // 고른 Site 가 어느 스토리지인지
  await userEvent.selectOptions(within(dlg).getByRole("combobox", { name: "목적지 Site" }), "DC2");
  // 둘 다 비면 저장할 수 없고 이유를 말한다
  expect(within(dlg).getByText("둘 중 하나는 입력하세요 — 둘 다 비우면 걸리는 한도가 없습니다.")).toBeInTheDocument();
  expect(saveBtn(dlg)).toBeDisabled();
  await userEvent.type(within(dlg).getByRole("textbox", { name: "노드(면당)" }), "2");
  expect(within(dlg).getByText("지금 정책(8)보다 작아 늘 걸립니다")).toBeInTheDocument();
  expect(within(dlg).getByText("비우면 이 칸은 한도 없음 — 지금 정책은 8, 배치 지정 시 32까지")).toBeInTheDocument();
  await userEvent.click(saveBtn(dlg));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(puts).toEqual([{ source_site: "본사", destination_site: "DC2", max_nodes: 2, procs_per_node: null }]);
  expect(cells(await rowOf("본사 → DC2")).slice(0, 2)).toEqual(["2", "한도 없음"]);
  // 닫힌 뒤 포커스는 연 버튼으로 돌아온다
  expect(screen.getByRole("button", { name: "쌍 추가" })).toHaveFocus();
});

test("추가: 이미 있는 쌍은 저장 전에 말하고 막는다(PUT 은 덮어쓰기라 남의 한도가 말없이 바뀐다) -- 반대 방향은 다른 쌍이다", async () => {
  limits = [row("본사", "DC2", 4, null)];
  wrap();
  const dlg = await openAdd();
  await userEvent.selectOptions(within(dlg).getByRole("combobox", { name: "소스 Site" }), "본사");
  await userEvent.selectOptions(within(dlg).getByRole("combobox", { name: "목적지 Site" }), "DC2");
  await userEvent.type(within(dlg).getByRole("textbox", { name: "노드당 프로세스" }), "2");
  expect(within(dlg).getByRole("alert")).toHaveTextContent(
    "이미 한도가 있는 쌍입니다(노드 4 · 노드당 프로세스 한도 없음) — 목록의 「수정」에서 바꾸세요.");
  expect(saveBtn(dlg)).toBeDisabled();
  await userEvent.type(within(dlg).getByRole("textbox", { name: "노드당 프로세스" }), "{Enter}");   // Enter 제출도 같은 판정
  expect(puts).toEqual([]);
  await userEvent.selectOptions(within(dlg).getByRole("combobox", { name: "소스 Site" }), "DC2");
  await userEvent.selectOptions(within(dlg).getByRole("combobox", { name: "목적지 Site" }), "본사");
  expect(within(dlg).queryByRole("alert")).toBeNull();
  expect(saveBtn(dlg)).toBeEnabled();
});

test.each([
  ["노드(면당)", "0", "노드(면당): 1 이상의 정수여야 합니다"],
  ["노드(면당)", "2147483648", "노드(면당): 2147483647 이하여야 합니다"],
  ["노드당 프로세스", "1025", "노드당 프로세스: 1024 이하여야 합니다"],
  ["노드당 프로세스", "1e", "노드당 프로세스: 1 이상의 정수여야 합니다"],     // 반쪽 입력이 「한도 없음」으로 저장되지 않는다
  ["노드당 프로세스", "2.5", "노드당 프로세스: 1 이상의 정수여야 합니다"],
])("검증(정책 수정 창과 같은 규칙): %s 에 %s", async (name, typed, message) => {
  limits = [row("본사", "DC2", 4, 4)];
  wrap();
  await userEvent.click(await screen.findByRole("button", { name: "본사 → DC2 한도 수정" }));
  const dlg = await screen.findByRole("dialog", { name: "Site 쌍 한도 수정" });
  const input = within(dlg).getByRole("textbox", { name });
  await userEvent.clear(input);
  await userEvent.type(input, typed);
  expect(within(dlg).getByText(message)).toBeInTheDocument();
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(saveBtn(dlg)).toBeDisabled();
});

test("수정: 쌍은 바꿀 수 없고 저장된 값에서 시작한다 -- 한 칸을 비우면 null 로 보낸다", async () => {
  limits = [row("본사", "DC2", 2, 4)];
  wrap();
  await userEvent.click(await screen.findByRole("button", { name: "본사 → DC2 한도 수정" }));
  const dlg = await screen.findByRole("dialog", { name: "Site 쌍 한도 수정" });
  expect(within(dlg).getByText("본사 → DC2")).toBeInTheDocument();
  expect(within(dlg).queryByRole("combobox")).toBeNull();
  const nodes = within(dlg).getByRole("textbox", { name: "노드(면당)" });
  expect(nodes).toHaveValue("2");
  expect(within(dlg).getByRole("textbox", { name: "노드당 프로세스" })).toHaveValue("4");
  await userEvent.clear(nodes);
  await userEvent.click(saveBtn(dlg));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(puts).toEqual([{ source_site: "본사", destination_site: "DC2", max_nodes: null, procs_per_node: 4 }]);
  expect(cells(await rowOf("본사 → DC2")).slice(0, 2)).toEqual(["한도 없음", "4"]);
  expect(screen.getByRole("button", { name: "본사 → DC2 한도 수정" })).toHaveFocus();
});

test("저장 실패는 창을 닫지 않고 사유를 말한다 -- 친 값은 남고, 고치면 사유가 사라진다", async () => {
  server.use(http.put("/api/admin/nsync-site-limits", () => HttpResponse.json({ detail: "unknown_site" }, { status: 422 })));
  wrap();
  const dlg = await openAdd();
  await userEvent.selectOptions(within(dlg).getByRole("combobox", { name: "소스 Site" }), "본사");
  await userEvent.selectOptions(within(dlg).getByRole("combobox", { name: "목적지 Site" }), "본사");
  const nodes = within(dlg).getByRole("textbox", { name: "노드(면당)" });
  await userEvent.type(nodes, "2");
  await userEvent.click(saveBtn(dlg));
  expect(await within(dlg).findByRole("alert")).toHaveTextContent(/^그 Site\(위치\)를 쓰는 스토리지가 없습니다/);
  expect(nodes).toHaveValue("2");
  await userEvent.type(nodes, "3");
  await waitFor(() => expect(within(dlg).queryByRole("alert")).toBeNull());
});

test("삭제: 확인 창을 거쳐 쿼리로 지우고(Site 이름의 「/」·공백 포함), 지운 뒤 포커스는 카드 제목으로 간다", async () => {
  storages = [st("a", "본사/1층 A&B"), st("b", "DC2")];
  limits = [row("본사/1층 A&B", "DC2", 2, null)];
  const deleted: (string | null)[][] = [];
  server.use(http.delete("/api/admin/nsync-site-limits", ({ request }) => {
    const q = new URL(request.url).searchParams;
    deleted.push([q.get("source_site"), q.get("destination_site")]);
    limits = [];
    return HttpResponse.json({ source_site: q.get("source_site"), destination_site: q.get("destination_site"), deleted: true });
  }));
  wrap();
  const btn = await screen.findByRole("button", { name: "본사/1층 A&B → DC2 한도 삭제" });
  await userEvent.click(btn);
  let dlg = await screen.findByRole("dialog", { name: "Site 쌍 한도 삭제" });
  expect(dlg).toHaveTextContent("본사/1층 A&B → DC2 한도를 지울까요?");
  await userEvent.click(within(dlg).getByRole("button", { name: "취소" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(deleted).toEqual([]);
  expect(btn).toHaveFocus();
  await userEvent.click(btn);
  dlg = await screen.findByRole("dialog", { name: "Site 쌍 한도 삭제" });
  await userEvent.click(within(dlg).getByRole("button", { name: "삭제 확인" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(deleted).toEqual([["본사/1층 A&B", "DC2"]]);
  expect(await screen.findByText(/^정한 쌍이 없습니다/)).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Site 쌍별 추가 한도" })).toHaveFocus();      // <body> 로 떨어지지 않는다
});

test("삭제 실패(다른 관리자가 먼저 지움)는 창 안에서 사유를 말한다", async () => {
  limits = [row("본사", "DC2", 2, null)];
  server.use(http.delete("/api/admin/nsync-site-limits", () => HttpResponse.json({ detail: "site_limit_not_found" }, { status: 404 })));
  wrap();
  await userEvent.click(await screen.findByRole("button", { name: "본사 → DC2 한도 삭제" }));
  const dlg = await screen.findByRole("dialog");
  await userEvent.click(within(dlg).getByRole("button", { name: "삭제 확인" }));
  expect(await within(dlg).findByRole("alert")).toHaveTextContent(/^등록되지 않은 Site 쌍 한도입니다/);
});

test("빈 상태: 정한 쌍이 없으면 정책 한도만 따른다고 말하고 추가를 연다", async () => {
  wrap();
  expect(await screen.findByText("정한 쌍이 없습니다 — nsync 는 어느 Site 사이든 위 정책 한도만 따릅니다.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "쌍 추가" })).toBeEnabled();
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByText(/Site 가 없는 스토리지/)).toBeNull();                    // 모두 적혀 있으면 안내도 없다
});

test("Site 가 적힌 스토리지가 하나도 없으면 추가 대신 스토리지 화면으로 보낸다", async () => {
  storages = [st("old-1", null), st("old-2", "")];
  wrap();
  expect(await screen.findByText(/Site 가 적힌 스토리지가 없어 쌍을 고를 수 없습니다/)).toBeInTheDocument();
  expect(within(card()).getByRole("link", { name: "스토리지 화면" })).toHaveAttribute("href", "/admin/storages");
  expect(screen.queryByRole("button", { name: "쌍 추가" })).toBeNull();
});

test("Site 미지정 스토리지가 있으면 이름과 함께 안 걸린다고 말한다(셋까지, 나머지는 개수)", async () => {
  storages = [...STORAGES, st("o1", null), st("o2", null), st("o3", null), st("o4", null)];
  wrap();
  const link = await within(card()).findByRole("link", { name: "스토리지 화면" });
  expect(link.closest("p")).toHaveTextContent(
    "Site 가 없는 스토리지 4개(o1, o2, o3 외 1개)가 낀 작업에는 이 한도가 걸리지 않습니다 — 스토리지 화면에서 Site 를 채우세요.");
});

test("쓰는 스토리지가 없는 Site 의 행은 그 사실을 말한다 -- 스토리지 목록을 못 읽었으면 단정하지 않는다", async () => {
  limits = [row("본사", "DC9", 2, null), row("본사", "DC2", 2, null)];
  const view = wrap();
  expect(await rowOf("본사 → DC9")).toHaveTextContent("DC9 — 이 Site 를 쓰는 스토리지가 없어 지금은 걸리는 작업이 없음");
  expect(await rowOf("본사 → DC2")).not.toHaveTextContent("쓰는 스토리지가 없어");
  view.unmount();
  server.use(http.get("/api/admin/storages", () => HttpResponse.json({ detail: "boom" }, { status: 500 })));
  wrap();
  expect(await rowOf("본사 → DC9")).not.toHaveTextContent("쓰는 스토리지가 없어");
  expect(screen.getByRole("alert")).toHaveTextContent(/^스토리지 목록을 불러오지 못해/);
  expect(screen.queryByRole("button", { name: "쌍 추가" })).toBeNull();
  expect(screen.getByRole("button", { name: "본사 → DC9 한도 삭제" })).toBeEnabled();     // 지우기·고치기는 된다
});

test("목록 읽기 실패는 빈 상태로 보이지 않는다", async () => {
  server.use(http.get("/api/admin/nsync-site-limits", () => HttpResponse.json({ detail: "boom" }, { status: 500 })));
  wrap();
  expect(await screen.findByRole("alert")).toHaveTextContent(/^Site 쌍 한도를 불러오지 못했습니다: /);
  expect(screen.queryByText(/^정한 쌍이 없습니다/)).toBeNull();
});

// 「쌍 추가」의 중복 검사는 읽은 목록이 근거다. 목록을 모르는 채 열면 이미 있는 쌍을 경고 없이 저장하고, PUT 은 전체 치환이라 비운 칸의
// 기존 한도까지 지운다(2026-12-22 리뷰 실증: 노드 2 · 프로세스 4 → 노드 7 · 한도 없음).
test("목록을 못 읽었으면 「쌍 추가」를 열지 않고 이유를 말한다", async () => {
  limits = [row("본사", "DC2", 2, 4)];
  server.use(http.get("/api/admin/nsync-site-limits", () => HttpResponse.json({ detail: "boom" }, { status: 500 })));
  wrap();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    /이미 있는 쌍인지 확인할 수 없어 목록을 읽을 때까지 쌍을 추가할 수 없습니다\.$/);
  expect(screen.queryByRole("button", { name: "쌍 추가" })).toBeNull();
});

test("목록 응답을 기다리는 동안에도 「쌍 추가」는 열리지 않고, 목록이 오면 열린다", async () => {
  limits = [row("본사", "DC2", 2, 4)];
  let release: () => void = () => {};
  const gate = new Promise<void>((r) => { release = r; });
  let storagesRead = false;
  server.use(
    http.get("/api/admin/storages", () => { storagesRead = true; return HttpResponse.json(storages); }),
    http.get("/api/admin/nsync-site-limits", async () => { await gate; return HttpResponse.json(limits); }));
  wrap();
  await waitFor(() => expect(storagesRead).toBe(true));
  await new Promise((r) => setTimeout(r, 30));                 // 스토리지 응답은 그려졌다 -- 남은 것은 한도 목록뿐
  expect(screen.getByText("불러오는 중…")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "쌍 추가" })).toBeNull();
  release();
  expect(await screen.findByRole("button", { name: "쌍 추가" })).toBeEnabled();
});

test("받아 둔 목록이 있으면 재조회가 실패해도 추가는 열리고, 중복 검사는 직전 목록으로 한다", async () => {
  limits = [row("본사", "DC2", 2, 4)];
  let fail = false;
  server.use(
    http.get("/api/admin/nsync-site-limits", () => (fail ? HttpResponse.json({ detail: "boom" }, { status: 500 }) : HttpResponse.json(limits))),
    http.delete("/api/admin/nsync-site-limits", () => { fail = true; return HttpResponse.json({ detail: "boom" }, { status: 500 }); }));
  wrap();
  await userEvent.click(await screen.findByRole("button", { name: "본사 → DC2 한도 삭제" }));
  await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "삭제 확인" }));
  expect(await screen.findByText(/^최신 목록을 다시 읽지 못했습니다\(표시는 직전 값\)/)).toBeInTheDocument();
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "취소" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const dlg = await openAdd();
  await userEvent.selectOptions(within(dlg).getByRole("combobox", { name: "소스 Site" }), "본사");
  await userEvent.selectOptions(within(dlg).getByRole("combobox", { name: "목적지 Site" }), "DC2");
  await userEvent.type(within(dlg).getByRole("textbox", { name: "노드(면당)" }), "7");
  expect(within(dlg).getByRole("alert")).toHaveTextContent(/^이미 한도가 있는 쌍입니다/);
  expect(saveBtn(dlg)).toBeDisabled();
});
