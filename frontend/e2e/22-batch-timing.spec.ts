import fs from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { STORAGE_NAME } from "./harness/env";
import { apiLogin } from "./helpers/session";

// E22 — 배치 「소요 시간」(2026-12-15 사용자 요청 「포탈에서 배치 작업이 얼마나 시간이 걸렸는지 요소별로 (프리뷰, 실제 수행, 등등) 보고
// 싶어. 진행중인 것도 배치항목을 클릭하면 얼마나 걸리고 있는지 보고싶어 … 사유는 접어놓고 펼칠수있게」). 단위 시험이 못 보는 것:
//   ① 실 컨트롤러가 남긴 전이로 단계가 실제로 잡히는가 -- 사람을 기다리는 rm 배치(결정적인 「진행 중」)에서 카드·항목이 살아 움직이고,
//      확인·실행 뒤 「실행」 단계가 생기며 멈춘다. 배치를 취소하면 취소 사유가 한 줄로 접혀 있고 눌러 펼친다.
//   ② 폭마다(1440·1280·1024·768·375·320) 문서가 넘치지 않고, 시간축 글자가 서로 겹치지 않는다(2026-12-15 화면 실측에서 겹쳤던 자리).

const card = (page: Page) => page.getByRole("region", { name: "소요 시간", exact: true });
const flow = (page: Page) => page.getByRole("region", { name: "단계별 흐름" });
const secs = (text: string): number => {
  const m = /^(?:(\d+)시간)?\s*(?:(\d+)분)?\s*(?:(\d+)초)?째?$/.exec(text.trim());
  if (!m) throw new Error(`시간 글자가 아니다: ${text}`);
  return Number(m[1] ?? 0) * 3600 + Number(m[2] ?? 0) * 60 + Number(m[3] ?? 0);
};

async function waitStatus(page: Page, bid: string, status: string) {
  await expect.poll(async () => ((await (await page.request.get(`/api/admin/batches/${bid}?view=summary`)).json()) as { status: string }).status,
    { timeout: 60_000, intervals: [300], message: `배치 ${bid} 가 ${status} 가 되지 않았다` }).toBe(status);
}
async function noOverflow(page: Page, what: string) {
  const [scroll, client] = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
  expect(scroll, `${what}: 문서가 가로로 넘친다(${scroll} > ${client})`).toBeLessThanOrEqual(client);
}

test.describe("E22 — 배치 소요 시간", () => {
  test.beforeEach(async ({ page }) => { await apiLogin(page); });

  test("기다리는 동안 1초마다 늘고, 확인·실행 뒤에는 단계별 시간이 남아 멈춘다 · 오래 걸린 항목으로 이동", async ({ page }) => {
    test.setTimeout(120_000);
    const root = process.env.DMS_E2E_STORAGE_DIR;
    if (!root || !fs.existsSync(root)) throw new Error(`DMS_E2E_STORAGE_DIR(${root}) 가 없다`);
    const base = `e22-${Date.now().toString(36)}`;
    for (const d of ["a", "b"]) {
      fs.mkdirSync(path.join(root, base, d), { recursive: true });
      fs.writeFileSync(path.join(root, base, d, "f"), "e22\n");
    }
    const created = await page.request.post("/api/admin/batches", { data: {
      operation: "rm", max_concurrency: 2, options: { recursive: true }, name: `timing-${base}`,
      items: ["a", "b"].map((d) => ({ storage: STORAGE_NAME, target: `${base}/${d}` })) } });
    expect(created.status(), await created.text()).toBe(202);
    const bid = ((await created.json()) as { batch_id: string }).batch_id;
    await waitStatus(page, bid, "PreviewReady");

    await page.goto(`/admin/batches/${bid}`);
    await expect(card(page)).toBeVisible();
    await expect(card(page)).toContainText("작업 2개 · 2개 진행 중");
    const waitRow = flow(page).getByRole("listitem").filter({ hasText: "확인·차례 대기" });
    const total = card(page).locator("p span").first();
    await expect(total).toHaveText(/째$/);
    const before = [secs(await total.innerText()), secs((await waitRow.locator("> span").nth(2).locator("> span").first().innerText()))];
    // 항목을 누르면 그 항목의 지금 단계와 걸린 시간
    const row = page.getByRole("button", { name: "항목 0 상세", exact: true });
    await row.click();
    const panel = page.locator("#batch-items").getByRole("list", { name: "단계별 소요 시간" });
    await expect(page.locator("#batch-items")).toContainText("지금 확인·차례 대기 중");
    await expect(panel).toContainText("미리보기");
    const itemWait = panel.getByRole("listitem").filter({ hasText: "확인·차례 대기" });
    const itemBefore = secs((await itemWait.innerText()).replace("확인·차례 대기", ""));
    await page.waitForTimeout(3_000);
    expect(secs(await total.innerText()), "전체 시간이 늘지 않았다").toBeGreaterThanOrEqual(before[0] + 2);
    expect(secs(await waitRow.locator("> span").nth(2).locator("> span").first().innerText())).toBeGreaterThanOrEqual(before[1] + 2);
    expect(secs((await itemWait.innerText()).replace("확인·차례 대기", "")), "항목 시간이 늘지 않았다").toBeGreaterThanOrEqual(itemBefore + 2);

    // 확인 → 실행 → 끝: 「실행」 단계가 생기고 시간이 멈춘다
    await page.getByRole("button", { name: "배치 확인" }).click();
    const dlg = page.getByRole("dialog", { name: "배치 확인" });
    await dlg.getByLabel("되돌릴 수 없는 삭제임을 확인했습니다").check();
    await dlg.getByRole("button", { name: "삭제 실행 확인" }).click();
    await expect.poll(async () => card(page).innerText(), { timeout: 60_000 }).not.toContain("진행 중");
    await expect(flow(page).getByRole("listitem").filter({ hasText: /^실행(?! )/ })).toBeVisible();
    await expect(page.locator("#batch-items")).not.toContainText("지금 ");
    await expect(panel).toContainText(/실행\d/);
    const end = await total.innerText();
    expect(end).not.toMatch(/째$/);
    await page.waitForTimeout(2_500);
    expect(await total.innerText(), "끝난 배치의 시간이 계속 늘었다").toBe(end);

    // 오래 걸린 항목을 누르면 거르기가 풀리고 그 항목이 펼쳐진다
    await page.getByRole("button", { name: "Succeeded 2", exact: true }).click();
    await expect(page).toHaveURL(/status=Succeeded/);
    const slow = page.getByRole("region", { name: "오래 걸린 항목" }).getByRole("button").first();
    const seq = /^항목 (\d+)/.exec((await slow.getAttribute("aria-label")) ?? "")![1];
    await slow.click();
    await expect(page).not.toHaveURL(/status=/);
    await expect(page.getByRole("button", { name: `항목 ${seq} 상세`, exact: true })).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByRole("button", { name: `항목 ${seq} 상세`, exact: true })).toBeFocused();
    fs.rmSync(path.join(root, base), { recursive: true, force: true });
  });

  test("취소 사유: 한 줄로 접혀 있고 누르면 사유가 펼쳐지며, 사유를 누르면 목록이 걸린다 · 끝난 배치는 시간이 멈춰 있다", async ({ page }) => {
    const base = `e22c-${Date.now().toString(36)}`;
    const root = process.env.DMS_E2E_STORAGE_DIR!;
    fs.mkdirSync(path.join(root, base, "a"), { recursive: true });
    const created = await page.request.post("/api/admin/batches", { data: {
      operation: "rm", max_concurrency: 1, options: { recursive: true }, name: `timing-${base}`,
      items: [{ storage: STORAGE_NAME, target: `${base}/a` }] } });
    expect(created.status(), await created.text()).toBe(202);
    const bid = ((await created.json()) as { batch_id: string }).batch_id;
    await waitStatus(page, bid, "PreviewReady");
    expect((await page.request.post(`/api/admin/batches/${bid}:cancel`)).status()).toBe(200);
    await waitStatus(page, bid, "Cancelled");
    await page.goto(`/admin/batches/${bid}`);
    const region = page.getByRole("region", { name: "취소 사유", exact: true });
    const line = region.getByRole("button", { expanded: false });
    await expect(line).toContainText("취소 1개");
    await expect(region.locator("button[aria-pressed]")).toHaveCount(0);
    await line.click();
    await region.locator("button[aria-pressed]").click();
    await expect(page).toHaveURL(/status=Cancelled&reason=cancelled_by_batch/);
    await expect(page.getByRole("button", { name: "항목 0 상세", exact: true })).toBeVisible();
    await expect(card(page)).toContainText("작업 1개");
    await expect(card(page)).not.toContainText("진행 중");
    fs.rmSync(path.join(root, base), { recursive: true, force: true });
  });

  test("폭마다 문서가 넘치지 않고 시간축 글자가 겹치지 않는다(긴 쉼·날 넘김·짧은 배치)", async ({ page }) => {
    test.setTimeout(120_000);
    const created = await page.request.post("/api/admin/batches", { data: {
      operation: "scan", max_concurrency: 1, options: {}, name: "timing-axis", items: [{ storage: STORAGE_NAME, target: "timing-axis" }] } });
    expect(created.status(), await created.text()).toBe(202);
    const bid = ((await created.json()) as { batch_id: string }).batch_id;
    const phase = (key: string, spans: [number, number][]) => {
      const wall = spans.reduce((a, [s, e]) => a + e - s, 0);
      return { key, count: 12_345, live: 0, unsplit: key === "execution" ? 7 : 0, wall_s: wall, sum_s: wall * 9, median_s: wall, max_s: wall, max_seq: 12_344, max_live: false, spans };
    };
    const shape = (pv: number, gap: number, run: number) => ({
      as_of: "2026-12-15T12:00:00Z", round: { seq: 0, started_at: "2026-12-13T22:41:07Z", via: null }, attempts: 12_345, retries: 3, live: 0,
      unknown: 0, started_at: "2026-12-13T22:41:07Z", ended_at: new Date(Date.parse("2026-12-13T22:41:07Z") + (pv + gap + run) * 1000).toISOString(),
      wall_s: pv + gap + run, span_s: pv + gap + run, wait_s: gap,
      phases: [phase("preflight", [[0, pv / 4]]), phase("preview", [[pv / 4, pv]]), phase("confirm", [[pv, pv + gap]]),
               phase("exec_preflight", [[pv + gap, pv + gap + 2]]), phase("execution", [[pv + gap + 2, pv + gap + run]])],
      slowest: [0, 1].map((i) => ({ seq: 12_000 + i, index: i, request_id: `r${i}`, live: false, unsplit: i === 1, work_s: run, total_s: run + gap,
        phases: { preflight: 3, preview: pv, execution: run }, payload: { storage: STORAGE_NAME, target: `very/${"long-directory-name/".repeat(12)}${i}` } })) });
    for (const [pv, gap, run] of [[180, 72_000, 300], [2400, 40, 2000], [12, 5, 21], [200_000, 100, 400_000]] as const) {
      await page.route(new RegExp(`/api/admin/batches/${bid}\\?view=timing`), (r) => r.fulfill({ json: shape(pv, gap, run) }));
      for (const width of [1440, 1280, 1024, 768, 375, 320]) {
        await page.setViewportSize({ width, height: 900 });
        await page.goto(`/admin/batches/${bid}`);
        await expect(flow(page)).toBeVisible();
        const what = `${width}px · ${pv}/${gap}/${run}s`;
        await noOverflow(page, what);
        // 축 글자 줄 = 흐름 구획의 마지막 aria-hidden 격자. 글자 상자가 서로 겹치지 않아야 한다.
        const boxes = await flow(page).locator(":scope > div[aria-hidden] > span.relative > span").evaluateAll((els) =>
          els.map((el) => { const b = el.getBoundingClientRect(); return [b.left, b.right, el.textContent ?? ""] as const; }));
        expect(boxes.length, what).toBeGreaterThanOrEqual(2);
        const sorted = [...boxes].sort((a, b) => a[0] - b[0]);
        for (let i = 1; i < sorted.length; i += 1) {
          expect(sorted[i][0], `${what}: 「${sorted[i - 1][2]}」와 「${sorted[i][2]}」가 겹친다`).toBeGreaterThanOrEqual(sorted[i - 1][1] + 2);
        }
        await page.getByRole("group", { name: "소요 시간 보기" }).getByRole("button", { name: "표로 보기" }).click();
        await expect(page.getByRole("table", { name: "단계별 소요 시간" })).toBeVisible();
        await noOverflow(page, `${what} 표`);
      }
      await page.unroute(new RegExp(`/api/admin/batches/${bid}\\?view=timing`));
    }
  });
});
