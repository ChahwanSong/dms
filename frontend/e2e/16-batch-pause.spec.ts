import fs from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { STORAGE_NAME } from "./harness/env";
import { apiLogin } from "./helpers/session";

// E17 — 배치 일시중단·재시작(dms-k8s 21-batch-pause.spec.ts 의 dms-ssc 이식, 2026-12-12 사용자 요청 「배치 일시중단 기능 - 기존 진행되고 있던 것들은 끄고 (표시는 stopped) 재시작 버튼
// 눌리면 stopped 잡들은 처음부터 다시 시작할것. 일시정지된 상태에서 취소되면 일괄취소 및 상태변경」). 단위 테스트가 못 보는 것을 여기서
// 본다: 실 서버·실 오케스트레이터·실 스테퍼로 rm 배치가 확인 대기까지 간 뒤
//   ① 「일시중단」 → Paused, 항목 Stopped, 끈 작업은 목록·상세에서 「Stopped」(취소로 읽히지 않는다), 파일은 그대로
//   ② 「재시작」 → 새 작업이 **미리보기부터** 다시 돌아 확인 대기에 멈춘다(받은 적 없는 확인으로 지우지 않는다) → 「배치 확인」 → 실제 삭제
//   ③ 일시중단된 배치의 「취소」 → 항목이 한꺼번에 Cancelled, 배치 Cancelled, 파일은 그대로
// 확인 대기를 쓰는 이유: 하네스의 scan·sync 는 즉시 성공하는 stub 이라 「도는 중」을 붙잡아 둘 수 없다 -- 사람을 기다리는 rm 자식이
// 결정적인 「진행 중」이다(도는 vcjob·파드의 종료는 테스트베드 실증의 몫).
//
// 하네스 전제는 12·15 번 spec 과 같다(global-setup): e2e_controller.py 가 drm 의 preview·execution 만 가짜 drm 으로 실제로 돌리고,
// admin 은 특권 목록 안 세션이다 -- 자식은 배치 요청자(admin) 자격으로 root 다(ssc 의 LDAP 강등은 여기서 돌지 않는다).

interface BatchRow {
  status: string; preview_round?: number; status_counts?: Record<string, number>;
  pause?: { by: string; at: string } | null;
  items: { seq: number; status: string; request_id: string | null; reason_code: string | null }[];
}

async function batchOf(page: Page, bid: string): Promise<BatchRow> {
  const response = await page.request.get(`/api/admin/batches/${bid}`);
  expect(response.status(), await response.text()).toBe(200);
  return response.json();
}

async function waitStatus(page: Page, bid: string, status: string) {
  await expect.poll(async () => (await batchOf(page, bid)).status, {
    timeout: 60_000, intervals: [300], message: `배치 ${bid} 가 ${status} 가 되지 않았다 -- controller.log 를 보라`,
  }).toBe(status);
}

function storageDir(): string {
  const dir = process.env.DMS_E2E_STORAGE_DIR;
  if (!dir || !fs.existsSync(dir)) throw new Error(`DMS_E2E_STORAGE_DIR(${dir}) 가 없다 -- global-setup 이 내보내야 한다`);
  return dir;
}

function plant(root: string, rel: string) {
  const p = path.join(root, rel);
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, `e2e ${rel}\n`);
}

async function createRm(page: Page, base: string, dirs: string[]): Promise<string> {
  const response = await page.request.post("/api/admin/batches", {
    data: { operation: "rm", max_concurrency: 2, options: { recursive: true }, name: `pause-${base}`,
            items: dirs.map((d) => ({ storage: STORAGE_NAME, target: `${base}/${d}` })) },
  });
  expect(response.status(), await response.text()).toBe(202);
  return ((await response.json()) as { batch_id: string }).batch_id;
}

async function pause(page: Page) {
  await page.getByRole("button", { name: "일시중단", exact: true }).click();
  const dlg = page.getByRole("dialog", { name: "배치 일시중단" });
  await expect(dlg).toContainText("이미 복사·삭제된 것은 되돌리지 않습니다");
  await expect(dlg).toContainText("마친 미리보기와 받은 확인도 버려집니다");
  await dlg.getByRole("button", { name: "지금 멈추기" }).click();
  await expect(page.getByRole("status", { name: "배치 일시중단" })).toContainText("일시중단했습니다");
  await expect(page.getByRole("dialog")).toHaveCount(0);
}

test.describe("E17 — 배치 일시중단·재시작", () => {
  test.beforeEach(async ({ page }) => {
    await apiLogin(page);
  });

  test("일시중단 → 항목·작업 「Stopped」, 재시작 → 새 작업이 미리보기부터, 확인해야 지운다", async ({ page }) => {
    const root = storageDir();
    const base = `e17-${Date.now().toString(36)}`;
    for (const f of ["a/f1", "a/f2", "b/f3"]) plant(root, `${base}/${f}`);
    const bid = await createRm(page, base, ["a", "b"]);
    await waitStatus(page, bid, "PreviewReady");
    const first = (await batchOf(page, bid)).items.map((it) => it.request_id!);

    await page.goto(`/admin/batches/${bid}`);
    await pause(page);
    const stopped = await batchOf(page, bid);
    expect(stopped.status).toBe("Paused");
    expect(stopped.pause?.by).toBe("admin");
    expect(stopped.items.map((it) => [it.status, it.reason_code, it.request_id])).toEqual(
      first.map((rid) => ["Stopped", "stopped_by_batch_pause", rid]));
    // 화면: 머리 상태·항목 배지·배너의 수, 버튼은 「재시작」·「취소」만(「일시중단」·「배치 확인」 없음)
    await expect(page.getByRole("status", { name: "배치 일시중단" })).toContainText("멈춘 항목 2개 · 대기 항목 0개");
    await expect(page.getByRole("button", { name: "재시작", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "일시중단", exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "배치 확인" })).toHaveCount(0);
    await expect(page.locator("#batch-items").getByText("Stopped", { exact: true })).toHaveCount(2);

    // 끈 작업: 목록·상세 모두 「Stopped」 -- 「취소되었습니다」로 안내하지 않는다
    await page.goto(`/jobs?batch=${bid}`);
    await expect(page.locator("main table tbody").getByText("Stopped", { exact: true })).toHaveCount(2);
    await page.goto(`/jobs/${first[0]}`);
    await expect(page.getByText("Stopped", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("Cancelled", { exact: true })).toHaveCount(0);

    // 여러 틱이 지나도 아무도 굴리지 않는다
    await page.waitForTimeout(3_000);
    expect((await batchOf(page, bid)).items.map((it) => it.request_id)).toEqual(first);

    await page.goto(`/admin/batches/${bid}`);
    await page.getByRole("button", { name: "재시작", exact: true }).click();
    const dlg = page.getByRole("dialog", { name: "배치 재시작" });
    await expect(dlg).toContainText("멈춘 항목 2개는 처음부터, 대기 항목 0개는 이어서 실행합니다");
    await expect(dlg).toContainText("「배치 확인」을 다시 눌러야 삭제됩니다");
    await dlg.getByRole("button", { name: "다시 시작" }).click();
    await waitStatus(page, bid, "PreviewReady");
    const again = await batchOf(page, bid);
    const second = again.items.map((it) => it.request_id!);
    expect(second.filter((rid) => first.includes(rid)), "재시작이 끈 작업을 다시 썼다 -- 처음부터가 아니다").toEqual([]);
    expect(again.items.map((it) => it.status)).toEqual(["Materialized", "Materialized"]);
    expect(again.pause ?? null).toBeNull();
    for (const rel of ["a/f1", "b/f3"])
      expect(fs.existsSync(path.join(root, base, rel)), `확인 전에 ${rel} 이 지워졌다`).toBe(true);

    // 「배치 확인」을 다시 눌러야 지워진다
    await expect(page.getByRole("status", { name: "배치 일시중단" })).toHaveCount(0);
    await page.getByRole("button", { name: "배치 확인" }).click();
    const confirm = page.getByRole("dialog", { name: "배치 확인" });
    await confirm.getByLabel("되돌릴 수 없는 삭제임을 확인했습니다").check();
    await confirm.getByRole("button", { name: "삭제 실행 확인" }).click();
    await waitStatus(page, bid, "Completed");
    expect(fs.existsSync(path.join(root, base, "a")) || fs.existsSync(path.join(root, base, "b"))).toBe(false);
    // 먼저 끈 작업은 지금도 「Stopped」 다(새 작업이 이어 끝냈다)
    const reqs = await (await page.request.get(`/api/user/requests?batch_id=${bid}`)).json() as
      { request_id: string; state: string; stopped_by_pause?: boolean }[];
    expect(Object.fromEntries(reqs.map((r) => [r.request_id, [r.state, r.stopped_by_pause]]))).toEqual(
      Object.fromEntries([...first.map((rid) => [rid, ["Cancelled", true]]),
                          ...second.map((rid) => [rid, ["Succeeded", false]])]));
    fs.rmSync(path.join(root, base), { recursive: true, force: true });
  });

  test("일시중단된 배치를 취소하면 남은 항목이 한꺼번에 Cancelled — 파일은 그대로, 375 폭에서 넘치지 않는다", async ({ page }) => {
    const root = storageDir();
    const base = `e17c-${Date.now().toString(36)}`;
    for (const f of ["a/f1", "b/f2", "c/f3"]) plant(root, `${base}/${f}`);
    const bid = await createRm(page, base, ["a", "b", "c"]);
    await waitStatus(page, bid, "PreviewReady");
    await page.goto(`/admin/batches/${bid}`);
    await pause(page);

    await page.setViewportSize({ width: 375, height: 800 });
    const overflow = () => page.evaluate(() =>
      [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
    let [scroll, client] = await overflow();
    expect(scroll, `375 에서 일시중단된 배치가 가로로 넘친다(${scroll} > ${client})`).toBeLessThanOrEqual(client);
    // 취소는 늘 묻는다(바로 옆이 「재시작」이다)
    await page.getByRole("button", { name: "취소", exact: true }).click();
    const dlg = page.getByRole("dialog", { name: "배치 취소" });
    await expect(dlg).toContainText("멈춘 항목 3개와 대기 항목 0개를 모두 취소합니다");
    [scroll, client] = await overflow();
    expect(scroll, `취소 창을 연 375 에서 문서가 가로로 넘친다(${scroll} > ${client})`).toBeLessThanOrEqual(client);
    await dlg.getByRole("button", { name: "모두 취소" }).click();
    await waitStatus(page, bid, "Cancelled");
    const done = await batchOf(page, bid);
    expect(done.items.map((it) => [it.status, it.reason_code])).toEqual(
      Array.from({ length: 3 }, () => ["Cancelled", "cancelled_by_batch"]));
    await expect(page.getByRole("button", { name: "재시작", exact: true })).toHaveCount(0);
    // 배치를 취소했으면 그 작업들은 더는 「Stopped」 가 아니다(재시작할 수 없다)
    const reqs = await (await page.request.get(`/api/user/requests?batch_id=${bid}`)).json() as { stopped_by_pause?: boolean }[];
    expect(reqs.map((r) => r.stopped_by_pause)).toEqual([false, false, false]);
    for (const rel of ["a/f1", "b/f2", "c/f3"])
      expect(fs.existsSync(path.join(root, base, rel)), `취소했는데 ${rel} 이 지워졌다`).toBe(true);
    fs.rmSync(path.join(root, base), { recursive: true, force: true });
  });
});
