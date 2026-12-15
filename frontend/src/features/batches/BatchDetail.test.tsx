import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider, QueryClient } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route } from "react-router-dom";
import { setupServer } from "msw/node";
import { http, HttpResponse, delay } from "msw";
import { beforeAll, afterAll, afterEach, test, expect } from "vitest";
import { BatchDetail } from "./BatchDetail";
import { BatchesList } from "./BatchesList";
import { parseItemsCsv } from "../../lib/csv";
import { DIRECT_HELP, QUIET_HELP, SYNC_OPTION_HELP } from "../jobs/optionRules";
import { REASON_MESSAGES } from "../../lib/api";
import { readSummary, summaryTool } from "../../lib/toolSummary";
// 기본 스토리지 목록은 **빈 배열**이다: 화면이 절대경로 조합용으로 이 목록을
// 부르는데(useStorageRoots), 기본이 없으면 모든 테스트가 MSW 미처리 경고를 뿜는다.
// 빈 배열 = 뿌리 모름 = 절대경로 표시 없음이라 기존 단언에는 영향이 없다.
// 자식 요청의 잡 목록도 기본은 **빈 배열**(= 도구 모름 = 도구 행 없음)이다: 펼친
// 항목이 실행 도구를 이 엔드포인트에서 읽으므로(배치 API 엔 tool 이 없다) 기본이
// 없으면 펼침 테스트마다 MSW 미처리 경고가 난다. 기존 단언에는 영향이 없다.
const server = setupServer(
  http.get("/api/user/storages", () => HttpResponse.json([])),
  http.get("/api/user/requests/:rid/jobs", () => HttpResponse.json([])),
  // 실행 설정(BatchSettings)·실행 설정 변경 창이 정책 배치 지정 상한을 읽는다(2026-12-15) -- 기본은 빈 목록(숫자 경고 없음).
  http.get("/api/admin/policies", () => HttpResponse.json([])));
beforeAll(() => server.listen()); afterEach(() => server.resetHandlers()); afterAll(() => server.close());
const batch = (over: any = {}) => ({ batch_id:"b1", operation:"sync", status:"PreviewReady",
  max_concurrency:2, item_count:1, succeeded_count:0, failed_count:0, note:null, created_at:"",
  items:[{seq:0, payload:{source:"a"}, status:"Materialized", request_id:"r1", reason_code:null}], ...over });

// 2026-11-16 상세 쪽 조회: 화면은 같은 경로에 view 를 달아 머리(summary)·항목 한 쪽(items)·가벼운 전 항목(payloads)·확인 창의
// 전체(all)를 따로 받는다. msw 는 쿼리스트링을 무시하므로 handler 안에서 view 로 갈라, **하나의 fixture**(옛 전체 응답 모양)로
// 새 서버의 응답들을 만든다 -- 서버 routes_batches.get_batch 의 거울(집계 규칙도 서버와 같다: executing_count 는 sync·rm 의
// 확인 단계에서만, direct_tools 는 options.direct === true 일 때만). view 없음·all 은 fixture 그대로(옛 전체 응답과 같은 모양).
// 2026-12-09(dms-k8s 이식): 사유 요약(reasons)과 items 의 reason 거르기·filters 메아리도 같은 fixture 에서 만든다.
// fixture 자리에 함수를 주면 요청마다 부른다(상태 있는 핸들러) -- 인자는 그 요청의 view. views 를 주면 받은 view 를 적는다.
// 옛 파드(view 를 모름) 물러서기 테스트만 이 도우미를 쓰지 않고 view 와 무관하게 전체 응답을 주는 핸들러를 직접 심는다.
type Fixture = Record<string, any>;
const strOrNull = (v: unknown) => (typeof v === "string" ? v : null);
function viewResponse(fx: Fixture, url: URL) {
  const view = url.searchParams.get("view");
  const items: any[] = fx.items ?? [];
  if (view === "summary") {
    const { items: _omit, ...row } = fx;
    const counts: Record<string, number> = {};
    for (const it of items) counts[it.status] = (counts[it.status] ?? 0) + 1;
    const confirmStage = (fx.operation === "sync" || fx.operation === "rm")
      && (fx.status === "Previewing" || fx.status === "PreviewReady");
    const first = items[0]?.payload ?? null;
    let direct: unknown = null;
    if (fx.options?.direct === true) {
      const tools = items.map((it) => summaryTool(readSummary(it.preview_summary), it.job_tool));
      direct = { tools_known: tools.filter((t) => t !== null).length, nsync: tools.filter((t) => t === "nsync").length,
                 undecided: items.filter((it, i) => tools[i] === null
                   && !["Rejected", "Failed", "Cancelled"].includes(it.status)).length };
    }
    // fixture 가 집계 키를 직접 주면 그 값이 이긴다(서버가 준 값을 화면이 그대로 쓰는지 가르는 테스트용).
    return { storage: strOrNull(first?.storage), source_storage: strOrNull(first?.source_storage),
             destination_storage: strOrNull(first?.destination_storage),
             item_total: items.length, status_counts: counts, first_payload: first,
             executing_count: confirmStage
               ? items.filter((it) => it.status === "Materialized" && it.job_state === "Executing").length : null,
             direct_tools: direct, ...row };
  }
  if (view === "items") {
    const q = url.searchParams.get("q") ?? "";
    const status = url.searchParams.get("status");
    // 사유 거르기(2026-12-09 dms-k8s 이식): 정확 일치, 「-」 = 사유 기록 없음(서버 batch_reasons.reason_matches 의 거울)
    const reason = url.searchParams.get("reason");
    const offset = Number(url.searchParams.get("offset") ?? 0);
    const limit = Number(url.searchParams.get("limit") ?? 100);
    const hits = items.filter((it) => (status === null || it.status === status)
      && (reason === null || (reason === "-" ? it.reason_code == null : it.reason_code === reason)) && (q === ""
      || ["target", "source", "destination"].some((k) => typeof it.payload?.[k] === "string" && it.payload[k].includes(q))));
    // 받은 거르기의 메아리(서버 get_batch 의 filters) -- 화면은 사유로 거른 조회를 이 메아리의 reason 키로만 믿는다(pageOf)
    return { total: hits.length, offset, limit, items: hits.slice(offset, offset + limit),
             filters: { q: q === "" ? null : q, status, reason } };
  }
  if (view === "reasons") {
    // 사유 요약(서버 BatchesRepository.reason_overview 의 거울 -- 실패·거부·취소의 reason_code 를 상태별로 센다). 실패 근거는
    // 잡 없음으로 둔다(이 파일은 상세 화면 연결을 본다 -- 근거 모양은 BatchReasonSummary.test 가 고정한다). 서버처럼 Failed 가 0 이어도
    // failed_detail 을 늘 싣는다(reason_overview 는 근거 행이 없으면 jobs_total 0 인 근거를 준다 -- null 로 두면 그 모양을 가린다).
    const counts: Record<string, number> = Object.fromEntries(
      ["Queued", "Materialized", "Succeeded", "Failed", "Rejected", "Cancelled"].map((s) => [s, 0]));
    type Group = { status: string; reason_code: string | null; count: number; seqs: number[] };
    const groups = new Map<string, Group>();
    for (const it of items) {
      counts[it.status] = (counts[it.status] ?? 0) + 1;
      if (!["Failed", "Rejected", "Cancelled"].includes(it.status)) continue;
      const code: string | null = it.reason_code ?? null;
      const k = `${it.status}|${code}`;
      const g: Group = groups.get(k) ?? { status: it.status, reason_code: code, count: 0, seqs: [] };
      g.count += 1; if (g.seqs.length < 5) g.seqs.push(it.seq); groups.set(k, g);
    }
    return { item_total: items.length, status_counts: counts,
             groups: [...groups.values()].sort((a, b) => b.count - a.count), groups_omitted: {}, group_cap: 50,
             failed_detail: { jobs_total: 0, jobs_scanned: 0, jobs_read: 0, aborted: 0, abort_ops: {},
               errnos: {}, ops: {}, tools: {}, capped: false, cap: 5000, legacy_total: 0, legacy_scanned: 0 } };
  }
  if (view === "payloads") return { items: items.map(({ seq, payload, status }) => ({ seq, payload, status })) };
  return fx;
}
function serveBatch(fx: Fixture | ((view: string | null) => Fixture | Promise<Fixture>), views?: (string | null)[]) {
  return http.get("/api/admin/batches/b1", async ({ request }) => {
    const url = new URL(request.url);
    const view = url.searchParams.get("view");
    views?.push(view);
    return HttpResponse.json(viewResponse(typeof fx === "function" ? await fx(view) : fx, url));
  });
}

function renderAt(state: string) {
  server.use(serveBatch(batch({status:state})));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
}

test("PreviewReady: 「배치 확인」은 대화상자를 열고 「실행 확인」에서만 confirm 을 보낸다", async () => {
  // 2026-10-07: 예전엔 한 번 클릭이 곧 :confirm 이었다(무엇을 승인하는지 못 봤다).
  let confirmed: unknown = null;
  server.use(http.post("/api/admin/batches/b1:confirm", async ({ request }) => {
    confirmed = await request.json(); return HttpResponse.json({status:"Running"}); }));
  renderAt("PreviewReady");
  await userEvent.click(await screen.findByRole("button", { name: "배치 확인" }));
  expect(await screen.findByRole("dialog", { name: "배치 확인" })).toBeInTheDocument();
  expect(confirmed).toBeNull();                                    // 여는 것만으로는 보내지 않는다
  await userEvent.click(screen.getByRole("button", { name: "실행 확인" }));
  // userEvent.click 은 fetch 착지를 보장하지 않는다 -- 단언을 waitFor 로 감싸 플레이키를 없앤다.
  // 대화상자를 연 확인 회차를 싣는다(fixture 엔 preview_round 가 없다 = 0회차).
  await waitFor(() => expect(confirmed).toEqual({ preview_round: 0 }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "배치 확인" })).not.toBeInTheDocument());
});

test("배치 확인 대화상자: 실행할 항목 수·미리보기 합계(도구 미기록)·동시 실행 상한·delete 경고·소유권·가장 이른 만료를 보인다", async () => {
  server.use(serveBatch(batch({
    status: "PreviewReady", options: { delete: true, chown: "10003:10000" }, item_count: 3,
    items: [
      // d192 전 미리보기(3키, tool 없음) -- 변경 예정 수인지 소스 전체 수인지 가를 수 없다
      { seq: 0, payload: { source: "a" }, status: "Materialized", request_id: "r1", reason_code: null,
        job_state: "ConfirmPending", preview_summary: { files: 40, bytes: null, returncode: 0 },
        preview_expires_at: "2099-10-08T03:00:00Z" },
      { seq: 1, payload: { source: "b" }, status: "Materialized", request_id: "r2", reason_code: null,
        job_state: "ConfirmPending", preview_summary: null, preview_expires_at: "2099-10-08T01:00:00Z" },
      { seq: 2, payload: { source: "c" }, status: "Rejected", request_id: "r3", reason_code: "destination_not_writable",
        job_state: "Rejected", preview_summary: null, preview_expires_at: null }] })));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  await userEvent.click(await screen.findByRole("button", { name: "배치 확인" }));
  const dlg = await screen.findByRole("dialog", { name: "배치 확인" });
  expect(dlg).toHaveTextContent("확인하면 미리보기를 마친 항목 2개가 동시 실행 상한 2개씩 차례로 관리자 특권(root)으로 "
    + "실행됩니다 — 항목별 확인은 없습니다.");
  expect(within(dlg).getByText("2 / 전체 3")).toBeInTheDocument();
  // 실행되지 않는 항목은 수와 함께 항목별 원인을 적는다(항목 행엔 사유가 없을 수 있다 -- 리뷰)
  const notRun = within(dlg).getByRole("list", { name: "실행되지 않는 항목" });
  expect(within(notRun).getAllByRole("listitem")).toHaveLength(1);
  expect(within(notRun).getByRole("listitem")).toHaveTextContent(/^#2 sync · —:c → —:—: /);
  // d192: 「복사 대상」 한 줄로 섞어 더하지 않는다 -- 도구 미기록(옛 미리보기)은 따로, 모르는 항목(요약 null)은 0 으로 더하지
  // 않고 따로 말한다(null≠0)
  const totals = within(dlg).getByRole("region", { name: "미리보기 합계" });
  expect(within(totals).getByText("도구 미기록").nextSibling).toHaveTextContent(
    "40개1개 항목 합계 — 이전 버전 미리보기라 변경 예정 수인지 소스 전체 수인지 가를 수 없습니다");
  expect(within(totals).getByText("수 모름").nextSibling).toHaveTextContent("1개 항목(미리보기 수 미기록 — 합계에 넣지 않음)");
  expect(within(dlg).queryByText("복사 대상")).toBeNull();
  expect(within(dlg).getByText("동시 실행 상한").nextSibling).toHaveTextContent("2");
  // 만료는 확인 마감이 아니다 -- 확인 뒤에도 슬롯을 기다리다 만료될 수 있다
  expect(within(dlg).getByText(/^2099-10-08 10:00:00 KST\(가장 이른 항목\) — 확인 시각이 아니라 각 항목의 실행 시작 기준입니다/))
    .toHaveTextContent("슬롯을 기다리다 만료된 항목은 실행되지 않고 거부(실패로 집계)됩니다.");
  // delete 문구는 제출 폼과 같은 한 출처(괴리 [3]·[28] -- 「미러 동기화」만으로는 예외를 말하지 않았다)
  expect(within(dlg).getByRole("note", { name: "delete 옵션" })).toHaveTextContent(`delete 옵션: ${SYNC_OPTION_HELP.delete}`);
  expect(within(dlg).getByRole("note", { name: "목적지 소유" }))
    .toHaveTextContent("소유권: chown 옵션으로 지정한 10003:10000 소유로 셋업됩니다 — 목적지에 이미 있던 같은 경로의 항목도 이 소유로 바뀝니다.");
});

function renderItems(over: any) {
  server.use(serveBatch(batch({ status: "PreviewReady", ...over })));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
}

async function openConfirmDialog() {
  await userEvent.click(await screen.findByRole("button", { name: "배치 확인" }));
  return await screen.findByRole("dialog", { name: "배치 확인" });
}

test("배치 확인 대화상자: chown 을 비운 root sync 도 목적지 소유가 소스 것으로 바뀐다고 말한다", async () => {
  // 2026-09-30 프로덕션 사고와 같은 종류 -- 승인 화면이 침묵하면 안 된다(리뷰).
  renderItems({ options: {} });
  const dlg = await openConfirmDialog();
  expect(within(dlg).getByRole("note", { name: "목적지 소유" })).toHaveTextContent(
    "소유권: root 실행이라 목적지와 복사된 파일·디렉토리는 소스의 소유자·그룹을 그대로 유지합니다 — 목적지에 이미 있던 "
    + "같은 경로의 항목(최상위 디렉토리 포함)도 소유자·그룹·권한·시각이 소스 것으로 바뀝니다.");
});

test("배치 확인 대화상자: 만료된 미리보기·이미 성공한 항목을 따로 세어 행이 전체와 맞는다(만료는 서버 판정만)", async () => {
  // PreviewReady 는 루프 밖이라 만료된 자식의 항목이 Materialized 로 남는다 -- 항목 status 만 보면 "없음" 이 거짓이 됐다.
  // 만료는 서버가 기록한 상태(잡 PreviewExpired)로만 센다: 브라우저 시계로 미리 빼면 시계가 빠를 때 root 로 돌 항목을
  // 덜 보인다(리뷰) -- 만료 시각이 지났어도 잡이 아직 ConfirmPending 이면 "실행할 항목" 이다.
  renderItems({ item_count: 4, items: [
    { seq: 0, payload: { source: "a" }, status: "Materialized", request_id: "r1", reason_code: null,
      job_state: "ConfirmPending", preview_summary: { files: 5, bytes: null, returncode: 0 },
      preview_expires_at: "2099-01-01T00:00:00Z" },
    { seq: 1, payload: { source: "b" }, status: "Succeeded", request_id: "r2", reason_code: null,
      request_state: "Succeeded", job_state: "Succeeded" },
    { seq: 2, payload: { source: "c" }, status: "Materialized", request_id: "r3", reason_code: null,
      request_state: "Rejected", job_state: "PreviewExpired", preview_summary: { files: 7, bytes: null, returncode: 0 },
      preview_expires_at: "2000-01-01T00:00:00Z" },
    { seq: 3, payload: { source: "d" }, status: "Materialized", request_id: "r4", reason_code: null,
      job_state: "ConfirmPending", preview_summary: { files: 9, bytes: null, returncode: 0 },
      preview_expires_at: "2000-01-01T00:00:00Z" }] });     // stepper 가 아직 못 본 만료 -- 서버 판정 전엔 실행 대상
  const dlg = await openConfirmDialog();
  expect(within(dlg).getByText("2 / 전체 4")).toBeInTheDocument();
  expect(within(dlg).getByText("1개(이전 실행에서 성공 — 다시 실행하지 않음)")).toBeInTheDocument();
  const notRun = within(dlg).getByRole("list", { name: "실행되지 않는 항목" });
  expect(within(notRun).getAllByRole("listitem").map((li) => li.textContent))
    .toEqual(["#2 sync · —:c → —:—: 미리보기 만료"]);
  // 만료된 항목(#2)의 수는 더하지 않는다(옛 미리보기라 「도구 미기록」 묶음)
  expect(within(dlg).getByText("도구 미기록").nextSibling).toHaveTextContent(/^14개2개 항목 합계/);
  expect(dlg).toHaveTextContent("미리보기 만료 1개 — 확인해도 실행되지 않고 거부로 기록됩니다(항목 재실행으로 다시 미리보기).");
  expect(dlg).toHaveTextContent("확인하면 미리보기를 마친 항목 2개가");
});

test("배치 확인 대화상자: 연 뒤 확인 회차가 바뀌면(다시 미리보기를 거친 확인 대기) 「실행 확인」을 잠그고 다시 열라고 말한다", async () => {
  // 숨은 탭이라 폴링이 멈춘 사이 항목이 추가돼 Previewing → 다시 PreviewReady 가 됐다(ABA) -- 운영자가 본 적 없는
  // 항목이 확인에 묻지 않게. 다시 열면 새 회차로 확인한다.
  let round = 3;
  const posted: unknown[] = [];
  server.use(
    serveBatch(() => batch({ status: "PreviewReady", preview_round: round })),
    http.post("/api/admin/batches/b1:confirm", async ({ request }) => {
      posted.push(await request.json()); return HttpResponse.json({ status: "Running" }); }));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  let dlg = await openConfirmDialog();
  round = 4;
  await qc.invalidateQueries({ queryKey: ["batch", "b1"] });
  expect(await within(dlg).findByText(/이 대화상자를 연 뒤 배치 내용이 바뀌었습니다/)).toBeInTheDocument();
  expect(within(dlg).getByRole("button", { name: "실행 확인" })).toBeDisabled();
  // 대화상자 닫기 「취소」는 회색 그대로다 -- 빨강은 실행을 멈추는 취소에만(신호가 흐려지지 않게).
  expect(within(dlg).getByRole("button", { name: "취소" }).className).not.toContain("border-bad");
  await userEvent.click(within(dlg).getByRole("button", { name: "취소" }));
  dlg = await openConfirmDialog();
  expect(within(dlg).queryByText(/이 대화상자를 연 뒤 배치 내용이 바뀌었습니다/)).toBeNull();
  await userEvent.click(within(dlg).getByRole("button", { name: "실행 확인" }));
  await waitFor(() => expect(posted).toEqual([{ preview_round: 4 }]));
});

test("확인 대기인데 이미 확인돼 실행 중인 항목이 있으면: 배너·대화상자가 그 항목은 계속 돈다고 말한다", async () => {
  renderItems({ items: [
    { seq: 0, payload: { source: "a" }, status: "Materialized", request_id: "r1", reason_code: null, job_state: "Executing" },
    { seq: 1, payload: { source: "b" }, status: "Materialized", request_id: "r2", reason_code: null,
      job_state: "ConfirmPending", preview_summary: { files: 3, bytes: null, returncode: 0 },
      preview_expires_at: "2099-01-01T00:00:00Z" }] });
  expect(await screen.findByRole("status")).toHaveTextContent(
    "미리보기가 끝났습니다 — 「배치 확인」을 눌러야 나머지가 실행됩니다. 이미 확인돼 실행 중인 항목 1개만 계속 돌고, "
    + "확인 전에는 다른 항목이 실행되지 않습니다.");
  const dlg = await openConfirmDialog();
  expect(within(dlg).getByText("1 / 전체 2")).toBeInTheDocument();
  expect(within(dlg).getByText("1개(이미 확인됨 — 이번 확인과 관계없이 끝까지 실행)")).toBeInTheDocument();
});

test("배치 확인 대화상자: 모든 항목의 수가 모름이면 0개가 아니라 모름", async () => {
  renderItems({ items: [
    { seq: 0, payload: { source: "a" }, status: "Materialized", request_id: "r1", reason_code: null,
      job_state: "ConfirmPending", preview_summary: { files: null, bytes: null, returncode: 0 },
      preview_expires_at: "2099-01-01T00:00:00Z" }] });
  const dlg = await openConfirmDialog();
  expect(within(dlg).getByText("모름(미리보기 1개 항목 모두 수 미기록)")).toBeInTheDocument();
  expect(dlg).not.toHaveTextContent("0개(항목별 미리보기 합계");
});

// ---- d192 summary v2: 미리보기 합계를 도구별 뜻으로 가른다(포탈 괴리 [1]·[5]·[6] 배치 몫) ----------------------------
// 실제 포크 출력(7a3189c)에서 러너가 만드는 모양 -- nsync_preview_ok.out: 「Planned actions: copy=3 mkdir=1 symlink-update=1
// meta-update=0 remove=2」, planned-volume=9 B / nsync_preview_type_change.out: 「copy=2 … remove=1 skipped-dst-only=1」 +
// 「Type changes: to-directory 0, from-directory 1」 + 「A directory that is replaced by a non-directory must be empty unless
// --delete is given…」 / dsync_preview.out: 첫 walk 6 items.
const NSYNC_PREVIEW_OK = { returncode: 0, files: 7, bytes: 9, detail_version: 2, tool: "nsync", dryrun: true,
  planned: { copy: 3, mkdir: 1, symlink_update: 1, meta_update: 0, remove: 2, skipped_dst_only: 0 }, planned_bytes: 9 };
const NSYNC_PREVIEW_TYPE_CHANGE = { returncode: 0, files: 3, bytes: 16, detail_version: 2, tool: "nsync", dryrun: true,
  planned: { copy: 2, mkdir: 0, symlink_update: 0, meta_update: 0, remove: 1, skipped_dst_only: 1 }, planned_bytes: 16,
  type_changes: { to_dir: 0, from_dir: 1 }, type_change_needs_delete: true };
const DSYNC_PREVIEW = { returncode: 0, files: 6, bytes: null, detail_version: 2, tool: "dsync", dryrun: true,
  source_items: 6 };
const syncItem = (seq: number, summary: unknown, over: any = {}) => ({
  seq, payload: { source_storage: "s1", source: `src${seq}`, destination_storage: "s2", destination: `dst${seq}` },
  status: "Materialized", request_id: `r${seq}`, reason_code: null, job_state: "ConfirmPending",
  preview_summary: summary, preview_expires_at: "2099-10-08T03:00:00Z", ...over });

test("배치 확인(sync, v2): nsync 변경 예정(종류별·삭제 포함)·dsync 소스 전체를 따로 더하고 한 「복사 대상」으로 섞지 않는다", async () => {
  // C13 사고 모양: 「복사 대상 7개」인데 실제로는 목적지 6개를 지웠다 -- 삭제 예정이 합계에 숨지 않게 종류별로 보인다.
  // dsync 항목의 skipped_special 은 합성이다(지금 포크의 dsync dry-run 은 「Skipped N special file(s)」을 찍지 않는다 --
  // 복사 단계의 줄이다). summary 가 그 키를 실어도 특수 파일 안내가 nsync 의 동작(목적지 항목 그대로)을 dsync 에 씌우지 않는지 본다.
  renderItems({ options: { delete: true }, item_count: 3, items: [
    syncItem(0, NSYNC_PREVIEW_OK), syncItem(1, NSYNC_PREVIEW_TYPE_CHANGE),
    syncItem(2, { ...DSYNC_PREVIEW, skipped_special: 1 })] });
  const dlg = await openConfirmDialog();
  const totals = within(dlg).getByRole("region", { name: "미리보기 합계" });
  const nsync = within(totals).getByText("변경 예정(nsync)").nextElementSibling as HTMLElement;
  // 7 + 3 = 10, 종류별 합: 복사 5 · 디렉토리 생성 1 · 링크 1 · 삭제 3, 크기 9 B + 16 B = 25 B
  expect(nsync).toHaveTextContent("10개복사 5 · 디렉토리 생성 1 · 링크 1 · 삭제 32개 항목 합계 · 복사할 크기 25 B");
  const dsync = within(totals).getByText("소스 전체(dsync)").nextElementSibling as HTMLElement;
  expect(dsync).toHaveTextContent("6개 — 변경 수는 실행 후 확정1개 항목 합계 · 이미 같은 항목도 셉니다(바뀔 수가 아님)");
  expect(within(totals).queryByText("도구 미기록")).toBeNull();
  expect(within(dlg).queryByText("복사 대상")).toBeNull();
  expect(dlg).not.toHaveTextContent("16개");                                // 7+3+6 을 한 수로 섞지 않는다
  // delete 켜짐: nsync 의 삭제 예정이 어디 있는지 말한다(dsync 는 실행 후 확정)
  expect(within(dlg).getByRole("note", { name: "delete 옵션" }))
    .toHaveTextContent("nsync 항목의 삭제 예정 수는 위 「변경 예정」의 삭제입니다(dsync 항목은 실행 후 확정).");
  // dsync 항목의 특수 파일(FIFO·소켓·장치)은 복사하지 않는다 -- 같은 이름 목적지 항목은 도구마다 다르다(2026-10-28 리뷰
  // portal-batch-26·contract-39: dsync 는 종류가 다른 목적지 항목을 지운 뒤 아무것도 만들지 않는다, 포크 빌드 실측)
  const special = within(dlg).getByRole("note", { name: "특수 파일" });
  expect(special).toHaveTextContent("FIFO·소켓·장치 1개(1개 항목)는 복사하지 않습니다 — 노드 간 실행(nsync)은 목적지의 같은 "
    + "이름 항목을 그대로 두고, 한 노드 실행(dsync)은 그 이름의 목적지 항목이 다른 종류면 지운 뒤 아무것도 만들지 않습니다.");
  expect(special).not.toHaveTextContent("목적지의 같은 이름 항목은 그대로 둡니다");
});

test("배치 확인(sync, v2): 특수 파일이 nsync 미리보기에서만 나왔으면 목적지의 같은 이름 항목은 그대로 둔다고 말한다", async () => {
  // nsync 는 계획 단계에서 특수 파일을 빼고 미리보기에도 「Skipped N special file(s) … the destination entry at that name is
  // left as it is」를 찍는다(nsync.c) -- 그 경우만 「그대로 둡니다」가 참이다.
  renderItems({ options: {}, item_count: 2, items: [
    syncItem(0, { ...NSYNC_PREVIEW_OK, skipped_special: 2 }), syncItem(1, DSYNC_PREVIEW)] });
  const dlg = await openConfirmDialog();
  expect(within(dlg).getByRole("note", { name: "특수 파일" }))
    .toHaveTextContent("FIFO·소켓·장치 2개(1개 항목)는 복사하지 않습니다 — 목적지의 같은 이름 항목은 그대로 둡니다.");
});

test("배치 확인(sync): 도구는 잡 행(job_tool)이 먼저 -- summary 에 tool 이 없어도 가르고, 둘이 어긋나면 잡 행을 따른다", async () => {
  // 실서버 모양: list_items_detail 이 data_jobs.tool 을 늘 조인한다(ConfirmPending 이면 잡이 있다). summary 의 tool 은
  // 도구 쪽 데이터라 어긋나면 잡 행이 권위다 -- 서버 감사 행의 files_by_tool(batch_orchestrator._preview_tool)과 같은 순서
  // (2026-10-28 리뷰 portal-batch-25·D10). 순서가 다르면 같은 확인의 창 합계와 감사 행이 다른 도구에 항목을 붙인다.
  const { tool: _t, ...nsyncNoTool } = NSYNC_PREVIEW_OK;
  renderItems({ options: {}, item_count: 2, items: [
    syncItem(0, nsyncNoTool, { job_tool: "nsync" }),
    syncItem(1, { ...NSYNC_PREVIEW_OK, files: 6, source_items: 6 }, { job_tool: "dsync" })] });
  const dlg = await openConfirmDialog();
  const totals = within(dlg).getByRole("region", { name: "미리보기 합계" });
  expect(within(totals).getByText("변경 예정(nsync)").nextElementSibling).toHaveTextContent(/^7개.*1개 항목 합계/);
  expect(within(totals).getByText("소스 전체(dsync)").nextElementSibling).toHaveTextContent(/^6개 — 변경 수는 실행 후 확정1개 항목 합계/);
  expect(within(totals).queryByText("도구 미기록")).toBeNull();
});

test("배치 확인(sync, v2): 타입 교체 WARN 항목을 세어 delete 없이는 실패로 남는다고 경고하고, delete 꺼짐의 삭제는 타입 교체라고 말한다", async () => {
  // d189-C8 모양: 미리보기는 rc 0 으로 확인 대기가 됐는데 실행은 replace-dir 실패(errno 39)로 끝났다 -- 확인 창이 말하지 않았다.
  renderItems({ options: {}, item_count: 2, items: [syncItem(0, NSYNC_PREVIEW_TYPE_CHANGE), syncItem(1, NSYNC_PREVIEW_OK)] });
  const dlg = await openConfirmDialog();
  const warn = within(dlg).getByRole("note", { name: "타입 교체 경고" });
  expect(warn).toHaveTextContent("1개 항목에서 디렉토리 1개가 파일·링크로 바뀝니다 — 삭제(delete)를 켜지 않으면 비어 있지 않은 "
    + "디렉토리는 바뀌지 않고 그 항목은 실패로 남습니다(나머지는 반영).");
  expect(within(dlg).queryByRole("note", { name: "delete 옵션" })).toBeNull();
  expect(dlg).toHaveTextContent("delete 는 꺼져 있지만 위 삭제 3개는 타입 교체입니다 — 종류가 바뀐 항목(파일↔디렉토리·링크)을 "
    + "다시 만들려고 목적지 쪽을 먼저 지웁니다.");
  expect(within(dlg).queryByRole("note", { name: "특수 파일" })).toBeNull();
});

test("배치 확인(sync, v2): 타입 교체 경고가 없는 미리보기엔 경고가 없다 — 0 삭제·0 변경은 「변경 없음」", async () => {
  const none = { ...NSYNC_PREVIEW_OK, files: 0, bytes: 0, planned_bytes: 0,
    planned: { copy: 0, mkdir: 0, symlink_update: 0, meta_update: 0, remove: 0, skipped_dst_only: 0 } };
  renderItems({ options: {}, items: [syncItem(0, none)] });
  const dlg = await openConfirmDialog();
  expect(within(dlg).getByText("변경 예정(nsync)").nextElementSibling).toHaveTextContent(/^0개변경 없음1개 항목 합계 · 복사할 크기 0 B$/);
  expect(within(dlg).queryByRole("note", { name: "타입 교체 경고" })).toBeNull();
  expect(dlg).not.toHaveTextContent("타입 교체입니다");
});

test("sync 항목 펼침: 결과 수는 「반영한 항목」, 미리보기는 도구별 뜻(nsync 변경 예정·종류 / dsync 소스 전체)", async () => {
  // d192: files_count 는 실행에서 실제로 반영된 수다(nsync 완료 액션 합·dsync 복사 성공) -- 「파일 수」라 부르지 않는다(괴리 [2]·[4]).
  renderBatch({ operation: "sync", status: "Completed", items: [
    syncItem(0, NSYNC_PREVIEW_OK, { status: "Succeeded", request_state: "Succeeded", job_state: "Succeeded", files_count: 5 }),
    syncItem(1, DSYNC_PREVIEW, { status: "Failed", request_state: "Failed", job_state: "Failed", files_count: 0,
                                 reason_code: "sync_items_failed" })] });
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  expect(screen.getByText("반영한 항목").nextSibling).toHaveTextContent(/^5$/);
  expect(screen.getByText("변경 예정(미리보기)").nextSibling)
    .toHaveTextContent("7개 — 복사 3 · 디렉토리 생성 1 · 링크 1 · 삭제 2");
  expect(screen.queryByText("파일 수")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "항목 1 상세" }));
  expect(screen.getByText("반영한 항목").nextSibling).toHaveTextContent(/^0$/);       // 0 은 정상값(null≠0)
  expect(screen.getByText("소스 전체(미리보기)").nextSibling).toHaveTextContent("6개(변경 수는 실행 후 확정)");
  expect(screen.getByText(REASON_MESSAGES.sync_items_failed)).toBeInTheDocument();
});

test("sync 항목 펼침: d192 전 기록(미리보기 summary 가 v2 아님)의 결과 수는 「반영한 항목」이 아니라 중립 「항목 수」", async () => {
  // 2026-10-28 리뷰 portal-batch-29·contract-37: d192 전 files_count 는 nsync 계획 합(실패한 실행 포함)·미리보기 실패의 승격
  // 수일 수 있다(d189-C8: 1개 반영인데 4). 배치 항목 API 엔 결과 summary 가 없어 같은 잡의 미리보기 summary v2 를 대리 신호로 쓴다.
  renderBatch({ operation: "sync", status: "Completed", items: [
    syncItem(0, { files: 4, bytes: 5, returncode: 0 }, { status: "Failed", request_state: "Failed", job_state: "Failed",
                                                       files_count: 4, job_tool: "nsync" }),
    syncItem(1, null, { status: "Succeeded", request_state: "Succeeded", job_state: "Succeeded", files_count: 3 })] });
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  expect(screen.getByText("항목 수").nextSibling).toHaveTextContent(/^4$/);
  expect(screen.queryByText("반영한 항목")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "항목 0 상세" }));
  await userEvent.click(screen.getByRole("button", { name: "항목 1 상세" }));       // 미리보기 summary 없음 → 대리 신호 없음
  expect(screen.getByText("항목 수").nextSibling).toHaveTextContent(/^3$/);
  expect(screen.queryByText("반영한 항목")).toBeNull();
});

test("실행 설정: direct 가 켜진 배치의 항목이 nsync 로 돌았으면 적용되지 않았다고 말한다(전부·일부)", async () => {
  // 괴리 [22]: nsync 는 --direct 를 받기만 한다(포크 db1e33c). 배치 API 엔 도구가 없어 항목 미리보기 summary 의 tool 로 센다.
  const view = renderBatch({ operation: "sync", status: "Completed", options: { direct: true },
    items: [syncItem(0, NSYNC_PREVIEW_OK, { status: "Succeeded" })] });
  await userEvent.click(await screen.findByText("실행 설정"));
  expect(screen.getByText("옵션").nextElementSibling)
    .toHaveTextContent("direct=truedirect 는 적용되지 않습니다 — 항목이 모두 nsync 로 실행됩니다(dsync 만 O_DIRECT 로 읽고 씁니다)");
  view.unmount();
  const view2 = renderBatch({ operation: "sync", status: "Completed", options: { direct: true },
    items: [syncItem(0, NSYNC_PREVIEW_OK, { status: "Succeeded" }), syncItem(1, DSYNC_PREVIEW, { status: "Succeeded" })] });
  await userEvent.click(await screen.findByText("실행 설정"));
  expect(screen.getByText("옵션").nextElementSibling)
    .toHaveTextContent("direct 는 nsync 로 실행되는 항목(1개)에는 적용되지 않습니다");
  view2.unmount();
  // dsync 만이거나 도구를 모르면(옛 미리보기) 말하지 않는다 -- 지어내지 않는다
  renderBatch({ operation: "sync", status: "Completed", options: { direct: true },
    items: [syncItem(0, { files: 3, bytes: null, returncode: 0 }, { status: "Succeeded" })] });
  await userEvent.click(await screen.findByText("실행 설정"));
  expect((screen.getByText("옵션").nextElementSibling as HTMLElement).textContent).toBe("direct=true");
});

test("실행 설정: 도구가 아직 정해지지 않은 항목이 있으면 「모두 nsync」라 하지 않고 확인된 항목 중의 수로만 말한다", async () => {
  // 2026-10-28 리뷰 portal-batch-28: 동시 실행 상한 1 로 미리보기 중 -- 첫 항목만 nsync 로 정해졌고 뒤 항목은 아직 Queued(잡
  // 없음 → job_tool·미리보기 없음). 뒤 항목은 공존 노드가 있으면 dsync(O_DIRECT 적용)로 갈 수 있다.
  const queued = (seq: number) => ({ seq, payload: { source_storage: "s1", source: `src${seq}`, destination_storage: "s2",
    destination: `dst${seq}` }, status: "Queued", request_id: null, reason_code: null, job_state: null, preview_summary: null,
    job_tool: null });
  const view = renderBatch({ operation: "sync", status: "Previewing", options: { direct: true }, max_concurrency: 1,
    items: [syncItem(0, NSYNC_PREVIEW_OK, { job_state: "PreviewRunning" }), queued(1), queued(2)] });
  await userEvent.click(await screen.findByText("실행 설정"));
  const opts = screen.getByText("옵션").nextElementSibling as HTMLElement;
  expect(opts).toHaveTextContent("도구가 확인된 항목 1개 중 nsync 로 실행되는 1개에는 direct 가 적용되지 않습니다(dsync 만 "
    + "O_DIRECT 로 읽고 씁니다) — 나머지 2개 항목은 아직 도구가 정해지지 않았습니다");
  expect(opts).not.toHaveTextContent("모두 nsync");
  view.unmount();
  // 도구 없이 끝난 항목(거부 -- 잡이 만들어지지 않았다)은 미정이 아니다: 나머지가 전부 nsync 면 「모두」
  renderBatch({ operation: "sync", status: "Completed", options: { direct: true },
    items: [syncItem(0, NSYNC_PREVIEW_OK, { status: "Succeeded" }),
            { ...queued(1), status: "Rejected", reason_code: "path_invalid" }] });
  await userEvent.click(await screen.findByText("실행 설정"));
  expect(screen.getByText("옵션").nextElementSibling)
    .toHaveTextContent("direct 는 적용되지 않습니다 — 항목이 모두 nsync 로 실행됩니다(dsync 만 O_DIRECT 로 읽고 씁니다)");
});

test("배치 확인 409 뒤 배치가 미리보기로 돌아가 대화상자가 사라져도 거부 사유는 헤더에 남는다", async () => {
  // 확인 대기 화면을 보고 누른 사이 항목이 추가돼 서버가 Previewing 으로 되돌렸다 -- 말하지 않으면 확인이 조용히 사라졌다.
  let status = "PreviewReady";
  server.use(
    serveBatch(() => batch({ status })),
    http.post("/api/admin/batches/b1:confirm", () => {
      status = "Previewing";
      return HttpResponse.json({ detail: "batch_not_confirmable" }, { status: 409 });
    }));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  const dlg = await openConfirmDialog();
  await userEvent.click(within(dlg).getByRole("button", { name: "실행 확인" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "배치 확인" })).not.toBeInTheDocument());
  expect(await screen.findByRole("alert")).toHaveTextContent("다시 미리보기 중일 수 있습니다");
  expect(screen.queryByRole("button", { name: "배치 확인" })).toBeNull();
});

test("미리보기 단계로 돌아온 sync 배치: 실행 중인 항목이 있으면 끝까지 돈다고 말한다, Running 은 차례 실행을 말한다", async () => {
  const { unmount } = renderItems({ status: "Previewing", items: [
    { seq: 0, payload: { source: "a" }, status: "Materialized", request_id: "r1", reason_code: null, job_state: "Executing" },
    { seq: 1, payload: { source: "b" }, status: "Queued", request_id: null, reason_code: null }] });
  expect(await screen.findByText(/미리보기 단계입니다 — 이미 실행 중인 항목 1개는 끝까지 실행\(root\)되고/)).toBeInTheDocument();
  expect(screen.queryByText(/항목별 미리보기\(dry-run\) 중입니다/)).toBeNull();
  unmount();
  renderAt("Running");
  expect(await screen.findByText("확인된 항목은 동시 실행 상한(2)만큼씩 차례로 실행됩니다.")).toBeInTheDocument();
});

test("배치 확인 대화상자의 「취소」는 confirm 을 보내지 않는다", async () => {
  let confirmed = false;
  server.use(http.post("/api/admin/batches/b1:confirm", () => { confirmed = true; return HttpResponse.json({status:"Running"}); }));
  renderAt("PreviewReady");
  await userEvent.click(await screen.findByRole("button", { name: "배치 확인" }));
  const dlg = await screen.findByRole("dialog", { name: "배치 확인" });
  await userEvent.click(within(dlg).getByRole("button", { name: "취소" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "배치 확인" })).not.toBeInTheDocument());
  expect(confirmed).toBe(false);
});

test("확인 대기는 「확인 대기」 배지(주의색) + 확인 전엔 실행되지 않는다는 안내, 미리보기 중엔 다음 단계를 말한다", async () => {
  const { unmount } = renderAt("PreviewReady");
  const pill = await screen.findByText("확인 대기");
  // 버튼 팔레트(accent)로 되돌아가면 배지가 눌리는 것처럼 보인다(확정값 ⑤) -- 그 회귀를 막는다.
  expect(pill.className).toContain("bg-attnbg");
  expect(pill.className).not.toContain("bg-accent");
  // 상태 원문은 설명 툴팁 첫 줄이 말한다(2026-10-12 -- 예전엔 title). 포커스(키보드)로 열린다.
  pill.focus();
  expect(await screen.findByRole("tooltip")).toHaveTextContent("상태 코드 PreviewReady");
  expect(pill).toHaveAccessibleDescription(/「배치 확인」 전에는 실행되지 않습니다/);
  pill.blur();
  expect(screen.getByRole("status")).toHaveTextContent("미리보기가 끝났습니다 — 「배치 확인」을 눌러야 실행됩니다. 확인 전에는 어떤 항목도 실행되지 않습니다.");
  unmount();
  renderAt("Previewing");
  expect(await screen.findByText("항목별 미리보기(dry-run) 중입니다 — 끝나면 「배치 확인」을 눌러야 실행됩니다.")).toBeInTheDocument();
});
test("renders items list with status", async () => {
  renderAt("Running");
  expect(await screen.findByText("Materialized")).toBeInTheDocument();
});

// --- 결과 항목 상세화: 접힘 기본 → 펼침 상세 → 재클릭 접힘 ---
const detailedBatch = () => batch({ operation: "scan", status: "Completed", items: [
  { seq: 0, payload: { storage: "s1", target: "team" }, status: "Succeeded",
    request_id: "r1", reason_code: null, request_state: "Succeeded",
    files_count: 42, completed_at: "2026-08-14T01:00:00Z" },
  { seq: 1, payload: { storage: "s1", target: "proj" }, status: "Failed",
    request_id: "r2", reason_code: "execution_failed", request_state: "Failed",
    files_count: null, completed_at: "2026-08-14T02:00:00Z" },
]});

function renderDetailed() {
  server.use(serveBatch(detailedBatch()));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
}

// 항목 편집 도구 3종은 버튼+팝업이다 — 버튼을 눌러 모달을 열고 그 안에서 조작한다.
// 팝업 안 요소는 within(dialog) 로만 집는다: 트리거 버튼과 팝업 안 실행 버튼이 같은
// 이름을 쓸 수 있어(예 「항목 추가」) screen 전역 질의는 모호해질 수 있다.
async function openDialog(name: string) {
  await userEvent.click(await screen.findByRole("button", { name }));
  return within(await screen.findByRole("dialog"));
}

test("항목 행은 접힘 기본: 순번·대상 요약·상태만 — 상세 미렌더", async () => {
  renderDetailed();
  // 대상 요약은 대시보드 summarize 관례 미러(scan: storage:target)
  expect(await screen.findByText("scan · s1:team")).toBeInTheDocument();
  expect(screen.getByText("Succeeded")).toBeInTheDocument();
  expect(screen.queryByText("파일 수")).toBeNull();
  expect(screen.queryByText("42")).toBeNull();
});

test("펼침: aria-expanded 토글 + 상세(사유·파일 수·완료 시각·요청 링크) → 재클릭 접힘", async () => {
  renderDetailed();
  const toggle = await screen.findByRole("button", { name: "항목 0 상세" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  await userEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText("파일 수")).toBeInTheDocument();
  expect(screen.getByText("42")).toBeInTheDocument();
  expect(screen.getByText("2026-08-14 10:00:00 KST")).toBeInTheDocument();  // 완료시각(KST=+9h)
  expect(screen.getByRole("link", { name: "요청 상세" }))
    .toHaveAttribute("href", "/jobs/r1");
  await userEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByText("파일 수")).toBeNull();
});

test("실패 항목 펼침: 사유는 reasonText 한글 문구, 파일 수 null 은 — (null≠0)", async () => {
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 1 상세" }));
  // 펼친 행 안에서 본다 -- 위 사유 요약 카드(2026-12-09)도 같은 짧은 사유를 막대 글자로 보인다
  expect(within(document.getElementById("batch-items")!).getByText("실행에 실패했습니다")).toBeInTheDocument();
  expect(screen.getByText("파일 수")).toBeInTheDocument();
  const dd = screen.getByText("파일 수").nextElementSibling as HTMLElement;
  expect(dd.textContent).toBe("—");
});
test("Completed 는 전체 재실행 버튼 노출 + :rescan 발사", async () => {
  let rescanned = false;
  server.use(http.post("/api/admin/batches/b1:rescan", () => { rescanned = true; return HttpResponse.json({status:"Running", requeued:1}); }));
  renderAt("Completed");
  await userEvent.click(await screen.findByRole("button", { name: "전체 재실행" }));
  // userEvent.click 은 fetch 착지를 보장하지 않는다 -- 단언을 waitFor 로 감싸 플레이키를 없앤다.
  await waitFor(() => expect(rescanned).toBe(true));
});
test("Cancelled 도 전체 재실행 버튼 노출", async () => {
  renderAt("Cancelled");
  expect(await screen.findByRole("button", { name: "전체 재실행" })).toBeInTheDocument();
});
test("취소 중(Cancelling): 「취소 중」 배지·무엇을 기다리는지 안내, 취소·재실행·삭제 버튼 없음", async () => {
  renderAt("Cancelling");
  expect(await screen.findByText("취소 중")).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("취소하는 중입니다 — 새 항목은 시작되지 않고");
  expect(screen.queryByRole("button", { name: "취소" })).toBeNull();
  expect(screen.queryByRole("button", { name: "전체 재실행" })).toBeNull();
  expect(screen.queryByRole("button", { name: /삭제/ })).toBeNull();
});
test("배치 취소의 거부는 헤더에 사유로 남는다", async () => {
  server.use(http.post("/api/admin/batches/b1:cancel", () =>
    HttpResponse.json({ detail: "batch_not_cancelable" }, { status: 409 })));
  renderAt("Running");
  await userEvent.click(await screen.findByRole("button", { name: "취소" }));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
});
test("Running 에선 전체 재실행 버튼 부재", async () => {
  renderAt("Running");
  await screen.findByText("Materialized");   // 렌더 완료 대기 후 부재 단언
  expect(screen.queryByRole("button", { name: "전체 재실행" })).toBeNull();
});
test("owner_username 이 있으면 실행 신원 표시 + 특권 실행 문구", async () => {
  server.use(serveBatch(batch({ owner_username: "alice" })));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  expect(await screen.findByText("실행 신원 alice")).toBeInTheDocument();
  expect(screen.getByText("특권 실행(root)")).toBeInTheDocument();
});
test("owner_username 이 없어도 특권 실행 문구는 항상 — 실행 신원 행만 부재", async () => {
  // 통일 게이트 후 배치는 전부 특권 실행이다. 행별 auth_method/owner 로 재판정하지
  // 않는다(프론트는 allowlist 를 모른다 — 판정 흉내가 더 큰 거짓말).
  renderAt("Running");
  await screen.findByText("Materialized");   // 렌더 완료 대기 후 부재 단언
  expect(screen.getByText("특권 실행(root)")).toBeInTheDocument();
  expect(screen.queryByText(/실행 신원/)).toBeNull();
});
// --- 항목별 데이터 온도(hot/cold): expand 패널 안에서 그 항목의 리포트만 ---
// 크기 버킷 fixture 는 **라이브 dscan 리포트 실측**(d63)이다: 버킷 **10개**,
// 구간은 [직전 상한+1, 상한](첫 버킷만 하한 0), 마지막은 상한 없음(열린 구간).
// 서버 투영(routes_scan_paths._buckets)이 구간 라벨 + lower/upper_inclusive 를
// 그대로 넘긴다. 10 이라는 수 자체가 회귀 못이다 — BarChart 저밀도 상한이 9 였을
// 때 이 차트만 고밀도로 떨어져 값 라벨·누적 오버레이가 통째로 사라졌다.
const SIZE_BUCKETS: [number, number | null, number][] = [
  [0, 4096, 3], [4097, 65536, 1], [65537, 1048576, 1],
  [1048577, 16777216, 1], [16777217, 268435456, 1],
  [268435457, 1073741824, 0], [1073741825, 17179869184, 0],
  [17179869185, 274877906944, 0], [274877906945, 4398046511104, 0],
  [4398046511105, null, 0]];
// 축약 라벨 기대값(축 순서대로). 하한이 "상한+1"(4097 = 4K+1)이라 소수로 흘러
// ".0" 이 붙기 쉬운데, 그 자리는 반올림해 붙지 않는다("4K~64K").
const SIZE_LABELS = ["0~4K", "4K~64K", "64K~1M", "1M~16M", "16M~256M",
                     "256M~1G", "1G~16G", "16G~256G", "256G~4T", "4T~"];
const sizeHistogram = () => SIZE_BUCKETS.map(([lo, hi, count]) => ({
  bucket: hi === null ? `[${lo},)` : `[${lo},${hi}]`,
  lower_inclusive: lo, count,
  ...(hi === null ? {} : { upper_inclusive: hi }) }));

const requestStats = (over: any = {}) => ({
  generated_at_epoch: 1785805962,
  summary: { total_files: 12, total_entries: 20 },
  file_size_histogram: sizeHistogram(),
  time_histograms: {
    atime: [{ bucket: "[0d,1d]", bytes: 2048 }, { bucket: "[1d,7d]", bytes: 0 }],
    mtime: [{ bucket: "[0d,1d]", bytes: 4096 }],
    ctime: [] },
  // 실 사용량: 서버 투영 규칙(mtime 우선)대로 mtime 합과 같은 값이어야 실물이다
  total_bytes: 4096,
  broken_paths_total: 4, broken_paths_limit: 100, ...over });

// 요청 단위 엔드포인트 계약: 항목의 자식 요청(request_id) 별로 나간다.
function statsHandler(rid: string, counter: { calls: number },
                      stats: object = requestStats()) {
  return http.get(`/api/admin/requests/${rid}/scan-stats`, () => {
    counter.calls += 1; return HttpResponse.json(stats); });
}

test("펼침 전에는 조회가 없고(lazy) 배치 레벨 온도 섹션도 없다", async () => {
  const c = { calls: 0 };
  server.use(statsHandler("r1", c));
  renderDetailed();
  await screen.findByText("scan · s1:team");
  expect(c.calls).toBe(0);
  expect(screen.queryByText("데이터 온도(hot/cold)")).toBeNull();
});

test("성공 scan 항목 펼침: 조회 발사 + 온도 섹션(사람 표기·온도 색·캡션·크기 분포·요약·파손)", async () => {
  const c = { calls: 0 };
  server.use(statsHandler("r1", c));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  expect(await screen.findByText("데이터 온도(hot/cold)")).toBeInTheDocument();
  expect(c.calls).toBe(1);
  // atime 기준 bytes 히스토그램이 기본 — 값은 사람 표기(humanBytes)
  const chart = screen.getByRole("img", { name: "데이터 온도(atime) 히스토그램" });
  // 막대 위 용량 글자는 없고(잘리던 문제, 2026-10-02) 값은 툴팁 -- 사람 표기(humanBytes) + 비중
  expect(within(chart).queryByText("2.0 KiB")).toBeNull();
  expect(chart.querySelector('[data-tip="[0d,1d]: 2.0 KiB (100%)"]')).not.toBeNull();
  expect(chart.querySelector('[data-tip="[1d,7d]: 0 B (0%)"]')).not.toBeNull();
  // 온도 색: 첫 막대(hot)=빨강, 끝 막대(cold)=파랑 — 막대 수와 무관한 비례 사상
  const fills = chart.getElementsByClassName("rounded-t");
  expect(fills[0]).toHaveStyle({ backgroundColor: "#dc2626" });
  expect(fills[1]).toHaveStyle({ backgroundColor: "#6366f1" });
  // 캡션이 색의 의미를 말한다
  expect(screen.getByText(/왼쪽\(빨강\)=hot·최근 접근, 오른쪽\(파랑\)=cold/)).toBeInTheDocument();
  // atime 근사의 이유는 마운트·스토리지(2026-10-27 d192, 괴리 [C3] -- 테스트베드 CephFS 는 읽어도 atime 이 그대로였다).
  // relatime 은 읽기를 하루 단위로 반영한다 -- 「반영 안 하는」 쪽에 넣지 않는다(2026-10-28 리뷰 portal-batch-27).
  const caption = screen.getByText(/읽기가 atime 에 반영되는지는 마운트·스토리지에 따라 달라 근사치입니다/);
  expect(caption).toHaveTextContent("리눅스 기본 relatime 은 읽기를 파일마다 많아야 하루에 한 번 반영하고, noatime 마운트나 "
    + "일부 CephFS 는 반영하지 않습니다");
  expect(caption).toHaveTextContent("반영하지 않는 곳에선 최근에 쓴 데이터가 hot 으로 보입니다");
  expect(caption).not.toHaveTextContent("relatime·noatime");
  expect(screen.queryByText(/relatime\/open_noatime 환경에선 근사/)).toBeNull();
  // 파일 크기 분포(count)는 온도가 아니다 — 온도 그라디언트 대신 단색 accent 유지
  // (크기는 hot/cold 축이 아니라 같은 색을 쓰면 "작은 파일=hot"이라는 거짓 의미가 된다)
  const sizeChart = screen.getByRole("img", { name: "파일 크기 분포" });
  expect(sizeChart.getElementsByClassName("bg-accent")).toHaveLength(10);
  // 요약(그 항목의 것)·파손 경로 수·리포트 생성 시각
  expect(screen.getByText("total_files")).toBeInTheDocument();
  expect(screen.getByText("12")).toBeInTheDocument();
  expect(screen.getByText(/파손 경로 4건/)).toBeInTheDocument();
  expect(screen.getByText("scan 리포트 생성: 2026-08-04 10:12:42 KST")).toBeInTheDocument();
  // 실 사용량(2026-08-23): 서버 투영값(total_bytes=4096)의 사람 표기
  expect(screen.getByText(/실 사용량\(파일 크기 합\):/)).toBeInTheDocument();
  expect(screen.getByText("4.0 KiB")).toBeInTheDocument();
});

test("실 사용량: total_bytes 부재(구형 서버)·null(모름)은 — 로 비운다(null≠0)", async () => {
  const { total_bytes: _drop, ...withoutTotal } = requestStats();
  server.use(statsHandler("r1", { calls: 0 }, withoutTotal));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  await screen.findByText("데이터 온도(hot/cold)");
  const label = screen.getByText(/실 사용량\(파일 크기 합\):/);
  expect(label).toHaveTextContent("—");
});

test("mtime 토글: 펼친 항목의 atime 차트가 mtime 으로 바뀐다", async () => {
  server.use(statsHandler("r1", { calls: 0 }));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  await screen.findByText("데이터 온도(hot/cold)");
  await userEvent.click(screen.getByRole("button", { name: "mtime" }));
  const mtimeChart = screen.getByRole("img", { name: "데이터 온도(mtime) 히스토그램" });
  expect(screen.queryByRole("img", { name: "데이터 온도(atime) 히스토그램" })).toBeNull();
  // 값은 툴팁(막대 위 글자 없음)
  expect(mtimeChart.querySelector('[data-tip="[0d,1d]: 4.0 KiB (100%)"]')).not.toBeNull();
});

test("온도 차트에 누적 오버레이(선+값) + 캡션 총 용량", async () => {
  server.use(statsHandler("r1", { calls: 0 }));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  await screen.findByText("데이터 온도(hot/cold)");
  const chart = screen.getByRole("img", { name: "데이터 온도(atime) 히스토그램" });
  // atime [2048, 0]: 첫 버킷에서 이미 총합 → 누적 100%·100% (running sum)
  expect(chart.querySelector("polyline")).not.toBeNull();
  const labels = within(chart).getAllByText("100%");
  expect(labels).toHaveLength(2);
  expect(labels[0].getAttribute("data-tip")).toBe("누적 2.0 KiB (100%)");
  // 캡션: 선의 의미 한 줄 + 총 용량 값 + 툴팁 안내
  expect(screen.getByText("선 = hot쪽부터의 누적 용량 비중 · 총 2.0 KiB · 막대에 마우스를 올리면 구간별 용량"))
    .toBeInTheDocument();
});

// --- 파일 크기 분포: 전 버킷 축약 라벨 + 개수 + 누적 % (온도 차트와 같은 문법) ---

test("크기 분포(10버킷): 축약 라벨이 하나도 안 솎이고 전부 보인다", async () => {
  server.use(statsHandler("r1", { calls: 0 }));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  const el = await screen.findByRole("img", { name: "파일 크기 분포" });
  const chart = within(el);
  // 원본 라벨("[0,4096]")은 열 폭(max-w-16)에서 잘린다 — 축약 표기가 전 버킷에 보인다.
  // 10버킷이 저밀도 상한(SPARSE_MAX) 안이라 라벨 솎기(labelStep)가 아예 없다.
  for (const label of SIZE_LABELS) expect(chart.getByText(label)).toBeInTheDocument();
  expect(screen.queryByText("[0,4096]")).toBeNull();
  // 상한+1 하한(4097 = 4K+1)이 ".0" 으로 새지 않는다 — 축 라벨이 넓어질 뿐이다
  expect(chart.queryByText(/\.0[KMGT]/)).toBeNull();
  // 단위 문법(K=KiB, 1024단위)은 화면이 스스로 말한다 — 안 그러면 K 가 1000 으로 읽힌다
  expect(screen.getByText(/K=KiB·M=MiB·G=GiB/)).toBeInTheDocument();
});

test("크기 분포(10버킷): 값=파일 개수 + 누적 % 오버레이(온도 차트와 같은 옵션)", async () => {
  server.use(statsHandler("r1", { calls: 0 }));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  const el = await screen.findByRole("img", { name: "파일 크기 분포" });
  const chart = within(el);
  // 막대 위 개수 글자는 없다(2026-10-02) -- 개수는 툴팁: 정수 그대로 + 비중(3/7=43%), 0 은 정상값(빈 버킷)
  expect(chart.queryByText("3")).toBeNull();
  expect(el.querySelector('[data-tip="0~4K: 3 (43%)"]')).not.toBeNull();
  expect(el.querySelector('[data-tip="4K~64K: 1 (14%)"]')).not.toBeNull();
  expect(el.querySelector('[data-tip="4T~: 0 (0%)"]')).not.toBeNull();
  // 누적 오버레이: 3·1·1·1·1·0… → 43%·57%·71%·86%·100%(이후 100% 유지)
  expect(el.querySelector("polyline")).not.toBeNull();
  expect(chart.getAllByText(/%$/).map((n) => n.textContent))
    .toEqual(["43%", "57%", "71%", "86%", "100%",
              "100%", "100%", "100%", "100%", "100%"]);
  // 툴팁의 누적값은 개수 표기(바이트가 아니다)
  expect(chart.getAllByText("100%")[0].getAttribute("data-tip"))
    .toBe("누적 7개 (100%)");
  // 총 개수는 제목에(회색 캡션에 묻히지 않게), 캡션은 선의 의미 + 툴팁 안내
  expect(screen.getByRole("heading", { name: "파일 크기 분포(개수) · 총 7개" })).toBeInTheDocument();
  expect(screen.getByText("선 = 작은 파일부터의 누적 개수 비중 · 막대에 마우스를 올리면 구간별 개수"))
    .toBeInTheDocument();
});

test("실패 항목 펼침: 조회 없이 '리포트 없음' — 성공 요청만 리포트를 가진다", async () => {
  const c = { calls: 0 };
  server.use(statsHandler("r2", c));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 1 상세" }));
  expect(await screen.findByText("리포트 없음")).toBeInTheDocument();
  expect(c.calls).toBe(0);
  expect(screen.queryByText("데이터 온도(hot/cold)")).toBeNull();
});

test("404 no_scan_report 도 '리포트 없음' — 성공 항목인데 리포트가 사라진 경우", async () => {
  server.use(http.get("/api/admin/requests/r1/scan-stats", () =>
    HttpResponse.json({ detail: "no_scan_report" }, { status: 404 })));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  expect(await screen.findByText("리포트 없음")).toBeInTheDocument();
});

// 2026-11-23 사고: 작업 기록 저장소(공유 스토리지)를 못 읽는 API 파드는 503 artifact_base_unavailable 을 낸다 -- 「리포트
// 없음」(영구 사실)이 아니라 사유 문구 + 「다시 시도」(일시 장애, queryClient retry 없음).
test("503 artifact_base_unavailable 은 '리포트 없음'이 아니라 사유 문구 + 다시 시도", async () => {
  let calls = 0;
  server.use(http.get("/api/admin/requests/r1/scan-stats", () => {
    calls += 1;
    return HttpResponse.json({ detail: "artifact_base_unavailable" }, { status: 503 });
  }));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  expect(await screen.findByText(/^작업 기록이 저장된 공유 스토리지에 지금 접근할 수 없습니다/)).toBeInTheDocument();
  expect(screen.queryByText("리포트 없음")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "다시 시도" }));
  await waitFor(() => expect(calls).toBe(2));
});

test("sync 배치 항목 펼침: 온도 섹션 자체가 없다(조회 없음)", async () => {
  const c = { calls: 0 };
  server.use(statsHandler("r1", c));
  renderAt("Completed");                        // 기본 fixture 는 sync 배치
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  expect(screen.getByText("payload")).toBeInTheDocument();   // 펼침 완료
  expect(c.calls).toBe(0);
  expect(screen.queryByText("데이터 온도(hot/cold)")).toBeNull();
  expect(screen.queryByText("리포트 없음")).toBeNull();
});

// --- 항목 펼침의 실행 도구(요청 상세 잡 카드와 같은 값·같은 규칙). 배치 API 는
// tool 을 싣지 않으므로(batch_items 조인 = 요청 상태·파일 수·완료 시각뿐) 펼친
// 항목에 한해 자식 요청의 잡을 lazy 로 조회한다 — ItemScanStats 와 같은 계약.
const jobRow = (over: object) => ({
  job_id: "j1", request_id: "r1", operation: "scan", state: "Succeeded",
  reason_code: null, preview_fingerprint: null, preview_expires_at: null,
  result_summary: null, transitions: [], artifact_uri: null, ...over });

test("펼침 전에는 잡 조회가 없다(lazy) — 펼치면 도구 행이 뜬다", async () => {
  let calls = 0;
  server.use(http.get("/api/user/requests/r1/jobs", () => {
    calls += 1;
    return HttpResponse.json([jobRow({ tool: "dscan",
      worker_pool: { node_count: 3, process_count: 12 } })]);
  }));
  renderDetailed();
  await screen.findByText("scan · s1:team");
  expect(calls).toBe(0);
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  expect(await screen.findByText("도구")).toBeInTheDocument();
  expect(screen.getByText("dscan · 3 노드")).toBeInTheDocument();
});

test("항목 도구 행: 머리 아래 줄어든 단계(지정 → 정책 → 노드 CPU 상한)를 줄마다(2026-12-15)", async () => {
  server.use(http.get("/api/user/requests/r1/jobs", () => HttpResponse.json([jobRow({ tool: "dscan",
    worker_pool: { node_count: 1, process_count: 8, procs_per_node: 8, procs_per_node_requested: 8,
                   fanout_limits: { policy: "scan", procs_per_node: { asked: 32, limit: 8, kind: "cpu_unknown" },
                                    nodes: { asked: null, limit: 4, kind: "default", per_side: false } } } })])));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  const head = await screen.findByText("dscan · 1 노드 × 8 프로세스");
  const line = screen.getByText("프로세스: 지정 32 → 정책 기본값 8(노드 CPU 상한 모름)");
  expect(line.tagName).toBe("SPAN");
  expect(line).toHaveClass("block", "break-keep");
  expect(head.closest("dd")).toContainElement(line);
});

test("nsync 항목은 양면 노드 수까지 — 요청 상세와 같은 문구", async () => {
  server.use(http.get("/api/user/requests/r1/jobs", () => HttpResponse.json([
    jobRow({ operation: "sync", tool: "nsync",
             worker_pool: { source_count: 2, destination_count: 2,
                            node_count: 4, process_count: 16 } })])));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  expect(await screen.findByText("nsync · 소스 2 + 목적지 2 노드")).toBeInTheDocument();
});

test("sync 진행률(2026-11-26, dms-k8s 이식)은 배치 화면에서 조회하지 않는다 -- 진행 중 dsync 자식을 펼쳐도 /progress 요청 0(요청 상세에서만)", async () => {
  let progressCalls = 0;
  server.use(
    serveBatch(batch({ operation: "sync", status: "Running", items: [
      { seq: 0, payload: { source_storage: "s1", source: "a", destination_storage: "s2", destination: "b" },
        status: "Materialized", request_id: "r1", reason_code: null, request_state: "Running", job_state: "Executing" }] })),
    http.get("/api/user/requests/r1/jobs", () => HttpResponse.json([jobRow({ operation: "sync", tool: "dsync",
      state: "Executing", phase_refs: { preflight: "pod/a", preview: "vcjob/b", exec_preflight: "pod/c", execution: "vcjob/d" },
      exec_submitted_at: "2026-11-26T08:28:56Z", sched_wait_seconds: 2 })])),
    http.get("*/progress", () => { progressCalls += 1; return HttpResponse.json({ phase: "execution", available: false }); }),
  );
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  expect(await screen.findByText("도구")).toBeInTheDocument();       // 자식 잡을 읽었다(진행 중 dsync)
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
  expect(progressCalls).toBe(0);
});

test("잡이 없으면(계획 전·미 materialize) 도구 행 자체를 생략한다", async () => {
  server.use(http.get("/api/user/requests/r1/jobs", () => HttpResponse.json([])));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  expect(await screen.findByText("파일 수")).toBeInTheDocument();   // 패널은 떴다
  expect(screen.queryByText("도구")).toBeNull();
});

test("이름이 있으면 헤더는 이름, 축약 batch_id 는 병기", async () => {
  server.use(serveBatch(batch({ name: "8월 정기 스캔 1차" })));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  expect(await screen.findByRole("heading", { name: "8월 정기 스캔 1차" })).toBeInTheDocument();
  expect(screen.getByText("b1")).toBeInTheDocument();   // 식별자는 사라지지 않는다
});
test("이름이 없으면 기존 축약 batch_id 헤더 유지", async () => {
  renderAt("Running");
  expect(await screen.findByRole("heading", { name: "배치 b1" })).toBeInTheDocument();
});
test("이름·메모 인라인 편집: 저장이 PATCH 를 쏘고 편집을 닫는다", async () => {
  let patched: any = null;
  server.use(http.patch("/api/admin/batches/b1", async ({ request }) => {
    patched = await request.json();
    return HttpResponse.json(batch({ name: "새 이름", note: "새 메모" }));
  }));
  renderAt("Running");
  // 버튼 라벨은 「편집」 하나로 통일(사용자 조정) — 폼이 이름·메모를 함께 고치므로
  // "메모 편집"은 어색했다. PATCH {name, note} 계약은 무변경.
  await userEvent.click(await screen.findByRole("button", { name: "편집" }));
  await userEvent.type(screen.getByLabelText("배치 이름"), "새 이름");
  await userEvent.type(screen.getByLabelText("메모"), "새 메모");
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(patched).toEqual({ name: "새 이름", note: "새 메모" }));
  // 저장 성공 후 편집 종료(입력 부재)
  await waitFor(() => expect(screen.queryByLabelText("배치 이름")).toBeNull());
});
test("메모는 라벨 없이 내용만 — '메모 ' 접두는 붙지 않는다", async () => {
  // 헤더 카드의 메모 줄은 문맥상 메모임이 자명하다(사용자 조정) — "메모 {내용}"은
  // 내용 앞에 군더더기를 붙여 읽기를 방해했다.
  renderBatch({ status: "Running", note: "8월 정기 스캔" });
  expect(await screen.findByText("8월 정기 스캔")).toBeInTheDocument();
  expect(screen.queryByText("메모 8월 정기 스캔")).toBeNull();
});

test("편집 취소는 PATCH 없이 닫힌다", async () => {
  let patchCalls = 0;
  server.use(http.patch("/api/admin/batches/b1", () => { patchCalls += 1;
    return HttpResponse.json(batch()); }));
  renderAt("Running");
  await userEvent.click(await screen.findByRole("button", { name: "편집" }));
  // 배치 취소 버튼("취소")과 겹치지 않는 라벨 — 편집 취소는 별개 동작이다.
  // 이름 매칭은 완전 일치라 「편집」이 「편집 취소」를 집지 않는다(양쪽 공존 계약).
  await userEvent.click(screen.getByRole("button", { name: "편집 취소" }));
  expect(screen.queryByLabelText("배치 이름")).toBeNull();
  expect(patchCalls).toBe(0);
});

test("머리의 세 수: 가운데는 failed_count(실패 + 거부)라 「실패·거부」 — 사유 카드가 둘을 따로 세는 수와 어긋나지 않게", async () => {
  // 2026-12-09 (dms-k8s 77486025 이식 -- k8s d57 실증): 머리 「실패 2」, 같은 화면의 사유 카드 「실패 1·거부 1」. 서버 failed_count 는
  // Failed + Rejected 다(BatchesRepository._recount). 목록 열은 dms-ssc 에서 숫자만 보여(「진행」 머리) 그대로 둔다.
  renderBatch({ status: "Completed", item_count: 5, succeeded_count: 1, failed_count: 2 });
  expect(await screen.findByText("sync · 성공 1/실패·거부 2/전체 5")).toBeInTheDocument();
  expect(screen.queryByText(/성공 1\/실패 2/)).toBeNull();
});
// --- 항목 편집(수정·삭제·추가): 종단 배치는 전 항목, 활성 배치는 Queued 만 ---

function renderBatch(over: any) {
  server.use(serveBatch(batch(over)));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
}

test("종단 배치: 행의 수정 버튼(펼치지 않아도) — 수정 저장이 PUT 을 쏜다", async () => {
  let sent: any = null;
  server.use(http.put("/api/admin/batches/b1/items/0", async ({ request }) => {
    sent = await request.json();
    return HttpResponse.json({ seq: 0, status: "Queued" });
  }));
  renderDetailed();                              // Completed scan 배치, 항목 0 = Succeeded
  // 수정은 행 버튼이다(삭제와 같은 자리) — 펼치지 않아도 폼이 행 밑에 열린다
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 수정" }));
  const input = screen.getByLabelText("대상 경로");
  expect(input).toHaveValue("team");             // 현재 경로가 드래프트 초기값
  await userEvent.clear(input);
  await userEvent.type(input, "edited");
  await userEvent.click(screen.getByRole("button", { name: "항목 저장" }));
  // 스토리지는 배치 동질성 계약 — 기존 payload 의 storage 를 그대로 싣는다
  await waitFor(() => expect(sent).toEqual({ storage: "s1", target: "edited" }));
  await waitFor(() => expect(screen.queryByLabelText("대상 경로")).toBeNull());
});

test("종단 배치: 펼치지 않은 행의 삭제 버튼 → 확인 클릭이 DELETE 를 쏘고 재조회한다", async () => {
  let deleted = false;
  let gets = 0;
  server.use(
    serveBatch(() => { gets += 1; return detailedBatch(); }),
    http.delete("/api/admin/batches/b1/items/1", () => {
      deleted = true; return HttpResponse.json({ deleted: 1 });
    }));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  // 펼치지 않아도 행 자체에 삭제 버튼이 보인다(이동 확정)
  await userEvent.click(await screen.findByRole("button", { name: "항목 1 삭제" }));
  expect(deleted).toBe(false);         // 1단 클릭만으로는 안 쏜다(오삭제 방지 2단 확인)
  const getsBefore = gets;
  await userEvent.click(screen.getByRole("button", { name: "항목 1 삭제 확인" }));
  await waitFor(() => expect(deleted).toBe(true));
  // 삭제 후 invalidate — 상세를 재조회해 목록이 갱신된다(종단 배치는 폴링 없음)
  await waitFor(() => expect(gets).toBeGreaterThan(getsBefore));
});

test("펼침 패널 안엔 수정·삭제 버튼이 없다 — 둘 다 행으로 이동 확정", async () => {
  renderDetailed();                              // 종단 배치 — 전 항목 편집 가능
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  expect(screen.getByText("payload")).toBeInTheDocument();   // 펼침 완료
  // 행 버튼(항목 N 수정·삭제)만 있고, 펼침 안의 무접두 버튼은 없다
  expect(screen.queryByRole("button", { name: "삭제" })).toBeNull();
  expect(screen.queryByRole("button", { name: "수정" })).toBeNull();
  expect(screen.getByRole("button", { name: "항목 0 삭제" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "항목 0 수정" })).toBeInTheDocument();
});

test("행 버튼 순서: 상세 토글 → 수정 → 삭제(수정이 삭제 왼쪽)", async () => {
  renderDetailed();
  const toggle = await screen.findByRole("button", { name: "항목 0 상세" });
  const row = toggle.parentElement as HTMLElement;
  expect(within(row).getAllByRole("button")
    .map((btn) => btn.getAttribute("aria-label") ?? btn.textContent))
    .toEqual(["항목 0 상세", "항목 0 수정", "항목 0 삭제"]);
});

test("활성 배치: Materialized 항목엔 행 삭제·수정 버튼이 없다", async () => {
  renderAt("Running");                           // 항목 0 = Materialized
  await screen.findByText("Materialized");       // 렌더 완료 대기 후 부재 단언
  expect(screen.queryByRole("button", { name: "항목 0 삭제" })).toBeNull();
  expect(screen.queryByRole("button", { name: "항목 0 수정" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "항목 0 상세" }));
  expect(screen.getByText("payload")).toBeInTheDocument();   // 펼침 완료
  expect(screen.queryByRole("button", { name: "수정" })).toBeNull();
});

test("활성 배치: Queued 항목엔 행 삭제·수정 버튼", async () => {
  renderBatch({ operation: "scan", status: "Running", items: [
    { seq: 0, payload: { storage: "s1", target: "a" }, status: "Queued",
      request_id: null, reason_code: null }] });
  expect(await screen.findByRole("button", { name: "항목 0 삭제" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "항목 0 수정" })).toBeInTheDocument();
});

test("항목 제목은 주변 글자(text-sm)와 같은 크기 — 체크박스보다 작아 보이지 않는다", async () => {
  renderDetailed();
  const title = await screen.findByText("scan · s1:team");
  expect(title.className).toMatch(/\btext-sm\b/);
  expect(title.className).not.toMatch(/\btext-xs\b/);
});

// 2026-12-10 (dms-k8s 73d29c1e 의 B75 손 이식, 사용자 결정 (b)안 -- 연산 접두 「scan · 」·「sync · 」는 그대로 둔다): 라이브 d210
// 390px 실측에서 한 줄에 체크박스·행 버튼(순번·요약·배지)·수정·삭제가 놓여 요약 칸이 9.2px(내용 546px)만 남아 「s」 한 글자만
// 보였다 -- 항목끼리 구분할 수 없고 절대경로는 title 뿐이라 터치 기기에선 볼 길이 없다. jsdom 은 배치를 계산하지 않으므로 반응형
// 클래스 계약을 고정한다.
test("항목 행은 좁은 폭(sm 미만)에서 줄바꿈된다 — 요약은 접어 보이고(sm 이상만 truncate) 수정·삭제는 다음 줄, 접두는 그대로", async () => {
  renderDetailed();                              // 종단 배치 — 전 항목 수정·삭제 가능
  const summary = await screen.findByText("scan · s1:team");    // (b)안: summarizeItem 출력 그대로
  expect(summary.className).toMatch(/\bbreak-all\b/);
  expect(summary.className).toMatch(/\bsm:truncate\b/);
  expect(summary.className).not.toMatch(/(^| )truncate\b/);       // sm 미만에서 잘라 내지 않는다
  const actions = screen.getByRole("button", { name: "항목 0 삭제" }).parentElement!;
  expect(actions).toContainElement(screen.getByRole("button", { name: "항목 0 수정" }));
  // sm 미만: 한 줄을 다 차지해 다음 줄로(요약 들여쓰기 ITEM_INDENT 에 맞춤), sm 이상: 종전처럼 같은 줄 끝
  expect(actions.className).toMatch(/\bbasis-full\b/);
  expect(actions.className).toMatch(/\bsm:basis-auto\b/);
  expect(actions.className).toMatch(/(^| )ml-\[4\.75rem\]/);
  expect(actions.className).toMatch(/\bsm:ml-0\b/);
  const row = actions.parentElement!;
  expect(row.className).toMatch(/\bflex-wrap\b/);
  expect(screen.getByRole("button", { name: "항목 0 상세" }).parentElement).toBe(row);
  // 편집 중엔 「수정」만 빠지고 「삭제」는 같은 묶음에 남는다
  await userEvent.click(screen.getByRole("button", { name: "항목 0 수정" }));
  expect(screen.queryByRole("button", { name: "항목 0 수정" })).toBeNull();
  expect(screen.getByRole("button", { name: "항목 0 삭제" }).parentElement!.className).toMatch(/\bbasis-full\b/);
});

test("고칠 수 없는 항목 행엔 수정·삭제 묶음이 없다 — 빈 basis-full 줄로 행이 늘지 않는다", async () => {
  renderAt("Running");                           // 항목 0 = Materialized(활성 배치 — 수정·삭제 없음)
  const toggle = await screen.findByRole("button", { name: "항목 0 상세" });
  await screen.findByText("Materialized");
  const row = toggle.parentElement!;
  expect(row.className).toMatch(/\bflex-wrap\b/);
  expect(row.querySelector(".basis-full")).toBeNull();
});

test("펼침 패널: 섹션마다 구분선·여백 — 정보 덩어리가 뭉쳐 보이지 않는다", async () => {
  server.use(statsHandler("r1", { calls: 0 }));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  await screen.findByText("데이터 온도(hot/cold)");
  // 네 덩어리(요청 정보 dl · 온도 · 크기 분포 · 요약)가 각각 제 섹션에 산다
  for (const title of ["요청 정보", "데이터 온도(hot/cold)",
                       "파일 크기 분포(개수) · 총 7개", "요약"]) {
    const heading = screen.getByText(title);
    const section = heading.closest("section");
    expect(section, `${title} 섹션`).not.toBeNull();
    expect(section!.className).toMatch(/border-t/);   // 구분선
    expect(section!.className).toMatch(/\bpt-/);      // 선 아래 여백
    expect(section!.className).toMatch(/\bmt-/);      // 선 위 여백
    expect(heading.className).toMatch(/font-semibold/); // 소제목 강조
  }
});

test("항목 추가 팝업: 배치 스토리지를 물려받아 POST — 성공 시 팝업이 닫힌다", async () => {
  let sent: any = null;
  server.use(http.post("/api/admin/batches/b1/items", async ({ request }) => {
    sent = await request.json();
    return HttpResponse.json({ seq: 2, status: "Running" }, { status: 202 });
  }));
  renderDetailed();                              // scan 배치, storage s1
  const d = await openDialog("항목 추가");
  await userEvent.type(d.getByLabelText("추가할 대상 경로"), "newpath");
  await userEvent.click(d.getByRole("button", { name: "항목 추가" }));
  await waitFor(() => expect(sent).toEqual({ storage: "s1", target: "newpath" }));
  // 성공 = 팝업 닫힘. 드래프트는 닫힐 때 비워지므로 재오픈이 빈 입력이다.
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const again = await openDialog("항목 추가");
  expect(again.getByLabelText("추가할 대상 경로")).toHaveValue("");
});

test("sync 배치 항목 추가 팝업: 소스·목적지 두 입력", async () => {
  renderBatch({ operation: "sync", status: "Completed", items: [
    { seq: 0, payload: { source_storage: "s1", source: "a",
        destination_storage: "s2", destination: "b" }, status: "Succeeded",
      request_id: "r1", reason_code: null }] });
  const d = await openDialog("항목 추가");
  expect(d.getByLabelText("추가할 소스 경로")).toBeInTheDocument();
  expect(d.getByLabelText("추가할 목적지 경로")).toBeInTheDocument();
  // 2026-10-01: 운영자 화면 전부에 목적지 조건·소유 안내(배치는 root -- chown 없으면 소스 그대로)
  const hint = d.getByRole("note", { name: "목적지 조건과 소유권" });
  expect(hint).toHaveTextContent("목적지가 없으면 새로 만듭니다(상위 디렉토리는 이미 있어야 하고");
  expect(hint).toHaveTextContent("소유: 소스의 소유자·그룹 그대로(root 실행)");
});

test("sync 배치 항목 수정·CSV 교체에도 목적지 조건·소유 안내 -- 배치 chown 이 있으면 그 값", async () => {
  renderBatch({ operation: "sync", status: "Completed", options: { chown: "10003:10000" }, items: [
    { seq: 0, payload: { source_storage: "s1", source: "a",
        destination_storage: "s2", destination: "b" }, status: "Succeeded",
      request_id: "r1", reason_code: null }] });
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 수정" }));
  expect(screen.getByRole("note", { name: "목적지 조건과 소유권" }))
    .toHaveTextContent("소유: chown 지정값 10003:10000");
  const d = await openDialog("CSV로 전체 교체");
  expect(d.getByRole("note", { name: "목적지 조건과 소유권" })).toHaveTextContent("소유: chown 지정값 10003:10000");
});

test("sync 배치 항목 수정: 소스·목적지 경로 두 입력 — 4필드 payload 로 PUT", async () => {
  let sent: any = null;
  server.use(http.put("/api/admin/batches/b1/items/0", async ({ request }) => {
    sent = await request.json();
    return HttpResponse.json({ seq: 0, status: "Queued" });
  }));
  renderBatch({ operation: "sync", status: "Completed", items: [
    { seq: 0, payload: { source_storage: "s1", source: "a",
        destination_storage: "s2", destination: "b" }, status: "Succeeded",
      request_id: "r1", reason_code: null }] });
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 수정" }));
  const dst = screen.getByLabelText("목적지 경로");
  expect(screen.getByLabelText("소스 경로")).toHaveValue("a");
  await userEvent.clear(dst);
  await userEvent.type(dst, "b2");
  await userEvent.click(screen.getByRole("button", { name: "항목 저장" }));
  await waitFor(() => expect(sent).toEqual({ source_storage: "s1", source: "a",
    destination_storage: "s2", destination: "b2" }));
});

test("항목이 없으면 추가 폼 대신 안내 — 스토리지를 물려받을 항목이 없다", async () => {
  renderBatch({ operation: "scan", status: "Completed", items: [] });
  await screen.findByText(/항목이 없어/);
  expect(screen.queryByRole("button", { name: "항목 추가" })).toBeNull();
});

// --- 배치 삭제: 종단 배치만 — 확인 다이얼로그 필수, 성공 시 목록으로 ---

function renderWithList(over: any) {
  server.use(serveBatch(batch(over)));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes>
      <Route path="/admin/batches" element={<p>배치 목록 화면</p>} />
      <Route path="/admin/batches/:batchId" element={<BatchDetail/>} />
    </Routes>
  </MemoryRouter></QueryClientProvider>);
}

test("머리줄에 「전체 작업에서 이 배치의 작업 보기」 -- 그 배치만 거른 작업 목록 링크", async () => {
  renderAt("Completed");
  const link = await screen.findByRole("link", { name: "전체 작업에서 이 배치의 작업 보기" });
  expect(link).toHaveAttribute("href", "/jobs?batch=b1");
});

test("종단 배치: 배치 삭제 버튼 → 확인 다이얼로그 → DELETE + 목록으로 이동", async () => {
  let deleted = false;
  server.use(http.delete("/api/admin/batches/b1", () => {
    deleted = true; return HttpResponse.json({ deleted: "b1" });
  }));
  renderWithList({ status: "Completed" });
  await userEvent.click(await screen.findByRole("button", { name: "배치 삭제" }));
  // 트리거만으로는 안 쏜다 — 다이얼로그의 확인이 실제 발사다
  expect(deleted).toBe(false);
  // 이 삭제는 배치 기록만 지운다 — 작업까지 지우는 길(전체 작업의 배치 단위 삭제)을 지우기 전에 말한다(2026-10-10).
  const dlg = await screen.findByRole("dialog");
  expect(within(dlg).getByText(/^배치 기록\(항목 목록·이름·메모·실행 설정\)만 삭제됩니다\. 작업 기록은 남습니다/))
    .toBeInTheDocument();
  expect(dlg).toHaveTextContent("전체 작업에서 이 배치의 작업을 골라 배치 단위로 삭제하세요");
  expect(dlg).not.toHaveTextContent("개별 삭제할 수 없습니다");
  // 「전체 작업에서 이 배치의 작업」은 그 배치만 거른 목록으로 가는 링크다(2026-10-11 검증 지적: 말로만 보내면 오래된
  // 배치의 작업은 무한 스크롤 수십 쪽 아래라 찾을 길이 없었다).
  expect(within(dlg).getByRole("link", { name: "전체 작업에서 이 배치의 작업" })).toHaveAttribute("href", "/jobs?batch=b1");
  // 기록을 먼저 지우면 이름이 사라져 남은 작업이 무엇으로 보이는지(작업 목록 배치 열과 같은 표기 -- id 12자)도 말한다.
  expect(dlg).toHaveTextContent("배치 이름 없이 「기록 없음 b1」로 표시됩니다");
  // 읽혀야 하는 안내 -- text-muted(장식 전용)가 아니다.
  const note = within(dlg).getByText(/^배치 기록\(항목 목록/).parentElement!;
  expect(note.className).toContain("text-ink/70");
  expect(note.className).not.toContain("text-muted");
  await userEvent.click(await screen.findByRole("button", { name: "삭제 확인" }));
  await waitFor(() => expect(deleted).toBe(true));
  // 삭제된 배치 상세는 404 화면이 될 뿐 — 목록으로 보낸다
  expect(await screen.findByText("배치 목록 화면")).toBeInTheDocument();
});

// 배치 자체 삭제는 앞의 셋과 조건이 다르다: 지운 뒤 이동할 **목록 쿼리는 그 시점에
// 비활성**(상세 화면에 있으니까)이라 invalidate 는 재조회를 트리거하지 않는다 —
// 표시만 stale 로 바뀐다. 그대로 이동하면 목록은 캐시에 남은 지워진 배치를 먼저
// 그리고(로딩 표시도 없다 — 데이터가 있으니 isLoading 은 false 다) 마운트 후
// 재조회가 착지해야 사라진다. 그래서 이 경로만 invalidate 가 아니라 refetch 를
// **기다린 뒤** 이동한다.
test("배치 삭제: 목록 화면에 도착한 순간 지워진 배치가 이미 없다(캐시 잔상 금지)", async () => {
  const listRow = (id: string, name: string) => ({ batch_id: id, operation: "scan",
    status: "Completed", max_concurrency: 2, item_count: 1, succeeded_count: 1,
    failed_count: 0, note: null, created_at: "", updated_at: "2026-08-15T00:00:00Z",
    name });
  const state = { rows: [listRow("b1", "지울 배치"), listRow("b9", "남을 배치")] };
  let listGets = 0;
  server.use(
    http.get("/api/admin/batches", async () => { listGets += 1;
      if (listGets > 1) await delay(200);          // 삭제 후 재조회만 느리게
      return HttpResponse.json(state.rows); }),
    serveBatch(batch({ status: "Completed" })),
    http.delete("/api/admin/batches/b1", () => {
      state.rows = state.rows.filter((r) => r.batch_id !== "b1");
      return HttpResponse.json({ deleted: "b1" }); }));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches"]}>
    <Routes>
      <Route path="/admin/batches" element={<BatchesList/>} />
      <Route path="/admin/batches/:batchId" element={<BatchDetail/>} />
    </Routes>
  </MemoryRouter></QueryClientProvider>);
  // 실제 동선: 목록에서 들어간다 = 목록 캐시가 이미 채워진 상태로 삭제한다
  await screen.findByText("지울 배치");
  await userEvent.click(screen.getByRole("link", { name: "b1" }));
  await userEvent.click(await screen.findByRole("button", { name: "배치 삭제" }));
  await userEvent.click(await screen.findByRole("button", { name: "삭제 확인" }));
  await screen.findByText("배치 작업");            // 목록 화면 도착
  expect(screen.queryByText("지울 배치")).toBeNull();
  expect(screen.getByText("남을 배치")).toBeInTheDocument();
});

test("활성 배치: 배치 삭제 버튼 부재 — 취소 먼저가 동선", async () => {
  renderAt("Running");
  await screen.findByText("Materialized");       // 렌더 완료 대기 후 부재 단언
  expect(screen.queryByRole("button", { name: "배치 삭제" })).toBeNull();
});

// --- CSV 전체 교체: 종단 배치만 — 붙여넣기 → 파스 미리보기(행 수·오류) → 교체 → PUT ---
// 파일 업로드가 아니라 textarea 붙여넣기다: 운영 환경 브라우저는 파일 업로드가
// 불가하다(환경 제약) — 배치 생성 화면의 CSV 붙여넣기 패턴을 미러한다.

test("종단 배치: CSV 붙여넣기 → 행 수 미리보기 → 교체가 PUT(스토리지 상속)을 쏘고 팝업이 닫힌다", async () => {
  let sent: any = null;
  server.use(http.put("/api/admin/batches/b1/items", async ({ request }) => {
    sent = await request.json();
    return HttpResponse.json({ replaced: 2 });
  }));
  renderDetailed();                              // Completed scan 배치, storage s1
  const d = await openDialog("CSV로 전체 교체");
  const ta = d.getByLabelText("교체 CSV");
  await userEvent.click(ta);
  await userEvent.paste("target\nx/y\nz");
  // 파스 미리보기가 먼저 — 교체는 미리보기를 본 뒤의 확인 클릭이다
  expect(await screen.findByText("2행 파싱됨")).toBeInTheDocument();
  expect(sent).toBeNull();
  await userEvent.click(d.getByRole("button", { name: "교체" }));
  // 배치 레벨 스토리지는 첫 항목 payload 에서 상속(동질성 계약)
  await waitFor(() => expect(sent).toEqual({ items: [
    { storage: "s1", target: "x/y" }, { storage: "s1", target: "z" }] }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("sync 배치 교체: source,destination 2열 — 4필드 payload 로 PUT", async () => {
  let sent: any = null;
  server.use(http.put("/api/admin/batches/b1/items", async ({ request }) => {
    sent = await request.json(); return HttpResponse.json({ replaced: 1 });
  }));
  renderBatch({ operation: "sync", status: "Completed", items: [
    { seq: 0, payload: { source_storage: "s1", source: "a",
        destination_storage: "s2", destination: "b" }, status: "Succeeded",
      request_id: "r1", reason_code: null }] });
  const d = await openDialog("CSV로 전체 교체");
  const ta = d.getByLabelText("교체 CSV");
  await userEvent.click(ta);
  await userEvent.paste("source,destination\nc,d");
  await screen.findByText("1행 파싱됨");
  await userEvent.click(d.getByRole("button", { name: "교체" }));
  await waitFor(() => expect(sent).toEqual({ items: [
    { source_storage: "s1", source: "c",
      destination_storage: "s2", destination: "d" }] }));
});

test("파스 오류가 있으면 교체 버튼 잠금 + 오류 나열", async () => {
  renderDetailed();
  const d = await openDialog("CSV로 전체 교체");
  const ta = d.getByLabelText("교체 CSV");
  await userEvent.click(ta);
  await userEvent.paste("a,b\nokpath");
  expect(await screen.findByText(/1행: 경로 1개/)).toBeInTheDocument();
  expect(d.getByRole("button", { name: "교체" })).toBeDisabled();
});

test("빈 입력(초기 상태)엔 미리보기·교체 버튼 없음 — 파일 input 도 없다", async () => {
  renderDetailed();
  const d = await openDialog("CSV로 전체 교체");
  expect(d.queryByText(/행 파싱됨/)).toBeNull();
  expect(d.queryByRole("button", { name: "교체" })).toBeNull();
  // 파일 업로드 경로는 제거됐다(운영 브라우저 제약) — 회귀 못
  expect(d.queryByLabelText("교체 CSV 파일")).toBeNull();
});

test("활성 배치: CSV 전체 교체 버튼 부재 — 종단 배치만", async () => {
  renderAt("Running");
  await screen.findByText("Materialized");       // 렌더 완료 대기 후 부재 단언
  expect(screen.queryByRole("button", { name: "CSV로 전체 교체" })).toBeNull();
  expect(screen.queryByLabelText("교체 CSV")).toBeNull();
});

// --- 현재 항목 CSV(읽기 전용): 항목을 CSV 텍스트로 노출 — 직접 선택·복사 ---
// clipboard API 는 안 쓴다: 운영 포탈은 http 비보안 컨텍스트라 navigator.clipboard
// 가 부재한다(BatchCreate downloadCsv 와 같은 제약).

test("현재 항목 CSV 팝업: serializeItemsCsv 텍스트를 읽기 전용으로 렌더 — 교체 파서와 왕복", async () => {
  renderDetailed();                              // scan 배치, 항목 team·proj
  const d = await openDialog("현재 항목 CSV");
  const ta = await d.findByLabelText("현재 항목 CSV");     // 열 때 전 항목을 받는다(?view=payloads)
  expect(ta).toHaveValue("target\nteam\nproj");
  expect(ta).toHaveAttribute("readonly");
  // 왕복 계약: 이 텍스트를 교체 textarea 에 넣으면 같은 항목이 복원된다
  expect(parseItemsCsv("scan", "target\nteam\nproj").rows)
    .toEqual([{ target: "team" }, { target: "proj" }]);
});

test("sync 배치의 현재 항목 CSV: source,destination 2열 — 왕복 계약", async () => {
  renderBatch({ operation: "sync", status: "Completed", items: [
    { seq: 0, payload: { source_storage: "s1", source: "a",
        destination_storage: "s2", destination: "b" }, status: "Succeeded",
      request_id: "r1", reason_code: null }] });
  const d = await openDialog("현재 항목 CSV");
  expect(await d.findByLabelText("현재 항목 CSV")).toHaveValue("source,destination\na,b");
  expect(parseItemsCsv("sync", "source,destination\na,b").rows)
    .toEqual([{ source: "a", destination: "b" }]);
});

// --- 도구 3종의 버튼 행: 인라인 영역은 팝업으로 이사했다(잔여물 없음) ---

test("항목 카드에 도구 버튼 3종 — 열기 전엔 입력·textarea 가 화면에 없다", async () => {
  renderDetailed();                              // 종단 scan 배치 + 항목 2개
  expect(await screen.findByRole("button", { name: "현재 항목 CSV" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "항목 추가" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "CSV로 전체 교체" })).toBeInTheDocument();
  // 팝업 밖 잔여물 부재 — 세 도구의 조작면은 전부 모달 안이다
  expect(screen.queryByLabelText("현재 항목 CSV")).toBeNull();
  expect(screen.queryByLabelText("추가할 대상 경로")).toBeNull();
  expect(screen.queryByLabelText("교체 CSV")).toBeNull();
});

test("활성 배치에도 현재 항목 CSV·항목 추가 버튼은 그대로(조건부 규칙 보존)", async () => {
  renderAt("Running");
  expect(await screen.findByRole("button", { name: "현재 항목 CSV" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "항목 추가" })).toBeInTheDocument();
});

test("항목이 없으면 도구 버튼도 없다 — 물려받을 스토리지가 없다", async () => {
  renderBatch({ operation: "scan", status: "Completed", items: [] });
  await screen.findByText(/항목이 없어/);
  expect(screen.queryByRole("button", { name: "현재 항목 CSV" })).toBeNull();
  expect(screen.queryByRole("button", { name: "CSV로 전체 교체" })).toBeNull();
});

// --- 실행 제어 설정 표시(읽기 전용): 생성 시 고른 값이 상세에서 보인다 ---

test("실행 설정: 지정값 표시 + 옵션 키=값 요약 + 실행 신원", async () => {
  renderBatch({ operation: "scan", status: "Completed", priority: "high",
    node_count: 4, procs_per_node: 2, max_concurrency: 8,
    options: { batch_files: 1000 }, owner_username: "alice",
    items: [{ seq: 0, payload: { storage: "s1", target: "a" }, status: "Succeeded",
      request_id: "r1", reason_code: null }] });
  expect(await screen.findByText("실행 설정")).toBeInTheDocument();
  const dd = (label: string) =>
    (screen.getByText(label).nextElementSibling as HTMLElement).textContent;
  expect(dd("우선순위")).toBe("high");
  expect(dd("노드 수")).toBe("4");
  expect(dd("노드당 프로세스")).toBe("2");
  expect(dd("동시 실행 상한")).toBe("8");
  expect(dd("옵션")).toBe("batch_files=1000");
  expect(dd("실행 신원")).toBe("alice");
});

test("실행 설정: 미지정(null)은 '정책 기본값' — 0·빈값으로 뭉개지 않는다(null≠0)", async () => {
  renderBatch({ operation: "scan", status: "Completed", priority: null,
    node_count: null, procs_per_node: null, options: {},
    items: [{ seq: 0, payload: { storage: "s1", target: "a" }, status: "Succeeded",
      request_id: "r1", reason_code: null }] });
  await screen.findByText("실행 설정");
  // priority/node_count/procs_per_node 세 항목 모두 "정책 기본값"(2026-12-15 -- 같은 dl 안 일관)
  expect(screen.getAllByText("정책 기본값")).toHaveLength(3);
  // 각주: 노드·프로세스는 계획 때 정책 상한·노드 CPU 상한 안에서 적용된다는 것까지
  expect(screen.getByText(/노드·프로세스는 계획 때 정책 상한과 노드 CPU 상한 안에서 적용되고/)).toBeInTheDocument();
  expect((screen.getByText("옵션").nextElementSibling as HTMLElement).textContent)
    .toBe("없음");
  // 실행 신원은 있을 때만 — 없으면 행 자체가 없다
  expect(screen.queryByText("실행 신원")).toBeNull();
});

// --- 배치 상태 색: 헤더 pill 은 batchPillVariant, 항목 pill 은 공유 pillVariant ---
// 항목 상태(Queued/Materialized/Succeeded/Failed/Cancelled — 요청/잡 판정 축)는
// 배치 상태와 다른 도메인이라 각자 맞는 매핑을 쓴다.

test("배치 헤더 pill: Completed=ok(초록) — 항목 pill(Materialized)은 공유 매핑 유지", async () => {
  renderAt("Completed");
  expect((await screen.findByText("Completed")).className).toContain("text-ok");
  expect(screen.getByText("Materialized").className).toContain("text-muted");
});

test("배치 헤더 pill: Running=busy — 공유 pillVariant(neutral)와 다르다", async () => {
  renderAt("Running");
  expect((await screen.findByText("Running")).className).toContain("text-busy");
});

test("배치 헤더 pill: Cancelled 는 neutral — 취소는 실패가 아니다", async () => {
  renderAt("Cancelled");
  const pill = await screen.findByText("Cancelled");
  expect(pill.className).toContain("text-muted");
  expect(pill.className).not.toContain("text-bad");
});

// --- 항목 다중 선택 삭제: 목록 화면의 일괄 삭제와 같은 UX 언어(2단 확인·부분 실패) ---

test("행 체크박스: 삭제 가능한 항목만 선택 가능 — 불가 항목은 disabled + 이유", async () => {
  renderBatch({ operation: "scan", status: "Running", items: [
    { seq: 0, payload: { storage: "s1", target: "a" }, status: "Queued",
      request_id: null, reason_code: null },
    { seq: 1, payload: { storage: "s1", target: "b" }, status: "Materialized",
      request_id: "r2", reason_code: null }] });
  const cb0 = await screen.findByLabelText("항목 0 선택");
  expect(cb0).toBeEnabled();
  const cb1 = screen.getByLabelText("항목 1 선택");
  expect(cb1).toBeDisabled();
  // disabled 로 끝내지 않고 이유·동선을 남긴다(목록 화면 ACTIVE_HINT 관례)
  expect(cb1).toHaveAttribute("title", expect.stringContaining("Queued"));
});

test("전체 선택: 선택 가능한 항목만 켠다 — 불가 항목은 그대로", async () => {
  renderBatch({ operation: "scan", status: "Running", items: [
    { seq: 0, payload: { storage: "s1", target: "a" }, status: "Queued",
      request_id: null, reason_code: null },
    { seq: 1, payload: { storage: "s1", target: "b" }, status: "Materialized",
      request_id: "r2", reason_code: null }] });
  await userEvent.click(await screen.findByLabelText("전체 선택"));
  expect(screen.getByLabelText("항목 0 선택")).toBeChecked();
  expect(screen.getByLabelText("항목 1 선택")).not.toBeChecked();
  expect(screen.getByText("1개 선택됨")).toBeInTheDocument();
});

test("액션 바는 자리를 예약한다 — 선택 전에도 컨테이너가 있어 레이아웃이 안 밀린다", async () => {
  renderDetailed();
  expect(await screen.findByText("항목을 선택하면 한 번에 삭제·재실행할 수 있습니다"))
    .toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "선택 삭제" })).toBeNull();
  expect(screen.queryByRole("button", { name: "선택 재실행" })).toBeNull();
});

test("선택 삭제: 2단 확인 후 선택 수만큼 DELETE — 부분 실패를 정직하게 말한다", async () => {
  const hit: number[] = [];
  server.use(
    http.delete("/api/admin/batches/b1/items/0", () => {
      hit.push(0); return HttpResponse.json({ deleted: 1 }); }),
    http.delete("/api/admin/batches/b1/items/1", () => {
      hit.push(1);
      return HttpResponse.json({ detail: "batch_item_not_editable" }, { status: 409 }); }));
  renderDetailed();                              // 종단 배치 — 두 항목 다 선택 가능
  await userEvent.click(await screen.findByLabelText("항목 0 선택"));
  await userEvent.click(screen.getByLabelText("항목 1 선택"));
  expect(screen.getByText("2개 선택됨")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "선택 삭제" }));
  expect(hit).toEqual([]);                       // 1단 클릭만으로는 안 쏜다
  await userEvent.click(screen.getByRole("button", { name: "2개 삭제 확인" }));
  await waitFor(() => expect([...hit].sort()).toEqual([0, 1]));
  // 부분 실패: 성공 수·실패 수·항목별 사유를 각각 말한다(전체 실패로 뭉개지 않는다)
  expect(await screen.findByText("1개 삭제됨 · 1개 실패")).toBeInTheDocument();
  expect(screen.getByText(/항목 1: 수정할 수 없는 항목입니다/)).toBeInTheDocument();
  // 완료 후 선택 초기화 — 액션 바는 자리만 남는다
  await waitFor(() => expect(screen.queryByText(/개 선택됨/)).toBeNull());
});

test("체크박스 클릭은 행 펼침을 토글하지 않는다", async () => {
  renderDetailed();
  const toggle = await screen.findByRole("button", { name: "항목 0 상세" });
  await userEvent.click(screen.getByLabelText("항목 0 선택"));
  expect(screen.getByLabelText("항목 0 선택")).toBeChecked();
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByText("파일 수")).toBeNull();
});

test("리페치로 사라진 항목은 선택에서 자동 제거된다(유령 선택 방지)", async () => {
  let deleted = false;
  server.use(
    serveBatch(() => {
      const d = detailedBatch();
      return deleted ? { ...d, items: d.items.filter((it: any) => it.seq !== 1) } : d; }),
    http.delete("/api/admin/batches/b1/items/1", () => {
      deleted = true; return HttpResponse.json({ deleted: 1 }); }));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  await userEvent.click(await screen.findByLabelText("항목 1 선택"));
  expect(screen.getByText("1개 선택됨")).toBeInTheDocument();
  // 단건 행 삭제로 그 항목이 사라지면 선택도 함께 사라져야 한다
  await userEvent.click(screen.getByRole("button", { name: "항목 1 삭제" }));
  await userEvent.click(screen.getByRole("button", { name: "항목 1 삭제 확인" }));
  await waitFor(() => expect(screen.queryByText(/개 선택됨/)).toBeNull());
});

// --- 항목 선택 재실행: 액션 바의 두 번째 일괄 동작(삭제와 같은 2단 확인 UX) ---

test("선택 재실행: 2단 확인 후 POST {seqs} — 부분 결과를 항목별 사유로 말한다", async () => {
  let sent: any = null;
  server.use(http.post("/api/admin/batches/b1/items:rerun", async ({ request }) => {
    sent = await request.json();
    return HttpResponse.json({ requeued: 1, skipped: [
      { seq: 1, reason: "batch_item_not_rerunnable" }], status: "Running" });
  }));
  renderDetailed();                              // 종단 배치 — 두 항목 다 종단
  await userEvent.click(await screen.findByLabelText("항목 0 선택"));
  await userEvent.click(screen.getByLabelText("항목 1 선택"));
  await userEvent.click(screen.getByRole("button", { name: "선택 재실행" }));
  expect(sent).toBeNull();                       // 1단 클릭만으로는 안 쏜다
  await userEvent.click(screen.getByRole("button", { name: "2개 재실행 확인" }));
  await waitFor(() => expect(sent).toEqual({ seqs: [0, 1] }));
  // 부분 결과: 요청 수·제외 수·항목별 사유를 각각 말한다(조용한 성공 금지)
  expect(await screen.findByText("1개 재실행 요청됨 · 1개 제외")).toBeInTheDocument();
  expect(screen.getByText(/항목 1: 재실행할 수 없는 항목입니다/)).toBeInTheDocument();
  // 완료 후 선택 초기화 — 액션 바는 자리만 남는다(삭제 경로와 같은 계약)
  await waitFor(() => expect(screen.queryByText(/개 선택됨/)).toBeNull());
});

test("전부 재큐잉되면 제외 문구 없이 요청 수만 말한다", async () => {
  server.use(http.post("/api/admin/batches/b1/items:rerun", () =>
    HttpResponse.json({ requeued: 1, skipped: [], status: "Running" })));
  renderDetailed();
  await userEvent.click(await screen.findByLabelText("항목 0 선택"));
  await userEvent.click(screen.getByRole("button", { name: "선택 재실행" }));
  await userEvent.click(screen.getByRole("button", { name: "1개 재실행 확인" }));
  expect(await screen.findByText("1개 재실행 요청됨")).toBeInTheDocument();
});

test("활성 배치: 고를 수 있는 건 Queued 뿐이라 재실행 버튼은 disabled + 이유", async () => {
  renderBatch({ operation: "scan", status: "Running", items: [
    { seq: 0, payload: { storage: "s1", target: "a" }, status: "Queued",
      request_id: null, reason_code: null },
    { seq: 1, payload: { storage: "s1", target: "b" }, status: "Materialized",
      request_id: "r2", reason_code: null }] });
  await userEvent.click(await screen.findByLabelText("항목 0 선택"));
  // 삭제는 되지만(Queued) 재실행은 종단 항목만 — 눌러도 전부 skipped 인 버튼은
  // 누르게 두지 않는다. disabled 로 끝내지 않고 title 로 이유를 남긴다.
  expect(screen.getByRole("button", { name: "선택 삭제" })).toBeEnabled();
  const rerun = screen.getByRole("button", { name: "선택 재실행" });
  expect(rerun).toBeDisabled();
  expect(rerun).toHaveAttribute("title", expect.stringContaining("재실행"));
});

test("선택 재실행: 결과 문구가 뜨는 시점엔 이미 재조회가 착지해 있다", async () => {
  // 삭제 경로와 같은 시점 계약(직전 커밋의 결함): onSettled 가 invalidate 프라미스를
  // 돌려주지 않으면 "끝났다"고 말한 뒤에도 화면은 옛 상태를 그린다.
  const state = { items: detailedBatch().items as any[], mutated: false };
  server.use(
    serveBatch(async () => {
      if (state.mutated) await delay(200);           // 재실행 뒤의 재조회만 느리게(머리·항목 쪽 둘 다)
      return { ...detailedBatch(), items: state.items }; }),
    http.post("/api/admin/batches/b1/items:rerun", () => {
      state.mutated = true;
      state.items = state.items.map((it) =>
        it.seq === 0 ? { ...it, status: "Queued", reason_code: null } : it);
      return HttpResponse.json({ requeued: 1, skipped: [], status: "Running" }); }));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  await screen.findByText("Succeeded");
  await userEvent.click(screen.getByLabelText("항목 0 선택"));
  await userEvent.click(screen.getByRole("button", { name: "선택 재실행" }));
  await userEvent.click(screen.getByRole("button", { name: "1개 재실행 확인" }));
  expect(await screen.findByText("1개 재실행 요청됨")).toBeInTheDocument();
  expect(screen.queryByText("Succeeded")).toBeNull();     // 이미 Queued 로 갱신됨
});

// --- 절대경로 표시(사용자 보고 2026-08-15: "완료된 작업을 볼 때도 관리 디렉토리가
// 안 보여서 정확한 path 를 알 수 없다"). payload 는 상대경로만 담고(서버 계약
// 무변경), 화면이 **지금의** managed_root 로 조합한다. 뿌리는 관리자 응답에만
// 실려 오므로 비관리자에겐 아무것도 안 뜬다.
function storagesHandler(rows: object[]) {
  return http.get("/api/user/storages", () => HttpResponse.json(rows));
}
const ROOTED = [{ storage_name: "s1", backend_type: "cephfs", status: "Ready",
                  managed_root: "/cephfs/dms" }];

test("항목 펼침: payload 아래 절대경로 행 + 행 요약 title 에도 절대경로", async () => {
  server.use(storagesHandler(ROOTED), statsHandler("r1", { calls: 0 }));
  renderDetailed();
  // 접힌 행에서도 title 로 절대경로를 준다(본문 길이는 그대로 — 레이아웃 불변)
  const summary = await screen.findByText("scan · s1:team");
  await waitFor(() => expect(summary).toHaveAttribute("title", "/cephfs/dms/team"));
  await userEvent.click(screen.getByRole("button", { name: "항목 0 상세" }));
  expect(screen.getByText("절대경로")).toBeInTheDocument();
  expect(screen.getByText("/cephfs/dms/team")).toBeInTheDocument();
});

test("managed_root 를 못 읽으면 절대경로 행도 title 도 없다", async () => {
  server.use(storagesHandler([{ storage_name: "s1", backend_type: "cephfs", status: "Ready" }]),
             statsHandler("r1", { calls: 0 }));
  renderDetailed();
  const summary = await screen.findByText("scan · s1:team");
  await userEvent.click(screen.getByRole("button", { name: "항목 0 상세" }));
  expect(screen.getByText("payload")).toBeInTheDocument();      // 펼침 완료
  expect(screen.queryByText("절대경로")).toBeNull();
  expect(summary).not.toHaveAttribute("title");
});

// --- 삭제 후 화면 갱신(사용자 보고 2026-08-15: "삭제 후 새로고침이 안되고 화면에
// 남아있다") -------------------------------------------------------------------
// 실측 결론: 무효화 키는 네 삭제 경로 모두 맞다(상세 ["batch", id] + 목록
// ["batches"]). 어긋난 건 **시점**이다 — onSettled 가 invalidate 의 프라미스를
// 돌려주지 않아 mutation 이 재조회가 끝나기 전에 "완료"를 선언했다. 그래서 확인
// 버튼이 되돌아오고 팝업이 닫히고 목록으로 이동한 뒤에도 지운 것이 화면에 그대로
// 남아 있고, 그동안 화면엔 아무 표시도 없다(재조회가 느릴수록 길어진다 —
// 실배포는 DB 조인 + 네트워크다). 아래 테스트들은 **재조회를 느리게** 해서 그
// 창을 열어 놓고, "끝났다고 말한 시점 = 화면이 갱신된 시점"을 못 박는다.
// 낙관적 제거는 쓰지 않는다: 서버 재조회 결과만 화면의 진실이다.

// 삭제 후 GET 만 느린 상세 렌더(첫 조회는 즉답 — 렌더 대기를 늘리지 않는다).
// renderDetailed 를 쓰지 않는 이유: 그 헬퍼가 정적 GET 핸들러를 다시 등록해
// (msw 는 나중 등록이 우선) 여기서 심은 상태 있는 핸들러를 덮는다.
function renderSlowRefetch(deletedSeq: number) {
  const state = { items: detailedBatch().items as any[], mutated: false };
  server.use(
    serveBatch(async () => {
      if (state.mutated) await delay(200);           // 삭제 뒤의 재조회만 느리게(머리·항목 쪽 둘 다)
      return { ...detailedBatch(), items: state.items, item_count: state.items.length }; }),
    http.delete(`/api/admin/batches/b1/items/${deletedSeq}`, () => {
      state.mutated = true;
      state.items = state.items.filter((it) => it.seq !== deletedSeq);
      return HttpResponse.json({ deleted: deletedSeq }); }));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
}

test("단건 항목 삭제: 삭제가 끝났다고 말하는 시점엔 이미 행이 사라져 있다", async () => {
  renderSlowRefetch(1);
  await screen.findByText("scan · s1:proj");
  await userEvent.click(screen.getByRole("button", { name: "항목 1 삭제" }));
  await userEvent.click(screen.getByRole("button", { name: "항목 1 삭제 확인" }));
  // 「삭제 확인」이 「삭제」로 되돌아온 순간 = 화면이 mutation 종료를 말한 순간
  await waitFor(() => expect(
    screen.queryByRole("button", { name: "항목 1 삭제 확인" })).toBeNull());
  expect(screen.queryByText("scan · s1:proj")).toBeNull();
});

test("다중 선택 항목 삭제: 결과 문구가 뜨는 시점엔 이미 행이 사라져 있다", async () => {
  renderSlowRefetch(1);
  await screen.findByText("scan · s1:proj");
  await userEvent.click(screen.getByLabelText("항목 1 선택"));
  await userEvent.click(screen.getByRole("button", { name: "선택 삭제" }));
  await userEvent.click(screen.getByRole("button", { name: "1개 삭제 확인" }));
  expect(await screen.findByText("1개 삭제됨")).toBeInTheDocument();
  expect(screen.queryByText("scan · s1:proj")).toBeNull();
});

// --- 펼침 패널 dl 정렬(사용자 지시 2026-08-15): 「요약」도 히스토그램 섹션들과
// 같은 왼쪽 정렬 기준을 쓴다. 이전 요약 dl 은 grid-cols-2(50/50 분할) + max-w-md
// 라 값 열이 라벨에서 14rem 떨어진 화면 중앙에서 시작했고, 같은 패널의 「요청
// 정보」(고정폭 라벨 열)와 눈으로 어긋났다. 두 dl 이 **같은 클래스 문자열**을
// 쓰는지로 못 박는다 — 한쪽만 고치면 다시 갈라진다.
test("펼침 패널의 요약·요청 정보 dl 은 같은 정렬 기준(고정폭 라벨 열·왼쪽 값)", async () => {
  server.use(statsHandler("r1", { calls: 0 }));
  renderDetailed();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  await screen.findByText("요약");
  const dlOf = (title: string) =>
    screen.getByText(title).closest("section")!.querySelector("dl")!;
  const summary = dlOf("요약");
  expect(summary.className).toBe(dlOf("요청 정보").className);
  expect(summary.className).toContain("grid-cols-[9rem_1fr]");
  // 50/50 분할·최대폭 제한은 값을 중앙으로 밀어낸 원인이라 되돌아오면 안 된다
  expect(summary.className).not.toContain("grid-cols-2");
  expect(summary.className).not.toContain("max-w-md");
});

test("PreviewReady also shows cancel button and posts cancel", async () => {
  let cancelled = false;
  server.use(http.post("/api/admin/batches/b1:cancel", () => { cancelled = true; return HttpResponse.json({status:"Cancelled"}); }));
  renderAt("PreviewReady");
  const btn = await screen.findByRole("button", { name: "취소" });
  expect(btn.className).toContain("border-bad");   // 배치 취소는 빨강 아웃라인(2026-10-12 사용자 요청)
  await userEvent.click(btn);
  // userEvent.click 은 fetch 착지를 보장하지 않는다 -- 단언을 waitFor 로 감싸 플레이키를 없앤다.
  await waitFor(() => expect(cancelled).toBe(true));
});


// 2026-10-01: chown 은 숫자 uid:gid 만 -- 이름이 든 옛 배치는 확인·재실행이 422 chown_name_not_supported 다. 버튼이
// 죽은 것처럼 보이지 않게 거부 사유를 보이고, 헤더에 "더 이상 실행할 수 없다"를 미리 알린다.
function renderLegacy(over: any) {
  server.use(serveBatch(batch({ options: { chown: "alice:users" }, ...over })));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
}

test("이름 chown 옛 배치: 헤더 안내 + 배치 확인 422 사유가 보인다", async () => {
  server.use(http.post("/api/admin/batches/b1:confirm", () =>
    HttpResponse.json({ detail: "chown_name_not_supported" }, { status: 422 })));
  renderLegacy({ status: "PreviewReady" });
  expect(await screen.findByRole("alert", { name: "이름 chown 배치" }))
    .toHaveTextContent("이대로는 실행할 수 없습니다");
  // 고칠 길을 말한다(2026-10-02 실행 설정 변경)
  expect(screen.getByRole("alert", { name: "이름 chown 배치" })).toHaveTextContent("「실행 설정 변경」에서 chown 을 숫자 uid:gid 로");
  await userEvent.click(screen.getByRole("button", { name: "배치 확인" }));
  // 확인 거부 사유는 확인 대화상자 안에서 말한다(2026-10-07 대화상자화)
  await userEvent.click(await screen.findByRole("button", { name: "실행 확인" }));
  await waitFor(() => expect(screen.getAllByRole("alert").some((a) =>
    /chown 은 숫자 uid:gid 만 지정할 수 있습니다\(예: 10003:10000\)/.test(a.textContent ?? ""))).toBe(true));
});

test("이름 chown 옛 배치: 실패분 재실행·전체 재실행 422 사유도 보인다", async () => {
  server.use(
    http.post("/api/admin/batches/b1:rerun-failed", () =>
      HttpResponse.json({ detail: "chown_name_not_supported" }, { status: 422 })),
    http.post("/api/admin/batches/b1:rescan", () =>
      HttpResponse.json({ detail: "chown_name_not_supported" }, { status: 422 })));
  renderLegacy({ status: "Completed", failed_count: 1,
                 items: [{ seq: 0, payload: { source: "a" }, status: "Rejected", request_id: null,
                           reason_code: "chown_name_not_supported" }] });
  await userEvent.click(await screen.findByRole("button", { name: "실패분 재실행" }));
  await waitFor(() => expect(screen.getAllByRole("alert").filter((a) =>
    /\(예: 10003:10000\)/.test(a.textContent ?? "")).length).toBe(1));
  await userEvent.click(screen.getByRole("button", { name: "전체 재실행" }));
  await waitFor(() => expect(screen.getAllByRole("alert").filter((a) =>
    /\(예: 10003:10000\)/.test(a.textContent ?? "")).length).toBe(2));
});

test("숫자 chown 배치엔 이름 안내가 없다", async () => {
  renderLegacy({ status: "PreviewReady", options: { chown: "10003:10000" } });
  await screen.findByRole("button", { name: "배치 확인" });
  expect(screen.queryByRole("alert", { name: "이름 chown 배치" })).not.toBeInTheDocument();
});


// --- 실행 설정 변경(2026-10-02): 종단 배치만, 다음 재실행부터 적용 ---
function renderExec(over: any) {
  server.use(serveBatch(batch(over)));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
}
const scanExec = { operation: "scan", status: "Cancelled", priority: "high", node_count: 4, procs_per_node: null,
                   options: { broken_limit: 50, verbose: true },
                   items: [{ seq: 0, payload: { storage: "s1", target: "a" }, status: "Cancelled",
                             request_id: null, reason_code: null }] };

test.each(["Completed", "Cancelled"])("%s 배치에 실행 설정 변경 버튼", async (status) => {
  renderExec({ ...scanExec, status });
  expect(await screen.findByRole("button", { name: "실행 설정 변경" })).toBeInTheDocument();
});

test.each(["Running", "Previewing", "PreviewReady"])("%s 배치엔 실행 설정 변경 버튼 없음(서버 409 미러)", async (status) => {
  renderExec({ ...scanExec, status });
  // 배치가 로드된 뒤에 단언한다 — "항목" 제목은 로딩 전 첫 렌더에도 있어, 그걸 기다리면 b 가 없어서 버튼이 없는
  // 것과 구분이 안 됐다(리뷰: 게이트를 지워도 통과). 로드 증거 = 활성 배치의 「취소」 버튼.
  await screen.findByRole("button", { name: "취소" });
  expect(screen.queryByRole("button", { name: "실행 설정 변경" })).toBeNull();
});

test("실행 설정 변경: 지금 값으로 채워지고, 바꾼 전체 상태를 PATCH /execution 으로 보낸 뒤 닫힌다", async () => {
  let sent: any = null;
  server.use(http.patch("/api/admin/batches/b1/execution", async ({ request }) => {
    sent = await request.json();
    return HttpResponse.json(batch(scanExec));
  }));
  renderExec(scanExec);
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const dlg = await screen.findByRole("dialog", { name: "실행 설정 변경" });
  const q = within(dlg);
  // 지금 값 프리필: null 은 빈칸(= 정책 기본), 키 없는 정수 옵션도 빈칸(= 서버 기본)
  expect(q.getByLabelText("동시 실행 상한")).toHaveValue("2");
  expect(q.getByLabelText("우선순위")).toHaveValue("high");
  expect(q.getByLabelText("노드 수")).toHaveValue("4");
  expect(q.getByLabelText("노드당 프로세스 수")).toHaveValue("");
  expect(q.getByLabelText("broken_limit")).toHaveValue("50");
  expect(q.getByLabelText("batch_files")).toHaveValue("");
  expect(q.getByLabelText("verbose")).toBeChecked();
  // 바뀐 것이 없으면 저장 잠김
  expect(q.getByRole("button", { name: "변경 없음" })).toBeDisabled();
  await userEvent.clear(q.getByLabelText("노드 수"));
  await userEvent.type(q.getByLabelText("노드 수"), "2");
  await userEvent.type(q.getByLabelText("노드당 프로세스 수"), "8");
  await userEvent.selectOptions(q.getByLabelText("우선순위"), "");
  await userEvent.click(q.getByLabelText("verbose"));
  await userEvent.clear(q.getByLabelText("broken_limit"));
  await userEvent.type(q.getByLabelText("batch_files"), "0");     // 0 은 정상값(배칭 끔) -- 생략과 다르다
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent).toEqual({ max_concurrency: 2, priority: null, node_count: 2,
                                             procs_per_node: 8, options: { batch_files: 0 } }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "실행 설정 변경" })).toBeNull());
});

test("실행 설정 변경: 서버가 거부하는 옛 옵션 키(top_k)는 '저장하면 빠집니다'로 보이고 실제로 뺀다", async () => {
  // 화면의 키 집합 = 서버 옵션 스펙(계약 테스트) — 그 밖의 키는 남겨 보내면 늘 422 unknown_option 이라, 이 창이 옛
  // 배치를 다시 돌릴 수 있게 고치는 길이 된다. 서버 흉내: 옛 키가 실리면 422, 아니면 200.
  const bodies: any[] = [];
  server.use(http.patch("/api/admin/batches/b1/execution", async ({ request }) => {
    const body: any = await request.json();
    bodies.push(body);
    return "top_k" in body.options
      ? HttpResponse.json({ detail: "unknown_option" }, { status: 422 })
      : HttpResponse.json(batch());
  }));
  renderExec({ operation: "scan", status: "Completed", options: { top_k: 10, broken_limit: 100 } });
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  expect(q.getByRole("note", { name: "지원하지 않는 옵션" })).toHaveTextContent("저장하면 빠집니다");
  expect(q.getByRole("note", { name: "지원하지 않는 옵션" })).toHaveTextContent("top_k=10");
  // 아무것도 안 건드려도 저장할 것이 있다(옛 키 제거)
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0].options).toEqual({ broken_limit: 100 });
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "실행 설정 변경" })).toBeNull());
});

test("실행 설정 변경: 저장된 명시 false 는 키 없음과 같다 — 손대지 않은 폼은 '변경 없음'", async () => {
  renderExec({ operation: "sync", status: "Completed", options: { delete: true, open_noatime: false } });
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  expect(q.getByLabelText("open_noatime")).not.toBeChecked();
  expect(q.getByRole("button", { name: "변경 없음" })).toBeDisabled();
});

test("실행 설정 변경(sync): 칸 설명(direct·quiet 등 생성 폼과 같은 문구)과 direct+bufsize 정렬 검사 — 옛 조합도 저장 전에 막는다", async () => {
  // 2026-10-27 d192(괴리 [8]·[9]·[22]): 예전 이 창은 이름만 있는 체크 칸이라 direct 가 nsync 에선 무시된다는 것, quiet 가 실패
  // 원인까지 지운다는 것을 말하지 않았고, bufsize 는 범위만 봤다(서버 422 direct_bufsize_misaligned 를 저장에서야 알았다).
  let sent: any = null;
  server.use(http.patch("/api/admin/batches/b1/execution", async ({ request }) => {
    sent = await request.json(); return HttpResponse.json(batch());
  }));
  renderExec({ operation: "sync", status: "Completed", options: { direct: true, bufsize: 8388608 } });
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  const helps = q.getByRole("list", { name: "옵션 설명" });
  expect(helps).toHaveTextContent(`direct — ${DIRECT_HELP}`);
  expect(helps).toHaveTextContent(`quiet — ${QUIET_HELP.sync}`);
  expect(helps).toHaveTextContent(`delete — ${SYNC_OPTION_HELP.delete}`);
  expect(q.getByLabelText("direct")).toHaveAccessibleDescription(`direct — ${DIRECT_HELP}`);
  // 저장된 direct + 8 MiB(이 규칙 전에 만든 배치) -- 그대로 두면 재실행마다 서버가 거부하므로 여기서 고치게 한다
  expect(q.getByText(REASON_MESSAGES.direct_bufsize_misaligned)).toBeInTheDocument();
  expect(q.getByRole("button", { name: "저장" })).toBeDisabled();
  await userEvent.clear(q.getByLabelText("bufsize"));
  await userEvent.type(q.getByLabelText("bufsize"), "4194304");
  expect(q.queryByText(REASON_MESSAGES.direct_bufsize_misaligned)).toBeNull();
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent?.options).toEqual({ direct: true, bufsize: 4194304 }));
});

test("실행 설정 변경(rm·scan): rm 은 quiet 설명만, scan 은 설명 목록이 없다(생성 폼과 같은 수준)", async () => {
  const view = renderExec(rmBatch({ status: "Cancelled", options: { recursive: true } }));
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  expect(within(q.getByRole("list", { name: "옵션 설명" })).getAllByRole("listitem").map((li) => li.textContent))
    .toEqual([`quiet — ${QUIET_HELP.rm}`]);
  view.unmount();
  renderExec(scanExec);
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q2 = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  expect(q2.queryByRole("list", { name: "옵션 설명" })).toBeNull();
});

test("실행 설정 변경: 노드 칸의 숫자 아닌 글자는 오류(빈칸 = 정책 기본으로 조용히 바뀌지 않는다)", async () => {
  renderExec(scanExec);
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  await userEvent.clear(q.getByLabelText("노드 수"));
  await userEvent.type(q.getByLabelText("노드 수"), "8e");
  expect(q.getByText("노드 수는 1..1024 범위의 정수여야 합니다")).toBeInTheDocument();
  expect(q.getByRole("button", { name: "저장" })).toBeDisabled();
});

test("실행 설정 변경: 저장된 노드 수는 그대로 두면 다른 설정 저장을 막지 않는다 · 새 값은 1..1024(서버 위생 상한)", async () => {
  let sent: any = null;
  server.use(http.patch("/api/admin/batches/b1/execution", async ({ request }) => {
    sent = await request.json(); return HttpResponse.json(batch());
  }));
  renderExec({ ...scanExec, node_count: 100, procs_per_node: 128 });
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  await userEvent.click(q.getByLabelText("quiet"));
  await userEvent.click(q.getByLabelText("verbose"));        // verbose+quiet 충돌 피하기
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent).not.toBeNull());
  expect(sent.node_count).toBe(100);
  expect(sent.procs_per_node).toBe(128);
  // 새로 1024 를 넘기면 화면 상한(생성 폼과 같은 1..1024 -- 2026-12-15, 예전 1..64 는 배치 지정 상한에 닿지 못했다)
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q2 = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  await userEvent.clear(q2.getByLabelText("노드 수"));
  await userEvent.type(q2.getByLabelText("노드 수"), "1025");
  expect(q2.getByRole("button", { name: "저장" })).toBeDisabled();
  await userEvent.clear(q2.getByLabelText("노드 수"));
  await userEvent.type(q2.getByLabelText("노드 수"), "99");
  expect(q2.getByRole("button", { name: "저장" })).toBeEnabled();
});

// ---- 정책 기본값·배치 지정 상한(2026-12-15): 지정값이 지금 정책 상한을 넘으면 실행 설정·변경 창이 그 사실을 말한다 ----

const POLICY_ROWS = [
  { tool: "scan", max_nodes: 4, procs_per_node: 8, queue: "dms-data", default_priority: "mid", max_priority: "high",
    preview_timeout_seconds: null, execution_timeout_seconds: 3600, enabled: 1, updated_at: "", updated_by: "admin",
    override_max_nodes: null, override_max_procs_per_node: 16 },
  { tool: "dsync", max_nodes: 8, procs_per_node: 8, queue: "dms-data", default_priority: "mid", max_priority: "high",
    preview_timeout_seconds: null, execution_timeout_seconds: 3600, enabled: 1, updated_at: "", updated_by: "admin",
    override_max_nodes: null, override_max_procs_per_node: 16 },
  { tool: "nsync", max_nodes: 8, procs_per_node: 8, queue: "dms-data", default_priority: "mid", max_priority: "high",
    preview_timeout_seconds: null, execution_timeout_seconds: 3600, enabled: 1, updated_at: "", updated_by: "admin" },
];

test("실행 설정: 저장값이 지금 정책 상한을 넘으면 값 아래 한 줄(값 칸은 저장값 그대로) -- sync 는 넘는 도구만", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json(POLICY_ROWS)));
  renderBatch({ operation: "sync", status: "Completed", priority: null, node_count: 2, procs_per_node: 32, options: {} });
  await screen.findByText("실행 설정");
  const procs = screen.getByText("노드당 프로세스").nextElementSibling as HTMLElement;
  expect(await within(procs).findByText("지금 정책으로는 dsync 로 돌면 16, nsync 로 돌면 8 까지만 적용됩니다(정책 상한)"))
    .toHaveClass("text-xs", "break-keep");
  expect(within(procs).getByText("32")).toBeInTheDocument();     // 값은 저장값(실제 값처럼 보이는 「→ 16」을 만들지 않는다)
  // 노드 2 는 어느 상한도 넘지 않아 줄이 없다
  expect((screen.getByText("노드 수").nextElementSibling as HTMLElement).textContent).toBe("2");
});

test("실행 설정: 정책을 못 읽으면 줄이 없다(모르면 말하지 않는다)", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json({ detail: "boom" }, { status: 500 })));
  renderBatch({ operation: "scan", status: "Completed", priority: null, node_count: 99, procs_per_node: 32, options: {} });
  await screen.findByText("실행 설정");
  await act(async () => { await new Promise((r) => setTimeout(r, 30)); });
  expect(screen.queryByText(/^지금 정책으로는/)).toBeNull();
});

test("실행 설정 변경: 늘 참인 폴백 문장 · 정책을 읽으면 칸 아래 숫자 경고 · 「정책보다 줄이기만」 문장 없음", async () => {
  let policyCalls = 0;
  server.use(http.get("/api/admin/policies", () => { policyCalls += 1; return HttpResponse.json(POLICY_ROWS); }));
  renderExec({ ...scanExec, node_count: null });
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  expect(q.getByText("비우면 정책 기본값, 지정한 값은 정책의 배치 지정 상한까지만 적용됩니다 — 노드당 프로세스는 계획 때 "
    + "노드 CPU 상한으로 더 줄어들 수 있습니다.")).toBeInTheDocument();
  expect(q.queryByText(/줄이기만/)).toBeNull();
  expect(q.getByRole("option", { name: "정책 기본값" })).toBeInTheDocument();
  expect(q.getByLabelText("노드 수")).toHaveAttribute("placeholder", "비우면 정책 기본값");
  await userEvent.type(q.getByLabelText("노드당 프로세스 수"), "32");
  expect(await q.findByText("32 는 정책 상한 16 까지만 적용됩니다")).toHaveClass("text-muted");
  await userEvent.type(q.getByLabelText("노드 수"), "5");
  expect(q.getByText("5 는 정책 상한 4 까지만 적용됩니다")).toBeInTheDocument();
  expect(q.getByRole("button", { name: "저장" })).toBeEnabled();          // 경고는 게이트가 아니다
  expect(policyCalls).toBeGreaterThan(0);
});

test("실행 설정 변경: 정책 조회 실패면 숫자 경고 없이 폴백 문장만", async () => {
  server.use(http.get("/api/admin/policies", () => HttpResponse.json({ detail: "boom" }, { status: 500 })));
  renderExec(scanExec);
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  await userEvent.type(q.getByLabelText("노드당 프로세스 수"), "32");
  await act(async () => { await new Promise((r) => setTimeout(r, 30)); });
  expect(q.queryByText(/까지만 적용됩니다$/)).toBeNull();
  expect(q.getByText(/정책의 배치 지정 상한까지만 적용됩니다/)).toBeInTheDocument();
});

test("실행 설정 변경: 이름 chown(옛 배치)·빈 동시 실행 상한은 즉답 오류로 저장 잠김, 숫자로 고치면 풀린다", async () => {
  renderExec({ operation: "sync", status: "Cancelled", options: { chown: "alice:staff" } });
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  expect(q.getByRole("button", { name: "저장" })).toBeDisabled();
  await userEvent.clear(q.getByLabelText("chown"));
  await userEvent.type(q.getByLabelText("chown"), "1000:1000");
  expect(q.getByRole("button", { name: "저장" })).toBeEnabled();
  await userEvent.clear(q.getByLabelText("동시 실행 상한"));
  expect(q.getByText("동시 실행 상한은 1..64 범위의 정수여야 합니다")).toBeInTheDocument();
  expect(q.getByRole("button", { name: "저장" })).toBeDisabled();
});

test("실행 설정 변경: 서버 거부(409 그 사이 재실행 시작)는 창 안에 사유로 보인다", async () => {
  server.use(http.patch("/api/admin/batches/b1/execution", () =>
    HttpResponse.json({ detail: "batch_settings_locked" }, { status: 409 })));
  renderExec(scanExec);
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  await userEvent.type(q.getByLabelText("노드당 프로세스 수"), "4");
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  expect(await q.findByRole("alert")).toHaveTextContent("완료·취소된 배치만 가능합니다");
});

// --- 진행 중·확인 대기 sync 배치에 항목 추가 → 다시 확인(서버 계약 2026-10-07 미러) ---

test("Running sync 배치의 항목 추가 대화상자는 다시 확인이 필요하다고 말한다(scan·종단엔 없음)", async () => {
  const { unmount } = renderAt("Running");
  await userEvent.click(await screen.findByRole("button", { name: "항목 추가" }));
  // 실제로 일어나는 일: 실행 중인 항목은 끝까지, 기다리던 항목은 재확인까지 멈춘다(리뷰 -- 예전 문구는 이걸 말하지 않았다)
  const note = await screen.findByText(/진행 중인 배치에 추가하면 배치가 다시 미리보기 단계로 돌아갑니다/);
  expect(note).toHaveTextContent("이미 실행 중인 항목은 끝까지 실행(root)되고, 실행을 기다리던 항목은 다시 확인할 때까지 시작되지 않습니다.");
  expect(note).toHaveTextContent("새 항목의 미리보기가 끝나면 「배치 확인」을 다시 눌러야 나머지가 실행되며, 그 사이 미리보기가 만료된 항목은 거부(실패로 집계)됩니다.");
  unmount();
  const r2 = renderAt("PreviewReady");
  await userEvent.click(await screen.findByRole("button", { name: "항목 추가" }));
  expect(await screen.findByText(/확인 대기 중인 배치에 추가하면 배치가 다시 미리보기 단계로 돌아갑니다/)).toBeInTheDocument();
  r2.unmount();
  renderAt("Completed");
  await userEvent.click(await screen.findByRole("button", { name: "항목 추가" }));
  await screen.findByRole("dialog", { name: "항목 추가" });
  expect(screen.queryByText(/다시 미리보기 단계로 돌아갑니다/)).toBeNull();
});


test("배치 확인 대화상자: 확인 대기 중에 끝난(아직 기록 전) 자식도 행에 잡혀 합계가 전체와 맞는다", async () => {
  // 실행 중이던 자식이 확인 대기 사이에 끝나면 다음 틱 기록 전까지 항목은 Materialized 다 -- 요청 상태로 센다.
  renderItems({ items: [
    { seq: 0, payload: { source: "a" }, status: "Materialized", request_id: "r1", reason_code: null,
      request_state: "Succeeded", job_state: "Succeeded" },
    { seq: 1, payload: { source: "b" }, status: "Materialized", request_id: "r2", reason_code: null,
      job_state: "ConfirmPending", preview_summary: { files: 2, bytes: null, returncode: 0 },
      preview_expires_at: "2099-01-01T00:00:00Z" }] });
  const dlg = await openConfirmDialog();
  expect(within(dlg).getByText("1 / 전체 2")).toBeInTheDocument();
  expect(within(dlg).getByText("1개(이전 실행에서 성공 — 다시 실행하지 않음)")).toBeInTheDocument();
  expect(within(dlg).getByText("실행되지 않는 항목").nextSibling).toHaveTextContent("없음");
});

test("409 batch_preview_changed 뒤에도 대화상자 경고는 하나다(회차 변경 경고와 겹치지 않는다)", async () => {
  let round = 3;
  server.use(
    serveBatch(() => batch({ status: "PreviewReady", preview_round: round })),
    http.post("/api/admin/batches/b1:confirm", () => {
      round = 4;                                   // 그 사이 다시 미리보기를 거쳐 확인 대기가 됐다
      return HttpResponse.json({ detail: "batch_preview_changed" }, { status: 409 });
    }));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  const dlg = await openConfirmDialog();
  await userEvent.click(within(dlg).getByRole("button", { name: "실행 확인" }));
  expect(await within(dlg).findByText(/이 대화상자를 연 뒤 배치 내용이 바뀌었습니다/)).toBeInTheDocument();
  expect(within(dlg).getAllByRole("alert")).toHaveLength(1);
  expect(within(dlg).getByRole("button", { name: "실행 확인" })).toBeDisabled();
});

// ---- sync 자동 확인(2026-10-11 — 옵션, 기본 꺼짐) ---------------------------------------------------------

test("자동 실행 켜진 Previewing: 「확인 없이 바로 실행」 안내 + 「자동 실행 끄기」가 :auto-confirm-off 를 보낸다", async () => {
  let off = 0;
  server.use(http.post("/api/admin/batches/b1:auto-confirm-off", () => {
    off += 1; return HttpResponse.json(batch({ status: "Previewing", auto_confirm: false, auto_confirm_by: null })); }));
  renderBatch({ status: "Previewing", auto_confirm: true, auto_confirm_by: "mason", auto_confirm_hold: null });
  expect(await screen.findByText(/자동 실행이 켜져 있어 끝나면 「배치 확인」 없이 바로 실행\(root\)됩니다/))
    .toBeInTheDocument();
  expect(screen.queryByText(/끝나면 「배치 확인」을 눌러야 실행됩니다/)).toBeNull();     // 거짓이 된 옛 문장은 없다
  await userEvent.click(screen.getByRole("button", { name: "자동 실행 끄기" }));
  await waitFor(() => expect(off).toBe(1));
});

test("자동 실행 켜진 PreviewReady: 보류가 없으면 「곧 실행」, 확인 버튼은 그대로 남는다", async () => {
  renderBatch({ status: "PreviewReady", auto_confirm: true, auto_confirm_by: "mason", auto_confirm_hold: null });
  expect(await screen.findByRole("status")).toHaveTextContent(
    "미리보기가 끝났습니다 — 자동 실행이 켜져 있어 곧 「배치 확인」 없이 실행됩니다.");
  expect(screen.getByRole("button", { name: "배치 확인" })).toBeInTheDocument();    // 사람이 먼저 눌러도 된다
});

test("자동 실행 보류: 사유 문구를 보이고 직접 확인하라고 말한다", async () => {
  renderBatch({ status: "PreviewReady", auto_confirm: true, auto_confirm_by: "mason",
                auto_confirm_hold: "auto_confirm_not_privileged" });
  const st = await screen.findByRole("status");
  expect(st).toHaveTextContent("자동 실행이 보류됐습니다");
  expect(st).toHaveTextContent("특권 실행 목록에 없어");
  expect(st).toHaveTextContent("「배치 확인」을 눌러 주세요");
});

test("자동 실행 꺼진 배치는 종전 안내 그대로 + 「자동 실행 끄기」 없음", async () => {
  renderBatch({ status: "PreviewReady" });
  expect(await screen.findByRole("status")).toHaveTextContent("「배치 확인」을 눌러야 실행됩니다");
  expect(screen.queryByRole("button", { name: "자동 실행 끄기" })).toBeNull();
});

test("실행 설정에 「실행 확인」 행 — 자동이면 켠 사람, 아니면 직접(scan 은 행 없음)", async () => {
  const view = renderBatch({ status: "Running", auto_confirm: true, auto_confirm_by: "mason" });
  await userEvent.click(await screen.findByText("실행 설정"));
  expect(screen.getByText("실행 확인").nextElementSibling).toHaveTextContent(
    "자동 — 미리보기가 끝나면 바로 실행 (켠 사람 mason)");
  view.unmount();
  renderBatch({ status: "Running", operation: "scan" });
  await userEvent.click(await screen.findByText("실행 설정"));
  expect(screen.queryByText("실행 확인")).toBeNull();
});

test("끝난 자동 배치에는 「자동 실행 끄기」 대신 실행 설정 변경에서 끈다 — 바꿨을 때만 auto_confirm 을 싣는다", async () => {
  let body: any = null;
  server.use(http.patch("/api/admin/batches/b1/execution", async ({ request }) => {
    body = await request.json(); return HttpResponse.json(batch({ status: "Completed" })); }));
  renderBatch({ status: "Completed", auto_confirm: true, auto_confirm_by: "mason", options: {} });
  await screen.findByRole("button", { name: "실행 설정 변경" });
  expect(screen.queryByRole("button", { name: "자동 실행 끄기" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "실행 설정 변경" }));
  const dlg = await screen.findByRole("dialog", { name: "실행 설정 변경" });
  const box = within(dlg).getByLabelText("미리보기 후 자동 실행");
  expect(box).toBeChecked();
  expect(within(dlg).getByRole("button", { name: "변경 없음" })).toBeDisabled();   // 손대지 않으면 저장 잠금
  await userEvent.click(box);
  await userEvent.click(within(dlg).getByRole("button", { name: "저장" }));
  await waitFor(() => expect(body).not.toBeNull());
  expect(body.auto_confirm).toBe(false);
});

test("항목 추가: 자동 실행 배치는 「다시 눌러야」 대신 「확인 없이 실행」을 말한다", async () => {
  renderBatch({ status: "Running", auto_confirm: true, auto_confirm_by: "mason",
                items: [{ seq: 0, payload: { source_storage: "s1", source: "a", destination_storage: "s2",
                                             destination: "b" }, status: "Materialized", request_id: "r1",
                          reason_code: null }] });
  await userEvent.click(await screen.findByRole("button", { name: "항목 추가" }));
  const dlg = await screen.findByRole("dialog", { name: "항목 추가" });
  expect(dlg).toHaveTextContent("자동 실행이 켜진 배치입니다 — 추가한 항목도 미리보기가 끝나면 「배치 확인」 없이 실행(root)됩니다.");
  expect(dlg).not.toHaveTextContent("「배치 확인」을 다시 눌러야");
});

test("헤더는 어느 상태에서나 「자동 실행(켠 사람)」 — 끝난 배치는 재실행이 확인 없이 돈다고 미리 말한다", async () => {
  renderBatch({ status: "Completed", auto_confirm: true, auto_confirm_by: "mason", options: {} });
  expect(await screen.findByText("자동 실행 (켠 사람 mason)")).toBeInTheDocument();
  expect(screen.getByText(/재실행하거나 항목을 추가하면 미리보기가 끝나는 즉시 「배치 확인」 없이 실행\(root\)됩니다/))
    .toBeInTheDocument();
});

test("보류될 상태의 Previewing: 「바로 실행」 대신 「확인을 눌러야」 + 사유, 항목 추가도 종전 문구", async () => {
  renderBatch({ status: "Previewing", auto_confirm: true, auto_confirm_by: "mason",
                auto_confirm_hold: "auto_confirm_not_admin",
                items: [{ seq: 0, payload: { source_storage: "s1", source: "a", destination_storage: "s2",
                                             destination: "b" }, status: "Queued", request_id: null,
                          reason_code: null }] });
  const p = await screen.findByText(/자동 실행이 켜져 있지만 지금은 보류될 상태라/);
  expect(p).toHaveTextContent("「배치 확인」을 눌러야 실행됩니다");
  expect(p).toHaveTextContent("관리자가 아니거나 비활성");
  expect(p).not.toHaveTextContent("바로 실행(root)됩니다");
  await userEvent.click(screen.getByRole("button", { name: "항목 추가" }));
  const dlg = await screen.findByRole("dialog", { name: "항목 추가" });
  expect(dlg).not.toHaveTextContent("자동 실행이 켜진 배치입니다");
});

test("확인 대화상자: 자동 실행이 곧 확인한다고 말한다(보류가 없을 때만)", async () => {
  renderBatch({ status: "PreviewReady", auto_confirm: true, auto_confirm_by: "mason", auto_confirm_hold: null });
  await userEvent.click(await screen.findByRole("button", { name: "배치 확인" }));
  const dlg = await screen.findByRole("dialog", { name: "배치 확인" });
  expect(dlg).toHaveTextContent("자동 실행이 켜져 있어 시스템이 곧 같은 확인을 합니다 — 먼저 누르면 직접 확인으로 기록됩니다.");
});

test("사람 확인이 자동 확인에 지면(409) 거짓 경보 대신 「이미 자동 확인돼 실행 중」", async () => {
  let status = "PreviewReady";
  server.use(
    serveBatch(() => batch({
      status, auto_confirm: true, auto_confirm_by: "mason", auto_confirm_hold: null })),
    http.post("/api/admin/batches/b1:confirm", () => {
      status = "Running";                                   // 그 사이 시스템이 먼저 확인했다
      return HttpResponse.json({ detail: "batch_not_confirmable" }, { status: 409 });
    }));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  await userEvent.click(await screen.findByRole("button", { name: "배치 확인" }));
  const dlg = await screen.findByRole("dialog", { name: "배치 확인" });
  await userEvent.click(within(dlg).getByRole("button", { name: "실행 확인" }));
  expect(await screen.findByText("이미 자동 확인돼 실행 중입니다.")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("배치 목록: 자동 실행 sync 배치는 작업 칸에 「자동」", async () => {
  server.use(http.get("/api/admin/batches", () => HttpResponse.json([
    { ...batch({ status: "Previewing", auto_confirm: true, auto_confirm_by: "mason" }), batch_id: "b1" },
    { ...batch({ status: "Previewing" }), batch_id: "b2" }])));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches"]}>
    <Routes><Route path="/admin/batches" element={<BatchesList/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  const marks = await screen.findAllByTitle("미리보기가 끝나면 「배치 확인」 없이 실행");
  expect(marks).toHaveLength(1);
  expect(marks[0]).toHaveTextContent("자동");
});


// --- rm 배치(2026-10-21 「배치작업에 rm도」): sync 와 같은 확인 흐름 + rm 문구·마찰 ---------------------------------
const rmItem = (seq: number, target: string, over: any = {}) => ({
  seq, payload: { storage: "s1", target }, status: "Materialized", request_id: `r${seq}`, reason_code: null,
  job_state: "ConfirmPending", preview_summary: { files: 6, bytes: null, returncode: 0 },
  preview_expires_at: "2099-10-08T03:00:00Z", ...over });
const rmBatch = (over: any = {}) => ({ operation: "rm", status: "PreviewReady", options: { recursive: true },
  item_count: 4, items: [
    rmItem(0, "team/old-a", { preview_summary: { files: 1234, bytes: null, returncode: 0 } }),
    rmItem(1, "team/typo", { preview_summary: { files: 0, bytes: null, returncode: 0 } }),
    rmItem(2, "team/unknown", { preview_summary: { files: null, bytes: null, returncode: 0 } }),
    rmItem(3, "team/gone", { status: "Rejected", job_state: "Rejected", preview_summary: null,
                             reason_code: "parent_not_writable" })], ...over });

test("rm 배치 확인 대화상자: 삭제 문장·삭제 경고·삭제 대상 합계(null≠0)·대상 경로 없음·항목별 목록·소유권 줄 없음", async () => {
  server.use(storagesHandler(ROOTED));
  renderItems(rmBatch());
  const dlg = await openConfirmDialog();
  expect(dlg).toHaveTextContent("확인하면 미리보기를 마친 항목 3개의 경로가 동시 실행 상한 2개씩 차례로 관리자 특권(root)으로 "
    + "삭제됩니다 — 항목별 확인은 없고, 되돌릴 수 없습니다.");
  expect(within(dlg).getByRole("note", { name: "삭제 경고" })).toHaveTextContent("root 로 실행돼 파일 권한·소유와 관계없이");
  expect(within(dlg).getByText("삭제 대상")).toBeInTheDocument();
  expect(within(dlg).queryByText("복사 대상")).toBeNull();
  // 모름(null)은 합계에 더하지 않고 따로, 0(대상 없음)은 아는 값이라 합계에 들어간다
  expect(within(dlg).getByText("1,234개(대상 경로 포함 파일·디렉터리, 항목별 미리보기 합계, 1개 항목은 모름)"))
    .toBeInTheDocument();
  expect(within(dlg).getByText("대상 경로 없음").nextSibling)
    .toHaveTextContent("1개 항목 — 미리보기에서 찾지 못했습니다(오타·이미 삭제·권한). 확인해도 지울 것이 없습니다.");
  const list = within(dlg).getByRole("list", { name: "항목별 삭제 대상" });
  const rows = within(list).getAllByRole("listitem");
  expect(rows).toHaveLength(3);                                      // 실행할 항목 전부(종단 #3 은 「실행되지 않는 항목」)
  expect(rows[0]).toHaveTextContent("#0 s1:team/old-a — 1,234개");
  // 글자 그대로 붙인 경로(링크 미해석)라 「지정 경로」(괴리 [C2])
  await waitFor(() => expect(rows[0]).toHaveTextContent("지정 경로: /cephfs/dms/team/old-a"));
  expect(list).not.toHaveTextContent("실제 경로");
  expect(rows[1]).toHaveTextContent("#1 s1:team/typo — 0개(대상 경로를 찾지 못함)");
  expect(rows[1]).toHaveClass("text-bad");
  expect(rows[2]).toHaveTextContent("#2 s1:team/unknown — 모름");
  expect(rows[2]).not.toHaveClass("text-bad");
  expect(within(dlg).queryByRole("note", { name: "목적지 소유" })).toBeNull();
  expect(dlg).not.toHaveTextContent("delete 옵션");
});

test("rm 배치 확인: 「되돌릴 수 없음」 체크 전엔 「삭제 실행 확인」이 잠기고, 체크 뒤 {preview_round, acknowledge_irreversible: true} 를 보낸다 — 다시 열면 체크가 풀린다", async () => {
  let confirmed: unknown = null;
  server.use(http.post("/api/admin/batches/b1:confirm", async ({ request }) => {
    confirmed = await request.json(); return HttpResponse.json({ status: "Running" }); }));
  renderItems(rmBatch({ preview_round: 2 }));
  let dlg = await openConfirmDialog();
  const go = within(dlg).getByRole("button", { name: "삭제 실행 확인" });
  expect(within(dlg).queryByRole("button", { name: "실행 확인" })).toBeNull();
  expect(go).toBeDisabled();
  const ack = within(dlg).getByLabelText("되돌릴 수 없는 삭제임을 확인했습니다");
  await userEvent.click(ack);
  expect(go).toBeEnabled();
  await userEvent.click(within(dlg).getByRole("button", { name: "취소" }));
  expect(confirmed).toBeNull();
  dlg = await openConfirmDialog();
  expect(within(dlg).getByLabelText("되돌릴 수 없는 삭제임을 확인했습니다")).not.toBeChecked();
  expect(within(dlg).getByRole("button", { name: "삭제 실행 확인" })).toBeDisabled();
  await userEvent.click(within(dlg).getByLabelText("되돌릴 수 없는 삭제임을 확인했습니다"));
  await userEvent.click(within(dlg).getByRole("button", { name: "삭제 실행 확인" }));
  // 2026-10-21: 서버도 rm 확인에 동의를 요구한다(없으면 422 batch_rm_confirm_ack_required) -- 체크했을 때만 싣는다.
  await waitFor(() => expect(confirmed).toEqual({ preview_round: 2, acknowledge_irreversible: true }));
});

test("rm 배치 확인: 서버가 동의 없음(422 batch_rm_confirm_ack_required)으로 거절하면 그 사유를 대화상자 안에 보인다", async () => {
  server.use(http.post("/api/admin/batches/b1:confirm", () =>
    HttpResponse.json({ detail: "batch_rm_confirm_ack_required" }, { status: 422 })));
  renderItems(rmBatch());
  const dlg = await openConfirmDialog();
  await userEvent.click(within(dlg).getByLabelText("되돌릴 수 없는 삭제임을 확인했습니다"));
  await userEvent.click(within(dlg).getByRole("button", { name: "삭제 실행 확인" }));
  expect(await within(dlg).findByRole("alert")).toHaveTextContent("삭제 배치 확인에는 「되돌릴 수 없음」 확인이 필요합니다");
});

test("rm 배치 확인: 삭제 경고는 「경로 자신이 링크면 링크만」 예외를 늘 말한다(d194 -- 링크 항목이 없어도 규칙)", async () => {
  renderItems(rmBatch());
  const dlg = await openConfirmDialog();
  expect(within(dlg).getByRole("note", { name: "삭제 경고" })).toHaveTextContent(
    "각 항목의 경로와 그 아래 파일·디렉토리가 모두 삭제됩니다(경로 자신이 심볼릭 링크인 항목은 링크만 지우고 가리키는 곳은 "
    + "지우지 않습니다). root 로 실행돼 파일 권한·소유와 관계없이 지워집니다.");
  // 링크 항목이 없으면 「링크 항목」 줄도, 항목 표지도 없다
  expect(within(dlg).queryByText("링크 항목")).toBeNull();
  expect(within(dlg).getByRole("list", { name: "항목별 삭제 대상" })).not.toHaveTextContent("링크만 삭제");
});

test("rm 배치 확인: 대상이 심볼릭 링크인 항목(d194 target_kind) -- 「링크 항목 N개(링크만 삭제 …)」 줄 + 항목 줄 표지", async () => {
  const LINK = { files: 1, bytes: null, returncode: 0, detail_version: 2, tool: "drm", target_items: 1, target_kind: "link" };
  renderItems(rmBatch({ items: [
    rmItem(0, "team/old-a", { preview_summary: { files: 1234, bytes: null, returncode: 0, target_kind: "dir" } }),
    rmItem(1, "team/link-a", { preview_summary: LINK }),
    rmItem(2, "team/link-b/", { preview_summary: LINK }),
    // 실행되지 않는 항목의 링크는 세지 않는다(확인 범위 밖)
    rmItem(3, "team/link-c", { status: "Rejected", job_state: "Rejected", preview_summary: LINK, reason_code: "parent_not_writable" }),
  ] }));
  const dlg = await openConfirmDialog();
  expect(within(dlg).getByText("링크 항목").nextSibling).toHaveTextContent(
    "2개(링크만 삭제 — 이 항목은 링크가 가리키는 곳을 지우지 않습니다. 같은 배치의 다른 항목이 그곳을 지우면 지워집니다. "
    + "실행 직전에 링크가 아니게 바뀐 항목은 실행하지 않습니다)");
  // 합계 문구(e2e 11-batch-rm 이 고정)는 그대로 -- 링크 항목은 1개씩 든다
  expect(within(dlg).getByText("1,236개(대상 경로 포함 파일·디렉터리, 항목별 미리보기 합계)")).toBeInTheDocument();
  const rows = within(within(dlg).getByRole("list", { name: "항목별 삭제 대상" })).getAllByRole("listitem");
  expect(rows[0]).toHaveTextContent("#0 s1:team/old-a — 1,234개");
  expect(rows[0]).not.toHaveTextContent("링크");
  expect(rows[1]).toHaveTextContent("#1 s1:team/link-a — 1개(심볼릭 링크 · 링크만 삭제)");
  expect(rows[2]).toHaveTextContent("#2 s1:team/link-b/ — 1개(심볼릭 링크 · 링크만 삭제)");
});

test("rm 항목 펼침: 대상이 링크인 항목은 「삭제 대상(미리보기)」 옆에 링크만 삭제 표지(d194)", async () => {
  renderItems(rmBatch({ status: "Completed", items: [
    rmItem(0, "team/link", { status: "Succeeded", request_state: "Succeeded", job_state: "Succeeded", files_count: 1,
      preview_summary: { files: 1, bytes: null, returncode: 0, target_kind: "link" } })] }));
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 상세" }));
  expect(screen.getByText("삭제 대상(미리보기)").nextSibling).toHaveTextContent("1개(심볼릭 링크 · 링크만 삭제)");
});

test("rm 배치 확인: dry-run 종료코드가 0 이 아니면 그 항목을 빨갛게 표시한다", async () => {
  renderItems(rmBatch({ items: [rmItem(0, "a", { preview_summary: { files: 3, bytes: null, returncode: 2 } })] }));
  const dlg = await openConfirmDialog();
  const row = within(within(dlg).getByRole("list", { name: "항목별 삭제 대상" })).getByRole("listitem");
  expect(row).toHaveTextContent("#0 s1:a — 3개 · dry-run 종료코드 2");
  expect(row).toHaveClass("text-bad");
});

test("rm 배치 확인: 회차가 바뀌면 체크와 무관하게 잠긴다(기존 ABA 계약 유지)", async () => {
  let round = 1;
  server.use(serveBatch(() => batch(rmBatch({ preview_round: round }))));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  const dlg = await openConfirmDialog();
  await userEvent.click(within(dlg).getByLabelText("되돌릴 수 없는 삭제임을 확인했습니다"));
  expect(within(dlg).getByRole("button", { name: "삭제 실행 확인" })).toBeEnabled();
  round = 2;
  await qc.invalidateQueries({ queryKey: ["batch", "b1"] });
  expect(await within(dlg).findByRole("alert")).toHaveTextContent("이 대화상자를 연 뒤 배치 내용이 바뀌었습니다");
  expect(within(dlg).getByRole("button", { name: "삭제 실행 확인" })).toBeDisabled();
});

test("rm 헤더 안내: 미리보기 중엔 「아무것도 지우지 않습니다」, 확인 대기엔 「확인 전에는 아무것도 지워지지 않습니다」, 자동 실행 표시 없음", async () => {
  const r1 = renderItems(rmBatch({ status: "Previewing" }));
  expect(await screen.findByText(/지울 항목을 세기만 하고 아무것도 지우지 않습니다/)).toHaveTextContent(
    "끝나면 「배치 확인」을 눌러야 삭제됩니다.");
  expect(screen.queryByRole("button", { name: "자동 실행 끄기" })).toBeNull();
  r1.unmount();
  const r2 = renderItems(rmBatch());
  expect(await screen.findByRole("status")).toHaveTextContent(
    "미리보기가 끝났습니다 — 「배치 확인」에서 항목별 삭제 대상을 검토하고 확인해야 삭제됩니다. 확인 전에는 아무것도 지워지지 않습니다.");
  r2.unmount();
  renderItems(rmBatch({ status: "Running" }));
  expect(await screen.findByText("확인된 항목은 동시 실행 상한(2)만큼씩 차례로 실행됩니다.")).toBeInTheDocument();
  expect(screen.queryByText(/^자동 실행/)).toBeNull();                 // 헤더 「자동 실행 (켠 사람 …)」 배지 없음
});

test("rm 실행 설정: 「실행 확인」 — 꺼짐이면 직접, 켜짐이면 「확인 없이 삭제 (켠 사람)」 빨강·옵션 recursive=true", async () => {
  const view = renderItems(rmBatch());
  await userEvent.click(await screen.findByText("실행 설정"));
  expect(screen.getByText("실행 확인").nextElementSibling).toHaveTextContent(/^직접 — 미리보기 후 「배치 확인」$/);
  expect(screen.getByText("recursive=true")).toBeInTheDocument();
  view.unmount();
  renderItems(rmBatch({ status: "Running", auto_confirm: true, auto_confirm_by: "mason" }));
  await userEvent.click(await screen.findByText("실행 설정"));
  const dd = screen.getByText("실행 확인").nextElementSibling!;
  expect(dd).toHaveTextContent("자동 — 미리보기가 끝나면 확인 없이 삭제 (켠 사람 mason)");
  expect(dd).toHaveClass("text-bad");
});

// ---- rm 자동 확인(2026-10-21 사용자 요청 — sync 와 같은 옵션, 켤 때 「되돌릴 수 없음」 동의) -------------------------

test("rm 자동 실행 Previewing: 헤더 빨간 배지 「확인 없이 삭제」 + 안내 「확인 없이 바로 삭제」 + 「자동 실행 끄기」가 :auto-confirm-off", async () => {
  let off = 0;
  server.use(http.post("/api/admin/batches/b1:auto-confirm-off", () => {
    off += 1; return HttpResponse.json(batch(rmBatch({ status: "Previewing" }))); }));
  renderItems(rmBatch({ status: "Previewing", auto_confirm: true, auto_confirm_by: "mason", auto_confirm_hold: null }));
  const badge = await screen.findByText("자동 실행 — 미리보기가 끝나면 확인 없이 삭제 (켠 사람 mason)");
  expect(badge).toHaveClass("text-bad");
  expect(screen.getByText(/자동 실행이 켜져 있어 끝나면 「배치 확인」 없이 바로 삭제\(root\)됩니다/)).toBeInTheDocument();
  expect(screen.queryByText(/끝나면 「배치 확인」을 눌러야 삭제됩니다/)).toBeNull();      // 거짓이 된 문장은 없다
  await userEvent.click(screen.getByRole("button", { name: "자동 실행 끄기" }));
  await waitFor(() => expect(off).toBe(1));
});

test("rm 자동 실행 PreviewReady: 「곧 … 없이 삭제됩니다」, 확인 버튼은 남고 사람 확인은 여전히 「되돌릴 수 없음」 체크", async () => {
  renderItems(rmBatch({ auto_confirm: true, auto_confirm_by: "mason", auto_confirm_hold: null }));
  expect(await screen.findByRole("status")).toHaveTextContent(
    "미리보기가 끝났습니다 — 자동 실행이 켜져 있어 곧 「배치 확인」 없이 삭제됩니다.");
  const dlg = await openConfirmDialog();
  expect(dlg).toHaveTextContent("자동 실행이 켜져 있어 시스템이 곧 같은 확인을 합니다");
  expect(within(dlg).getByRole("button", { name: "삭제 실행 확인" })).toBeDisabled();
});

test("rm 자동 실행 보류: 사유와 「눌러야 삭제됩니다」", async () => {
  renderItems(rmBatch({ status: "Previewing", auto_confirm: true, auto_confirm_by: "mason",
                        auto_confirm_hold: "auto_confirm_not_privileged" }));
  const p = await screen.findByText(/자동 실행이 켜져 있지만 지금은 보류될 상태라/);
  expect(p).toHaveTextContent("「배치 확인」을 눌러야 삭제됩니다");
  expect(p).toHaveTextContent("특권 실행 목록에 없어");
});

test("끝난 rm 자동 배치: 재실행·추가가 확인 없이 삭제된다고 빨강으로 미리 말한다 — 항목 추가 창도 「확인 없이 삭제」", async () => {
  renderItems(rmBatch({ status: "Completed", auto_confirm: true, auto_confirm_by: "mason",
                        items: [rmItem(0, "old/a", { status: "Succeeded" })] }));
  const warn = await screen.findByText(/재실행하거나 항목을 추가하면 미리보기가 끝나는 즉시 「배치 확인」 없이 삭제\(root\)됩니다/);
  expect(warn).toHaveClass("text-bad");
  expect(screen.queryByRole("button", { name: "자동 실행 끄기" })).toBeNull();          // 종단은 실행 설정 변경에서 끈다
  await userEvent.click(screen.getByRole("button", { name: "항목 추가" }));
  const dlg = await screen.findByRole("dialog", { name: "항목 추가" });
  expect(dlg).toHaveTextContent("자동 실행이 켜진 배치입니다 — 추가한 경로도 미리보기가 끝나면 「배치 확인」 없이 삭제(root)됩니다.");
  expect(dlg).not.toHaveTextContent("「배치 확인」을 다시 눌러야");
});

test("rm 항목 추가: 대상 경로 하나 + 진행 중엔 다시 확인 안내, 루트·겹침은 즉답으로 잠근다(종단 항목 포함)", async () => {
  let sent: any = null;
  server.use(http.post("/api/admin/batches/b1/items", async ({ request }) => {
    sent = await request.json(); return HttpResponse.json({ seq: 4, status: "Previewing" }, { status: 202 }); }));
  renderItems(rmBatch({ status: "Running" }));
  await userEvent.click(await screen.findByRole("button", { name: "항목 추가" }));
  const dlg = await screen.findByRole("dialog", { name: "항목 추가" });
  expect(within(dlg).queryByLabelText("추가할 목적지 경로")).toBeNull();
  expect(dlg).toHaveTextContent("진행 중인 배치에 추가하면 배치가 다시 미리보기 단계로 돌아갑니다");
  // 겹침 재료(기존 항목 전부)는 창을 열 때 받는다(?view=payloads) -- 받기 전엔 추가가 잠겨 있다.
  await waitFor(() => expect(within(dlg).queryByText(/기존 항목을 불러오는 중/)).toBeNull());
  const input = within(dlg).getByLabelText("추가할 대상 경로");
  const add = within(dlg).getByRole("button", { name: "항목 추가" });
  await userEvent.type(input, ".");
  expect(within(dlg).getByRole("list", { name: "추가할 수 없는 삭제 경로" }))
    .toHaveTextContent("관리 디렉토리 자신(.)은 지정할 수 없습니다");
  expect(add).toBeDisabled();
  await userEvent.clear(input);
  await userEvent.type(input, "team");                                // 기존 항목 전부의 조상
  expect(within(dlg).getByRole("list", { name: "추가할 수 없는 삭제 경로" })).toHaveTextContent(
    "기존 #0: 추가할 경로의 경로(team) 아래입니다");
  expect(add).toBeDisabled();
  await userEvent.clear(input);
  await userEvent.type(input, "team/gone/x");                         // 종단(거부) 항목의 자손도 같은 집합
  expect(within(dlg).getByRole("list", { name: "추가할 수 없는 삭제 경로" })).toHaveTextContent(
    "추가할 경로: 기존 #3의 경로(team/gone) 아래입니다");
  await userEvent.clear(input);
  await userEvent.type(input, "team/new");
  expect(within(dlg).queryByRole("list", { name: "추가할 수 없는 삭제 경로" })).toBeNull();
  await userEvent.click(add);
  await waitFor(() => expect(sent).toEqual({ storage: "s1", target: "team/new" }));
});

test("rm 항목 펼침: 「삭제한 항목」 라벨 + 「삭제 대상(미리보기)」 행, 데이터 온도 섹션 없음", async () => {
  renderItems(rmBatch({ status: "Completed", items: [
    rmItem(0, "team/old-a", { status: "Succeeded", request_state: "Succeeded", job_state: "Succeeded", files_count: 1234 }),
    rmItem(1, "team/typo", { status: "Succeeded", request_state: "Succeeded", job_state: "Succeeded", files_count: 0,
                             preview_summary: { files: 0, bytes: null, returncode: 0 } })] }));
  await userEvent.click(await screen.findByRole("button", { name: "항목 1 상세" }));
  expect(screen.getByText("삭제한 항목").nextSibling).toHaveTextContent("0");
  expect(screen.getByText("삭제 대상(미리보기)").nextSibling).toHaveTextContent("0개(대상 경로를 찾지 못함)");
  expect(screen.queryByText("파일 수")).toBeNull();
  expect(screen.queryByText("데이터 온도")).toBeNull();
});

test("rm CSV 교체 안내: 자동 실행이 켜진 배치면 「배치 확인」을 약속하지 않고 확인 없이 삭제된다고 말한다", async () => {
  renderItems(rmBatch({ status: "Completed", auto_confirm: true, auto_confirm_by: "root",
                        items: [rmItem(0, "old/a", { status: "Succeeded" })] }));
  await userEvent.click(await screen.findByRole("button", { name: "CSV로 전체 교체" }));
  const note = within(await screen.findByRole("dialog", { name: "CSV로 전체 교체" }))
    .getByRole("note", { name: "삭제 경로 교체" });
  expect(note).toHaveTextContent("「배치 확인」 없이 이 경로들이 root 로 삭제됩니다");
  expect(note).not.toHaveTextContent("「배치 확인」을 거쳐");
});

test("rm 현재 항목 CSV·CSV 교체: target 1열 왕복 + {storage,target} PUT + 「교체만으로는 지워지지 않습니다」·겹침 즉답", async () => {
  let sent: any = null;
  server.use(http.put("/api/admin/batches/b1/items", async ({ request }) => {
    sent = await request.json(); return HttpResponse.json({ replaced: 2 }); }));
  renderItems(rmBatch({ status: "Completed", items: [rmItem(0, "old/a", { status: "Succeeded" })] }));
  await userEvent.click(await screen.findByRole("button", { name: "현재 항목 CSV" }));
  const cur = await screen.findByRole("dialog", { name: "현재 항목 CSV" });
  expect(await within(cur).findByLabelText("현재 항목 CSV")).toHaveValue("target\nold/a");
  await userEvent.click(within(cur).getByRole("button", { name: "닫기" }));
  await userEvent.click(screen.getByRole("button", { name: "CSV로 전체 교체" }));
  const dlg = await screen.findByRole("dialog", { name: "CSV로 전체 교체" });
  expect(within(dlg).getByRole("note", { name: "삭제 경로 교체" })).toHaveTextContent("교체만으로는 아무것도 지워지지 않습니다");
  expect(within(dlg).queryByRole("note", { name: "목적지 조건과 소유권" })).toBeNull();
  await userEvent.type(within(dlg).getByLabelText("교체 CSV"), "target{enter}x{enter}x/y");
  expect(within(dlg).getByRole("list", { name: "교체할 수 없는 삭제 경로" })).toHaveTextContent(
    "2행: 1행의 경로(x) 아래입니다");
  expect(within(dlg).getByRole("button", { name: "교체" })).toBeDisabled();
  await userEvent.clear(within(dlg).getByLabelText("교체 CSV"));
  await userEvent.type(within(dlg).getByLabelText("교체 CSV"), "target{enter}x{enter}y");
  await userEvent.click(within(dlg).getByRole("button", { name: "교체" }));
  await waitFor(() => expect(sent).toEqual({ items: [{ storage: "s1", target: "x" }, { storage: "s1", target: "y" }] }));
});

test("rm 실행 설정 변경: recursive·stat·lite·quiet 칸 — recursive 해제·stat+lite 는 즉답 잠금, 자동 실행은 꺼진 채(손대지 않으면 싣지 않음), recursive 가 옛 옵션으로 빠지지 않는다", async () => {
  let sent: any = null;
  server.use(http.patch("/api/admin/batches/b1/execution", async ({ request }) => {
    sent = await request.json(); return HttpResponse.json(batch(rmBatch({ status: "Cancelled" }))); }));
  renderExec(rmBatch({ status: "Cancelled", options: { recursive: true, quiet: true } }));
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  expect(q.getByText("rm 옵션")).toBeInTheDocument();
  expect(q.getByLabelText("recursive")).toBeChecked();
  expect(q.getByLabelText("quiet")).toBeChecked();
  for (const k of ["verbose", "batch_files", "broken_limit", "delete", "chown"]) expect(q.queryByLabelText(k)).toBeNull();
  expect(q.getByLabelText("미리보기 후 자동 실행")).not.toBeChecked();
  expect(q.queryByRole("note", { name: "자동 삭제 경고" })).toBeNull();               // 켜기 전엔 경고·동의 칸이 없다
  expect(q.queryByRole("note", { name: "지원하지 않는 옵션" })).toBeNull();
  expect(q.getByRole("button", { name: "변경 없음" })).toBeDisabled();
  await userEvent.click(q.getByLabelText("recursive"));
  expect(q.getByText("재귀 옵션이 필요합니다")).toBeInTheDocument();
  expect(q.getByRole("button", { name: "저장" })).toBeDisabled();
  await userEvent.click(q.getByLabelText("recursive"));
  await userEvent.click(q.getByLabelText("stat"));
  await userEvent.click(q.getByLabelText("lite"));
  expect(q.getByText("stat과 lite는 함께 쓸 수 없습니다")).toBeInTheDocument();
  expect(q.getByRole("button", { name: "저장" })).toBeDisabled();
  await userEvent.click(q.getByLabelText("lite"));
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent?.options).toEqual({ recursive: true, stat: true, quiet: true }));
  expect("auto_confirm" in sent).toBe(false);
});

test("rm 실행 설정 변경: 자동 실행을 켜면 빨간 경고 + 필수 동의 — 체크 전엔 저장 잠금, 체크 뒤 {auto_confirm: true, acknowledge_irreversible: true}", async () => {
  let sent: any = null;
  server.use(http.patch("/api/admin/batches/b1/execution", async ({ request }) => {
    sent = await request.json(); return HttpResponse.json(batch(rmBatch({ status: "Cancelled" }))); }));
  renderExec(rmBatch({ status: "Cancelled" }));
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  await userEvent.click(q.getByLabelText("미리보기 후 자동 실행"));
  const warn = q.getByRole("note", { name: "자동 삭제 경고" });
  expect(warn).toHaveTextContent("미리보기가 끝나면 사람 확인 없이 root 권한으로 삭제됩니다 — 되돌릴 수 없습니다");
  expect(warn).toHaveClass("text-bad");
  expect(q.getByText(/「배치 확인」 없이 삭제\(root\)됩니다/)).toBeInTheDocument();
  const save = q.getByRole("button", { name: "저장" });
  expect(save).toBeDisabled();
  const ack = q.getByLabelText(/되돌릴 수 없다는 것을 이해했습니다/);
  await userEvent.click(ack);
  expect(save).toBeEnabled();
  // 자동 실행 체크를 껐다 켜면 동의도 다시 받는다(지난 동의가 이어지지 않게)
  await userEvent.click(q.getByLabelText("미리보기 후 자동 실행"));
  await userEvent.click(q.getByLabelText("미리보기 후 자동 실행"));
  expect(q.getByLabelText(/되돌릴 수 없다는 것을 이해했습니다/)).not.toBeChecked();
  expect(q.getByRole("button", { name: "저장" })).toBeDisabled();
  await userEvent.click(q.getByLabelText(/되돌릴 수 없다는 것을 이해했습니다/));
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent).not.toBeNull());
  expect(sent.auto_confirm).toBe(true);
  expect(sent.acknowledge_irreversible).toBe(true);
});

test("rm 실행 설정 변경: 이미 켜진 rm 배치는 동의를 다시 묻지 않고, 끄면 auto_confirm: false 만 싣는다", async () => {
  let sent: any = null;
  server.use(http.patch("/api/admin/batches/b1/execution", async ({ request }) => {
    sent = await request.json(); return HttpResponse.json(batch(rmBatch({ status: "Completed" }))); }));
  renderExec(rmBatch({ status: "Completed", auto_confirm: true, auto_confirm_by: "mason" }));
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  expect(q.getByLabelText("미리보기 후 자동 실행")).toBeChecked();
  expect(q.queryByRole("note", { name: "자동 삭제 경고" })).toBeNull();
  expect(q.getByRole("button", { name: "변경 없음" })).toBeDisabled();
  await userEvent.click(q.getByLabelText("미리보기 후 자동 실행"));
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent).not.toBeNull());
  expect(sent.auto_confirm).toBe(false);
  expect("acknowledge_irreversible" in sent).toBe(false);
});

test("배치 목록: rm 자동 배치의 「자동」은 빨강 + 「없이 삭제」 제목", async () => {
  server.use(http.get("/api/admin/batches", () => HttpResponse.json([
    { ...batch(rmBatch({ status: "Previewing", auto_confirm: true, auto_confirm_by: "mason" })), batch_id: "b1" }])));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches"]}>
    <Routes><Route path="/admin/batches" element={<BatchesList/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  const mark = await screen.findByTitle("미리보기가 끝나면 「배치 확인」 없이 삭제");
  expect(mark).toHaveTextContent("자동");
  expect(mark).toHaveClass("text-bad");
});

// --- 상세 쪽 조회(2026-11-16): 머리 = ?view=summary, 항목 = ?view=items 한 쪽(100개), 대화상자 = ?view=all·payloads 1회 ---------
// 1만 항목 배치를 2.5초마다 통째로 받아 전 행을 다시 그리던 것이 화면이 멈춘 원인이었다. 아래는 쪽·검색·상태 칩·쪽 단위 선택·
// 확인 창의 회차 고정·옛 파드(view 를 모르는 서버) 물러서기를 못 박는다.
const manyScan = (n: number, over: (i: number) => any = () => ({})) => batch({
  operation: "scan", status: "Completed", item_count: n,
  items: Array.from({ length: n }, (_, i) => ({ seq: i, payload: { storage: "s1", target: `dir${i}` }, status: "Succeeded",
                                                request_id: `r${i}`, reason_code: null, ...over(i) })) });
function renderDetail() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const r = render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  return { ...r, qc };
}
// 항목 GET 의 쿼리스트링을 적는다(msw 는 쿼리를 무시하므로 handler 안에서 읽는다).
function itemQueries(fx: Fixture | (() => Fixture)) {
  const seen: URLSearchParams[] = [];
  server.use(http.get("/api/admin/batches/b1", ({ request }) => {
    const url = new URL(request.url);
    if (url.searchParams.get("view") === "items") seen.push(url.searchParams);
    return HttpResponse.json(viewResponse(typeof fx === "function" ? fx() : fx, url));
  }));
  return seen;
}

test("쪽 조회: 머리는 view=summary, 항목은 view=items 의 100개 한 쪽 — 쪽 넘김(Pager)이 offset 을 바꾼다", async () => {
  const views: (string | null)[] = [];
  server.use(serveBatch(manyScan(250), views));
  renderDetail();
  expect(await screen.findByText("scan · s1:dir0")).toBeInTheDocument();
  expect(screen.getByText("scan · s1:dir99")).toBeInTheDocument();
  expect(screen.queryByText("scan · s1:dir100")).toBeNull();          // 한 쪽 = 100개
  expect(views).toContain("summary");
  expect(views).toContain("items");
  expect(views).not.toContain(null);                                  // 옛 「전체」 GET 은 더 쏘지 않는다
  expect(views).not.toContain("all");                                 // 확인 창 전용
  const nav = screen.getByRole("navigation", { name: "항목 쪽" });
  expect(nav).toHaveTextContent("1 / 3쪽");
  await userEvent.click(within(nav).getByRole("button", { name: "다음" }));
  expect(await screen.findByText("scan · s1:dir100")).toBeInTheDocument();
  expect(screen.queryByText("scan · s1:dir0")).toBeNull();
  expect(nav).toHaveTextContent("2 / 3쪽");
  await userEvent.click(within(nav).getByRole("button", { name: "마지막" }));
  expect(await screen.findByText("scan · s1:dir249")).toBeInTheDocument();
  expect(within(nav).getByRole("button", { name: "다음" })).toBeDisabled();
});

test("넘긴 쪽의 조회가 실패해도 쪽 넘김이 남아 앞 쪽으로 돌아갈 수 있다(종단 배치 — 폴링 없음)", async () => {
  // 오류 상태엔 자리표시가 없어 total 을 모르고 쪽 넘김이 사라져 그 쪽에 갇혔다(2026-11-16 리뷰: 일시 5xx, 깨진 payload 가 든
  // 쪽의 영구 500). 넘기던 때의 쪽 수를 기억해 남긴다.
  const fx = manyScan(250);
  server.use(http.get("/api/admin/batches/b1", ({ request }) => {
    const url = new URL(request.url);
    if (url.searchParams.get("view") === "items" && url.searchParams.get("offset") === "100") {
      return HttpResponse.json({ detail: "internal" }, { status: 500 });
    }
    return HttpResponse.json(viewResponse(fx, url));
  }));
  renderDetail();
  expect(await screen.findByText("scan · s1:dir0")).toBeInTheDocument();
  const nav = screen.getByRole("navigation", { name: "항목 쪽" });
  await userEvent.click(within(nav).getByRole("button", { name: "다음" }));
  await waitFor(() => expect(screen.queryByText("scan · s1:dir0")).toBeNull());
  expect(screen.queryByText("불러오는 중…")).toBeNull();
  const after = screen.getByRole("navigation", { name: "항목 쪽" });
  expect(after).toHaveTextContent("2 / 3쪽");
  await userEvent.click(within(after).getByRole("button", { name: "이전" }));
  expect(await screen.findByText("scan · s1:dir0")).toBeInTheDocument();
  expect(screen.getByRole("navigation", { name: "항목 쪽" })).toHaveTextContent("1 / 3쪽");
});

test("쪽 조회 요청: offset·limit 이 쪽에서, 검색 q 는 300ms 디바운스 뒤 1쪽부터, 상태 칩은 status", async () => {
  const seen = itemQueries(manyScan(250, (i) => ({ status: i % 50 === 0 ? "Failed" : "Succeeded" })));
  const last = () => seen[seen.length - 1];
  renderDetail();
  await screen.findByText("scan · s1:dir1");
  expect(seen[0].get("offset")).toBe("0");
  expect(seen[0].get("limit")).toBe("100");
  expect(seen[0].has("q")).toBe(false);                               // 빈 검색은 싣지 않는다
  expect(seen[0].has("status")).toBe(false);                          // 전체는 싣지 않는다
  await userEvent.click(screen.getByRole("button", { name: "다음" }));
  await waitFor(() => expect(last().get("offset")).toBe("100"));
  await userEvent.type(screen.getByLabelText("항목 경로 검색"), "dir12");
  await waitFor(() => expect(last().get("q")).toBe("dir12"));
  expect(last().get("offset")).toBe("0");                       // 검색이 바뀌면 1쪽부터
  // dir12·dir120~129 -- 11개, 한 쪽이라 쪽 넘김도 없다
  expect(await screen.findByText("검색 결과 11개")).toBeInTheDocument();
  expect(screen.queryByRole("navigation", { name: "항목 쪽" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "실패 5" }));
  await waitFor(() => expect(last().get("status")).toBe("Failed"));
  expect(last().get("q")).toBe("dir12");                        // 검색과 함께 건다
  expect(await screen.findByText("검색 결과 0개")).toBeInTheDocument();
});

test("상태 칩: 수는 머리 집계(배치 전체, 0 도 그대로) — 누르면 그 상태만, 「전체」로 돌아온다", async () => {
  server.use(serveBatch(batch({ operation: "scan", status: "Running", item_count: 3, items: [
    { seq: 0, payload: { storage: "s1", target: "a" }, status: "Queued", request_id: null, reason_code: null },
    { seq: 1, payload: { storage: "s1", target: "b" }, status: "Materialized", request_id: "r1", reason_code: null },
    { seq: 2, payload: { storage: "s1", target: "c" }, status: "Failed", request_id: "r2", reason_code: "execution_failed" }] })));
  renderDetail();
  await screen.findByText("scan · s1:a");
  const group = screen.getByRole("group", { name: "항목 상태" });
  expect(within(group).getAllByRole("button").map((b) => b.textContent))
    .toEqual(["전체 3", "대기 1", "진행 1", "중단 0", "성공 0", "실패 1", "거부 0", "취소 0"]);
  expect(within(group).getByRole("button", { name: "전체 3" })).toHaveAttribute("aria-pressed", "true");
  await userEvent.click(within(group).getByRole("button", { name: "실패 1" }));
  expect(within(group).getByRole("button", { name: "실패 1" })).toHaveAttribute("aria-pressed", "true");
  await waitFor(() => expect(screen.queryByText("scan · s1:a")).toBeNull());
  expect(screen.getByText("scan · s1:c")).toBeInTheDocument();
  expect(screen.getByText("검색 결과 1개")).toBeInTheDocument();
  // 칩의 수는 거른 쪽이 아니라 배치 전체다 -- 걸러도 그대로
  expect(within(group).getByRole("button", { name: "대기 1" })).toBeInTheDocument();
  await userEvent.click(within(group).getByRole("button", { name: "전체 3" }));
  expect(await screen.findByText("scan · s1:a")).toBeInTheDocument();
  expect(screen.queryByText(/^검색 결과/)).toBeNull();                // 거르지 않으면 건수 줄은 없다(머리가 말한다)
});

test("검색 0건은 「검색 결과가 없습니다」 — 「항목이 없어…」가 아니고 도구 버튼(CSV·추가)도 그대로", async () => {
  server.use(serveBatch(detailedBatch()));
  renderDetail();
  await screen.findByText("scan · s1:team");
  await userEvent.type(screen.getByLabelText("항목 경로 검색"), "zzz");
  expect(await screen.findByText("검색 결과가 없습니다")).toBeInTheDocument();
  expect(screen.queryByText(/항목이 없어/)).toBeNull();
  expect(screen.getByRole("button", { name: "현재 항목 CSV" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "항목 추가" })).toBeInTheDocument();
  expect(screen.getByLabelText("전체 선택")).toBeInTheDocument();
  // 항목 추가는 여전히 배치 스토리지를 물려받는다(머리의 first_payload -- 거른 쪽이 비어도)
  let sent: any = null;
  server.use(http.post("/api/admin/batches/b1/items", async ({ request }) => {
    sent = await request.json(); return HttpResponse.json({ seq: 2, status: "Running" }, { status: 202 }); }));
  const d = await openDialog("항목 추가");
  await userEvent.type(d.getByLabelText("추가할 대상 경로"), "newpath");
  await userEvent.click(d.getByRole("button", { name: "항목 추가" }));
  await waitFor(() => expect(sent).toEqual({ storage: "s1", target: "newpath" }));
  // 「검색 지우기」가 검색을 비우고 전체로 돌린다
  await userEvent.click(screen.getByRole("button", { name: "검색 지우기" }));
  expect(await screen.findByText("scan · s1:team")).toBeInTheDocument();
  expect(screen.getByLabelText("항목 경로 검색")).toHaveValue("");
});

test("쪽 단위 선택: 전체 선택은 이 쪽의 선택 가능한 행만 — 쪽·검색·상태가 바뀌면 선택이 비워진다", async () => {
  server.use(serveBatch(manyScan(150)));
  renderDetail();
  await screen.findByText("scan · s1:dir0");
  await userEvent.click(screen.getByLabelText("전체 선택"));
  expect(screen.getByText("100개 선택됨")).toBeInTheDocument();        // 150개가 아니다
  await userEvent.click(screen.getByRole("button", { name: "다음" }));
  await screen.findByText("scan · s1:dir100");
  expect(screen.queryByText(/개 선택됨/)).toBeNull();
  expect(screen.getByLabelText("전체 선택")).not.toBeChecked();
  await userEvent.click(screen.getByLabelText("항목 120 선택"));
  expect(screen.getByText("1개 선택됨")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "실패 0" }));
  await waitFor(() => expect(screen.queryByText(/개 선택됨/)).toBeNull());
});

test("쪽 단위 선택 삭제: 2단 확인이 이 쪽에서 고른 seq 만 보낸다", async () => {
  const hit: number[] = [];
  server.use(serveBatch(manyScan(150)),
             http.delete("/api/admin/batches/b1/items/:seq", ({ params }) => {
               hit.push(Number(params.seq)); return HttpResponse.json({ deleted: 1 }); }));
  renderDetail();
  await screen.findByText("scan · s1:dir0");
  await userEvent.click(screen.getByRole("button", { name: "다음" }));
  await screen.findByText("scan · s1:dir100");
  await userEvent.click(screen.getByLabelText("전체 선택"));
  expect(screen.getByText("50개 선택됨")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "선택 삭제" }));
  await userEvent.click(screen.getByRole("button", { name: "50개 삭제 확인" }));
  await waitFor(() => expect(hit).toHaveLength(50));
  expect(Math.min(...hit)).toBe(100);                                 // 앞 쪽(0~99)은 하나도 나가지 않았다
});

test("편집 중인 행이 쪽 넘김으로 사라지면 편집 상태를 정리한다 — 돌아와도 폼이 남아 있지 않다", async () => {
  server.use(serveBatch(manyScan(150)));
  renderDetail();
  await userEvent.click(await screen.findByRole("button", { name: "항목 0 수정" }));
  expect(screen.getByLabelText("대상 경로")).toHaveValue("dir0");
  await userEvent.click(screen.getByRole("button", { name: "다음" }));
  await screen.findByText("scan · s1:dir100");
  expect(screen.queryByLabelText("대상 경로")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "이전" }));
  await screen.findByText("scan · s1:dir0");
  expect(screen.queryByLabelText("대상 경로")).toBeNull();
  expect(screen.getByRole("button", { name: "항목 0 수정" })).toBeInTheDocument();
});

test("항목이 줄어 지금 쪽이 범위 밖이 되면 마지막 쪽으로 물러선다", async () => {
  let n = 150;
  server.use(serveBatch(() => manyScan(n)));
  const { qc } = renderDetail();
  await screen.findByText("scan · s1:dir0");
  await userEvent.click(screen.getByRole("button", { name: "다음" }));
  await screen.findByText("scan · s1:dir100");
  n = 40;                                                             // 다른 세션의 CSV 교체 등
  await qc.invalidateQueries({ queryKey: ["batch", "b1"] });
  expect(await screen.findByText("scan · s1:dir0")).toBeInTheDocument();
  expect(screen.queryByText("검색 결과가 없습니다")).toBeNull();
  // 1쪽의 옛 캐시(150개 시절)가 잠깐 비칠 수 있다 -- 재조회가 착지하면 한 쪽뿐이라 쪽 넘김이 사라진다.
  await waitFor(() => expect(screen.queryByRole("navigation", { name: "항목 쪽" })).toBeNull());
  expect(screen.queryByText("scan · s1:dir40")).toBeNull();
});

test("머리가 종단으로 넘어가면 항목 쪽을 한 번 더 받는다 — 항목의 마지막 폴링이 그보다 앞서도 끝 상태가 굳지 않는다", async () => {
  // 머리와 항목은 따로 도는 두 폴링이다. 항목의 마지막 조회가 머리가 Completed 를 본 시점보다 앞서면(최대 한 주기) 종단이라
  // 둘 다 멈춰 「Completed 배치 + Materialized 항목」으로 굳었다(리뷰). 여기선 머리만 다시 받아(정확 키) 그 순간을 만든다 --
  // 항목 쪽의 다음 폴링(2.5초)은 아직 오지 않았다.
  let done = false;
  const views: (string | null)[] = [];
  server.use(serveBatch(() => batch({
    operation: "scan", status: done ? "Completed" : "Running", succeeded_count: done ? 1 : 0,
    items: [{ seq: 0, payload: { storage: "s1", target: "a" }, status: done ? "Succeeded" : "Materialized",
              request_id: "r1", reason_code: null }] }), views));
  const { qc } = renderDetail();
  expect(await screen.findByRole("button", { name: "항목 0 상세" })).toHaveTextContent("Materialized");
  expect(views.filter((v) => v === "items")).toHaveLength(1);        // 처음 불러올 때는 쪽을 한 번만 받는다
  done = true;
  await qc.refetchQueries({ queryKey: ["batch", "b1"], exact: true });
  await waitFor(() => expect(screen.getByRole("button", { name: "항목 0 상세" })).toHaveTextContent("Succeeded"));
});

test("행은 머리가 온 뒤에만 그린다 — 항목 쪽이 먼저 와도 연산·종단 여부를 모르는 행(수정·삭제 게이트)을 그리지 않는다", async () => {
  let release: () => void = () => {};
  const headerGate = new Promise<void>((r) => { release = r; });
  const views: (string | null)[] = [];
  server.use(serveBatch(async (view) => {
    if (view === "summary") await headerGate;
    return manyScan(2);                                              // 종단(Completed) -- 행마다 수정·삭제가 붙는다
  }, views));
  renderDetail();
  await waitFor(() => expect(views).toContain("items"));
  await new Promise((r) => setTimeout(r, 50));                       // 항목 응답이 착지할 틈
  expect(screen.queryByRole("button", { name: "항목 0 상세" })).toBeNull();
  release();
  expect(await screen.findByRole("button", { name: "항목 0 상세" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "항목 0 수정" })).toBeInTheDocument();
});

test("거르지 않았는데 쪽이 0건이면(머리와 다른 순간에 읽힘) 「검색 결과가 없습니다」라 말하지 않는다", async () => {
  server.use(http.get("/api/admin/batches/b1", ({ request }) => {
    const url = new URL(request.url);
    if (url.searchParams.get("view") === "items") return HttpResponse.json({ total: 0, offset: 0, limit: 100, items: [] });
    return HttpResponse.json(viewResponse(manyScan(3), url));
  }));
  renderDetail();
  expect(await screen.findByRole("group", { name: "항목 상태" })).toBeInTheDocument();   // 머리는 항목 3개
  await waitFor(() => expect(screen.queryByText("불러오는 중…")).toBeNull());
  expect(screen.queryByText("검색 결과가 없습니다")).toBeNull();
  expect(screen.queryByText(/항목이 없어 스토리지를/)).toBeNull();
});

test("배치 확인 창: 열 때만 view=all 을 1회 받고(폴링 없음), 그 응답의 회차를 고정한다 — 다시 열면 다시 받는다", async () => {
  // 머리(summary)는 회차 3 을 들고 있는데 창을 여는 사이 서버는 회차 4(항목 추가로 다시 미리보기 → 확인 대기)가 됐다. 창은
  // 그 응답(회차 4)의 항목을 보여 주고 회차 4 를 보낸다 -- 보여 준 항목과 보내는 회차가 같은 응답이다. 머리가 아직 3 이라
  // 「바뀌었다」로 잠그고, 머리가 4 로 따라오면 풀린다.
  let round = 3;
  const views: (string | null)[] = [];
  const posted: unknown[] = [];
  server.use(serveBatch(() => batch({ status: "PreviewReady", preview_round: round, item_count: round === 3 ? 1 : 2,
                                      items: [
                                        syncItem(0, NSYNC_PREVIEW_OK),
                                        ...(round === 3 ? [] : [syncItem(1, NSYNC_PREVIEW_OK)])] }), views),
             http.post("/api/admin/batches/b1:confirm", async ({ request }) => {
               posted.push(await request.json()); return HttpResponse.json({ status: "Running" }); }));
  const { qc } = renderDetail();
  await screen.findByRole("button", { name: "배치 확인" });
  expect(views).not.toContain("all");                                 // 닫혀 있는 동안 전체를 받지 않는다
  round = 4;
  let dlg = await openConfirmDialog();
  expect(await within(dlg).findByText("2 / 전체 2")).toBeInTheDocument();   // 전체 응답의 항목(회차 4)
  expect(views.filter((v) => v === "all")).toHaveLength(1);
  expect(within(dlg).getByText(/이 대화상자를 연 뒤 배치 내용이 바뀌었습니다/)).toBeInTheDocument();
  expect(within(dlg).getByRole("button", { name: "실행 확인" })).toBeDisabled();
  await qc.invalidateQueries({ queryKey: ["batch", "b1"] });          // 머리가 4 로 따라온다
  await waitFor(() => expect(within(dlg).getByRole("button", { name: "실행 확인" })).toBeEnabled());
  expect(views.filter((v) => v === "all")).toHaveLength(1);           // 머리 무효화가 창의 전체 조회를 다시 쏘지 않는다
  await userEvent.click(within(dlg).getByRole("button", { name: "실행 확인" }));
  await waitFor(() => expect(posted).toEqual([{ preview_round: 4 }]));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "배치 확인" })).toBeNull());
  dlg = await openConfirmDialog();
  await within(dlg).findByText("2 / 전체 2");
  expect(views.filter((v) => v === "all")).toHaveLength(2);           // 다시 열면 새로 받는다
});

test("배치 확인 창: 받기 전엔 「불러오는 중」 + 「실행 확인」 잠금, 조회 실패는 사유를 보이고 잠긴 채", async () => {
  let fail = false;
  server.use(http.get("/api/admin/batches/b1", async ({ request }) => {
    const url = new URL(request.url);
    if (url.searchParams.get("view") === "all") {
      await delay(150);
      if (fail) return HttpResponse.json({ detail: "http_500" }, { status: 500 });
    }
    return HttpResponse.json(viewResponse(batch({ status: "PreviewReady" }), url));
  }));
  renderDetail();
  let dlg = await openConfirmDialog();
  expect(within(dlg).getByText("확인할 항목을 불러오는 중…")).toBeInTheDocument();
  expect(within(dlg).getByRole("button", { name: "실행 확인" })).toBeDisabled();
  expect(await within(dlg).findByText("0 / 전체 1")).toBeInTheDocument();
  await userEvent.click(within(dlg).getByRole("button", { name: "취소" }));
  fail = true;
  dlg = await openConfirmDialog();
  expect(await within(dlg).findByRole("alert")).toHaveTextContent("서버 오류가 발생했습니다");
  expect(within(dlg).queryByRole("button", { name: "실행 확인" })).toBeNull();
});

test("배치 확인 창의 집계는 목록의 검색·쪽과 무관하게 전 항목이다", async () => {
  renderItems({ item_count: 3, items: [syncItem(0, NSYNC_PREVIEW_OK), syncItem(1, NSYNC_PREVIEW_OK),
                                       syncItem(2, null, { status: "Rejected", job_state: "Rejected" })] });
  await screen.findByText(/src0/);
  await userEvent.type(screen.getByLabelText("항목 경로 검색"), "src1");
  expect(await screen.findByText("검색 결과 1개")).toBeInTheDocument();
  const dlg = await openConfirmDialog();
  expect(await within(dlg).findByText("2 / 전체 3")).toBeInTheDocument();
});

test("실행 설정의 direct 안내는 머리의 direct_tools(서버 셈)를 쓴다 — 쪽에 보이는 항목으로 다시 세지 않는다", async () => {
  // 서버는 전 항목을 세고(4개 모두 nsync), 화면 첫 쪽엔 도구를 모르는 항목만 보인다고 해도 서버 셈이 진실이다.
  server.use(serveBatch(batch({ status: "Completed", options: { direct: true },
    direct_tools: { tools_known: 4, nsync: 4, undecided: 0 },
    items: [{ seq: 0, payload: { source: "a" }, status: "Succeeded", request_id: "r1", reason_code: null }] })));
  renderDetail();
  await userEvent.click(await screen.findByText("실행 설정"));
  expect(screen.getByText("옵션").nextElementSibling)
    .toHaveTextContent("direct 는 적용되지 않습니다 — 항목이 모두 nsync 로 실행됩니다(dsync 만 O_DIRECT 로 읽고 씁니다)");
});

test("머리의 executing_count 가 null(서버가 세지 않음)이면 「이미 실행 중」을 말하지 않는다", async () => {
  server.use(serveBatch(batch({ status: "PreviewReady", executing_count: null, items: [
    { seq: 0, payload: { source: "a" }, status: "Materialized", request_id: "r1", reason_code: null, job_state: "Executing" }] })));
  renderDetail();
  expect(await screen.findByRole("status")).toHaveTextContent(
    "미리보기가 끝났습니다 — 「배치 확인」을 눌러야 실행됩니다. 확인 전에는 어떤 항목도 실행되지 않습니다.");
});

test("rm 항목 추가: 겹침 재료는 창을 열 때 view=payloads 로 받고, 받는 동안 「항목 추가」가 잠긴다", async () => {
  const views: (string | null)[] = [];
  server.use(http.get("/api/admin/batches/b1", async ({ request }) => {
    const url = new URL(request.url);
    views.push(url.searchParams.get("view"));
    if (url.searchParams.get("view") === "payloads") await delay(150);
    return HttpResponse.json(viewResponse(batch(rmBatch({ status: "Completed" })), url));
  }));
  renderDetail();
  await screen.findByText(/team\/old-a/);
  expect(views).not.toContain("payloads");                            // 닫혀 있는 동안은 받지 않는다
  await userEvent.click(screen.getByRole("button", { name: "항목 추가" }));
  const dlg = await screen.findByRole("dialog", { name: "항목 추가" });
  expect(within(dlg).getByText(/기존 항목을 불러오는 중/)).toBeInTheDocument();
  expect(within(dlg).getByRole("button", { name: "항목 추가" })).toBeDisabled();
  await waitFor(() => expect(within(dlg).queryByText(/기존 항목을 불러오는 중/)).toBeNull());
  expect(views.filter((v) => v === "payloads")).toHaveLength(1);
  await userEvent.type(within(dlg).getByLabelText("추가할 대상 경로"), "team/gone/x");   // 종단(거부) 항목의 자손
  expect(within(dlg).getByRole("list", { name: "추가할 수 없는 삭제 경로" })).toHaveTextContent("기존 #3의 경로(team/gone) 아래입니다");
});

test("현재 항목 CSV 는 열 때만 view=payloads 로 받는다 — 검색으로 거른 쪽이 아니라 전 항목(왕복 계약)", async () => {
  const views: (string | null)[] = [];
  server.use(serveBatch(detailedBatch(), views));
  renderDetail();
  await screen.findByText("scan · s1:team");
  expect(views).not.toContain("payloads");
  await userEvent.type(screen.getByLabelText("항목 경로 검색"), "proj");
  await screen.findByText("검색 결과 1개");
  const d = await openDialog("현재 항목 CSV");
  expect(await d.findByLabelText("현재 항목 CSV")).toHaveValue("target\nteam\nproj");
  expect(views.filter((v) => v === "payloads")).toHaveLength(1);
});

// 옛 파드(롤링 중 view 를 모르는 서버): 어떤 view 를 달아도 옛 전체 응답(배치 + 전 항목, 집계 키 없음)을 준다. 화면은 그 items
// 에서 머리 집계·쪽·검색·상태를 파생해 같은 화면을 그린다(batchView). 이 핸들러는 serveBatch 를 쓰지 않는다 -- view 를 무시한다.
function serveOldPod(fx: Fixture) {
  server.use(http.get("/api/admin/batches/b1", () => HttpResponse.json(fx)));
}

test("옛 파드 물러서기: 전체 응답만 와도 칩 수·쪽 나눔·검색·상태 거르기가 화면에서 같은 규칙으로 된다", async () => {
  serveOldPod(manyScan(150, (i) => ({ status: i < 3 ? "Failed" : "Succeeded" })));
  renderDetail();
  expect(await screen.findByText("scan · s1:dir0")).toBeInTheDocument();
  expect(screen.queryByText("scan · s1:dir100")).toBeNull();          // 화면이 100개로 자른다
  expect(screen.getByRole("navigation", { name: "항목 쪽" })).toHaveTextContent("1 / 2쪽");
  const group = screen.getByRole("group", { name: "항목 상태" });
  expect(within(group).getByRole("button", { name: "전체 150" })).toBeInTheDocument();
  expect(within(group).getByRole("button", { name: "실패 3" })).toBeInTheDocument();
  expect(within(group).getByRole("button", { name: "대기 0" })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "다음" }));
  expect(await screen.findByText("scan · s1:dir149")).toBeInTheDocument();
  await userEvent.click(within(group).getByRole("button", { name: "실패 3" }));
  expect(await screen.findByText("검색 결과 3개")).toBeInTheDocument();
  expect(screen.getByText("scan · s1:dir2")).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("항목 경로 검색"), "dir1");
  expect(await screen.findByText("검색 결과 1개")).toBeInTheDocument();     // 실패 ∧ dir1
});

test("옛 파드 물러서기: 머리 문구(실행 중 배너·direct 안내)·도구 버튼·확인 창이 items 에서 파생된다", async () => {
  serveOldPod(batch({ status: "PreviewReady", options: { direct: true }, item_count: 2, items: [
    { seq: 0, payload: { source_storage: "s1", source: "a", destination_storage: "s2", destination: "b" },
      status: "Materialized", request_id: "r1", reason_code: null, job_state: "Executing", job_tool: "nsync" },
    syncItem(1, NSYNC_PREVIEW_OK)] }));
  renderDetail();
  expect(await screen.findByRole("status")).toHaveTextContent("이미 확인돼 실행 중인 항목 1개만 계속 돌고");
  await userEvent.click(screen.getByText("실행 설정"));
  expect(screen.getByText("옵션").nextElementSibling)
    .toHaveTextContent("direct 는 적용되지 않습니다 — 항목이 모두 nsync 로 실행됩니다");
  expect(screen.getByRole("button", { name: "현재 항목 CSV" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "항목 추가" })).toBeInTheDocument();   // 첫 항목에서 물려받는다
  const dlg = await openConfirmDialog();
  expect(await within(dlg).findByText("1 / 전체 2")).toBeInTheDocument();
  const d = await openDialogAfterClose(dlg, "현재 항목 CSV");
  expect(await d.findByLabelText("현재 항목 CSV")).toHaveValue("source,destination\na,b\nsrc1,dst1");
});
async function openDialogAfterClose(dlg: HTMLElement, name: string) {
  await userEvent.click(within(dlg).getByRole("button", { name: "취소" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  return openDialog(name);
}

test("옛 파드 물러서기: 항목이 0개인 전체 응답은 「항목이 없어…」(머리·쪽 모두 0)", async () => {
  serveOldPod(batch({ operation: "scan", status: "Completed", item_count: 0, items: [] }));
  renderDetail();
  expect(await screen.findByText(/항목이 없어 스토리지를 물려받을 수 없습니다/)).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "항목 상태" })).toBeNull();
  expect(screen.queryByText("검색 결과가 없습니다")).toBeNull();
});

// --- 배치 스케줄(2026-11-16 배치 스케줄러): 머리 링크 · 삭제 안내 · 취소 안내 -------------------------------------------------
// summary 응답의 schedule(요약 | null). 부재 = 옛 서버(모름) -- 「스케줄 추가」를 권하지 않는다.

const SCHED = { schedule_id: "sch1", kind: "daily", spec: { hour: 2, minute: 0 }, enabled: true,
  next_run_at: "2099-01-01T00:00:00Z", last_run_at: null, last_outcome: null, last_reason_code: null,
  paused_reason_code: null };

function renderFx(fx: Fixture) {
  server.use(serveBatch(fx));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail/>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
}

test("스케줄이 있으면 머리 링크 줄에 「반복 실행: 주기 · 다음 KST (남은 시간)」 — 배치 스케줄러 ?batch= 로 간다", async () => {
  renderFx(batch({ status: "Completed", operation: "scan", items: [], item_count: 0, schedule: SCHED }));
  const link = await screen.findByRole("link", { name: /^반복 실행/ });
  expect(link).toHaveTextContent(/^반복 실행: 매일 02:00 \(KST\) · 다음 2099-01-01 09:00 \(.+일 후\)$/);
  expect(link).toHaveAttribute("href", "/admin/batch-schedules?batch=b1");
  expect(screen.queryByRole("link", { name: "스케줄 추가" })).toBeNull();
});

test("링크 아래 회차 보존 안내 — 서버 keep_rounds 가 숫자일 때만(옛 서버면 말하지 않는다)", async () => {
  const { unmount } = renderFx(batch({ status: "Completed", operation: "scan", items: [], item_count: 0,
                                       schedule: { ...SCHED, keep_rounds: 10, pruned_total: 3,
                                                   pruned_at: "2026-11-16T09:00:00Z" } }));
  const line = await screen.findByText("최근 10회차만 보존 — 전체 재실행하면 가장 오래된 회차가 정리될 수 있습니다");
  // 링크 밖(링크 이름에 섞이지 않는다) · 어절 중간에서 꺾이지 않게 break-keep
  expect(screen.getByRole("link", { name: /^반복 실행/ })).not.toHaveTextContent(/회차만 보존/);
  expect(line.className).toContain("break-keep");
  unmount();
  renderFx(batch({ status: "Completed", operation: "scan", items: [], item_count: 0, schedule: SCHED }));
  await screen.findByRole("link", { name: /^반복 실행/ });
  expect(screen.queryByText(/회차만 보존/)).toBeNull();
});

test("꺼진 스케줄은 「반복 실행(꺼짐) … 다음 —」, 자동 일시정지는 사유를 title 로", async () => {
  const { unmount } = renderFx(batch({ status: "Completed", operation: "scan", items: [], item_count: 0,
                                       schedule: { ...SCHED, enabled: false, next_run_at: null } }));
  expect(await screen.findByRole("link", { name: /^반복 실행/ }))
    .toHaveTextContent(/^반복 실행\(꺼짐\): 매일 02:00 \(KST\) · 다음 —$/);
  unmount();
  renderFx(batch({ status: "Completed", operation: "scan", items: [], item_count: 0,
                   schedule: { ...SCHED, enabled: 0, next_run_at: null,
                               paused_reason_code: "batch_schedule_batch_changed" } }));
  const link = await screen.findByRole("link", { name: /^반복 실행/ });
  expect(link).toHaveTextContent(/^반복 실행\(자동 일시정지\): 매일 02:00 \(KST\) · 다음 —$/);
  expect(link).toHaveAttribute("title", REASON_MESSAGES.batch_schedule_batch_changed);
});

test("스케줄이 없으면(null) scan·sync·rm 은 「스케줄 추가」 — 옛 서버(필드 부재)·반복할 수 없는 연산은 링크 없음", async () => {
  for (const op of ["scan", "sync", "rm"]) {
    const { unmount } = renderFx(batch({ status: "Completed", operation: op, schedule: null }));
    expect(await screen.findByRole("link", { name: "스케줄 추가" })).toHaveAttribute("href", "/admin/batch-schedules?batch=b1");
    unmount();
  }
  const { unmount } = renderFx(batch({ status: "Completed", operation: "scan" }));    // 옛 서버: schedule 키 없음
  await screen.findByRole("link", { name: "전체 작업에서 이 배치의 작업 보기" });
  expect(screen.queryByRole("link", { name: "스케줄 추가" })).toBeNull();
  expect(screen.queryByRole("link", { name: /^반복 실행/ })).toBeNull();
  unmount();
  renderFx(batch({ status: "Completed", operation: "bogus", schedule: null }));
  await screen.findByRole("link", { name: "전체 작업에서 이 배치의 작업 보기" });
  expect(screen.queryByRole("link", { name: "스케줄 추가" })).toBeNull();
});

test("배치 삭제 확인 창: 스케줄이 있으면 스케줄·실행 기록·보존 회차 기록도 함께 지워진다고 말한다, 없으면 말하지 않는다", async () => {
  const { unmount } = renderFx(batch({ status: "Completed", operation: "scan", schedule: SCHED }));
  await userEvent.click(await screen.findByRole("button", { name: "배치 삭제" }));
  expect(within(await screen.findByRole("dialog", { name: "배치 삭제" }))
    .getByText("이 배치의 스케줄(매일 02:00 (KST) · 사용 중)과 실행 기록·보존 회차 기록도 함께 삭제됩니다(감사 기록은 남습니다)."))
    .toBeInTheDocument();
  unmount();
  renderFx(batch({ status: "Completed", operation: "scan", schedule: null }));
  await userEvent.click(await screen.findByRole("button", { name: "배치 삭제" }));
  const dlg = await screen.findByRole("dialog", { name: "배치 삭제" });
  expect(within(dlg).queryByText(/이 배치의 스케줄/)).toBeNull();
});

test("반복 스케줄이 켜진 진행 중 배치의 취소: 이번 회차만 멈춘다고 말한다(버튼 title + 한 줄) — 꺼진 스케줄은 말하지 않는다", async () => {
  const note = "이번 회차만 취소합니다 — 다음 예정 시각에 다시 실행됩니다. 반복을 멈추려면 스케줄을 끄세요.";
  const { unmount } = renderFx(batch({ status: "Running", operation: "scan", schedule: SCHED }));
  const cancel = await screen.findByRole("button", { name: "취소" });
  expect(cancel).toHaveAttribute("title", note);
  expect(screen.getByText(`취소는 ${note}`)).toBeInTheDocument();
  unmount();
  renderFx(batch({ status: "Running", operation: "scan", schedule: { ...SCHED, enabled: false, next_run_at: null } }));
  expect(await screen.findByRole("button", { name: "취소" })).not.toHaveAttribute("title");
  expect(screen.queryByText(`취소는 ${note}`)).toBeNull();
});
