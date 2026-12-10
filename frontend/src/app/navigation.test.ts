import { describe, expect, test } from "vitest";
import { NAVIGATION, activeNavPath, breadcrumbFor, loginReturnPath } from "./navigation";
import type { NavItem } from "./navigation";

// 메뉴는 데이터가 진실이다(슬라이스 31 T2) -- 이 파일은 그 데이터가 "현행 사이드바
// 전수"와 어긋나지 않음을 못 박는다. 항목 한 줄이 사라지면 여기가 문다(뮤테이션
// 증명 대상). 슬라이스 37: 내 스캔 경로·scan 실행 제거(scan 은 단일 작업으로 흡수),
// 아티팩트 경로는 운영으로 이동. 2026-08-23: 운영에 사용량 분석(/admin/usage)
// 추가 -- 작업2+스토리지2+운영7+관리4 = 15링크. 2026-11-25: 빌드·릴리스·컨트롤 상태·아티팩트 경로를 운영 → 관리로
// 옮겼다(링크 수 불변) -- 지금은 운영2+작업4+스토리지3+관리10 = 19링크.

/** DMS 섹션의 모든 항목을 (그룹 라벨과 함께) 평탄화한다. */
function dmsItems(): { group: string; groupAdminOnly: boolean; item: NavItem }[] {
  const dms = NAVIGATION.find((s) => s.groups !== undefined);
  expect(dms, "그룹을 가진 DMS 섹션이 있어야 한다").toBeDefined();
  return (dms!.groups ?? []).flatMap((g) =>
    g.items.map((item) => ({ group: g.label, groupAdminOnly: g.adminOnly === true, item })));
}

// 2026-11-16: 작업 그룹에 배치 스케줄러(/admin/batch-schedules, 관리자 전용) 추가 -- 18링크.
// 2026-11-23: 스토리지 그룹에 마운트 현황(/admin/mounts) 추가 -- 19링크.
test("현행 사이드바 19링크가 전부 데이터에 있다(전수 -- 초과도 누락도 없다)", () => {
  const paths = dmsItems().map((x) => x.item.path).sort();
  expect(paths).toEqual([
    "/admin/accounts", "/admin/artifact-base", "/admin/audit", "/admin/batch-schedules", "/admin/batches",
    "/admin/builds", "/admin/control", "/admin/dashboard", "/admin/denylist", "/admin/mail",
    "/admin/mounts", "/admin/nodes", "/admin/policies", "/admin/portal", "/admin/releases",
    "/admin/storages", "/admin/usage", "/jobs", "/jobs/new",
  ].sort());
});

test("스토리지 그룹은 스토리지 → 마운트 현황 → 노드 순서다(2026-11-23 사용자 요청 「스토리지 하위 마운트 현황」)", () => {
  const storage = (NAVIGATION[0].groups ?? []).find((g) => g.label === "스토리지")!;
  expect(storage.adminOnly).toBe(true);
  expect(storage.items.map((i) => i.label)).toEqual(["스토리지", "마운트 현황", "노드"]);
  expect(storage.items.map((i) => i.path)).toEqual(["/admin/storages", "/admin/mounts", "/admin/nodes"]);
  expect(breadcrumbFor("/admin/mounts").map((c) => c.label)).toEqual(["HOME", "DMS", "스토리지", "마운트 현황"]);
  expect(activeNavPath("/admin/mounts")).toBe("/admin/mounts");
});

test("관리 그룹(관리자 전용) 순서: 빌드~아티팩트 경로는 포탈 설정 뒤다(2026-11-25 사용자 결정 -- 운영 → 관리)", () => {
  const admin = (NAVIGATION[0].groups ?? []).find((g) => g.label === "관리")!;
  expect(admin.adminOnly).toBe(true);
  expect(admin.items.map((i) => i.label))
    .toEqual(["계정", "정책", "denylist", "감사 로그", "메일 설정", "포탈 설정",
              "빌드", "릴리스", "컨트롤 상태", "아티팩트 경로"]);
});

test("운영 그룹(관리자 전용)에는 대시보드·사용량 분석만 남는다(2026-11-25 사용자 결정 -- 빌드 등 넷은 관리로)", () => {
  const ops = (NAVIGATION[0].groups ?? []).find((g) => g.label === "운영")!;
  expect(ops.adminOnly).toBe(true);
  expect(ops.items.map((i) => i.label)).toEqual(["대시보드", "사용량 분석"]);
});

test.each([
  ["/admin/builds", "빌드"], ["/admin/releases", "릴리스"], ["/admin/control", "컨트롤 상태"],
  ["/admin/artifact-base", "아티팩트 경로"],
])("%s 크럼은 「관리」 아래 「%s」이고 경로는 그대로다(2026-11-25)", (path, label) => {
  expect(breadcrumbFor(path).map((c) => c.label)).toEqual(["HOME", "DMS", "관리", label]);
  expect(activeNavPath(path)).toBe(path);
});

test("adminOnly 표시가 기존 isAdmin 게이트와 일치한다", () => {
  // 비관리자에게는 /jobs·/jobs/new 만 보인다 -- 그룹 또는 항목의 adminOnly 로
  // 같은 게이트가 재현돼야 한다(항목이 새 통로로 새면 안 된다).
  const visibleToUser = dmsItems()
    .filter((x) => !x.groupAdminOnly && x.item.adminOnly !== true)
    .map((x) => x.item.path)
    .sort();
  expect(visibleToUser).toEqual(["/jobs", "/jobs/new"]);
});

test("최상위 섹션은 DMS 하나뿐이다(NAS·Monitoring 은 추후 추가 — 데이터에서 제거됨)", () => {
  expect(NAVIGATION.map((s) => s.label)).toEqual(["DMS"]);
});

test("그룹 순서는 운영·작업·스토리지·관리다(접힘은 AppShell 아코디언이 정한다)", () => {
  // 홈=대시보드(운영)와 짝: 로그인 직후엔 활성 그룹(운영)만 열린다 -- 열림
  // 접힘 상태는 데이터가 아니라 AppShell(lib/navState -- 사용자 토글 유지)의 몫이라 여기선 순서만.
  const groups = NAVIGATION[0].groups ?? [];
  expect(groups.map((g) => g.label)).toEqual(["운영", "작업", "스토리지", "관리"]);
});

test("작업 그룹은 단일 작업(제출)이 내 작업(목록)보다 위다(사용자 결정 2026-08-19)", () => {
  const jobs = (NAVIGATION[0].groups ?? []).find((g) => g.label === "작업")!;
  expect(jobs.items.map((i) => i.label)).toEqual(["단일 작업", "배치 작업", "배치 스케줄러", "전체 작업"]);
});

test("배치 스케줄러는 작업 그룹의 관리자 전용 항목이고 배치 작업 바로 아래다(2026-11-16 사용자 결정)", () => {
  const jobs = (NAVIGATION[0].groups ?? []).find((g) => g.label === "작업")!;
  const paths = jobs.items.map((i) => i.path);
  expect(paths.indexOf("/admin/batch-schedules")).toBe(paths.indexOf("/admin/batches") + 1);
  expect(jobs.items.find((i) => i.path === "/admin/batch-schedules")?.adminOnly).toBe(true);
  expect(breadcrumbFor("/admin/batch-schedules").map((c) => c.label)).toEqual(["HOME", "DMS", "작업", "배치 스케줄러"]);
  // 자기 경로가 활성이고, 접두가 비슷한 배치 작업(/admin/batches)은 이 경로를 물지 않는다(경계 '/' 규칙).
  expect(activeNavPath("/admin/batch-schedules")).toBe("/admin/batch-schedules");
  expect(activeNavPath("/admin/batches/x")).toBe("/admin/batches");
  expect(activeNavPath("/admin/batches")).toBe("/admin/batches");
});

describe("breadcrumbFor", () => {
  test("상세 라우트: /jobs/abc = HOME>DMS>작업>내 작업>요청 상세", () => {
    expect(breadcrumbFor("/jobs/abc").map((c) => c.label))
      .toEqual(["HOME", "DMS", "작업", "전체 작업", "요청 상세"]);
  });

  test("사이드바 항목: /admin/storages = HOME>DMS>스토리지>스토리지", () => {
    expect(breadcrumbFor("/admin/storages").map((c) => c.label))
      .toEqual(["HOME", "DMS", "스토리지", "스토리지"]);
  });

  test("/jobs/new 는 상세 패턴(:requestId)이 아니라 항목이 이긴다", () => {
    // matchPath("/jobs/:requestId", "/jobs/new") 도 참이라 -- 항목 스캔이 먼저가
    // 아니면 "단일 작업" 화면이 "요청 상세" 크럼을 달게 된다.
    expect(breadcrumbFor("/jobs/new").map((c) => c.label))
      .toEqual(["HOME", "DMS", "작업", "단일 작업"]);
  });

  test("HOME 은 / 링크, 마지막 크럼은 현재 화면(경로 유무 무관)", () => {
    const crumbs = breadcrumbFor("/jobs/abc");
    expect(crumbs[0]).toEqual({ label: "HOME", path: "/" });
    // 부모 항목("내 작업")은 되돌아갈 링크 경로를 가진다.
    expect(crumbs[3]).toEqual({ label: "전체 작업", path: "/jobs" });
  });

  test("미지 경로는 HOME 만", () => {
    expect(breadcrumbFor("/no-such-route")).toEqual([{ label: "HOME", path: "/" }]);
  });

  test("미지 경로는 HOME 만(placeholder 제거 후 /nas 도 미지다)", () => {
    expect(breadcrumbFor("/nas").map((c) => c.label)).toEqual(["HOME"]);
  });

  // 빌드는 사이드바 항목 하나(「빌드」) 아래 하위 페이지 둘(빌드하기·빌드 이력)이다 --
  // 이력은 사이드바에 없으므로 DETAIL_ROUTES 를 타야 크럼과 활성 항목(「빌드」)을 얻는다.
  test("빌드 이력은 「빌드」 항목 아래 크럼을 단다", () => {
    expect(breadcrumbFor("/admin/builds/history").map((c) => c.label))
      .toEqual(["HOME", "DMS", "관리", "빌드", "빌드 이력"]);
    expect(activeNavPath("/admin/builds/history")).toBe("/admin/builds");
  });

  test("「history」가 :buildId 로 먹히지 않는다(DETAIL_ROUTES 순서)", () => {
    // matchPath("/admin/builds/:buildId", "/admin/builds/history") 도 참이라 --
    // 구체적인 쪽(history)이 먼저 물지 않으면 이력 화면이 "빌드 상세" 크럼을 단다
    // (/admin/batches/new vs :batchId 와 같은 함정).
    const last = (path: string) => {
      const crumbs = breadcrumbFor(path);
      return crumbs[crumbs.length - 1].label;
    };
    expect(last("/admin/builds/history")).toBe("빌드 이력");
    expect(last("/admin/builds/abc123")).toBe("빌드 상세");
  });
});

describe("activeNavPath — 사이드바 활성은 최장 일치 하나", () => {
  test("접두 형제(/jobs vs /jobs/new)에서 구체적인 쪽만 켠다(사용자 보고 결함)", () => {
    expect(activeNavPath("/jobs/new")).toBe("/jobs/new");   // 내 작업이 함께 켜지면 안 됨
    expect(activeNavPath("/jobs")).toBe("/jobs");
  });

  test("상세 경로에서는 부모 항목이 켜진다(end 방식이 잃는 성질)", () => {
    expect(activeNavPath("/jobs/abc123")).toBe("/jobs");
    expect(activeNavPath("/admin/batches/xyz")).toBe("/admin/batches");
    expect(activeNavPath("/admin/builds/history")).toBe("/admin/builds");
    expect(activeNavPath("/admin/builds/images")).toBe("/admin/builds");
  });

  test("경계 '/' 없는 유사 접두는 물지 않고, 무매칭은 null", () => {
    expect(activeNavPath("/jobs-archive")).toBeNull();
    expect(activeNavPath("/nowhere")).toBeNull();
  });
});

test("배치 작업은 작업 그룹의 관리자 전용 항목이다(사용자 결정 2026-10-01: 운영 → 작업)", () => {
  const groups = NAVIGATION[0].groups ?? [];
  const jobs = groups.find((g) => g.label === "작업")!;
  const ops = groups.find((g) => g.label === "운영")!;
  expect(jobs.adminOnly).toBeUndefined();              // 그룹은 모두에게 보인다
  expect(jobs.items.find((i) => i.path === "/admin/batches")?.adminOnly).toBe(true);
  expect(ops.items.map((i) => i.path)).not.toContain("/admin/batches");
  // 크럼도 새 자리를 따른다(상세 라우트는 부모 항목으로 귀속)
  expect(breadcrumbFor("/admin/batches").map((c) => c.label)).toEqual(["HOME", "DMS", "작업", "배치 작업"]);
  expect(breadcrumbFor("/admin/batches/abc").map((c) => c.label))
    .toEqual(["HOME", "DMS", "작업", "배치 작업", "배치 상세"]);
});

// 로그인 뒤 복귀(2026-12-10, dms-k8s 73d29c1e 이식): RequireRole 이 실은 state.from 중 앱 내부 경로만 받는다(그 밖은 「/」 --
// Home 이 역할별로 보낸다). state 는 history.state 라 같은 출처 스크립트·옛 기록이 무엇이든 넣을 수 있다 -- 열린 리다이렉트 금지.
test("loginReturnPath: 내부 경로만 돌려주고 외부·프로토콜 상대·/login·이상한 값은 「/」", () => {
  expect(loginReturnPath({ from: "/jobs/r-1?tab=log#x" })).toBe("/jobs/r-1?tab=log#x");
  expect(loginReturnPath({ from: "/admin/batches/b1" })).toBe("/admin/batches/b1");
  for (const bad of [null, undefined, "x", 3, {}, { from: 1 }, { from: "" }, { from: "jobs" },
                     { from: "//evil.example/x" }, { from: "/\\evil.example" }, { from: "https://evil.example/" },
                     { from: "javascript:alert(1)" }, { from: " /jobs" },
                     // 브라우저 URL 파서가 탭·개행을 지우면 「//evil.example」(프로토콜 상대)이 되는 값(ssc 추가)
                     { from: "/\t/evil.example" }, { from: "/\n/evil.example" }, { from: "/jobs\u0000" },
                     { from: "/login" }, { from: "/login?x=1" }, { from: "/login#a" }, { from: "/login/" }]) {
    expect(loginReturnPath(bad)).toBe("/");
  }
  // /login 으로 시작할 뿐 다른 경로는 그대로(접두 오판 금지)
  expect(loginReturnPath({ from: "/loginx" })).toBe("/loginx");
});
