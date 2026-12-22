import fs from "node:fs";
import path from "node:path";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { SHARED_TOKEN, STORAGE_NAME } from "./harness/env";
import { apiLogin } from "./helpers/session";
import { chooseOperation, pickStorageCard, wizardNext } from "./helpers/wizard";

// E23 — 정책 기본값·배치 지정 상한(2026-12-15 사용자: 「포탈의 배치에서 설정변경을 했는데, 적용되지않는것 같아서 너가 검증좀 해봐」
// → 결정 「정책을 기본값·상한 둘로」). 프로덕션 배치가 노드당 프로세스 32 를 지정했는데 정책(dsync 시드 8)이 상한이라 8 로 돌았고,
// 화면 어디에도 줄어든 사실이 없었다. 단위 시험이 못 보는 것을 실 스택으로 본다:
//   ① 세션 관리자가 정책 화면에서 배치 지정 상한을 저장하면(새 서버는 저장 응답에 두 칸을 돌려준다 -- 창이 닫힌다) 「배치 지정 상한」 식이 그 값
//   ② 공유 토큰(모든 노드 에이전트가 가진 Bearer)으로는 상한을 올릴 수 없다(403 admin_session_required)
//   ③ 배치 생성 화면이 상한 초과 지정을 미리 말한다(④ 칸 경고·⑤ 검토 행)
//   ④ 실 planner 가 계획한 항목의 도구 줄이 줄어든 단계를 말한다. 하네스는 노드 1대(e2e-node)이고 에이전트가 클러스터 밖이라 노드 CPU
//      상한을 모른다(agent/probes.probe_k8s_node → not_in_cluster) -- 그래서 기본값을 넘는 지정은 「CPU 상한 모름 → 정책 기본값으로 접음」
//      (placement.resolve_fanout)이 결정적으로 걸린다. 그 사슬을 단언한다(노드 연쇄는 노드 1대라 재현되지 않는다 -- 단위 시험 몫).
//
// 전역 정책 행(scan)을 바꾸므로 afterAll 에서 원래 값으로 되돌린다 -- 하네스는 sqlite 하나를 공유하고 workers 1 이라, 되돌리지 않으면
// 다시 돌린 스위트의 앞 spec(07·11·12·18·20·21·22)이 바뀐 정책으로 계획된다.

interface PolicyRow {
  tool: string; max_nodes: number; procs_per_node: number; queue: string; default_priority: string; max_priority: string;
  preview_timeout_seconds: number | null; execution_timeout_seconds: number; enabled: number;
  override_max_nodes?: number | null; override_max_procs_per_node?: number | null;
}

let ctx: BrowserContext;
let admin: Page;
let original: PolicyRow;

async function scanPolicy(page: Page): Promise<PolicyRow> {
  const response = await page.request.get("/api/admin/policies");
  expect(response.status(), await response.text()).toBe(200);
  const row = ((await response.json()) as PolicyRow[]).find((p) => p.tool === "scan");
  if (!row) throw new Error("scan 정책 행이 없다(migrate 시드)");
  return row;
}

const bodyOf = (p: PolicyRow, over: Partial<Record<"override_max_nodes" | "override_max_procs_per_node", number | null>> = {}) => ({
  max_nodes: p.max_nodes, procs_per_node: p.procs_per_node, queue: p.queue, default_priority: p.default_priority,
  max_priority: p.max_priority, preview_timeout_seconds: p.preview_timeout_seconds,
  execution_timeout_seconds: p.execution_timeout_seconds, enabled: p.enabled === 1,
  override_max_nodes: p.override_max_nodes ?? null, override_max_procs_per_node: p.override_max_procs_per_node ?? null, ...over,
});

const noOverflow = async (page: Page, what: string) => {
  const [scroll, client] = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
  expect(scroll, `${what}: 문서가 가로로 넘친다(${scroll} > ${client})`).toBeLessThanOrEqual(client);
};

test.describe.serial("E23 — 정책 기본값·배치 지정 상한", () => {
  // 기본값 D(시드 8)와 배치 지정 상한 OVER(> D) -- 시드가 바뀌어도 사슬이 성립하게 읽은 값에서 만든다.
  let D = 0;
  let OVER = 0;

  test.beforeAll(async ({ browser }) => {
    ctx = await browser.newContext();
    admin = await ctx.newPage();
    await apiLogin(admin);
    original = await scanPolicy(admin);
    D = original.procs_per_node;
    OVER = Math.max(32, D * 2);
    expect(OVER * 2, "지정값이 배치 폼 상한(1024)을 넘는다 -- scan 시드가 너무 크다").toBeLessThanOrEqual(1024);
  });

  test.afterAll(async () => {
    // 원래 행 그대로(두 칸도 원래 값 -- 없던 칸은 null). 세션 관리자라 어느 방향이든 저장된다.
    const restored = await admin.request.put("/api/admin/policies/scan", { data: bodyOf(original) });
    expect(restored.status(), await restored.text()).toBe(200);
    await ctx.close();
  });

  test.beforeEach(async ({ page }) => { await apiLogin(page); });

  test("정책 화면: 세션 관리자가 배치 지정 상한을 저장하면 창이 닫히고 「배치 지정 상한」 식이 그 값 · 공유 토큰으로는 올릴 수 없다", async ({ page }) => {
    await page.goto("/admin/policies/scan");
    const card = page.getByRole("article", { name: "scan 정책" });
    // 병렬 자원은 두 줄의 곱셈식이다(2026-12-22 탭 분리): 노드 × 노드당 프로세스 = 최대 프로세스. 「노드당 프로세스」는 둘째 칸
    const procs = (row: "기본값" | "배치 지정 상한") => card.getByRole("group", { name: row, exact: true }).getByRole("definition").nth(1);
    // 저장 전: 상한을 정하지 않은 행도 생략하지 않는다(이번 사고의 침묵)
    await expect(procs("기본값")).toHaveText(String(D));
    await expect(procs("배치 지정 상한")).toHaveText(String(original.override_max_procs_per_node ?? D));
    await card.getByRole("button", { name: "수정" }).click();
    const dlg = page.getByRole("dialog");
    await expect(dlg.getByText("배치 지정 상한 — 배치가 노드·프로세스를 지정할 때")).toBeVisible();
    const field = dlg.getByRole("spinbutton", { name: "배치 지정 상한: 노드당 프로세스", exact: true });
    await field.fill(String(OVER));
    await dlg.getByRole("button", { name: "저장", exact: true }).click();
    // 새 서버는 저장 응답에 두 칸을 돌려준다 -- 옛 서버면 창이 「배포 중」 경고와 함께 남는다(그러면 여기서 실패한다)
    await expect(dlg, "저장 뒤 창이 닫히지 않았다 -- 서버가 배치 지정 상한을 돌려주지 않았나").toBeHidden();
    await expect(procs("배치 지정 상한")).toHaveText(String(OVER));
    await expect(procs("기본값")).toHaveText(String(D));
    await expect(card.getByText(/배치가 더 크게 지정하면 이 상한으로 낮춰집니다/)).toBeVisible();
    expect((await scanPolicy(page)).override_max_procs_per_node).toBe(OVER);

    // 공유 토큰(auth=token)으로 상한을 더 올리면 403 -- 배치 실행 설정의 3중 게이트를 정책 화면으로 우회하지 못하게.
    const raised = await page.request.put("/api/admin/policies/scan", {
      headers: { authorization: `Bearer ${SHARED_TOKEN}` },
      data: bodyOf({ ...original, override_max_procs_per_node: OVER }, { override_max_procs_per_node: OVER * 2 }),
    });
    expect(raised.status(), await raised.text()).toBe(403);
    expect(((await raised.json()) as { detail: string }).detail).toBe("admin_session_required");
    expect((await scanPolicy(page)).override_max_procs_per_node).toBe(OVER);       // 바뀌지 않았다
  });

  test("배치 생성: 상한을 넘는 지정은 ④ 칸 아래와 ⑤ 검토 행에서 미리 말한다(생성은 막지 않는다)", async ({ page }) => {
    const asked = OVER * 2;
    await page.goto("/admin/batches/new");
    await chooseOperation(page, "scan");
    await wizardNext(page, "스토리지");
    await pickStorageCard(page, "스토리지", STORAGE_NAME);
    await wizardNext(page, "항목");
    await page.getByLabel("1행 경로").fill(`e23-form-${Date.now().toString(36)}`);
    await wizardNext(page, "옵션·실행 제어");
    await page.getByLabel("노드당 프로세스 수", { exact: true }).fill(String(asked));
    const warn = page.getByText(new RegExp(`^노드당 프로세스 ${asked} [은는] 정책 상한 ${OVER} 까지만 적용됩니다$`));
    await expect(warn).toBeVisible();
    await wizardNext(page, "이름·검토");
    await expect(page.locator("[data-wizard-card]").getByText(new RegExp(`^${asked} [은는] 정책 상한 ${OVER} 까지만 적용됩니다$`)))
      .toBeVisible();
    await expect(page.getByRole("button", { name: "배치 생성", exact: true })).toBeEnabled();
  });

  test("계획된 항목: 도구 줄이 「지정 → 정책 기본값(노드 CPU 상한 모름)」을 말한다 · 실행 설정 각주 · 375 폭", async ({ page }) => {
    test.setTimeout(120_000);
    const root = process.env.DMS_E2E_STORAGE_DIR;
    if (!root || !fs.existsSync(root)) throw new Error(`DMS_E2E_STORAGE_DIR(${root}) 가 없다`);
    const target = `e23-${Date.now().toString(36)}`;
    fs.mkdirSync(path.join(root, target), { recursive: true });
    fs.writeFileSync(path.join(root, target, "f"), "e23\n");
    // 지정 = 배치 지정 상한(OVER) -- 정책 단계는 통과하고(kind batch, 32), CPU 상한을 모르는 노드라 기본값으로 접힌다. 사고 재현과
    // 같은 모양(프로덕션 배치의 32 가 8 로 돌았다)이고, 이번엔 그 사실이 화면에 남는다.
    const asked = OVER;
    const created = await page.request.post("/api/admin/batches", { data: {
      operation: "scan", max_concurrency: 1, options: {}, name: `fanout-${target}`, procs_per_node: asked,
      items: [{ storage: STORAGE_NAME, target }] } });
    expect(created.status(), await created.text()).toBe(202);
    const bid = ((await created.json()) as { batch_id: string }).batch_id;

    // 자식 요청 → 그 잡의 worker_pool(계획 결과). 하네스 컨트롤러는 1초 틱이다.
    let rid = "";
    await expect.poll(async () => {
      const r = await page.request.get(`/api/user/requests?batch_id=${bid}`);
      const rows = r.status() === 200 ? (await r.json()) as { request_id: string }[] : [];
      rid = rows[0]?.request_id ?? "";
      return rid;
    }, { timeout: 30_000, intervals: [500], message: `배치 ${bid} 의 자식 요청이 생기지 않았다` }).not.toBe("");
    type Wp = { procs_per_node?: number; procs_per_node_requested?: number; cpu_cap_known?: boolean | null;
                fanout_limits?: { procs_per_node?: { asked?: unknown; limit?: unknown; kind?: unknown } } };
    let wp: Wp | null = null;
    await expect.poll(async () => {
      const r = await page.request.get(`/api/user/requests/${rid}/jobs`);
      const jobs = r.status() === 200 ? (await r.json()) as { worker_pool?: Wp | null }[] : [];
      wp = jobs[0]?.worker_pool ?? null;
      return wp?.fanout_limits !== undefined;
    }, { timeout: 30_000, intervals: [500], message: `요청 ${rid} 의 잡이 계획(worker_pool.fanout_limits)되지 않았다` }).toBe(true);
    // 하네스 전제를 먼저 단언한다 -- 상한을 아는 노드였다면 사슬이 달라진다(그때는 이 spec 의 전제를 고쳐야 한다).
    const plan = wp as unknown as Wp;
    expect(plan.cpu_cap_known, "하네스 노드의 CPU 상한을 알게 됐다 -- 에이전트가 클러스터 안에서 돌았나").not.toBe(true);
    expect(plan.fanout_limits?.procs_per_node).toMatchObject({ asked, limit: D, kind: "cpu_unknown" });
    expect([plan.procs_per_node_requested, plan.procs_per_node]).toEqual([D, D]);

    await page.goto(`/admin/batches/${bid}`);
    await page.getByRole("button", { name: "항목 0 상세", exact: true }).click();
    // 도구 행(dt 「도구」 바로 다음 dd): 머리는 실제 값, 그 아래 줄어든 단계 한 줄
    const tool = page.locator("#batch-items").locator("dt", { hasText: /^도구$/ }).locator("xpath=following-sibling::dd[1]");
    await expect(tool).toContainText(`dscan · 1 노드 × ${D} 프로세스`);
    const line = tool.getByText(`프로세스: 지정 ${asked} → 정책 기본값 ${D}(노드 CPU 상한 모름)`, { exact: true });
    await expect(line).toBeVisible();

    // 실행 설정: 값은 저장값 그대로(지정 = 지금 상한이라 「지금 정책으로는」 줄 없음) + 계획 때 두 상한 안에서 적용된다는 각주
    await page.getByText("실행 설정", { exact: true }).click();
    await expect(page.getByText(/노드·프로세스는 계획 때 정책 상한과 노드 CPU 상한 안에서 적용되고/)).toBeVisible();
    await expect(page.getByText(/^지금 정책으로는/)).toHaveCount(0);

    // 375 폭: 도구 줄은 낱자 단위로 끊기지 않고(break-keep) 문서가 넘치지 않는다
    await page.setViewportSize({ width: 375, height: 800 });
    await expect(line).toBeVisible();
    await noOverflow(page, "375 배치 상세(도구 줄·실행 설정 펼침)");
    fs.rmSync(path.join(root, target), { recursive: true, force: true });
  });
});
