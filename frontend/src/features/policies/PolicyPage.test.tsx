import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider, QueryClient } from "@tanstack/react-query";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router-dom";
import { beforeAll, afterAll, afterEach, test, expect } from "vitest";
import { PolicyPage } from "./PolicyPage";
import { policyToolPath } from "./PolicyTabs";
import { POLICY_TOOLS, type PolicyTool } from "./policyText";

// 도구 정책 화면(2026-12-22 -- 도구 넷이 한 페이지에 있던 PoliciesList.test 를 옮겼다: 값·검증·문구 단언은 그대로 새 자리에서).
// nsync 화면에는 「Site 쌍별 추가 한도」가 함께 있다 -- 이 파일은 도구 정책이 관심사라 빈 목록만 준다(그 카드는
// SiteLimitsSection.test, 허용 쌍 편집기는 SyncPairsPanel.test 가 고정).
const server = setupServer(
  http.get("/api/admin/storages", () => HttpResponse.json([])),
  http.get("/api/admin/nsync-site-limits", () => HttpResponse.json([])),
);
beforeAll(() => server.listen()); afterEach(() => server.resetHandlers()); afterAll(() => server.close());

const POLICIES = [
  { tool: "scan", max_nodes: 4, procs_per_node: 8, queue: "dms-data",
    default_priority: "mid", max_priority: "high",
    preview_timeout_seconds: null, execution_timeout_seconds: 3600,
    enabled: 1, updated_at: "2026-08-05T00:00:00Z", updated_by: "admin" },
  { tool: "dsync", max_nodes: 8, procs_per_node: 8, queue: "dms-data",
    default_priority: "mid", max_priority: "high",
    preview_timeout_seconds: 3600, execution_timeout_seconds: 259200,
    enabled: 1, updated_at: "2026-08-05T00:00:00Z", updated_by: "admin" },
  { tool: "nsync", max_nodes: 8, procs_per_node: 8, queue: "dms-data",
    default_priority: "mid", max_priority: "high",
    preview_timeout_seconds: 3600, execution_timeout_seconds: 259200,
    enabled: 1, updated_at: "2026-08-05T00:00:00Z", updated_by: "admin" },
  { tool: "rm", max_nodes: 4, procs_per_node: 8, queue: "dms-data",
    default_priority: "mid", max_priority: "high",
    preview_timeout_seconds: 1800, execution_timeout_seconds: 3600,
    enabled: 1, updated_at: "2026-08-05T00:00:00Z", updated_by: "admin" },
];

function wrap(tool: PolicyTool) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[policyToolPath(tool)]}><PolicyPage tool={tool} /></MemoryRouter>
    </QueryClientProvider>,
  );
}

const sheet = (tool: PolicyTool) => screen.findByRole("article", { name: `${tool} 정책` });

/** dl 한 묶음의 [라벨, 값] -- 값은 dd 의 첫 글자 노드(보조 줄은 따로 단언한다). */
const terms = (dl: Element) => Array.from(dl.children).map((c) => [c.querySelector("dt")!.textContent,
                                                                   c.querySelector("dd")!.firstChild!.textContent]);
/** 병렬 자원 곱셈식 한 줄(「기본값」 또는 「배치 지정 상한」). */
const equation = (card: HTMLElement, row: "기본값" | "배치 지정 상한") =>
  terms(within(card).getByRole("group", { name: row }).querySelector("dl")!);
const total = (card: HTMLElement, row: "기본값" | "배치 지정 상한") => equation(card, row).pop();
/** 시트의 구획(제목으로 찾는다). */
const block = (card: HTMLElement, title: string) =>
  within(card).getByRole("heading", { name: title, level: 3 }).closest("section")!;
const facts = (card: HTMLElement, title: string) => terms(block(card, title).querySelector("dl")!);

test("타임아웃은 사람 단위가 큰 글자, 초는 보조 줄이다", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  wrap("dsync");
  const dsync = await sheet("dsync");
  expect(facts(dsync, "타임아웃")).toEqual([["미리보기", "1시간"], ["실행", "3일"]]);
  expect(within(dsync).getByText("3,600초")).toBeInTheDocument();
  expect(within(dsync).getByText("259,200초")).toBeInTheDocument();
});

test("editing a policy sends the correct PUT body, including null preview timeout when cleared", async () => {
  let capturedBody: unknown;
  server.use(
    http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)),
    http.put("/api/admin/policies/:tool", async ({ request }) => {
      capturedBody = await request.json();
      return HttpResponse.json({ ...POLICIES[1], max_nodes: 16, preview_timeout_seconds: null,
                                 override_max_nodes: null, override_max_procs_per_node: null });
    }));
  wrap("dsync");
  const row = await sheet("dsync");
  await userEvent.click(within(row).getByRole("button", { name: "수정" }));

  const maxNodes = await screen.findByRole("spinbutton", { name: "최대 노드" });
  await userEvent.clear(maxNodes);
  await userEvent.type(maxNodes, "16");

  const previewTimeout = screen.getByRole("spinbutton", { name: "미리보기 타임아웃(초)" });
  await userEvent.clear(previewTimeout);

  await userEvent.click(screen.getByRole("button", { name: "저장" }));

  expect(capturedBody).toEqual({
    max_nodes: 16, procs_per_node: 8, queue: "dms-data",
    default_priority: "mid", max_priority: "high",
    preview_timeout_seconds: null, execution_timeout_seconds: 259200,
    enabled: true,
    // 배치 지정 상한 두 키는 늘 싣는다(비움 = 명시 null -- 서버는 키 부재를 「유지」로 읽는다, 2026-12-15)
    override_max_nodes: null, override_max_procs_per_node: null,
  });
  // 응답이 보낸 상한을 돌려주면(새 서버) 창이 닫힌다
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("숫자 필드를 지우면 빈 칸(0 이 아님) + 인라인 오류 + 저장 비활성", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  wrap("scan");
  const row = await sheet("scan");
  await userEvent.click(within(row).getByRole("button", { name: "수정" }));
  const maxNodes = await screen.findByRole("spinbutton", { name: "최대 노드" });
  await userEvent.clear(maxNodes);
  // 결함 회귀 그물: number 상태 시절엔 Number("")=0 이 "0"으로 그려져 필드를
  // 비우는 것 자체가 불가능했다.
  expect(maxNodes).toHaveValue(null);
  expect(screen.getByText("최대 노드: 값을 입력하세요")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "저장" })).toBeDisabled();
  // 다시 치면 친 그대로 보인다("08" 잔류 없음 — 문자열 상태라 표시 = 상태)
  await userEvent.type(maxNodes, "8");
  expect(maxNodes).toHaveValue(8);
  expect(screen.queryByText("최대 노드: 값을 입력하세요")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "저장" })).toBeEnabled();
});

test("0·음수는 서버까지 가기 전에 인라인 오류로 막는다(pydantic ge=1 미러)", async () => {
  const calls: string[] = [];
  server.use(
    http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)),
    http.put("/api/admin/policies/:tool", () => { calls.push("put"); return HttpResponse.json(POLICIES[0]); }));
  wrap("scan");
  const row = await sheet("scan");
  await userEvent.click(within(row).getByRole("button", { name: "수정" }));
  const et = await screen.findByRole("spinbutton", { name: "실행 타임아웃(초)" });
  await userEvent.clear(et);
  await userEvent.type(et, "0");
  expect(screen.getByText("실행 타임아웃: 1 이상의 정수여야 합니다")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  expect(calls).toEqual([]);   // 저장이 비활성이라 PUT 이 나가지 않았다
});

test("노드당 프로세스 1024 초과는 인라인 오류로 막는다(서버 PolicyBody le=1024 미러)", async () => {
  // 2026-10-16 리뷰: 서버가 1025 이상을 422 로 거절한다(워커 빌더의 워커당 rank 상한) — 서버의 원시 pydantic 문구 대신
  // 필드 밑에 한국어로 말하고 저장을 막는다.
  const calls: string[] = [];
  server.use(
    http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)),
    http.put("/api/admin/policies/:tool", () => { calls.push("put"); return HttpResponse.json(POLICIES[0]); }));
  wrap("scan");
  const row = await sheet("scan");
  await userEvent.click(within(row).getByRole("button", { name: "수정" }));
  const ppn = await screen.findByRole("spinbutton", { name: "노드당 프로세스" });
  expect(ppn).toHaveAttribute("max", "1024");
  await userEvent.clear(ppn);
  await userEvent.type(ppn, "1025");
  expect(screen.getByText("노드당 프로세스: 1024 이하여야 합니다")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "저장" })).toBeDisabled();
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  expect(calls).toEqual([]);
  await userEvent.clear(ppn);
  await userEvent.type(ppn, "1024");                 // 상한 자체는 허용
  expect(screen.queryByText("노드당 프로세스: 1024 이하여야 합니다")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "저장" })).toBeEnabled();
});

test("shows an inline message when the PUT returns 422 invalid_priority", async () => {
  server.use(
    http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)),
    http.put("/api/admin/policies/:tool", () => HttpResponse.json({ detail: "invalid_priority" }, { status: 422 })));
  wrap("scan");
  const row = await sheet("scan");
  await userEvent.click(within(row).getByRole("button", { name: "수정" }));
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  expect(await screen.findByText("우선순위 값이 올바르지 않습니다")).toBeInTheDocument();
});

// ---- 2026-09-30 정책 UI 개선: 도구별 카드 + 값의 뜻 ------------------------------------

test("시트: 용도 설명·병렬도(노드 × 노드당 프로세스 = 최대)·타임아웃 없음을 사람이 읽게 보인다", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  const view = wrap("scan");
  const scan = await sheet("scan");
  // 제목은 정책 키(사용자 결정 2026-10-01: 한국어 이름 대신 dsync·nsync 등) -- 도구명이 다른 scan·rm 만 옆에 dscan·drm
  expect(within(scan).getByRole("heading", { name: "scan", level: 2 })).toBeInTheDocument();
  expect(within(scan).getByText("dscan")).toBeInTheDocument();
  expect(within(scan).queryByText("스캔")).not.toBeInTheDocument();
  expect(within(scan).getByText(/파일 수·용량·데이터 온도/)).toBeInTheDocument();
  expect(within(scan).getByText("활성")).toBeInTheDocument();
  // 노드·노드당 프로세스는 「기본값」과 「배치 지정 상한」 두 줄(2026-12-15) -- 상한을 정하지 않은 행(옛 응답의 키 부재 포함)도 생략하지
  // 않는다
  expect(equation(scan, "기본값")).toEqual([["노드", "4"], ["노드당 프로세스", "8"], ["최대 프로세스", "32"]]);
  expect(equation(scan, "배치 지정 상한")).toEqual([["노드", "4"], ["노드당 프로세스", "8"], ["최대 프로세스", "32"]]);
  // 미리보기 타임아웃: scan 은 미리보기가 없어 값이 쓰이지 않는다(2026-11-11 -- 옛 단언 「없음」(null)은 preview 값이 사전 점검
  // 시한으로도 쓰이던 11-04 이전 의미였다). null 의 「없음」은 미리보기가 있는 도구의 것이다.
  expect(facts(scan, "타임아웃")).toEqual([["미리보기", "쓰지 않음"], ["실행", "1시간"]]);
  expect(within(scan).getByText("scan 은 미리보기가 없습니다")).toBeInTheDocument();
  // 노드당 프로세스 = 워커 CPU 요청 코어, 노드 CPU 상한에서 줄어든다(2026-10-16) -- 시트의 설명 칸
  expect(within(scan).getByText(/워커는 노드당 프로세스 수만큼 CPU 코어를 요청합니다/)).toBeInTheDocument();
  view.unmount();
  // dsync 와 nsync 의 차이가 화면에 있다(같은 노드 공존 vs 노드 간).
  wrap("nsync");
  const nsync = await sheet("nsync");
  expect(within(nsync).getByText(/함께 마운트한 노드가 없을 때/)).toBeInTheDocument();
  // nsync 의 최대 노드는 면당(소스·목적지 각각) -- 합계는 2배(placement.resolve_fanout). 그 2 가 식에 드러난다.
  expect(equation(nsync, "기본값")).toEqual(
    [["노드(면당)", "8"], ["노드당 프로세스", "8"], ["면(소스·목적지)", "2"], ["최대 프로세스", "128"]]);
  expect(within(nsync).getByText(/^상한을 따로 정하지 않음 — 기본값과 같습니다/)).toBeInTheDocument();
});

test("비활성 정책은 시트에 거부 결과를 경고한다", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(
    [{ ...POLICIES[3], enabled: 0 }])));
  wrap("rm");
  const rm = await sheet("rm");
  expect(within(rm).getByText("비활성")).toBeInTheDocument();
  expect(within(rm).getByText(/계획 단계에서 거부됩니다\(policy_disabled\)/)).toBeInTheDocument();
});

test("수정 다이얼로그는 병렬 자원·스케줄링·타임아웃·상태로 묶이고, 초를 사람 단위로 보조 표기한다", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  wrap("dsync");
  const card = await sheet("dsync");
  await userEvent.click(within(card).getByRole("button", { name: "수정" }));
  for (const g of ["병렬 자원", "스케줄링", "타임아웃", "상태"])
    expect(await screen.findByRole("group", { name: g })).toBeInTheDocument();
  expect(screen.getByText("최대 64개 프로세스로 실행됩니다")).toBeInTheDocument();
  expect(screen.getByText("= 3일")).toBeInTheDocument();               // 259200s
  expect(screen.getByText("= 1시간")).toBeInTheDocument();             // 3600s
});

test("한 화면에 도구 하나 · 제목은 정책 키(dsync·nsync 등) -- 한국어 이름 없음(사용자 결정 2026-10-01)", async () => {
  // 옛 화면은 카드 넷이 세로로 쌓였다(2026-10-01 「한 줄에 하나」). 2026-12-22 부터 도구마다 주소가 따로다.
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  for (const tool of POLICY_TOOLS) {
    const view = wrap(tool);
    const card = await sheet(tool);
    expect(screen.getAllByRole("article")).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("정책");
    expect(within(card).getByRole("heading", { level: 2 })).toHaveTextContent(tool);
    for (const ko of ["동기화", "노드 간 동기화", "삭제", "스캔"])
      expect(screen.queryByText(ko)).not.toBeInTheDocument();
    // 키 = 도구명이면 덧붙이지 않는다
    const binary = { dsync: null, nsync: null, scan: "dscan", rm: "drm" }[tool];
    if (binary === null) expect(within(card).queryByText(/실행 도구/)).not.toBeInTheDocument();
    else expect(within(card).getByText(binary)).toBeInTheDocument();
    view.unmount();
  }
});

// ---- 2026-11-11 전수조사 수정 -----------------------------------------------------------------------------------------
test("scan 의 미리보기 타임아웃은 값이 있어도 「쓰지 않음」, null 인 dsync 는 「없음」", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json([
    { ...POLICIES[0], preview_timeout_seconds: 43200 }, { ...POLICIES[1], preview_timeout_seconds: null }])));
  const view = wrap("scan");
  const scan = await sheet("scan");
  expect(facts(scan, "타임아웃")[0]).toEqual(["미리보기", "쓰지 않음"]);
  expect(within(scan).queryByText("12시간")).toBeNull();
  expect(within(scan).queryByText("43,200초")).toBeNull();
  view.unmount();
  wrap("dsync");
  const dsync = await sheet("dsync");
  expect(facts(dsync, "타임아웃")[0]).toEqual(["미리보기", "없음"]);
  expect(within(dsync).getByText("제한 시간을 두지 않습니다")).toBeInTheDocument();
});

test("큐를 비우거나 k8s 이름 규칙 밖이면 인라인 오류 + 저장 비활성, 앞뒤 공백은 지워 보낸다", async () => {
  // 빈 큐는 Volcano 가 default 큐로 채워 dms-data 한도 밖에서 돌고, 규칙 밖 이름은 없는 큐라 잡 생성이 전부 실패한다.
  let captured: { queue?: string } | null = null;
  server.use(
    http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)),
    http.put("/api/admin/policies/:tool", async ({ request }) => {
      captured = await request.json() as { queue?: string }; return HttpResponse.json(POLICIES[1]); }));
  wrap("dsync");
  const card = await sheet("dsync");
  await userEvent.click(within(card).getByRole("button", { name: "수정" }));
  const queue = await screen.findByRole("textbox", { name: "큐" });
  await userEvent.clear(queue);
  expect(screen.getByText("큐: 값을 입력하세요")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "저장" })).toBeDisabled();
  await userEvent.type(queue, "   ");
  expect(screen.getByText("큐: 값을 입력하세요")).toBeInTheDocument();
  await userEvent.clear(queue);
  await userEvent.type(queue, "DMS data");
  expect(screen.getByText(/큐: 소문자·숫자·하이픈·점만 쓸 수 있습니다/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "저장" })).toBeDisabled();
  await userEvent.clear(queue);
  await userEvent.type(queue, " dms-data ");
  expect(screen.queryByText(/^큐: /)).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(captured?.queue).toBe("dms-data"));
});

test("최대 노드·타임아웃은 int4 상한(2147483647)을 넘으면 인라인 오류로 막는다(서버 le 미러 -- PostgreSQL 500 방지)", async () => {
  const calls: string[] = [];
  server.use(
    http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)),
    http.put("/api/admin/policies/:tool", () => { calls.push("put"); return HttpResponse.json(POLICIES[1]); }));
  wrap("dsync");
  const card = await sheet("dsync");
  await userEvent.click(within(card).getByRole("button", { name: "수정" }));
  for (const [name, label] of [["최대 노드", "최대 노드"], ["실행 타임아웃(초)", "실행 타임아웃"],
                               ["미리보기 타임아웃(초)", "미리보기 타임아웃"]]) {
    const input = await screen.findByRole("spinbutton", { name });
    await userEvent.clear(input);
    await userEvent.type(input, "9999999999");
    expect(screen.getByText(`${label}: 2147483647 이하여야 합니다`)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "저장" })).toBeDisabled();
    await userEvent.clear(input);
    await userEvent.type(input, "2147483647");                // 상한 자체는 허용
    expect(screen.queryByText(`${label}: 2147483647 이하여야 합니다`)).toBeNull();
  }
  expect(screen.getByRole("button", { name: "저장" })).toBeEnabled();
  expect(calls).toEqual([]);
});

test("nsync 의 기본 우선순위는 쓰이지 않는다: 시트는 「dsync 따름」, 수정 창은 칸을 잠그고 이유를, dsync 엔 nsync 에도 적용됨을", async () => {
  // domain.resolve_priority 가 sync 를 늘 dsync 정책에 대응시킨다 -- nsync 행의 default_priority 는 죽은 값이다.
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  const view = wrap("dsync");
  const dsync = await sheet("dsync");
  expect(facts(dsync, "스케줄링")).toEqual([["큐(Volcano)", "dms-data"], ["기본 우선순위", "mid"], ["최대 우선순위", "high"]]);
  expect(within(dsync).getByText(/기본값은 nsync 로 실행되는 sync 에도 적용/)).toBeInTheDocument();
  view.unmount();
  wrap("nsync");
  const nsync = await sheet("nsync");
  expect(facts(nsync, "스케줄링")).toEqual([["큐(Volcano)", "dms-data"], ["기본 우선순위", "dsync 따름"], ["최대 우선순위", "high"]]);
  expect(within(nsync).getByText(/기본값은 dsync 정책 값을 씁니다/)).toBeInTheDocument();
  await userEvent.click(within(nsync).getByRole("button", { name: "수정" }));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByRole("combobox", { name: "기본 우선순위" })).toBeDisabled();
  expect(within(dialog).getByRole("combobox", { name: "최대 우선순위" })).toBeEnabled();
  expect(within(dialog).getByText(/sync 의 기본 우선순위는 dsync 정책 값을 씁니다/)).toBeInTheDocument();
});

test("값의 순서: 병렬 자원(기본값 → 배치 지정 상한) → 스케줄링 → 타임아웃, 마지막 수정은 시트 끝", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  wrap("dsync");
  const dsync = await sheet("dsync");
  expect(within(dsync).getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual(
    ["병렬 자원", "스케줄링", "타임아웃", "노드 CPU 상한", "바꾼 값이 적용되는 때"]);
  expect(within(dsync).getAllByRole("group").map((g) => g.getAttribute("aria-label"))).toEqual(["기본값", "배치 지정 상한"]);
  expect(dsync.lastElementChild).toHaveTextContent("마지막 수정 2026-08-05 09:00:00 KST · admin");
});

// ---- 2026-12-15 정책 기본값·배치 지정 상한 분리(사용자 결정 「정책을 기본값·상한 둘로」) ---------------------------------------------

const WITH_OVERRIDE = [
  { ...POLICIES[1], override_max_nodes: 16, override_max_procs_per_node: 32 },
  { ...POLICIES[2], override_max_nodes: null, override_max_procs_per_node: 32 },
];

test("배치 지정 상한: 정했으면 낮춰짐 안내와 총 프로세스, 안 정했으면 「기본값과 같습니다」를 생략하지 않는다", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json([...WITH_OVERRIDE, POLICIES[3]])));
  let view = wrap("dsync");
  const dsync = await sheet("dsync");
  expect(equation(dsync, "기본값")).toEqual([["노드", "8"], ["노드당 프로세스", "8"], ["최대 프로세스", "64"]]);
  expect(equation(dsync, "배치 지정 상한")).toEqual([["노드", "16"], ["노드당 프로세스", "32"], ["최대 프로세스", "512"]]);
  const cap = within(dsync).getByRole("group", { name: "배치 지정 상한" });
  expect(cap).toHaveTextContent("배치가 더 크게 지정하면 이 상한으로 낮춰집니다.");
  expect(cap).not.toHaveTextContent("따로 정하지 않음");
  view.unmount();
  // nsync: 노드 상한 null(= 기본값과 같음)·프로세스만 32 -- 면당·양쪽 합계
  view = wrap("nsync");
  const nsync = await sheet("nsync");
  expect(total(nsync, "기본값")).toEqual(["최대 프로세스", "128"]);
  expect(equation(nsync, "배치 지정 상한")).toEqual(
    [["노드(면당)", "8"], ["노드당 프로세스", "32"], ["면(소스·목적지)", "2"], ["최대 프로세스", "512"]]);
  expect(within(nsync).getByRole("group", { name: "배치 지정 상한" })).toHaveTextContent(
    "이 상한으로 낮춰집니다. 노드는 상한을 따로 정하지 않음 — 기본값과 같습니다.");
  view.unmount();
  // rm(키 부재 = 옛 응답): 기본값과 같음으로 읽고 생략하지 않는다(2026-12-15 사고의 침묵)
  wrap("rm");
  const rm = await sheet("rm");
  expect(equation(rm, "배치 지정 상한")).toEqual([["노드", "4"], ["노드당 프로세스", "8"], ["최대 프로세스", "32"]]);
  expect(within(rm).getByRole("group", { name: "배치 지정 상한" })).toHaveTextContent(
    "상한을 따로 정하지 않음 — 기본값과 같습니다. 배치가 더 크게 지정해도 기본값까지입니다.");
  // 적용 시점(진행 중 배치의 아직 시작하지 않은 항목 포함)
  expect(within(rm).getByText(/진행 중인 배치의 아직 시작하지 않은 항목도 포함하고, 이미 계획된 항목은 그대로입니다/)).toBeInTheDocument();
});

test("변조된 배치 지정 상한은 지어내지 않고 「?」와 거부 경고로 보인다(null ≠ 0)", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json([
    { ...POLICIES[1], override_max_nodes: 16, override_max_procs_per_node: 0 }])));
  wrap("dsync");
  const dsync = await sheet("dsync");
  expect(equation(dsync, "배치 지정 상한")).toEqual([["노드", "16"], ["노드당 프로세스", "?"], ["최대 프로세스", "?"]]);
  expect(within(dsync).getByText("배치 지정 상한 값이 올바르지 않습니다(노드당 프로세스) — 지정한 배치는 계획 때 거부됩니다")).toBeInTheDocument();
  expect(total(dsync, "기본값")).toEqual(["최대 프로세스", "64"]);      // 기본값 줄은 그대로다
});

test("정책을 못 읽으면 사유를, 그 도구의 행이 없으면 거부된다는 사실을 말한다", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json({ detail: "boom" }, { status: 500 })));
  const view = wrap("scan");
  expect(await screen.findByRole("alert")).toHaveTextContent(/^정책을 불러오지 못했습니다: /);
  expect(screen.queryByRole("article")).toBeNull();
  view.unmount();
  server.use(http.get("/api/admin/policies", () => HttpResponse.json([POLICIES[0]])));
  wrap("rm");
  expect(await screen.findByText(/^rm 정책이 없습니다 — .*\(missing_policy\)/)).toBeInTheDocument();
});

test("nsync: Site 쌍 표의 「실제 적용」도 읽기 실패와 행 없음을 갈라 말한다 -- 바로 위 카드와 같은 사실", async () => {
  server.use(
    http.get("/api/admin/storages", () => HttpResponse.json([{ storage_name: "a", site: "본사", mount_path: "/a", managed_root: "/a",
      backend_type: "nfs", enabled: 1, user_enabled: 1, status: "Ready", status_detail: null }])),
    http.get("/api/admin/nsync-site-limits", () => HttpResponse.json([
      { source_site: "본사", destination_site: "본사", max_nodes: 2, procs_per_node: null }])),
    http.get("/api/admin/policies", () => HttpResponse.json([POLICIES[1]])));
  const view = wrap("nsync");
  expect(await screen.findByText("nsync 정책이 없어 견줄 수 없음")).toBeInTheDocument();
  expect(screen.getByText(/^nsync 정책이 없습니다 — /)).toBeInTheDocument();
  view.unmount();
  server.use(http.get("/api/admin/policies", () => HttpResponse.json({ detail: "boom" }, { status: 500 })));
  wrap("nsync");
  expect(await screen.findByText("정책을 읽지 못해 견줄 수 없음")).toBeInTheDocument();
  expect(screen.queryByText(/정책이 없어 견줄 수 없음/)).toBeNull();
});

test("병렬 자원 숫자는 좁은 폭에서도 아래 값(text-lg)보다 작아지지 않는다 -- 합계 1,024 까지는 더 크다", async () => {
  // 375 에서 합계가 다섯 글자면 모두 text-base(16px)로 줄어 스케줄링·타임아웃 값(18px)보다 작았다(2026-12-22 리뷰)
  const figures = (card: HTMLElement) => Array.from(card.querySelectorAll("[role=group] dd"));
  server.use(http.get("/api/admin/policies", () => HttpResponse.json([
    { ...POLICIES[2], override_max_nodes: 16, override_max_procs_per_node: 32 }])));
  const view = wrap("nsync");
  const nsync = await sheet("nsync");
  expect(total(nsync, "배치 지정 상한")).toEqual(["최대 프로세스", "1,024"]);
  for (const dd of figures(nsync)) expect(dd).toHaveClass("text-xl");                  // 두 식의 모든 숫자가 같은 크기
  view.unmount();
  server.use(http.get("/api/admin/policies", () => HttpResponse.json([
    { ...POLICIES[2], override_max_nodes: 64, override_max_procs_per_node: 1024 }])));
  wrap("nsync");
  const big = await sheet("nsync");
  expect(total(big, "배치 지정 상한")).toEqual(["최대 프로세스", "131,072"]);
  for (const dd of figures(big)) expect(dd).toHaveClass("text-lg");
});

test("받아 둔 정책은 재조회가 실패해도 남고 경고만 얹는다", async () => {
  let fail = false;
  server.use(
    http.get("/api/admin/policies", () => fail ? HttpResponse.json({ detail: "boom" }, { status: 500 })
      : HttpResponse.json(POLICIES)),
    http.put("/api/admin/policies/:tool", () => {
      fail = true;
      return HttpResponse.json({ ...POLICIES[0], override_max_nodes: null, override_max_procs_per_node: null });
    }));
  wrap("scan");
  await openPolicy("scan");
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  expect(await screen.findByText(/^최신 정책을 다시 읽지 못했습니다\(표시는 직전 값\)/)).toBeInTheDocument();
  expect(total(await sheet("scan"), "기본값")).toEqual(["최대 프로세스", "32"]);
});

async function openPolicy(tool: PolicyTool) {
  const card = await sheet(tool);
  await userEvent.click(within(card).getByRole("button", { name: "수정" }));
  return screen.findByRole("dialog");
}
const openDsync = () => openPolicy("dsync");

test("수정 창: 병렬 자원이 기본값·배치 지정 상한 두 묶음 · 상한 칸은 저장값(없으면 빈칸)에서 시작 · 적용 시점 문장", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(WITH_OVERRIDE)));
  wrap("dsync");
  const dlg = await openDsync();
  expect(within(dlg).getByText("기본값 — 단건 작업과 노드·프로세스를 비운 배치")).toBeInTheDocument();
  expect(within(dlg).getByText("배치 지정 상한 — 배치가 노드·프로세스를 지정할 때")).toBeInTheDocument();
  expect(within(dlg).getByRole("spinbutton", { name: "최대 노드" })).toHaveValue(8);
  expect(within(dlg).getByRole("spinbutton", { name: "배치 지정 상한: 노드" })).toHaveValue(16);
  expect(within(dlg).getByRole("spinbutton", { name: "배치 지정 상한: 노드당 프로세스" })).toHaveValue(32);
  expect(within(dlg).getByRole("spinbutton", { name: "배치 지정 상한: 노드당 프로세스" }))
    .toHaveAttribute("placeholder", "비우면 기본값과 같음");
  expect(within(dlg).getByText(/노드 CPU 상한으로 더 줄어들 수 있습니다/)).toBeInTheDocument();
  expect(within(dlg).queryByText(/줄 수 있습니다/)).toBeNull();
  expect(within(dlg).getByText(/이미 계획된 항목\(미리보기 확인 대기 포함\)은 그대로입니다/)).toBeInTheDocument();
  expect(within(dlg).getByText("최대 64개 프로세스로 실행됩니다 · 배치 지정 시 최대 512개")).toBeInTheDocument();
  expect(within(dlg).queryByText(/Site 쌍/)).toBeNull();                     // dsync 에는 걸리지 않는 한도다
});

test("수정 창(nsync): 배치 지정 상한보다 우선하는 Site 쌍별 추가 한도를 말한다", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(WITH_OVERRIDE)));
  wrap("nsync");
  const dlg = await openPolicy("nsync");
  expect(within(dlg).getByText(/Site 쌍에 추가 한도가 있으면 기본값도 지정한 값도 그 한도까지 줄어듭니다\(배치 지정 상한보다 우선\)/)).toBeInTheDocument();
});

// 접근 이름 = 「배치 지정 상한: 」 + 보이는 라벨(2026-12-15 dms-ssc 이식 검토 -- WCAG 2.5.3 Label in Name). 예전 「…: 최대 노드」는
// nsync 의 보이는 「노드(면당)」를 담지 않았다. name 문자열은 정확히 일치로 찾는다(「…: 노드」가 「…: 노드당 프로세스」를 잡지 않는다).
test.each([
  ["dsync", "노드", 16],
  ["nsync", "노드(면당)", null],
] as const)("수정 창(%s): 배치 지정 상한 노드 칸의 접근 이름은 보이는 라벨 「%s」를 담는다 · 「최대」 없음", async (tool, label, value) => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(WITH_OVERRIDE)));
  wrap(tool);
  const dlg = await openPolicy(tool);
  const field = within(dlg).getByRole("spinbutton", { name: `배치 지정 상한: ${label}` });
  expect(field).toHaveValue(value);
  // 보이는 라벨 = 칸을 감싼 label 의 머리 글(접근 이름의 꼬리와 같은 문자열)
  expect(field.closest("label")?.firstChild?.textContent).toBe(label);
  expect(within(dlg).queryByRole("spinbutton", { name: /^배치 지정 상한: 최대/ })).toBeNull();
});

test("수정 창: 상한을 지우고 저장하면 body 에 null 이 명시로 실린다 · 기본값과 같은 수도 null · 친 값은 그대로", async () => {
  const bodies: Record<string, unknown>[] = [];
  server.use(
    http.get("/api/admin/policies", () => HttpResponse.json(WITH_OVERRIDE)),
    http.put("/api/admin/policies/:tool", async ({ request }) => {
      const b = await request.json() as Record<string, unknown>;
      bodies.push(b);
      return HttpResponse.json({ ...WITH_OVERRIDE[0], ...b, enabled: 1 });
    }));
  wrap("dsync");
  let dlg = await openDsync();
  await userEvent.clear(within(dlg).getByRole("spinbutton", { name: "배치 지정 상한: 노드" }));
  const procs = within(dlg).getByRole("spinbutton", { name: "배치 지정 상한: 노드당 프로세스" });
  await userEvent.clear(procs);
  await userEvent.type(procs, "8");                           // 기본값과 같은 수 = 비움과 같은 뜻
  await userEvent.click(within(dlg).getByRole("button", { name: "저장" }));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({ override_max_nodes: null, override_max_procs_per_node: null });
  expect(Object.keys(bodies[0])).toEqual(expect.arrayContaining(["override_max_nodes", "override_max_procs_per_node"]));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  // 다시 열어 값을 넣으면 그 값
  dlg = await openDsync();
  const nodes = within(dlg).getByRole("spinbutton", { name: "배치 지정 상한: 노드" });
  await userEvent.clear(nodes);
  await userEvent.type(nodes, "24");
  await userEvent.click(within(dlg).getByRole("button", { name: "저장" }));
  await waitFor(() => expect(bodies).toHaveLength(2));
  expect(bodies[1]).toMatchObject({ override_max_nodes: 24, override_max_procs_per_node: 32 });
});

test("수정 창: 상한이 기본값보다 작거나 위생 상한을 넘으면 인라인 오류 + 저장 비활성 · 기본값을 올려서 생긴 경우도 같은 칸", async () => {
  const calls: string[] = [];
  server.use(
    http.get("/api/admin/policies", () => HttpResponse.json(WITH_OVERRIDE)),
    http.put("/api/admin/policies/:tool", () => { calls.push("put"); return HttpResponse.json(WITH_OVERRIDE[0]); }));
  wrap("dsync");
  const dlg = await openDsync();
  const procs = within(dlg).getByRole("spinbutton", { name: "배치 지정 상한: 노드당 프로세스" });
  await userEvent.clear(procs);
  await userEvent.type(procs, "4");
  expect(within(dlg).getByText("배치 지정 상한은 기본값 8 이상이어야 합니다 — 비우면 기본값과 같습니다")).toBeInTheDocument();
  expect(within(dlg).getByRole("button", { name: "저장" })).toBeDisabled();
  await userEvent.clear(procs);
  await userEvent.type(procs, "1025");
  expect(within(dlg).getByText("배치 지정 상한(노드당 프로세스): 1024 이하여야 합니다")).toBeInTheDocument();
  await userEvent.clear(procs);
  await userEvent.type(procs, "32");
  expect(within(dlg).getByRole("button", { name: "저장" })).toBeEnabled();
  // 기본값(노드 8)을 20 으로 올리면 저장된 상한 16 이 기본값보다 작다 -- 같은 칸에서 말한다(비우면 풀린다)
  const def = within(dlg).getByRole("spinbutton", { name: "최대 노드" });
  await userEvent.clear(def);
  await userEvent.type(def, "20");
  expect(within(dlg).getByText("배치 지정 상한은 기본값 20 이상이어야 합니다 — 비우면 기본값과 같습니다")).toBeInTheDocument();
  await userEvent.clear(within(dlg).getByRole("spinbutton", { name: "배치 지정 상한: 노드" }));
  expect(within(dlg).queryByText(/배치 지정 상한은 기본값/)).toBeNull();
  expect(within(dlg).getByRole("button", { name: "저장" })).toBeEnabled();
  expect(calls).toEqual([]);
});

// 옛 API(≤d64)는 모르는 키를 버리고 DELETE+INSERT 로 두 칸을 비운다(NULL). 응답은 SELECT * 라 마이그레이션 전이면 두 키가 없고,
// 뒤면(새 api 파드의 migrate initContainer 가 칸을 더한 뒤 -- 롤링 배포의 실제 창, 2026-12-15 dms-ssc 이식 검토) null 로 실린다.
// 뒤쪽은 키 존재 검사를 지나 값 비교만 잡는다 -- 예전 이 시험은 앞쪽(키 없음)만 봐서 값 비교를 빼도 초록이었다. 값 비교는 칸마다
// 따로라 뒤쪽은 칸마다 한 번씩 친다(2026-12-15 재검토: 노드당 프로세스 칸만 치면 노드 칸 비교를 빼도 초록이었다).
const OLD_REPLY_NULL_KEYS = () => ({ ...POLICIES[1], override_max_nodes: null, override_max_procs_per_node: null });
test.each([
  ["마이그레이션 전 — 응답에 두 키가 없다", () => POLICIES[1], "배치 지정 상한: 노드당 프로세스", "32"],
  ["마이그레이션 뒤 — 두 키가 null 로 실린다 · 노드당 프로세스 칸", OLD_REPLY_NULL_KEYS, "배치 지정 상한: 노드당 프로세스", "32"],
  ["마이그레이션 뒤 — 두 키가 null 로 실린다 · 노드 칸", OLD_REPLY_NULL_KEYS, "배치 지정 상한: 노드", "16"],
])("수정 창: 옛 서버가 상한을 저장하지 않으면(배포 중, %s) 창을 닫지 않고 말한다 — 친 값은 남는다", async (_label, reply, name, typed) => {
  server.use(
    http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)),
    http.put("/api/admin/policies/:tool", () => HttpResponse.json(reply())));
  wrap("dsync");
  const dlg = await openDsync();
  const field = within(dlg).getByRole("spinbutton", { name });
  await userEvent.type(field, typed);
  await userEvent.click(within(dlg).getByRole("button", { name: "저장" }));
  expect(await within(dlg).findByRole("alert")).toHaveTextContent(
    "서버가 아직 배치 지정 상한을 모르는 버전입니다(배포 중) — 잠시 뒤 다시 저장하세요");
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  expect(field).toHaveValue(Number(typed));
});

test("서버 422 policy_override_below_default 는 한국어 문장으로(REASON_MESSAGES)", async () => {
  server.use(
    http.get("/api/admin/policies", () => HttpResponse.json(WITH_OVERRIDE)),
    http.put("/api/admin/policies/:tool", () =>
      HttpResponse.json({ detail: "policy_override_below_default" }, { status: 422 })));
  wrap("dsync");
  const dlg = await openDsync();
  await userEvent.click(within(dlg).getByRole("button", { name: "저장" }));
  expect(await within(dlg).findByText("배치 지정 상한은 기본값보다 작을 수 없습니다 — 비우면 기본값과 같습니다"))
    .toBeInTheDocument();
});

