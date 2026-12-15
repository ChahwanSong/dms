import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider, QueryClient } from "@tanstack/react-query";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { beforeAll, afterAll, afterEach, test, expect } from "vitest";
import { PoliciesList } from "./PoliciesList";

// 허용 쌍 편집기(SyncPairsPanel, 2026-09-30)가 같은 화면에 있다 -- 이 파일은 도구 정책이 관심사라
// 빈 목록만 준다(편집기 자체는 SyncPairsPanel.test 가 고정).
const server = setupServer(
  http.get("/api/admin/storages", () => HttpResponse.json([])),
  http.get("/api/admin/sync-pairs", () => HttpResponse.json([])),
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

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><PoliciesList /></QueryClientProvider>);
}

test("lists the four tool policies with human-readable timeouts", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  wrap();
  expect(await screen.findByText("scan")).toBeInTheDocument();
  expect(screen.getByText("dsync")).toBeInTheDocument();
  expect(screen.getAllByText("3600s (1h)").length).toBeGreaterThan(0);
  expect(screen.getAllByText("259200s (3d)").length).toBeGreaterThan(0);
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
  wrap();
  const row = (await screen.findByText("dsync")).closest("article")!;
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
  wrap();
  const row = (await screen.findByText("scan")).closest("article")!;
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
  wrap();
  const row = (await screen.findByText("scan")).closest("article")!;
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
  wrap();
  const row = (await screen.findByText("scan")).closest("article")!;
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
  wrap();
  const row = (await screen.findByText("scan")).closest("article")!;
  await userEvent.click(within(row).getByRole("button", { name: "수정" }));
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  expect(await screen.findByText("우선순위 값이 올바르지 않습니다")).toBeInTheDocument();
});

// ---- 2026-09-30 정책 UI 개선: 도구별 카드 + 값의 뜻 ------------------------------------

test("도구별 카드: 용도 설명·병렬도(노드×프로세스=최대)·타임아웃 없음을 사람이 읽게 보인다", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  wrap();
  const scan = await screen.findByRole("article", { name: "scan 정책" });
  // 제목은 정책 키(사용자 결정 2026-10-01: 한국어 이름 대신 dsync·nsync 등) -- 도구명이 다른 scan 만 옆에 dscan
  expect(within(scan).getByText("scan")).toBeInTheDocument();
  expect(within(scan).getByText("dscan")).toBeInTheDocument();
  expect(within(scan).queryByText("스캔")).not.toBeInTheDocument();
  expect(within(scan).getByText(/파일 수·용량·데이터 온도/)).toBeInTheDocument();
  // 노드·노드당 프로세스는 「기본 / 배치 지정 상한」(2026-12-15) -- 상한을 정하지 않은 행(옛 응답의 키 부재 포함)도 생략하지 않는다
  expect(within(scan).getByText("4 / 4")).toBeInTheDocument();
  expect(within(scan).getByText("8 / 8")).toBeInTheDocument();
  expect(within(scan).getByText("기본 최대 32개 프로세스")).toBeInTheDocument();
  // 미리보기 타임아웃: scan 은 미리보기가 없어 값이 쓰이지 않는다(2026-11-11 -- 옛 단언 「없음」(null)은 preview 값이 사전 점검
  // 시한으로도 쓰이던 11-04 이전 의미였다). null 의 「없음」은 미리보기가 있는 도구의 것이다.
  expect(within(scan).getByText("쓰지 않음")).toBeInTheDocument();
  expect(within(scan).getByText("scan 은 미리보기가 없습니다")).toBeInTheDocument();
  // 노드당 프로세스 = 워커 CPU 요청 코어, 노드 CPU 상한에서 줄어든다(2026-10-16) -- 머리 설명 한 번
  expect(screen.getByText(/워커는 노드당 프로세스 수만큼 CPU 코어를 요청합니다/)).toBeInTheDocument();
  // dsync 와 nsync 의 차이가 화면에 있다(같은 노드 공존 vs 노드 간).
  const nsync = screen.getByRole("article", { name: "nsync 정책" });
  expect(within(nsync).getByText(/함께 마운트한 노드가 없을 때/)).toBeInTheDocument();
  // nsync 의 최대 노드는 면당(소스·목적지 각각) -- 합계는 2배(placement.resolve_fanout).
  expect(within(nsync).getByText("소스·목적지 각각 · 배치 지정 상한을 따로 정하지 않음 — 기본값과 같음")).toBeInTheDocument();
  expect(within(nsync).getByText("기본 최대 양쪽 합계 16노드 · 128개 프로세스")).toBeInTheDocument();
});

test("비활성 정책은 카드에 거부 결과를 경고한다", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(
    [{ ...POLICIES[3], enabled: 0 }])));
  wrap();
  const rm = await screen.findByRole("article", { name: "rm 정책" });
  expect(within(rm).getByText("비활성")).toBeInTheDocument();
  expect(within(rm).getByText(/계획 단계에서 거부됩니다\(policy_disabled\)/)).toBeInTheDocument();
});

test("수정 다이얼로그는 병렬 자원·스케줄링·타임아웃·상태로 묶이고, 초를 사람 단위로 보조 표기한다", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  wrap();
  const card = (await screen.findByText("dsync")).closest("article")!;
  await userEvent.click(within(card).getByRole("button", { name: "수정" }));
  for (const g of ["병렬 자원", "스케줄링", "타임아웃", "상태"])
    expect(await screen.findByRole("group", { name: g })).toBeInTheDocument();
  expect(screen.getByText("최대 64개 프로세스로 실행됩니다")).toBeInTheDocument();
  expect(screen.getByText("= 3일")).toBeInTheDocument();               // 259200s
  expect(screen.getByText("= 1시간")).toBeInTheDocument();             // 3600s
});

test("카드는 한 줄에 하나씩, 제목은 정책 키(dsync·nsync 등) -- 한국어 이름 없음(사용자 결정 2026-10-01)", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  wrap();
  const cards = await screen.findAllByRole("article");
  expect(cards).toHaveLength(4);
  // 한 열: 카드들의 부모가 격자(2열)가 아니라 세로 스택
  const list = cards[0].parentElement!;
  expect(list.className).toContain("space-y-4");
  expect(list.className).not.toMatch(/grid-cols/);
  for (const ko of ["동기화", "노드 간 동기화", "삭제", "스캔"])
    expect(screen.queryByText(ko)).not.toBeInTheDocument();
  const dsync = screen.getByRole("article", { name: "dsync 정책" });
  expect(within(dsync).getByText("dsync")).toBeInTheDocument();
  expect(within(dsync).queryByText(/^도구/)).not.toBeInTheDocument();    // 키 = 도구명이면 덧붙이지 않는다
  const rm = screen.getByRole("article", { name: "rm 정책" });
  expect(within(rm).getByText("drm")).toBeInTheDocument();
});

// ---- 2026-11-11 전수조사 수정 -----------------------------------------------------------------------------------------
test("scan 카드의 미리보기 타임아웃은 값이 있어도 「쓰지 않음」, null 인 dsync 는 「없음」", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json([
    { ...POLICIES[0], preview_timeout_seconds: 43200 }, { ...POLICIES[1], preview_timeout_seconds: null }])));
  wrap();
  const scan = await screen.findByRole("article", { name: "scan 정책" });
  expect(within(scan).getByText("쓰지 않음")).toBeInTheDocument();
  expect(within(scan).queryByText("43200s (12h)")).toBeNull();
  const dsync = screen.getByRole("article", { name: "dsync 정책" });
  expect(within(dsync).getByText("없음")).toBeInTheDocument();
});

test("큐를 비우거나 k8s 이름 규칙 밖이면 인라인 오류 + 저장 비활성, 앞뒤 공백은 지워 보낸다", async () => {
  // 빈 큐는 Volcano 가 default 큐로 채워 dms-data 한도 밖에서 돌고, 규칙 밖 이름은 없는 큐라 잡 생성이 전부 실패한다.
  let captured: { queue?: string } | null = null;
  server.use(
    http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)),
    http.put("/api/admin/policies/:tool", async ({ request }) => {
      captured = await request.json() as { queue?: string }; return HttpResponse.json(POLICIES[1]); }));
  wrap();
  const card = (await screen.findByText("dsync")).closest("article")!;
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
  wrap();
  const card = (await screen.findByText("dsync")).closest("article")!;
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

test("nsync 의 기본 우선순위는 쓰이지 않는다: 카드는 「dsync 따름」, 수정 창은 칸을 잠그고 이유를, dsync 엔 nsync 에도 적용됨을", async () => {
  // domain.resolve_priority 가 sync 를 늘 dsync 정책에 대응시킨다 -- nsync 행의 default_priority 는 죽은 값이다.
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  wrap();
  const nsync = await screen.findByRole("article", { name: "nsync 정책" });
  expect(within(nsync).getByText("dsync 따름 / high")).toBeInTheDocument();
  expect(within(nsync).getByText(/기본값은 dsync 정책 값을 씁니다/)).toBeInTheDocument();
  const dsync = screen.getByRole("article", { name: "dsync 정책" });
  expect(within(dsync).getByText("mid / high")).toBeInTheDocument();
  expect(within(dsync).getByText(/기본값은 nsync 로 실행되는 sync 에도 적용/)).toBeInTheDocument();
  await userEvent.click(within(nsync).getByRole("button", { name: "수정" }));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByRole("combobox", { name: "기본 우선순위" })).toBeDisabled();
  expect(within(dialog).getByRole("combobox", { name: "최대 우선순위" })).toBeEnabled();
  expect(within(dialog).getByText(/sync 의 기본 우선순위는 dsync 정책 값을 씁니다/)).toBeInTheDocument();
});

test("지표 여섯 칸(노드·노드당 프로세스·우선순위·큐·타임아웃 둘)은 한 격자 -- 넓으면 한 줄, 좁으면 자연 줄바꿈(2026-10-02)", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICIES)));
  wrap();
  const dsync = await screen.findByRole("article", { name: "dsync 정책" });
  const grid = within(dsync).getByLabelText("정책 지표");
  expect(grid.className).toContain("grid-cols-[repeat(auto-fit,minmax(11rem,1fr))]");
  const labels = Array.from(grid.children).map((c) => c.firstElementChild?.textContent);
  expect(labels).toEqual(["노드(기본 / 배치 지정 상한)", "노드당 프로세스(기본 / 배치 지정 상한)", "우선순위(기본 / 최대)", "큐",
                          "미리보기 타임아웃", "실행 타임아웃"]);
});

// ---- 2026-12-15 정책 기본값·배치 지정 상한 분리(사용자 결정 「정책을 기본값·상한 둘로」) ---------------------------------------------

const WITH_OVERRIDE = [
  { ...POLICIES[1], override_max_nodes: 16, override_max_procs_per_node: 32 },
  { ...POLICIES[2], override_max_nodes: null, override_max_procs_per_node: 32 },
];

test("지표: 상한이 있으면 「기본 / 상한」과 낮춰짐 안내, 없으면 「기본값과 같음」 · 배치 지정 시 총 프로세스", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json([...WITH_OVERRIDE, POLICIES[3]])));
  wrap();
  const dsync = await screen.findByRole("article", { name: "dsync 정책" });
  expect(within(dsync).getByText("8 / 16")).toBeInTheDocument();
  expect(within(dsync).getByText("8 / 32")).toBeInTheDocument();
  expect(within(dsync).getAllByText("배치가 더 크게 지정하면 상한으로 낮춰집니다")).toHaveLength(2);
  expect(within(dsync).getByText("기본 최대 64개 프로세스 · 배치 지정 시 최대 512개 프로세스")).toBeInTheDocument();
  // nsync: 노드 상한 null(= 기본값과 같음)·프로세스만 32 -- 면당·양쪽 합계
  const nsync = screen.getByRole("article", { name: "nsync 정책" });
  expect(within(nsync).getByText("8 / 8")).toBeInTheDocument();
  expect(within(nsync).getByText("8 / 32")).toBeInTheDocument();
  expect(within(nsync).getByText("소스·목적지 각각 · 배치 지정 상한을 따로 정하지 않음 — 기본값과 같음")).toBeInTheDocument();
  expect(within(nsync).getByText("기본 최대 양쪽 합계 16노드 · 128개 프로세스 · 배치 지정 시 최대 양쪽 합계 16노드 · 512개 프로세스"))
    .toBeInTheDocument();
  // rm(키 부재 = 옛 응답): 기본값과 같음으로 읽고 생략하지 않는다(이번 사고의 침묵)
  const rm = screen.getByRole("article", { name: "rm 정책" });
  expect(within(rm).getByText("4 / 4")).toBeInTheDocument();
  expect(within(rm).getAllByText("배치 지정 상한을 따로 정하지 않음 — 기본값과 같음")).toHaveLength(2);   // 노드·프로세스 둘
  // 머리 문장: 적용 시점(진행 중 배치의 아직 시작하지 않은 항목 포함)
  expect(screen.getByText(/진행 중인 배치의 아직 시작하지 않은 항목\s*포함/)).toBeInTheDocument();
});

async function openPolicy(tool: string) {
  const card = await screen.findByRole("article", { name: `${tool} 정책` });
  await userEvent.click(within(card).getByRole("button", { name: "수정" }));
  return screen.findByRole("dialog");
}
const openDsync = () => openPolicy("dsync");

test("수정 창: 병렬 자원이 기본값·배치 지정 상한 두 묶음 · 상한 칸은 저장값(없으면 빈칸)에서 시작 · 적용 시점 문장", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(WITH_OVERRIDE)));
  wrap();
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
});

// 접근 이름 = 「배치 지정 상한: 」 + 보이는 라벨(2026-12-15 dms-ssc 이식 검토 -- WCAG 2.5.3 Label in Name). 예전 「…: 최대 노드」는
// nsync 의 보이는 「노드(면당)」를 담지 않았다. name 문자열은 정확히 일치로 찾는다(「…: 노드」가 「…: 노드당 프로세스」를 잡지 않는다).
test.each([
  ["dsync", "노드", 16],
  ["nsync", "노드(면당)", null],
] as const)("수정 창(%s): 배치 지정 상한 노드 칸의 접근 이름은 보이는 라벨 「%s」를 담는다 · 「최대」 없음", async (tool, label, value) => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(WITH_OVERRIDE)));
  wrap();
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
  wrap();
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
  wrap();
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
  wrap();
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
  wrap();
  const dlg = await openDsync();
  await userEvent.click(within(dlg).getByRole("button", { name: "저장" }));
  expect(await within(dlg).findByText("배치 지정 상한은 기본값보다 작을 수 없습니다 — 비우면 기본값과 같습니다"))
    .toBeInTheDocument();
});

