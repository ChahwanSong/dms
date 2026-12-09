import fs from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { STORAGE_NAME } from "./harness/env";
import { apiLogin } from "./helpers/session";
import { chooseOperation, pickStorageCard, wizardNext } from "./helpers/wizard";

// E16 — 배치 미리보기 생략(2026-12-08 dms-k8s 20-batch-skip-preview.spec.ts, 2026-12-09 dms-ssc 이식). 단위 테스트가 못 보는 것을 여기서
// 본다: 생성 화면의 자식 토글 「미리보기도 건너뛰기」 → 실 서버 저장(skip_preview_by, ssc 는 켤 때의 스토리지 경로 바인딩까지) → **실
// 오케스트레이터가 Previewing 에서 Running 으로 넘기고**(PreviewReady·「배치 확인」 없음) → **실 스테퍼가 사전 점검 직후 원자 승인으로
// Executing**(미리보기 없음 -- 전이에 PreviewRunning·ConfirmPending 이 없고 잡에 skip_preview_grant) → 실행 직전 재점검 → 실행 →
// Completed. rm 은 하네스 스토리지의 그 경로가 실제로 지워진다(미리보기 없이 실행만 실제로 돈다).
//
// 하네스 전제(global-setup): 컨트롤러 진입점은 e2e_controller.py(dms-k8s 와 바이트 동일) — drm 의 preview·execution 만 가짜 drm 으로
// 실제로 돌리고 scan·sync·preflight·exec_preflight 는 stub 이 성공시킨다. 오케스트레이터·스테퍼 1초 틱, admin 은 특권 목록 안(배치
// 생성의 3중 게이트 · 생략 승인의 켠 사람 자격 · ssc 의 배치 요청자 자격 + 세션 -- 배치는 apiLogin 세션으로 만든다).

interface BatchRow {
  status: string; operation: string; preview_round?: number;
  auto_confirm?: boolean; auto_confirm_by?: string | null; skip_preview?: boolean; skip_preview_by?: string | null;
  skip_preview_hold?: string | null;
  items: { seq: number; status: string; request_id: string | null; files_count: number | null }[];
}
interface JobRow {
  state: string; transitions: { from_state: string | null; to_state: string }[];
  skip_preview_grant?: { batch_id?: string; by?: string; round_seq?: number } | null;
  phase_refs?: Record<string, string> | null;
}

async function batchOf(page: Page, bid: string): Promise<BatchRow> {
  const response = await page.request.get(`/api/admin/batches/${bid}`);
  expect(response.status(), await response.text()).toBe(200);
  return response.json();
}

async function jobsOf(page: Page, rid: string): Promise<JobRow[]> {
  const response = await page.request.get(`/api/user/requests/${rid}/jobs`);
  expect(response.status(), await response.text()).toBe(200);
  return response.json();
}

// 끝날 때까지 배치 상태를 짧은 간격으로 읽어 본 상태를 모두 모은다 -- 「PreviewReady 를 한 번도 보지 않았다」를 단언하려고.
async function pollToTerminal(page: Page, bid: string, seen: Set<string>): Promise<string> {
  const deadline = Date.now() + 60_000;
  for (;;) {
    const st = (await batchOf(page, bid)).status;
    seen.add(st);
    if (st === "Completed" || st === "Cancelled") return st;
    if (Date.now() > deadline) throw new Error(`배치 ${bid} 가 60s 안에 끝나지 않았다(본 상태 ${[...seen].join(",")}) -- controller.log 를 보라`);
    await page.waitForTimeout(250);
  }
}

// 자식 잡이 미리보기·컨펌을 거치지 않고 생략 승인으로 실행됐다.
async function expectSkippedChild(page: Page, rid: string) {
  const jobs = await jobsOf(page, rid);
  expect(jobs, `요청 ${rid} 의 잡 수`).toHaveLength(1);
  const j = jobs[0];
  expect(j.state).toBe("Succeeded");
  const states = j.transitions.map((t) => t.to_state);
  expect(states, `잡 전이 ${states.join(" → ")}`).not.toContain("PreviewRunning");
  expect(states).not.toContain("ConfirmPending");
  expect(j.transitions.some((t) => t.from_state === "Preflight" && t.to_state === "Executing"),
         `Preflight → Executing 전이가 없다: ${states.join(" → ")}`).toBe(true);
  expect(j.skip_preview_grant?.by).toBe("admin");
  expect(j.phase_refs ?? {}).not.toHaveProperty("preview");
}

// 지울 트리를 하네스 스토리지에 심는다. 하네스가 알려 준 실디렉터리가 없으면 실패다(skip 은 「안 봤다」를 초록으로 숨긴다).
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

test.describe("E16 — 배치 미리보기 생략", () => {
  test.beforeEach(async ({ page }) => {
    await apiLogin(page);
  });

  test("sync: 「미리보기도 건너뛰기」를 켠 배치는 PreviewReady 를 한 번도 거치지 않고 끝나고, 작업 상세에 「사전 점검(미리보기 생략)」·「미리보기·컨펌 생략」", async ({ page }) => {
    const stamp = Date.now().toString(36);
    // ① sync → ② 소스·목적지 → ③ 1행 → ④ 자동 실행 + 미리보기도 건너뛰기(비파괴 sync 는 동의 없음) → ⑤ 「배치 생성」.
    await page.goto("/admin/batches/new");
    await chooseOperation(page, "sync");
    await wizardNext(page, "스토리지");
    await pickStorageCard(page, "소스 스토리지", STORAGE_NAME);
    await pickStorageCard(page, "목적지 스토리지", STORAGE_NAME);
    await wizardNext(page, "항목");
    await page.getByLabel("1행 소스").fill(`skip-src-${stamp}`);
    await page.getByLabel("1행 목적지").fill(`skip-dst-${stamp}`);
    await wizardNext(page, "옵션·실행 제어");
    await expect(page.getByLabel("미리보기도 건너뛰기", { exact: true })).toHaveCount(0);   // 부모가 꺼져 있으면 없다
    await page.getByLabel("미리보기 후 자동 실행", { exact: true }).check();
    const skip = page.getByLabel("미리보기도 건너뛰기", { exact: true });
    await expect(skip).not.toBeChecked();                                                 // 기본 꺼짐
    await skip.check();
    await expect(page.getByRole("note", { name: "미리보기 없는 삭제 경고", exact: true })).toHaveCount(0);
    // ssc: 생략은 켜는 순간의 스토리지 경로에 묶인다는 안내
    await expect(page.getByText(/생략은 켜는 순간의 스토리지 경로에 묶입니다/)).toBeVisible();
    await wizardNext(page, "이름·검토");
    await expect(page.getByRole("note", { name: "미리보기 생략 경고", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "배치 생성", exact: true }).click();
    await page.waitForURL(/\/admin\/batches\/[0-9a-f]{32}$/);
    const bid = page.url().split("/").pop()!;
    const created = await batchOf(page, bid);
    expect(created).toMatchObject({ auto_confirm: true, auto_confirm_by: "admin", skip_preview: true, skip_preview_by: "admin" });
    await expect(page.getByText("미리보기 생략 (켠 사람 admin)", { exact: true })).toBeVisible();

    const seen = new Set<string>();
    expect(await pollToTerminal(page, bid, seen)).toBe("Completed");
    expect([...seen], "생략 배치가 확인 대기(PreviewReady)를 거쳤다").not.toContain("PreviewReady");
    const done = await batchOf(page, bid);
    expect(done.preview_round ?? 0, "확인 회차가 올랐다 -- 미리보기 경로로 물러섰다").toBe(0);
    expect(done.items.map((it) => it.status)).toEqual(["Succeeded"]);
    const rid = done.items[0].request_id!;
    await expectSkippedChild(page, rid);

    // 작업 상세: 구획 ① 머리는 「사전 점검(미리보기 생략)」, 미리보기·컨펌 단계는 「생략(배치 설정)」, 관문 줄은 배치 승인(켠 사람)을 말한다.
    await page.goto(`/jobs/${rid}`);
    await expect(page.getByText(/^미리보기·컨펌 생략\(배치 설정\) — 배치 승인: admin/)).toBeVisible();
    await expect(page.getByRole("heading", { name: "사전 점검(미리보기 생략)", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "사전 점검·미리보기", exact: true })).toHaveCount(0);
  });

  test("rm: 동의 없이는 넘어갈 수 없고(서버도 422), 동의하면 미리보기 없이 그 경로만 실제로 지운다 -- 실행 설정 창의 자식 체크(375)", async ({ page }) => {
    const root = storageDir();
    const base = `e15-${Date.now().toString(36)}`;
    // a = 디렉터리 + 파일 2 = 3, keep 은 목록 밖(남아야 한다)
    for (const f of ["a/f1", "a/f2", "keep/f3"]) plant(root, `${base}/${f}`);

    // 서버도 동의를 본다: 생략 동의 없이 → batch_skip_preview_ack_required, 「되돌릴 수 없음」 없이 → batch_rm_auto_confirm_ack_required.
    const body = { operation: "rm", max_concurrency: 1, options: { recursive: true }, name: `rm-skip-api-${base}`,
                   items: [{ storage: STORAGE_NAME, target: `${base}/a` }], auto_confirm: true, skip_preview: true };
    const noSkipAck = await page.request.post("/api/admin/batches", { data: { ...body, acknowledge_irreversible: true } });
    expect(noSkipAck.status(), await noSkipAck.text()).toBe(422);
    expect((await noSkipAck.json()).detail).toBe("batch_skip_preview_ack_required");
    const noIrrev = await page.request.post("/api/admin/batches", { data: { ...body, acknowledge_skip_preview: true } });
    expect(noIrrev.status(), await noIrrev.text()).toBe(422);
    expect((await noIrrev.json()).detail).toBe("batch_rm_auto_confirm_ack_required");
    expect(fs.existsSync(path.join(root, base, "a", "f1")), "거부된 요청이 지웠다").toBe(true);

    await page.goto("/admin/batches/new");
    await chooseOperation(page, "rm");
    await wizardNext(page, "스토리지");
    await pickStorageCard(page, "스토리지", STORAGE_NAME);
    await wizardNext(page, "항목");
    await page.getByLabel("1행 경로").fill(`${base}/a`);
    await wizardNext(page, "옵션·실행 제어");
    await page.getByLabel("미리보기 후 자동 실행", { exact: true }).check();
    await page.getByLabel("미리보기도 건너뛰기", { exact: true }).check();
    // 「자동 삭제 경고」 대신 「미리보기 없는 삭제 경고」 하나 -- 체크 전엔 「다음」이 막히고 이유 줄도 하나. ssc 는 대상 종류 안내를 더 싣는다.
    await expect(page.getByRole("note", { name: "자동 삭제 경고", exact: true })).toHaveCount(0);
    const warn = page.getByRole("note", { name: "미리보기 없는 삭제 경고", exact: true });
    await expect(warn).toContainText("미리보기도 사람 확인도 없이 root 권한으로 삭제됩니다 — 되돌릴 수 없습니다");
    await expect(warn).toContainText("실행 직전 대상 종류(링크·디렉터리·파일)를 미리보기와 대조하지 않습니다");
    const next = page.getByRole("button", { name: "다음", exact: true });
    await expect(next).toHaveAttribute("aria-disabled", "true");
    await expect(page.locator("[data-wizard-reason]")).toContainText("미리보기 없이 실행하려면 경고를 읽고 동의를 체크하세요");
    // 막힌 「다음」은 그 상자의 동의 체크로 포커스한다(data-wizard-nudge)
    await next.click({ force: true });
    await expect(page.getByLabel(/되돌릴 수 없다는 것을 이해했습니다/)).toBeFocused();
    await page.getByLabel(/되돌릴 수 없다는 것을 이해했습니다/).check();
    await wizardNext(page, "이름·검토");
    const create = page.getByRole("button", { name: "배치 생성", exact: true });
    await expect(create).toBeEnabled();
    await create.click();
    await page.waitForURL(/\/admin\/batches\/[0-9a-f]{32}$/);
    const bid = page.url().split("/").pop()!;
    await expect(page.getByText("미리보기 생략 — 사전 점검 뒤 확인 없이 삭제 (켠 사람 admin)", { exact: true })).toBeVisible();

    const seen = new Set<string>();
    expect(await pollToTerminal(page, bid, seen)).toBe("Completed");
    expect([...seen]).not.toContain("PreviewReady");
    expect(fs.existsSync(path.join(root, base, "a")), "a 가 남아 있다").toBe(false);
    expect(fs.existsSync(path.join(root, base, "keep", "f3")), "목록 밖 keep 이 지워졌다").toBe(true);
    const done = await batchOf(page, bid);
    expect(done.items.map((it) => [it.status, it.files_count])).toEqual([["Succeeded", 3]]);
    await expectSkippedChild(page, done.items[0].request_id!);

    // 375 폭: 끝난 생략 rm 배치의 머리(빨간 「미리보기 생략 — … 삭제 (켠 사람)」)와 실행 설정 창의 자식 체크가 넘치지 않는다.
    await page.setViewportSize({ width: 375, height: 800 });
    await page.reload();
    await expect(page.getByText("미리보기 생략 — 사전 점검 뒤 확인 없이 삭제 (켠 사람 admin)", { exact: true })).toBeVisible();
    const overflow = () => page.evaluate(() =>
      [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
    let [scroll, client] = await overflow();
    expect(scroll, `375 에서 문서가 가로로 넘친다(${scroll} > ${client})`).toBeLessThanOrEqual(client);
    await page.getByRole("button", { name: "실행 설정 변경", exact: true }).click();
    const dlg = page.getByRole("dialog", { name: "실행 설정 변경", exact: true });
    const child = dlg.getByLabel("미리보기도 건너뛰기", { exact: true });
    await expect(child).toBeChecked();
    await child.scrollIntoViewIfNeeded();
    const box = await child.boundingBox();
    expect(box !== null && box.x >= 0 && box.x + box.width <= 375, `자식 체크가 창 밖이다(${JSON.stringify(box)})`).toBe(true);
    [scroll, client] = await overflow();
    expect(scroll, `실행 설정 창을 연 375 에서 문서가 가로로 넘친다(${scroll} > ${client})`).toBeLessThanOrEqual(client);
    await dlg.getByRole("button", { name: "닫기", exact: true }).click();
    fs.rmSync(path.join(root, base), { recursive: true, force: true });
  });
});
