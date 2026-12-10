import { expect, test, type Page } from "@playwright/test";
import { apiLogin } from "./helpers/session";
import { assertLayoutSane, assertMainColumn, assertTableOverflows } from "./helpers/layout";
import { singleLayoutFlow } from "./helpers/layoutSingle";
import { batchLayoutFlow } from "./helpers/layoutBatch";
import { STORAGE_NAME } from "./harness/env";

// E3 — 화면 순회 × 2 뷰포트. 이 슬라이스의 회귀 방어 본체다: 9fbef86·6bc2ecb 두
// 결함은 jsdom 이 기하를 계산하지 않는 탓에 단위 테스트 228건을 통과했고, 그래서
// "실제로 배포되는 것"을 실 브라우저로 재는 이 파일이 유일한 그물이다.
//
// 진입 후 안정화는 **heading 가시성**으로 한다. networkidle 은 이 앱에서 영원히
// 오지 않는다 -- 요청 목록 3s·대시보드 5s 폴링이 상시 돌기 때문이다(설계 §1-11).
async function visit(page: Page, path: string, heading: string): Promise<void> {
  await page.goto(path);
  await expect(page.getByRole("heading", { name: heading, level: 1 })).toBeVisible();
}

// 사용량 분석(2026-10-20 스토리지 탭): 탭 줄과 고른 탭의 패널(표·빈 상태 어느 쪽이든)이 그려진 뒤에 잰다 -- 탭은 등록
// 목록이 오면 바로 그려지지만 패널은 요약(기본 탭 판정)을 기다린다.
async function visitUsage(page: Page): Promise<void> {
  await visit(page, "/admin/usage", "사용량 분석");
  await expect(page.getByRole("tab", { name: new RegExp(`^${STORAGE_NAME}`) })).toHaveAttribute("aria-selected", "true");
  const panel = page.getByRole("tabpanel");
  await expect(panel.locator("table").first().or(panel.getByText("이 스토리지에는 아직 성공한 scan 이 없습니다"))).toBeVisible();
}

// 제출 화면 둘(단일 작업·배치 생성)의 흐름은 helpers/layoutSingle·layoutBatch 에 있다(dms-k8s fe87a767 이식 -- 2026-11-27 단계별
// 등록으로 흐름이 단계마다 길어져 이 spec 에서 뺐다). 이 파일은 폭마다 singleLayoutFlow·batchLayoutFlow 를 부르기만 한다.

// 배치 목록(2026-11-16 「대상 스토리지」 열 추가): 표(배치가 있을 때)나 빈 상태 문구 어느 쪽이든 그려진 뒤에 잰다 -- 목록은
// heading 보다 늦게 온다.
async function visitBatches(page: Page): Promise<void> {
  await visit(page, "/admin/batches", "배치 작업");
  await expect(page.locator("main table").first().or(page.getByText("배치가 없습니다"))).toBeVisible();
}

// 배치 스케줄러(2026-11-16): 표(스케줄이 있을 때)나 빈 상태 문구 어느 쪽이든 그려진 뒤에 잰다 -- 목록은 heading 보다 늦게 온다.
async function visitSchedules(page: Page): Promise<void> {
  await visit(page, "/admin/batch-schedules", "배치 스케줄러");
  await expect(page.locator("main table").first().or(page.getByText(/^스케줄이 없습니다/))).toBeVisible();
}

// 마운트 현황(2026-11-23): 표는 노드 보고(global-setup 의 에이전트 e2e-node)가 와야 그려진다 -- heading 보다 늦게 오므로 노드 칸의
// 이름 링크가 보일 때까지 기다린다.
async function visitMounts(page: Page): Promise<void> {
  await visit(page, "/admin/mounts", "마운트 현황");
  await expect(page.getByRole("table").getByRole("link", { name: "e2e-node", exact: true })).toBeVisible();
}

// 표 칸 글자가 한 줄인가(2026-12-10 dms-k8s 7434e1c5 #3 이식). L4 는 `table button` 만 재고 td 는 행 높이를 따라 늘어 높이로는
// 못 잰다 -- 칸 내용의 줄 상자(Range.getClientRects)의 서로 다른 top 개수로 잰다. 칸이 하나도 안 잡히면 잰 게 없으니 실패다.
async function assertCellsOneLine(page: Page, selector: string, label: string): Promise<void> {
  const { count, wrapped } = await page.locator(selector).evaluateAll((tds) => ({
    count: tds.length,
    wrapped: tds.filter((td) => {
      const range = document.createRange();
      range.selectNodeContents(td);
      return new Set(Array.from(range.getClientRects()).map((r) => Math.round(r.top))).size > 1;
    }).map((td) => td.textContent),
  }));
  expect(count, `${label}: 칸(${selector})을 하나도 못 찾았다 -- 셀렉터가 화면과 어긋났다`).toBeGreaterThan(0);
  expect(wrapped, `${label}이 두 줄 이상으로 쪼개졌다(whitespace-nowrap 회귀)`).toEqual([]);
}

// 각 화면의 minTableCells 는 **소스 실측치**다(완화가 아니라 실측으로 정한다):
//   /admin/accounts  th 6 + (admin 1 + e2ewide 3)행 × td 6 = 30 >= 24
//   /jobs            th 10(관리자 선택 열 1 + 관리자 배치 열 1 + 요청·요청자·작업·대상·우선순위·상태·생성·갱신 8)
//                    + 0행(이 파일 시점엔 요청이 없다) = 10. 하한은 4 로 둔다 -- 선택·배치 열은 me 도착 뒤에 생겨(그
//                    전엔 8) 바닥만 건다. 체크·배치 열이 있는 표의 셀 불변식은 E7(06-request-delete)이 행과 함께 잰다.
//   /admin/storages  th 6 + e2e-store 1행 × td 6 = 12
//   /admin/builds    빌드하기(폼 전용) -- 표가 없다 -> 하한 0. L1/L3/L4 가 진다.
//   /admin/builds/history
//                    th 8(시각·ref·이미지·상태·사유·경과·태그·작업) + 0행 = 8
//                    commit·노드는 상세로 밀었다(DS Cloud 재설계) -- 열을 더 줄이면
//                    이 하한이 문다. 밀도를 낮추더라도 8열이 바닥이라는 뜻이다.
//                    빌드 표는 하위 페이지 분리로 여기로 옮겨 왔다(d72) -- 표 불변식을
//                    "빌드 화면"이 아니라 **표가 실제로 있는 화면**에 건다.
//   /admin/dashboard 표는 잡 통계·큐 데이터가 있을 때만 그려진다 -> 하한 불가(0).
//                    이 화면은 L1/L3/L4 가 진다.
//   /admin/batches   표는 배치가 있을 때만 그려진다(이 파일 시점엔 배치가 없다 -- 07 이 처음 만든다) -> 하한 0. 2026-11-16
//                    「대상 스토리지」 열(자유 글자 스토리지 이름, break-all + 최소 폭)로 8열이 돼 375 에서 표가 넘치는 자리라
//                    순회에 넣는다 -- 넘쳐도 Table 래퍼 안에서만 스크롤하고 문서는 넘치지 않아야 한다(L1).
//   /admin/batch-schedules
//                    표는 스케줄이 있을 때만 그려진다(이 파일 시점엔 없다 -- E15(14)가 처음 만들고 그 행의 표 불변식도 잰다) ->
//                    하한 0. 2026-11-16 새 화면(9열 표 + 안내 패널 + 「스케줄 추가」 머리줄)이라 L1/L3/L4 를 여기서 진다.
//   /admin/usage     표는 고른 스토리지 탭에 성공 scan 이 있을 때만 그려진다(이 파일 시점엔 보통 없다) -> 하한 0.
//                    2026-10-20 스토리지 탭 줄(가로 스크롤)이 새 L1 위험이라 순회에 넣는다 -- 탭 안 sr-only 노드가 화면
//                    밖으로 문서를 넓히던 유형(StatusPill 619/375). 행·펼침 상세의 375 불변식은 E10(09)이 기록과 함께 잰다.
//   /admin/mounts    th 3(노드·e2e-store·아티팩트 경로) + e2e-node 1행 × td 3 = 6 -- 이 파일 시점엔 스토리지 1·보고 노드 1이다.
//                    「본문 열」 테스트(가장 넓은 표 화면)와 375 spot check(2026-11-27 표 압축 -- 거르기 줄·고정 머리 래퍼)에서
//                    순회한다.
//   /admin/nodes     th 9 + e2e-node 1행 × td 9 = 18(2026-12-10 표 안 버튼·칸 nowrap, 375 spot check)
//   /admin/audit     th 6 + 시드가 남긴 기록(스토리지 등록 등) 1행 이상 × td 6 >= 12(같은 날, 375 spot check)
//   /admin/denylist  th 4 + 375 spot check 가 심는 규칙 1행 × td 4 = 8(같은 날 -- 이 파일 시점엔 비어 있다)
test.describe("E3 레이아웃 불변식", () => {
  test("1280x800 주요 화면 순회", async ({ page }) => {
    await apiLogin(page);

    await visit(page, "/admin/dashboard", "대시보드");
    // 노드 칸(2026-10-16 CPU 사용률 추가로 노드당 5칸)이 그려진 뒤에 잰다 -- 시계열은 heading 보다 늦게 온다.
    await expect(page.getByRole("group", { name: / CPU 사용률$/ }).first()).toBeVisible();
    await assertLayoutSane(page, { minTableCells: 0 });

    // 계정 화면이 두 결함이 실제로 터졌던 자리다. 전제 단언을 **먼저** 건다 --
    // 표가 넘치지 않으면 아래 불변식들은 아무것도 증명하지 못한다.
    await visit(page, "/admin/accounts", "계정");
    await assertTableOverflows(page);
    await assertLayoutSane(page, { minTableCells: 24 });

    await visit(page, "/jobs", "전체 작업");
    await assertLayoutSane(page, { minTableCells: 4 });

    // StoragesList 작업 셀의 flex td 결함(슬라이스 23 이 knownNonTableCells: 1 로
    // 기록)은 슬라이스 26 이 수리했다 -- td 안 div 로 flex 이동(9fbef86 형태).
    await visit(page, "/admin/storages", "스토리지");
    await assertLayoutSane(page, { minTableCells: 12 });

    // 빌드는 하위 페이지 둘이다(빌드하기·빌드 이력). 폼 화면에는 표가 없으므로
    // 하한을 0 으로 두되 **순회에서 빼지는 않는다** -- L1(가로 오버플로)·L3·L4 는
    // 여기서도 진다. 8셀 하한은 표를 실제로 가진 이력 화면이 이어받는다.
    await visit(page, "/admin/builds", "빌드");
    await assertLayoutSane(page, { minTableCells: 0 });

    await visit(page, "/admin/builds/history", "빌드 이력");
    await assertLayoutSane(page, { minTableCells: 8 });

    // 제출 화면 둘(2026-11-27 단계별 등록) -- 표가 없으므로 하한 0, 단계마다 L1·L3(사이드바 240, 카드·바가 <aside> 가 아님)·L4 가
    // 진다(흐름은 helpers/layoutSingle·layoutBatch -- 1280 흐름은 768×900 재측정을 품고 끝에 1280×800 으로 돌린다).
    await singleLayoutFlow(page, 1280);
    await batchLayoutFlow(page, 1280);

    await visitBatches(page);
    await assertLayoutSane(page, { minTableCells: 0 });

    await visitSchedules(page);
    await assertLayoutSane(page, { minTableCells: 0 });

    await visitUsage(page);
    await assertLayoutSane(page, { minTableCells: 0 });
  });

  test("375x667 모바일 spot check", async ({ page }) => {
    await apiLogin(page);
    // md: 분기 **아래**라 사이드바는 전폭 블록이다 -> L3 제외, L1/L2/L4 만(설계 §3).
    await page.setViewportSize({ width: 375, height: 667 });

    await visit(page, "/admin/accounts", "계정");
    await assertTableOverflows(page);
    await assertLayoutSane(page, { sidebarFixed: false, minTableCells: 24 });

    await visit(page, "/jobs", "전체 작업");
    await assertLayoutSane(page, { sidebarFixed: false, minTableCells: 4 });

    // 제출 화면은 좁은 폭으로 접힌다 -- 경로 줄·검토 칸·항목 표·입력 방식 세그먼트가 375 에서 넘치거나 접히지 않고, 포커스한
    // 입력·동의 체크가 하단 고정 바에 가리지 않아야 한다(흐름은 helpers).
    await singleLayoutFlow(page, 375);
    await batchLayoutFlow(page, 375);

    await visitBatches(page);
    await assertLayoutSane(page, { sidebarFixed: false, minTableCells: 0 });

    await visitSchedules(page);
    await assertLayoutSane(page, { sidebarFixed: false, minTableCells: 0 });

    // 사용량 분석 스토리지 탭 줄은 375 에서 줄바꿈 없이 가로 스크롤한다 -- 줄 자체만 넘치고 문서는 넘치지 않아야 한다(L1).
    await visitUsage(page);
    await assertLayoutSane(page, { sidebarFixed: false, minTableCells: 0 });

    // 마운트 현황(2026-11-27 표 압축 -- dms-k8s 7a172d1d 이식): 거르기 줄(토글 둘 + 스토리지 찾기 칸)·범례는 375 에서 접히고, 고정
    // 머리·노드 칸 표는 자기 래퍼(가로·세로 스크롤) 안에서만 넘친다 -- 문서는 넘치지 않는다(L1).
    await visitMounts(page);
    await assertLayoutSane(page, { sidebarFixed: false, minTableCells: 6 });

    // 대시보드 노드 칸(2026-10-16 CPU 사용률 추가로 5칸): md 아래는 2열로 쌓여 375 에서 넘치지 않아야 한다.
    await visit(page, "/admin/dashboard", "대시보드");
    await expect(page.getByRole("group", { name: / CPU 사용률$/ }).first()).toBeVisible();
    await assertLayoutSane(page, { sidebarFixed: false, minTableCells: 0 });

    // 표 안 버튼·시각 칸 nowrap(2026-12-10 dms-k8s 7434e1c5 #3 이식): 라이브 d210 의 390 에서 노드 표 「배치 제외」(4줄)·「상세」
    // (2줄)·마지막 리포트 시각(4줄)·노드명(하이픈에서 2줄), 감사 로그 시각 칸(4줄)·「펼치기」(3줄)가 음절마다 세로로 쪼개졌다(노드 표는
    // 1240 미만, 감사는 1000 미만 데스크톱 창에서도) -- 공용 Button 엔 nowrap 이 없어 표 안 버튼마다 붙여야 한다(9fbef86 규약). 같은
    // nowrap 이 빠지면 375 에서 먼저 물리므로 이 폭 하나로 그물을 친다. L4 는 `table button` 을 재므로 **버튼이 그려진 뒤에** 잰다
    // (없으면 잰 게 없는 초록). 셀 하한은 위 표의 소스 실측치다.
    //
    // 전제 단언 assertTableOverflows(같은 날 리뷰 반영): 칸이 꺾이는 건 표가 래퍼보다 넓어 열이 min-content 로 줄 때뿐이다 -- 안
    // 넘치는 표는 nowrap 이 없어도 한 줄이라 아래 줄 수 단언이 공허한 초록이 된다. 넘침은 **nowrap 을 붙인 칸과 무관한 열**이 져야
    // 한다(nowrap 을 빼면 그 칸의 min-content 가 줄어 넘침이 사라질 수 있다): 노드 표는 nowrap pill(상태·Ready n/m 둘)·CPU 칸·메모리
    // 막대(min-w 7rem), 감사 표는 시드 계정 e2ewide*(64자, 하이픈 하나뿐인 토큰 -- global-setup)의 대상·실행자 칸, denylist 표는 아래서
    // 심는 64자 단일 토큰 대상 칸이 진다. 세 화면의 첫 .overflow-x-auto 는 그 표의 Table 래퍼다(AppShell·세 화면엔 다른 래퍼가 없다 --
    // 노드 상세 창의 표는 열 때만 그려진다).
    await visit(page, "/admin/nodes", "노드");
    await expect(page.getByRole("button", { name: "e2e-node 배치 제외", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "상세", exact: true })).toBeVisible();
    await assertTableOverflows(page);
    await assertLayoutSane(page, { sidebarFixed: false, minTableCells: 18 });
    await assertCellsOneLine(page, "main table tbody tr td:first-child", "노드 표 노드명 칸");
    // 맨 끝 「마지막 리포트」 칸은 의도된 두 블록(경과 + 시각)이라 칸 전체가 아니라 시각 줄 하나만 잰다(LastReport).
    await assertCellsOneLine(page, "main table tbody tr td:last-child > div > div:last-child", "노드 표 마지막 리포트 시각");

    // denylist 는 이 파일 시점엔 비어 있다 -- 아무 시나리오도 쓰지 않는 이름으로 하나 심고 끝에 지운다(감사 기록이 둘 는다 -- 감사
    // 행 수를 세는 시나리오는 없다). 「해제」는 L4(`table button`)가 잰다. 이름은 줄바꿈 기회가 없는 64자 단일 토큰이다(e2ewide* 와
    // 같은 길이 -- 서버는 소문자화만 한다): 짧은 이름이면 4열 표가 375 래퍼(293px)를 겨우 채울 뿐 넘치지 않아(dist CSS 정적 탐침:
    // scrollWidth == clientWidth) 「해제」가 nowrap 없이 꺾이는지가 열 폭 분배에 달린다 -- 넘치게 해 열을 min-content 로 고정한다.
    // 지우기의 성공은 try 가 끝난 **뒤에** 단언한다 -- finally 안에서 단언하면 그 실패가 본문에서 먼저 난 원래
    // 오류(가시성·L1~L4)를 덮는다. 본문이 던지면 지우기만 하고 원래 오류가 올라간다.
    const denyPath = `/api/admin/identity-denylist/requester/e2elayoutnobody${"x".repeat(49)}`;
    const denied = await page.request.put(denyPath, { data: { reason: "e2e 375 레이아웃" } });
    expect(denied.status(), await denied.text()).toBe(201);
    const cleanup = { status: -1, text: "규칙 지우기(DELETE)를 부르지 못했다" };
    try {
      await visit(page, "/admin/denylist", "denylist");
      await expect(page.getByRole("button", { name: "해제", exact: true })).toBeVisible();
      await assertTableOverflows(page);
      await assertLayoutSane(page, { sidebarFixed: false, minTableCells: 8 });
    } finally {
      const allowed = await page.request.delete(denyPath);
      cleanup.status = allowed.status();
      cleanup.text = await allowed.text();
    }
    expect(cleanup.status, `denylist 규칙 지우기: ${cleanup.text}`).toBe(200);

    await visit(page, "/admin/audit", "감사 로그");
    await expect(page.getByRole("button", { name: "펼치기", exact: true }).first()).toBeVisible();
    await assertTableOverflows(page);
    await assertLayoutSane(page, { sidebarFixed: false, minTableCells: 12 });
    await assertCellsOneLine(page, "main table tbody tr td:nth-child(2)", "감사 로그 시각 칸");
  });

  // 본문 열(dms-k8s 08cba773 이식 -- 2026-11-26 사용자 결정 「A안」, AppShell main 의 mx-auto max-w-[90rem]): 넓은 창(1920)에서는
  // 최대 1440 열이 사이드바 오른쪽 영역 가운데에 서고, 1680 이하 창(1280)에서는 예전처럼 여백 없이 영역을 꽉 채운다(L5 --
  // helpers/layout assertMainColumn). 네 화면의 h1 왼쪽이 같아야 한다: 기준선은 본문 열의 왼쪽 하나다 -- 한 화면이 스스로
  // mx-auto 하면(2026-08-16 사용자 지적 유형) 그 화면 제목만 옆으로 튄다. 화면은 넓은 표(마운트 현황)·목록(전체 작업)·
  // 제출 위저드(단일 작업)·카드(대시보드) 한 벌씩이다.
  test("본문 열: 1920 에서 최대 1440 가운데 · 1280 에서 여백 없음 · 화면 제목 기준선 하나", async ({ page }) => {
    await apiLogin(page);
    const screens: Array<[string, () => Promise<void>, number]> = [
      ["대시보드", () => visit(page, "/admin/dashboard", "대시보드"), 0],
      ["전체 작업", () => visit(page, "/jobs", "전체 작업"), 4],
      ["단일 작업", () => visit(page, "/jobs/new", "단일 작업"), 0],
      ["마운트 현황", () => visitMounts(page), 6],
    ];
    for (const [width, height] of [[1920, 1080], [1280, 900]] as const) {
      await page.setViewportSize({ width, height });
      const h1Lefts: Array<[string, number | null]> = [];
      for (const [name, go, minTableCells] of screens) {
        await go();
        await assertLayoutSane(page, { minTableCells });
        const col = await assertMainColumn(page);
        if (width === 1920) {
          // 1920 − 240 = 1680 > 1440 -- 열이 실제로 묶이고 좌우에 여백이 생겨야 한다(여백 0 이면 가운데 단언이 공허하다).
          expect(col.width, `${name} 1920: 본문 열 폭`).toBeLessThanOrEqual(1440.5);
          expect(col.left - 240, `${name} 1920: 왼쪽 여백이 없다 -- 열이 가운데로 가지 않았다`).toBeGreaterThan(10);
        } else {
          expect(Math.abs(col.left - 240), `${name} 1280: main.left ${col.left} -- 좁은 창은 사이드바에 붙어야 한다`).toBeLessThanOrEqual(0.5);
          expect(Math.abs(col.right - col.clientWidth),
                 `${name} 1280: main.right ${col.right} ≠ clientWidth ${col.clientWidth} -- 좁은 창에 오른쪽 여백이 생겼다`).toBeLessThanOrEqual(0.5);
        }
        h1Lefts.push([name, col.h1Left]);
      }
      for (const [name, left] of h1Lefts) expect(left, `${width}: ${name} 화면 제목(h1)이 main 안에 없다`).not.toBeNull();
      const [firstName, firstLeft] = h1Lefts[0];
      for (const [name, left] of h1Lefts.slice(1)) {
        expect(Math.abs((left as number) - (firstLeft as number)),
               `${width}: ${name} 제목 왼쪽 ${left} ≠ ${firstName} ${firstLeft} -- 화면이 본문 열의 왼쪽 기준선을 벗어났다(혼자 mx-auto?)`)
          .toBeLessThanOrEqual(0.5);
      }
    }
  });
});
