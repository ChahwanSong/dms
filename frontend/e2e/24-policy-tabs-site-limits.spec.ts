import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { SHARED_TOKEN, STORAGE_NAME } from "./harness/env";
import { apiLogin } from "./helpers/session";
import { assertLayoutSane } from "./helpers/layout";

// E24 — 정책 화면 탭 분리 + nsync Site 쌍별 추가 한도(2026-12-22 사용자: 「각 도구별 실행 한도를 개별적인 탭이나 페이지로 …
// nsync 의 경우, source 와 destination 스토리지의 Site 가 특정 pair 인 경우 실행 한도를 추가적으로 거는 것도」). 단위 시험이 못 보는 것:
//   ① 실 라우터·실 기록(history)에서 /admin/policies → dsync 이동이 replace 라 뒤로 가기가 이동 화면에 걸리지 않는가
//   ② 등록한 스토리지의 Site 가 추가 창의 선택지로 오고, 실 서버가 저장·수정·삭제한 행이 표와 API 에 같은 값으로 남는가 -- Site
//      이름의 「/」·「&」·한글이 삭제 쿼리를 온전히 지나는가
//   ③ 공유 토큰(모든 노드 에이전트가 가진 Bearer)으로는 한도를 더하거나 지울 수 없는가(403 admin_session_required)
//      -- 이미 적힌 스토리지 Site 도 토큰으로는 못 바꾸고(쌍만 벗어나는 길), 포탈 「수정」 창으로는 그대로 바뀌는가
//   ④ 긴 Site 이름의 행이 있어도 문서가 넘치지 않고(L1), 1280 미만에서는 쌍마다 한 칸이라 이름·수정·삭제가 가로로 밀지 않고 보이며,
//      두 창이 뷰포트 안에 드는가
// 한도가 nsync 계획에 걸리는 것 자체는 파이썬 단위 시험의 몫이다(하네스는 노드 1대라 nsync 가 돌지 않는다).
// Site 쌍 한도·스토리지는 전역이라 afterAll 에서 지운다.

const RUN = Date.now().toString(36);
const OTHER = `e2e-site-${RUN}`;
const FAR = "수도권 제2데이터센터 북관/4층 A&B 고성능 병렬 스토리지 전용실";
const LIMITS = "/api/admin/nsync-site-limits";

interface LimitRow { source_site: string; destination_site: string; max_nodes: number | null; procs_per_node: number | null }

let ctx: BrowserContext;
let admin: Page;
let HERE = "";                 // 시드 스토리지의 Site(global-setup)

const limitsOf = async (page: Page): Promise<LimitRow[]> => {
  const response = await page.request.get(LIMITS);
  expect(response.status(), await response.text()).toBe(200);
  return (await response.json()) as LimitRow[];
};
const query = (s: string, d: string) => `${LIMITS}?${new URLSearchParams({ source_site: s, destination_site: d })}`;

test.describe.serial("E24 — 정책 탭·Site 쌍별 추가 한도", () => {
  test.beforeAll(async ({ browser }) => {
    ctx = await browser.newContext();
    admin = await ctx.newPage();
    await apiLogin(admin);
    const storages = (await (await admin.request.get("/api/admin/storages")).json()) as { storage_name: string; site: string | null }[];
    HERE = storages.find((s) => s.storage_name === STORAGE_NAME)?.site ?? "";
    expect(HERE, "시드 스토리지에 Site 가 없다(global-setup)").not.toBe("");
    // 증거(에이전트 보고)는 필요 없다 -- 한도의 Site 는 등록 정보만 본다(상태는 Unknown 으로 남는다).
    const created = await admin.request.post("/api/admin/storages", {
      data: { storage_name: OTHER, mount_path: `/mnt/${OTHER}`, managed_root: `/mnt/${OTHER}`, backend_type: "nfs", site: FAR } });
    expect(created.status(), await created.text()).toBe(201);
  });

  test.afterAll(async () => {
    for (const l of await limitsOf(admin)) {
      if (l.source_site === FAR || l.destination_site === FAR) await admin.request.delete(query(l.source_site, l.destination_site));
    }
    const removed = await admin.request.delete(`/api/admin/storages/${OTHER}`);
    expect(removed.status(), await removed.text()).toBe(200);
    await ctx.close();
  });

  test.beforeEach(async ({ page }) => { await apiLogin(page); });

  test("「정책」은 첫 도구로 옮기고(뒤로 가기에 안 걸림), 탭마다 주소·크럼·사이드바가 함께 움직인다", async ({ page }) => {
    await page.goto("/admin/denylist");
    await expect(page.getByRole("heading", { name: "denylist", level: 1 })).toBeVisible();
    const side = page.locator("aside").getByRole("link", { name: "정책", exact: true });
    await side.click();
    await expect(page).toHaveURL(/\/admin\/policies\/dsync$/);
    await expect(page.getByRole("article", { name: "dsync 정책" })).toBeVisible();
    await page.goBack();
    await expect(page).toHaveURL(/\/admin\/denylist$/);

    await page.goto("/admin/policies/no-such-tool");
    await expect(page).toHaveURL(/\/admin\/policies\/dsync$/);
    const tabs = page.getByRole("navigation", { name: "정책 하위 메뉴" });
    for (const [name, slug] of [["nsync", "nsync"], ["scan", "scan"], ["rm", "rm"], ["사용자 Sync 허용 쌍", "sync-pairs"], ["dsync", "dsync"]]) {
      await tabs.getByRole("link", { name, exact: true }).click();
      await expect(page).toHaveURL(new RegExp(`/admin/policies/${slug}$`));
      await expect(tabs.locator('[aria-current="page"]')).toHaveText(name);
      await expect(page.getByRole("navigation", { name: "breadcrumb" })).toContainText(name);
      await expect(side).toHaveAttribute("aria-current", "page");
      if (slug === "sync-pairs") await expect(page.getByRole("heading", { name: "사용자 Sync 허용 스토리지 쌍" })).toBeVisible();
      else await expect(page.getByRole("article")).toHaveAttribute("aria-label", `${name} 정책`);
    }
  });

  test("Site 쌍 한도: 더하고 · 고치고 · 공유 토큰은 막히고 · 지운다", async ({ page }) => {
    const pair = `${HERE} → ${FAR}`;
    await page.goto("/admin/policies/nsync");
    const card = page.getByRole("region", { name: "Site 쌍별 추가 한도" });
    const row = card.getByRole("row").filter({ has: page.getByRole("rowheader", { name: pair }) });
    await expect(card.getByText(/^정한 쌍이 없습니다/)).toBeVisible();

    // 더하기 -- 선택지는 등록된 스토리지의 Site 다
    await card.getByRole("button", { name: "쌍 추가" }).click();
    let dlg = page.getByRole("dialog", { name: "Site 쌍 한도 추가" });
    await dlg.getByRole("combobox", { name: "소스 Site" }).selectOption(HERE);
    await dlg.getByRole("combobox", { name: "목적지 Site" }).selectOption(FAR);
    await expect(dlg.getByRole("button", { name: "저장", exact: true })).toBeDisabled();        // 둘 다 비었다
    await dlg.getByRole("textbox", { name: "노드(면당)" }).fill("1");
    await dlg.getByRole("button", { name: "저장", exact: true }).click();
    await expect(dlg).toBeHidden();
    await expect(row.getByRole("cell").nth(0)).toHaveText("1");
    await expect(row.getByRole("cell").nth(1)).toHaveText("한도 없음");
    expect(await limitsOf(page)).toMatchObject([{ source_site: HERE, destination_site: FAR, max_nodes: 1, procs_per_node: null }]);

    // 고치기 -- 비운 칸은 null
    await row.getByRole("button", { name: `${pair} 한도 수정` }).click();
    dlg = page.getByRole("dialog", { name: "Site 쌍 한도 수정" });
    await dlg.getByRole("textbox", { name: "노드(면당)" }).fill("");
    await dlg.getByRole("textbox", { name: "노드당 프로세스" }).fill("2");
    await dlg.getByRole("button", { name: "저장", exact: true }).click();
    await expect(dlg).toBeHidden();
    await expect(row.getByRole("cell").nth(0)).toHaveText("한도 없음");
    await expect(row.getByRole("cell").nth(1)).toHaveText("2");

    // 공유 토큰: 더하기·지우기 모두 403, 값은 그대로
    const headers = { authorization: `Bearer ${SHARED_TOKEN}` };
    const put = await page.request.put(LIMITS, { headers,
      data: { source_site: HERE, destination_site: FAR, max_nodes: 100, procs_per_node: 100 } });
    const del = await page.request.delete(query(HERE, FAR), { headers });
    for (const r of [put, del]) {
      expect(r.status(), await r.text()).toBe(403);
      expect(((await r.json()) as { detail: string }).detail).toBe("admin_session_required");
    }
    expect(await limitsOf(page)).toMatchObject([{ max_nodes: null, procs_per_node: 2 }]);

    // 지우기 -- 「/」·「&」가 든 이름이 쿼리를 지난다. 지운 행의 버튼 대신 카드 제목이 포커스를 받는다
    await row.getByRole("button", { name: `${pair} 한도 삭제` }).click();
    dlg = page.getByRole("dialog", { name: "Site 쌍 한도 삭제" });
    await dlg.getByRole("button", { name: "삭제 확인" }).click();
    await expect(dlg).toBeHidden();
    await expect(card.getByText(/^정한 쌍이 없습니다/)).toBeVisible();
    await expect(card.getByRole("heading", { name: "Site 쌍별 추가 한도" })).toBeFocused();
    expect(await limitsOf(page)).toEqual([]);
  });

  test("긴 Site 이름의 행이 있어도 문서는 넘치지 않고(1280·768·375), 두 창은 뷰포트 안에 든다", async ({ page }) => {
    for (const [s, d, nodes, procs] of [[HERE, FAR, 1, 2], [FAR, HERE, 2147483647, null], [FAR, FAR, null, 1024]] as const) {
      const saved = await page.request.put(LIMITS, { data: { source_site: s, destination_site: d, max_nodes: nodes, procs_per_node: procs } });
      expect(saved.status(), await saved.text()).toBe(200);
    }
    for (const width of [1280, 768, 375]) {
      await page.setViewportSize({ width, height: 800 });
      await page.goto("/admin/policies/nsync");
      const card = page.getByRole("region", { name: "Site 쌍별 추가 한도" });
      if (width >= 1280) {
        await expect(card.getByRole("rowheader")).toHaveCount(3);
      } else {
        // 표(여섯 열)는 이 폭에서 「노드당 프로세스」 열 끝에 끊겨 실제 적용·버튼이 숨었다(2026-12-22 리뷰) -- 칸마다 다 보여야 한다
        const items = card.getByRole("list", { name: "Site 쌍 한도 목록" }).getByRole("listitem");
        await expect(items).toHaveCount(3);
        const hidden = await items.evaluateAll((lis) => lis.flatMap((li) => {
          const box = li.getBoundingClientRect();
          return Array.from(li.querySelectorAll("h3, dt, dd, button, p")).filter((el) => {
            const r = el.getBoundingClientRect();
            return r.width === 0 || r.left < box.left || r.right > box.right + 0.5 || el.scrollWidth > el.clientWidth + 1;
          }).map((el) => `${el.tagName} ${(el.textContent ?? "").slice(0, 30)}`);
        }));
        expect(hidden, `${width}: 칸 밖으로 나가거나 잘린 내용`).toEqual([]);
      }
      // 넓은 폭의 표: 머리 th 6 + 3행 × (th 1 + td 5) = 24
      await assertLayoutSane(page, { sidebarFixed: width >= 768, minTableCells: width >= 1280 ? 24 : 0 });
      for (const [open, title] of [["쌍 추가", "Site 쌍 한도 추가"], [`${FAR} → ${HERE} 한도 수정`, "Site 쌍 한도 수정"]]) {
        await card.getByRole("button", { name: open, exact: true }).click();
        const dlg = page.getByRole("dialog", { name: title });
        await expect(dlg).toBeVisible();
        const box = await dlg.evaluate((el) => {
          const r = el.getBoundingClientRect();
          return { left: r.left, right: r.right, vw: document.documentElement.clientWidth, over: el.scrollWidth - el.clientWidth };
        });
        expect(box.left, `${title} ${width}: 창이 왼쪽으로 넘친다`).toBeGreaterThanOrEqual(0);
        expect(box.right, `${title} ${width}: 창이 오른쪽으로 넘친다`).toBeLessThanOrEqual(box.vw);
        expect(box.over, `${title} ${width}: 창 안이 가로로 넘친다`).toBeLessThanOrEqual(1);
        await dlg.getByRole("button", { name: "취소" }).click();
        await expect(dlg).toBeHidden();
      }
    }
  });

  test("이미 적힌 스토리지 Site 는 공유 토큰으로 못 바꾸고, 포탈의 「수정」 창으로는 바뀐다", async ({ page }) => {
    const siteOf = async () => ((await (await page.request.get("/api/admin/storages")).json()) as { storage_name: string; site: string | null }[])
      .find((s) => s.storage_name === OTHER)?.site;
    const body = { mount_path: `/mnt/${OTHER}`, managed_root: `/mnt/${OTHER}`, backend_type: "nfs", enabled: true };
    const headers = { authorization: `Bearer ${SHARED_TOKEN}` };
    const denied = await page.request.put(`/api/admin/storages/${OTHER}`, { headers, data: { ...body, site: "DC9" } });
    expect(denied.status(), await denied.text()).toBe(403);
    expect(((await denied.json()) as { detail: string }).detail).toBe("admin_session_required");
    const kept = await page.request.put(`/api/admin/storages/${OTHER}`, { headers, data: body });       // Site 를 안 바꾸는 수정은 토큰도 된다
    expect(kept.status(), await kept.text()).toBe(200);
    expect(await siteOf()).toBe(FAR);

    await page.goto("/admin/storages");
    await page.getByRole("row").filter({ hasText: OTHER }).getByRole("button", { name: "수정", exact: true }).click();
    const dlg = page.getByRole("dialog", { name: "스토리지 수정" });
    await dlg.getByRole("textbox", { name: "Site (위치)" }).fill("DC9");
    await dlg.getByRole("button", { name: "저장", exact: true }).click();
    await expect(dlg).toBeHidden();
    expect(await siteOf()).toBe("DC9");
  });
});
