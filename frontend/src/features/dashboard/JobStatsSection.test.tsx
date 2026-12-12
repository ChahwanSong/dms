import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider, QueryClient } from "@tanstack/react-query";
import { setupServer } from "msw/node";
import { http, HttpResponse, delay } from "msw";
import { beforeAll, afterAll, afterEach, test, expect } from "vitest";
import { JobStatsSection, successRate, rateTone, humanSeconds, bucketLabel } from "./JobStatsSection";
import type { StateCount } from "../../lib/types";

const server = setupServer();
beforeAll(() => server.listen());
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

const STATS = {
  window_hours: 24, bucket: "hour",
  by_state: [
    { state: "Succeeded", count: 20 }, { state: "Failed", count: 8 },
    { state: "TimedOut", count: 2 }, { state: "Rejected", count: 9 },
    { state: "Cancelled", count: 3 }, { state: "PreviewExpired", count: 1 },
    { state: "Pending", count: 2 },
  ],
  // d192: 분해 행은 실패(Failed·TimedOut)·거부(Rejected)·취소·만료(Cancelled·PreviewExpired)를 따로 싣는다.
  by_tool: [{ tool: "dscan", count: 23, succeeded: 20, failed: 3, rejected: 0, cancelled: 0 }],
  by_storage: [{ storage: "cephfs-a", count: 30, succeeded: 18, failed: 8, rejected: 3, cancelled: 1 }],
  by_requester: [{ requester_id: "alice", count: 30, succeeded: 20, failed: 6, rejected: 2, cancelled: 2 }],
  failure_reasons: [{ reason_code: "execution_failed", count: 2 }],
  throughput: [{ bucket: "2026-08-09T01", count: 2 },
               { bucket: "2026-08-09T02", count: 1 }],
  duration_histogram: [
    { bucket: "<1m", count: 1 }, { bucket: "1-10m", count: 0 },
    { bucket: "10-60m", count: 1 }, { bucket: "1-6h", count: 0 },
    { bucket: "6-24h", count: 0 }, { bucket: ">24h", count: 0 }],
  submit_wait_histogram: [
    { bucket: "<10s", count: 2 }, { bucket: "10-30s", count: 1 },
    { bucket: "30-60s", count: 0 }, { bucket: "1-5m", count: 0 },
    { bucket: "5-30m", count: 0 }, { bucket: ">30m", count: 0 }],
  submit_wait_counted: 3, submit_wait_excluded: 1,
  sched_wait_histogram: [
    { bucket: "<10s", count: 1 }, { bucket: "10-30s", count: 1 },
    { bucket: "30-60s", count: 0 }, { bucket: "1-5m", count: 0 },
    { bucket: "5-30m", count: 0 }, { bucket: ">30m", count: 0 }],
  sched_wait_counted: 2, sched_wait_excluded: 4,
  exec_runtime_histogram: [
    { bucket: "<1m", count: 0 }, { bucket: "1-10m", count: 0 },
    { bucket: "10-60m", count: 1 }, { bucket: "1-6h", count: 0 },
    { bucket: "6-24h", count: 0 }, { bucket: ">24h", count: 0 }],
  exec_runtime_counted: 1, exec_runtime_excluded: 2,
  duration_summary: { mean_seconds: 800, p50_seconds: 42, p95_seconds: 1600 },
  exec_runtime_summary: { mean_seconds: 940, p50_seconds: 940, p95_seconds: 940 },
  plan_rejected: 3,
  plan_rejection_reasons: [
    { reason_code: "ldap_identity_not_found", count: 2 },
    { reason_code: "storage_missing", count: 1 }],
  sync_items_total: null, sync_bytes_total: null, rm_items_total: null,
};

function renderSection(stats: unknown = STATS) {
  server.use(http.get("/api/admin/metrics/jobs", () => HttpResponse.json(stats ?? STATS)));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}><JobStatsSection /></QueryClientProvider>);
}

test("성공률·처리량·분해 표·실패 사유를 그린다", async () => {
  renderSection();
  // 종단 43건 중 성공 20 = 47%
  expect(await screen.findByText(/47%/)).toBeInTheDocument();
  const chart = screen.getByRole("img", { name: "처리량" });
  expect(chart.querySelectorAll("[data-tip]")).toHaveLength(2);
  expect(screen.getByText("dscan")).toBeInTheDocument();
  expect(screen.getByText("cephfs-a")).toBeInTheDocument();
  expect(screen.getByText("alice")).toBeInTheDocument();
  // 사유 코드는 reasonText로 한글화된다(설계 §4.3)
  expect(screen.getByText("실행에 실패했습니다")).toBeInTheDocument();
});

test("처리 항목: 서버 합계가 NULL(아는 행 없음)이면 0 이 아니라 — 로 표기한다", async () => {
  renderSection();
  const tile = (await screen.findByText("처리 항목(실행 결과)")).parentElement!;
  expect(within(tile).getByText("sync 반영").nextElementSibling).toHaveTextContent(/^— 항목 · —$/);
  expect(within(tile).getByText("rm 삭제").nextElementSibling).toHaveTextContent(/^— 항목$/);
});

test("처리 항목: sync 반영 항목·크기와 rm 삭제 항목을 따로 보이고, 실패·중단 실행의 부분 처리가 들어 있다고 말한다", async () => {
  // d192: 예전 files_total 은 sync 항목과 rm 삭제 수를 한 숫자로 섞었다 -- 연산별 키(sync_items_total 등)를 따로 그린다.
  renderSection({ ...STATS, sync_items_total: 12345, sync_bytes_total: 3 * 1024 ** 3, rm_items_total: 0 });
  const tile = (await screen.findByText("처리 항목(실행 결과)")).parentElement!;
  expect(within(tile).getByText("sync 반영").nextElementSibling).toHaveTextContent(/^12,345 항목 · 3\.0 GiB$/);
  // 0 은 정상값(지운 것이 없었다) -- 「—」로 뭉개지 않는다(null≠0).
  expect(within(tile).getByText("rm 삭제").nextElementSibling).toHaveTextContent(/^0 항목$/);
  expect(tile).toHaveTextContent("실패·중단된 실행의 부분 처리 포함 · scan 제외");
  expect(screen.queryByText("처리 항목/바이트")).toBeNull();       // 섞인 옛 타일은 없다
});

test("분해 표: 성공·실패·거부·취소·만료 열 -- 옛 서버(거부·취소 없음)는 0 이 아니라 —", async () => {
  renderSection({ ...STATS,
    by_tool: [{ tool: "nsync", count: 5, succeeded: 1, failed: 2 }] });    // 옛 서버: rejected·cancelled 없음
  await waitFor(() => expect(screen.queryByText("불러오는 중…")).toBeNull());
  const storageBox = screen.getByText("스토리지별").closest("div")!;
  expect(within(storageBox).getAllByRole("columnheader").map((th) => th.textContent))
    .toEqual(["이름", "총", "성공", "실패", "거부", "취소·만료"]);
  const storageRow = within(storageBox).getByText("cephfs-a").closest("tr")!;
  expect([...storageRow.querySelectorAll("td")].map((td) => td.textContent)).toEqual(["cephfs-a", "30", "18", "8", "3", "1"]);
  const toolRow = within(screen.getByText("도구별").closest("div")!).getByText("nsync").closest("tr")!;
  expect([...toolRow.querySelectorAll("td")].map((td) => td.textContent)).toEqual(["nsync", "5", "1", "2", "—", "—"]);
  // 열의 뜻은 구획 캡션이 말한다(대시보드 KPI 「실패(24h)」와 같은 Failed·TimedOut)
  expect(screen.getByText(/실패 = Failed·TimedOut, 거부 = Rejected, 취소·만료 = Cancelled·PreviewExpired\(배치 일시중단으로 멈춘 작업 포함/)).toBeInTheDocument();
});

test("응답이 비배열이어도 죽지 않는다", async () => {
  renderSection({ by_state: null });
  expect(await screen.findByText("잡 통계")).toBeInTheDocument();
});

test("by_state 가 비배열 truthy(\"oops\")여도 죽지 않는다 -- asArray 의 구분 사례", async () => {
  renderSection({ by_state: "oops" });
  // 헤더 "잡 통계"는 로딩 첫 렌더에도 그려져 즉시 단언은 데이터 착지 전에
  // 초록으로 끝난다(뮤테이션 실측: `?? []` 구현도 통과) -- 로딩 문구 소거를
  // 기다려 관찰 창을 착지 뒤로 민다. 크래시하면 트리째 언마운트라 헤더도 사라진다.
  await waitFor(() => expect(screen.queryByText("불러오는 중…")).toBeNull());
  expect(screen.getByText("잡 통계")).toBeInTheDocument();
});

test("성공률은 큰 % 숫자와 성공/비성공 스택 바로 그린다", async () => {
  renderSection();
  const pct = await screen.findByText("47%");
  // 47% 는 절반 미만 -- bad 톤(임계: ≥80 ok, ≥50 busy, 미만 bad)
  expect(pct.className).toContain("text-bad");
  const bar = screen.getByRole("img", { name: "성공률" });
  const segs = bar.querySelectorAll("[title]");
  expect(segs).toHaveLength(2);
  // 세그먼트 폭 = 실제 비율(20/43 = 46.51%) -- 반올림된 47% 표기와 별개로
  // 바 기하는 원비율을 유지한다
  expect((segs[0] as HTMLElement).style.width).toBe("46.51%");
  expect(segs[0].getAttribute("title")).toBe("성공 20");
  expect(segs[1].getAttribute("title")).toBe("비성공 23");
  expect(screen.getByText(/성공 20 \/ 종단 43/)).toBeInTheDocument();
});

test("종단 잡이 없으면 0%/100% 로 뭉개지 않고 명시한다", async () => {
  renderSection({ ...STATS, by_state: [{ state: "Pending", count: 2 }] });
  expect(await screen.findByText(/종단 잡 없음/)).toBeInTheDocument();
});

test("successRate 문자열 계약 유지(기존 소비자 호환)", () => {
  const byState = [
    { state: "Succeeded", count: 1 }, { state: "Failed", count: 1 },
  ] as StateCount[];
  expect(successRate(byState)).toBe("50% (1/2)");
  expect(successRate([])).toBe("—");
});

test("rateTone 임계: 80 이상 ok, 50 이상 busy, 미만 bad", () => {
  expect(rateTone(80)).toBe("text-ok");
  expect(rateTone(79)).toBe("text-busy");
  expect(rateTone(50)).toBe("text-busy");
  expect(rateTone(49)).toBe("text-bad");
});

test("제출 대기 분포와 집계/제외 건수를 보여준다", async () => {
  renderSection();
  const chart = await screen.findByRole("img", { name: "제출 대기 분포" });
  expect(chart.querySelectorAll("[data-tip]")).toHaveLength(6);
  // 제외 건수를 숨기지 않는다(설계 §3) + 전체 수명과의 포함 관계 명시(설계 §2.4)
  expect(screen.getByText(/집계 3건 · 제외\(기록 없음\) 1건/)).toBeInTheDocument();
  expect(screen.getByText(/전체 수명 분포는 이 대기를 포함/)).toBeInTheDocument();
});

test("「수행시간」이 「전체 수명」으로 개명되고 실행시간 분포가 나란히 나온다", async () => {
  renderSection();
  // 라벨 정직화(슬라이스 31): created_at→updated_at 는 실행이 아니라 수명이다.
  // 옛 라벨 「수행시간」이 화면 어디에도 남으면 안 된다 -- 두 이름이 공존하면
  // 어느 쪽이 "진짜 실행"인지 화면이 거짓말한다.
  const life = await screen.findByRole("img", { name: "전체 수명 분포" });
  expect(life.querySelectorAll("[data-tip]")).toHaveLength(6);
  expect(screen.queryByText(/수행시간/)).toBeNull();
  // 포함 관계 캡션: 전체 수명 ⊇ (제출·확인·스케줄 대기 + 실행)
  expect(screen.getByText(/제출·확인\(사람\)·스케줄 대기를 모두 포함/)).toBeInTheDocument();
  expect(screen.getByText(/실행시간 분포가 순수 실행 구간/)).toBeInTheDocument();
  // 실행시간 분포(파생 계산): 집계/제외 캡션 + 근사 오차 명시 -- sched_wait
  // 캡션 관례 그대로(제외 건수가 보여야 앵커 없는 과거 잡의 공백이 숨지 않는다).
  const chart = screen.getByRole("img", { name: "실행시간 분포" });
  expect(chart.querySelectorAll("[data-tip]")).toHaveLength(6);
  expect(screen.getByText(
    /집계 1건 · 제외\(앵커 없음·한 틱 완료·실행 미도달\) 2건/)).toBeInTheDocument();
  expect(screen.getByText(/첫 RUNNING 관측→종단의 근사/)).toBeInTheDocument();
});

test("숫자 요약: 전체 수명·실행시간의 평균/중앙값/p95 를 사람이 읽는 단위로", async () => {
  renderSection();
  // 헤딩 "숫자 요약"은 로딩 첫 렌더에도 그려진다(그리드는 d 없이 렌더) --
  // 즉시 findByText 로 잡으면 데이터 착지 전의 "—" 를 본다. 로딩 문구 소거를
  // 기다려 관찰 창을 착지 뒤로 민다(by_state 비배열 테스트의 선례).
  await waitFor(() => expect(screen.queryByText("불러오는 중…")).toBeNull());
  const block = screen.getByText("숫자 요약").closest("div")!;
  // 행 라벨은 분포 제목("… 분포")과 다른 정확 일치 텍스트 -- 두 구간이 구분된다.
  expect(within(block).getByText("전체 수명")).toBeInTheDocument();
  expect(within(block).getByText("실행시간")).toBeInTheDocument();
  // duration_summary: 800s→13.3m, 42s, 1600s→26.7m
  expect(within(block).getByText("13.3m")).toBeInTheDocument();
  expect(within(block).getByText("42s")).toBeInTheDocument();
  expect(within(block).getByText("26.7m")).toBeInTheDocument();
  // exec_runtime_summary: 표본 1개라 평균=중앙값=p95 = 940s→15.7m
  expect(within(block).getAllByText("15.7m")).toHaveLength(3);
});

test("요약 표본이 없으면(null) 0 으로 뭉개지 않고 — 로 표기한다", async () => {
  renderSection({ ...STATS, duration_summary: null, exec_runtime_summary: null });
  // 로딩 중 렌더도 "—" 라 즉시 단언은 헛초록이 된다 -- 착지 뒤를 관찰한다.
  await waitFor(() => expect(screen.queryByText("불러오는 중…")).toBeNull());
  const block = screen.getByText("숫자 요약").closest("div")!;
  // 2행 × 3열(평균/중앙값/p95) 전부 "—" -- null(표본 없음) ≠ 0(즉시 종료).
  expect(within(block).getAllByText("—")).toHaveLength(6);
});

test("humanSeconds: 초→사람 단위, null 은 —(0 은 정상값 0s)", () => {
  expect(humanSeconds(null)).toBe("—");
  expect(humanSeconds(0)).toBe("0s");
  expect(humanSeconds(42)).toBe("42s");
  expect(humanSeconds(90)).toBe("1.5m");
  expect(humanSeconds(3600)).toBe("1h");      // 후행 .0 은 소음 -- 떨군다
  expect(humanSeconds(4320)).toBe("1.2h");
  expect(humanSeconds(172800)).toBe("2d");
});

test("계획 거부 사유 상위 표가 실패 사유와 분리돼 나오고 캡션이 구간을 정직화한다", async () => {
  renderSection();
  expect(await screen.findByText("계획 거부 사유 상위")).toBeInTheDocument();
  // 실패·거부 사유 상위(잡 실패·점검 거부 -- d192 서버가 취소·만료를 뺀다)와 한 화면에 공존하되 다른 표다 -- 섞으면 라벨 거짓말.
  expect(screen.getByText("실패·거부 사유 상위")).toBeInTheDocument();
  // 사유는 reasonText 매핑 재사용(실패 사유 표와 같은 한글화)
  expect(screen.getByText(/^이전 버전\(LDAP 신원\)에서 기록된 사유입니다 — 그때 LDAP 에서 실행 신원 계정을 찾지 못했습니다/)).toBeInTheDocument();
  expect(screen.getByText("등록되지 않은 스토리지입니다")).toBeInTheDocument();
  // 캡션 정직화: 계획 거부는 data_jobs 가 없어 잡 통계 밖 -- 이 표가 그 구간이다.
  expect(screen.getByText(/계획 거부 3건/)).toBeInTheDocument();
  expect(screen.getByText(/계획 단계 거부는 잡이 되지 못해 잡 통계 밖/)).toBeInTheDocument();
});

test("계획 거부 사유가 없으면 표를 내지 않는다", async () => {
  renderSection({ ...STATS, plan_rejected: 0, plan_rejection_reasons: [] });
  await waitFor(() => expect(screen.queryByText("불러오는 중…")).toBeNull());
  expect(screen.queryByText("계획 거부 사유 상위")).toBeNull();
});

test("스케줄 대기(Volcano) 분포가 제출 대기와 구분돼 나온다", async () => {
  renderSection();
  const chart = await screen.findByRole("img", { name: "스케줄 대기(Volcano) 분포" });
  expect(chart.querySelectorAll("[data-tip]")).toHaveLength(6);
  // 두 대기의 라벨이 한 화면에서 구분된다 -- getByText 는 유일 매치를 강제하므로
  // 라벨이 같은 문자열로 뭉치면 여기서 터진다(설계 §3: 「제출 대기」 옆에
  // 나란히, 서로 다른 이름으로 -- 슬라이스 17 이 queue_wait 라벨을 정정한 교훈).
  expect(screen.getByText("제출 대기 분포")).toBeInTheDocument();
  expect(screen.getByText("스케줄 대기(Volcano) 분포")).toBeInTheDocument();
  // 집계/제외 캡션(설계 §2.5: 백필이 없으므로 도입 직후 "제외 N건"이 정상 표시
  // -- 숨으면 "데이터 없음"처럼 보인다) + 근사 오차 명시(설계 §2.2).
  expect(screen.getByText(/집계 2건 · 제외\(기록 없음\) 4건/)).toBeInTheDocument();
  expect(screen.getByText(/Volcano 큐 대기의 근사/)).toBeInTheDocument();
});

// ---- 2026-09-30 사용자 보고: "내용별 구분이 안 돼 헷갈리고 테이블 boundary 도 없어 보인다" ----

test("내용별 구획(처리량·소요 시간 / 대기 시간 / 분해 / 사유)으로 나뉘고 각 블록이 테두리 박스다", async () => {
  renderSection();
  await waitFor(() => expect(screen.queryByText("불러오는 중…")).toBeNull());
  for (const group of ["처리량 · 소요 시간", "대기 시간", "분해", "사유"])
    expect(screen.getByRole("region", { name: group })).toBeInTheDocument();
  // 두 대기 분포는 "대기 시간" 구획 안에, 처리량은 "처리량 · 소요 시간" 구획 안에 있다.
  const waits = screen.getByRole("region", { name: "대기 시간" });
  expect(within(waits).getByText("제출 대기 분포")).toBeInTheDocument();
  expect(within(waits).getByText("스케줄 대기(Volcano) 분포")).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "처리량 · 소요 시간" }))
    .getByRole("img", { name: "처리량" })).toBeInTheDocument();
  // 블록 = 테두리 박스, 표 = 테두리(boxed) -- 경계가 보인다.
  const toolBox = screen.getByText("도구별").closest("div")!;
  expect(toolBox.className).toMatch(/\bborder\b/);
  expect(within(toolBox).getByRole("table").parentElement!.className).toMatch(/\bborder\b/);
});

test("요약 타일: 성공률·상태별 잡 수·처리 항목·계획 거부가 맨 위에 모인다", async () => {
  renderSection();
  await waitFor(() => expect(screen.queryByText("불러오는 중…")).toBeNull());
  expect(screen.getByText("상태별 잡 수")).toBeInTheDocument();
  expect(screen.getByText("처리 항목(실행 결과)")).toBeInTheDocument();
  expect(screen.getByText("계획 거부")).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "성공률" })).toBeInTheDocument();
});

// ---- 2026-11-11 전수조사 수정 ----

test("처리량 시간 버킷 라벨은 KST 벽시계다(UTC 01시 = 「10시」), 일 버킷은 서버가 접은 KST 날짜 그대로", async () => {
  // 예전엔 UTC 버킷 글자를 잘라 KST 10:15 에 낸 잡이 「01시」 막대에 보였다(다른 화면은 KST).
  expect(bucketLabel("2026-08-09T01", "hour")).toBe("10시");
  expect(bucketLabel("2026-08-09T15", "hour")).toBe("00시");       // KST 다음날 0시
  expect(bucketLabel("2026-08-10", "day")).toBe("08-10");
  expect(bucketLabel("oops", "hour")).toBe("oops");                // 모양을 모르면 지어내지 않는다
  renderSection();
  const chart = await screen.findByRole("img", { name: "처리량" });
  expect([...chart.querySelectorAll("[data-tip]")].map((el) => el.getAttribute("data-tip")))
    .toEqual(["10시: 2", "11시: 1"]);
});

test("첫 조회가 실패하면 오류를 말하고 「집계된 잡 없음」·「집계 0건」을 정상값처럼 그리지 않는다", async () => {
  server.use(http.get("/api/admin/metrics/jobs", () => HttpResponse.json({ detail: "boom" }, { status: 500 })));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><JobStatsSection /></QueryClientProvider>);
  expect(await screen.findByText(/^잡 통계를 불러오지 못했습니다 — /)).toBeInTheDocument();
  expect(screen.queryByText("집계된 잡 없음")).toBeNull();
  expect(screen.queryByText("해당 기간 잡 없음")).toBeNull();
  expect(screen.queryByText(/집계 0건/)).toBeNull();
  expect(screen.queryByRole("region", { name: "처리량 · 소요 시간" })).toBeNull();
});

test("기간을 바꾸는 동안 앞 기간 값을 두고 「불러오는 중…」을 함께 낸다 -- 0 으로 깜빡이지 않는다", async () => {
  let calls = 0;
  server.use(http.get("/api/admin/metrics/jobs", async ({ request }) => {
    calls += 1;
    const w = Number(new URL(request.url).searchParams.get("window"));
    if (w === 168) await delay(80);
    return HttpResponse.json({ ...STATS, window_hours: w, bucket: w > 48 ? "day" : "hour" });
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><JobStatsSection /></QueryClientProvider>);
  await screen.findByText("47%");
  await userEvent.click(screen.getByRole("button", { name: "7d" }));
  expect(await screen.findByText("불러오는 중…")).toBeInTheDocument();
  expect(screen.getByText("47%")).toBeInTheDocument();             // 앞 기간 값이 남는다
  expect(screen.queryByText("집계된 잡 없음")).toBeNull();
  expect(screen.queryByText(/보존 기간/)).toBeNull();             // 앞 기간 window_hours(24)로 클램프를 알리지 않는다
  await waitFor(() => expect(screen.queryByText("불러오는 중…")).toBeNull());
  expect(calls).toBeGreaterThanOrEqual(2);
});

test("서버가 창을 보존 기간으로 접었으면(window_hours < 고른 값) 한 줄로 알린다", async () => {
  // DMS_AGENT_REPORT_RETENTION_DAYS=3 인 사이트: 「7d」를 눌러도 서버는 72h 만 집계한다.
  server.use(http.get("/api/admin/metrics/jobs", ({ request }) => {
    const w = Number(new URL(request.url).searchParams.get("window"));
    return HttpResponse.json({ ...STATS, window_hours: Math.min(w, 72), bucket: w > 48 ? "day" : "hour" });
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><JobStatsSection /></QueryClientProvider>);
  await screen.findByText("47%");
  expect(screen.queryByText(/보존 기간/)).toBeNull();             // 24h 는 접히지 않았다
  await userEvent.click(screen.getByRole("button", { name: "7d" }));
  expect(await screen.findByText(/최근 72시간만 보여 줍니다/)).toBeInTheDocument();
});

test("처리 항목: 1 MiB 미만도 KiB 로 접는다(원시 「524288 B」 아님)", async () => {
  renderSection({ ...STATS, sync_items_total: 3, sync_bytes_total: 512000, rm_items_total: 0 });
  const tile = (await screen.findByText("처리 항목(실행 결과)")).parentElement!;
  expect(within(tile).getByText("sync 반영").nextElementSibling).toHaveTextContent(/^3 항목 · 500\.0 KiB$/);
});

test("기간 안내는 위치(「오른쪽」)에 기대지 않는다 -- 좁은 폭에선 기간 선택이 아래로 내려간다", async () => {
  renderSection();
  expect(await screen.findByText(/기간 버튼\(1h·6h·24h·7d\)으로 바꿉니다/)).toBeInTheDocument();
  expect(screen.queryByText(/오른쪽에서/)).toBeNull();
});
