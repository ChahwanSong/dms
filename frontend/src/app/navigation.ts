import { matchPath } from "react-router-dom";
import type { LucideIcon } from "lucide-react";
import {
  Ban, Boxes, CalendarClock, Database, FilePlus, FolderCog, Grid3x3, Hammer,
  Layers, LayoutDashboard, ListTodo, Mail, Rocket, ScrollText,
  Server, Settings, Shield, ShieldAlert, ShipWheel, SlidersHorizontal, TrendingUp, Users,
} from "lucide-react";

// 메뉴는 **데이터가 진실**이다(슬라이스 31 T2): 항목 추가·이동은 아래 배열 한 줄이고,
// AppShell 은 이 데이터를 렌더만 한다. adminOnly 는 표시 게이트일 뿐 보안이 아니다 --
// 진짜 차단은 라우터의 RequireRole(role="admin")과 서버가 한다.

export interface NavItem { path: string; label: string; icon: LucideIcon; adminOnly?: boolean }
// 접힘: 그룹 토글은 서로 독립(사용자 결정 2026-08-19 — 아코디언은 같은 날
// 도입했다가 해제). 로그인 직후엔 **모든 그룹이 펼쳐져** 있고 이후 사용자가 접고 편 상태는
// 화면을 오가도 유지되므로(AppShell·lib/navState, 2026-09-30 사용자 결정) 그룹별 접힘 기본
// 필드는 없다 -- 경로 이동은 그룹을 자동으로 열지 않는다(접힌 그룹은 헤더에 "현재 화면" 표식).
export interface NavGroup { label: string; items: NavItem[]; adminOnly?: boolean }
export interface NavSection {           // 최상위: 지금은 DMS 뿐(NAS·Monitoring 추후 추가)
  label: string; icon: LucideIcon;
  groups?: NavGroup[];                  // DMS
  path?: string;                        // 미래의 단일 링크 섹션용(현재 미사용)
}

// 항목 라벨은 기존 사이드바 문구 그대로다 -- router.test 가 「사이드바 라벨 = h1」
// 짝을 단언하는 화면(릴리스 등)이 있어 문구를 바꾸면 화면까지 연쇄로 바꿔야 한다.
// 그룹 순서(사용자 조정, 2026-08-13): 홈=대시보드(운영)와 짝.
export const NAVIGATION: NavSection[] = [
  {
    label: "DMS", icon: Boxes,
    groups: [
      {
        label: "운영", adminOnly: true,
        items: [
          { path: "/admin/dashboard", label: "대시보드", icon: LayoutDashboard },
          // 사용량 분석(2026-08-23): 디렉터리별 scan 이력(실 사용량·데이터 온도)
          // 시계열 — 전 요청자 통합이라 운영 그룹(admin 전용)이다. 하위 화면(경로별·스토리지별, 2026-10-29)은
          // 사이드바가 아니라 화면 안 탭(UsageTabs)이다(k8s 연동·빌드 선례).
          { path: "/admin/usage", label: "사용량 분석", icon: TrendingUp },
          // 빌드·릴리스·컨트롤 상태·아티팩트 경로는 관리 그룹으로 옮겼다(사용자 결정 2026-11-25) -- 운영 그룹은 「보는」 화면
          // (대시보드·사용량 분석)만 남는다.
        ],
      },
      {
        // 슬라이스 37(사용자 결정): 「작업 제출」→「단일 작업」(배치 작업과 같은
        // 성격의 단일 항목 제출). 「내 스캔 경로」·「scan 실행」 메뉴는 제거 --
        // scan 은 단일 작업(운영자 전용 연산)으로 흡수됐다.
        // 순서: 제출 동선 둘(단일 작업·배치 작업) 다음에 목록(전체 작업) -- 단일이 전체보다
        // 위(사용자 결정 2026-08-19), 배치 작업은 운영 그룹에서 이리로(사용자 결정 2026-10-01
        // "작업 밑에 둬야"). 배치는 관리자 전용 화면(/admin/batches, RequireRole)이라 항목에
        // adminOnly -- 그룹은 모두에게 보이고 사용자에겐 단일·전체 두 항목만 남는다.
        // 「전체 작업」(구 「내 작업」, 개명 2026-08-22): 운영자는 전 요청, 사용자는 자기
        // 요청 -- 요청자 열·필터·무한 스크롤이 붙었다.
        // 「배치 스케줄러」(2026-11-16 사용자 결정): 배치 작업 바로 아래 -- 정해진 KST 시각에 배치 「전체 재실행」. 배치와 같은
        // 관리자 전용 화면(/admin/batch-schedules, RequireRole).
        label: "작업",
        items: [
          { path: "/jobs/new", label: "단일 작업", icon: FilePlus },
          { path: "/admin/batches", label: "배치 작업", icon: Layers, adminOnly: true },
          { path: "/admin/batch-schedules", label: "배치 스케줄러", icon: CalendarClock, adminOnly: true },
          { path: "/jobs", label: "전체 작업", icon: ListTodo },
        ],
      },
      {
        label: "스토리지", adminOnly: true,
        items: [
          { path: "/admin/storages", label: "스토리지", icon: Database },
          // 2026-11-23 노드×스토리지 마운트 매트릭스 — 스토리지 바로 아래(스토리지의 하위 관점, 사용자 요청 「스토리지 하위에 마운트
          // 현황 메뉴」). 경로가 /admin/storages 의 하위라 최장 접두 일치로 이 항목만 켜진다. 아이콘은 HardDrive 가 아니다(브랜드 로고).
          { path: "/admin/storages/mounts", label: "마운트 현황", icon: Grid3x3 },
          // k8s 연동(dms-k8s, 2026-10-25 설계 §7): 호출 노드·클러스터 등록·StorageClass 매핑·PV 탐색·사용자 권한·동기화
          // 이력 -- 하위 여섯 화면은 사이드바가 아니라 화면 안 탭(K8sTabs)이다(빌드 선례). 스토리지와 노드 사이: PV 는
          // 스토리지의 한 종류이고, 호출 노드는 노드 화면의 노드다.
          { path: "/admin/k8s", label: "k8s 연동", icon: ShipWheel },
          { path: "/admin/nodes", label: "노드", icon: Server },
        ],
      },
      {
        label: "관리", adminOnly: true,
        items: [
          { path: "/admin/accounts", label: "계정", icon: Users },
          { path: "/admin/policies", label: "정책", icon: Shield },
          { path: "/admin/denylist", label: "denylist", icon: Ban },
          { path: "/admin/audit", label: "감사 로그", icon: ScrollText },
          // 보안 이벤트(2026-11-03): 로그인·인증번호 보호 장치 상태 + 인증번호 잠금 해제 + 보안 이벤트 목록 -- 감사 로그 바로 뒤
          // (둘 다 「누가 언제 무엇을」 기록을 보는 화면이다).
          { path: "/admin/security", label: "보안 이벤트", icon: ShieldAlert },
          // 메일 설정(2026-10-01): 인증 메일(Knox 릴레이) 연결값 -- 계정 셀프서비스의 운영 설정이라 관리 그룹.
          { path: "/admin/mail", label: "메일 설정", icon: Mail },
          // 포탈 설정(2026-10-02): 포탈 이름의 서브네임(사이트 표시 이름).
          { path: "/admin/portal", label: "포탈 설정", icon: Settings },
          // 운영 그룹에서 이동(사용자 결정 2026-11-25): 빌드·릴리스·컨트롤 상태·아티팩트 경로는 배포·제어면 설정이라 관리 그룹의
          // 끝에 예전 상대 순서 그대로 둔다. 경로·화면·DETAIL_ROUTES(빌드 이력·이미지 관리·빌드 상세)는 그대로 -- 크럼만 「관리」가 된다.
          // (아티팩트 경로는 2026-08-18 스토리지 → 운영으로 옮겼던 항목이다 -- 잡 산출물 저장 위치라 스토리지 등록보다 설정에 가깝다.)
          { path: "/admin/builds", label: "빌드", icon: Hammer },
          { path: "/admin/releases", label: "릴리스", icon: Rocket },
          { path: "/admin/control", label: "컨트롤 상태", icon: SlidersHorizontal },
          { path: "/admin/artifact-base", label: "아티팩트 경로", icon: FolderCog },
        ],
      },
    ],
  },
];

// 사이드바 밖 상세 라우트 → 브레드크럼 부모 매핑(react-router matchPath 패턴).
// /admin/batches/new 가 :batchId 보다 앞인 것은 router.tsx 의 라우트 순서와 같은
// 이유다 -- 패턴상 "new" 도 :batchId 에 매칭되므로 구체적인 쪽이 먼저 물어야 한다.
export const DETAIL_ROUTES = [
  { pattern: "/jobs/:requestId", label: "요청 상세", parent: "/jobs" },
  { pattern: "/admin/batches/new", label: "배치 생성", parent: "/admin/batches" },
  { pattern: "/admin/batches/:batchId", label: "배치 상세", parent: "/admin/batches" },
  // 빌드 이력은 사이드바 항목이 아니라 「빌드」의 하위 페이지(탭)다 -- 여기 있어야
  // 크럼이 「… > 빌드 > 빌드 이력」이 되고 사이드바가 「빌드」를 활성으로 칠한다.
  // ":buildId" 보다 앞인 것도 batches/new 와 같은 이유다("history" 가 매칭된다).
  { pattern: "/admin/builds/history", label: "빌드 이력", parent: "/admin/builds" },
  { pattern: "/admin/builds/images", label: "이미지 관리", parent: "/admin/builds" },
  { pattern: "/admin/builds/:buildId", label: "빌드 상세", parent: "/admin/builds" },
  // k8s 연동의 하위 화면(탭) -- 라벨은 탭(K8sTabs)·h1 과 같은 문자열이다. :param 패턴이 없어 순서 함정은 없다.
  { pattern: "/admin/k8s/clusters", label: "클러스터", parent: "/admin/k8s" },
  { pattern: "/admin/k8s/storageclasses", label: "StorageClass", parent: "/admin/k8s" },
  { pattern: "/admin/k8s/volumes", label: "PV 탐색", parent: "/admin/k8s" },
  { pattern: "/admin/k8s/access", label: "사용자 권한", parent: "/admin/k8s" },
  { pattern: "/admin/k8s/history", label: "동기화 이력", parent: "/admin/k8s" },
  // 사용량 분석의 하위 화면(탭, 2026-10-29) -- 라벨은 탭(UsageTabs)·h1 과 같은 문자열. 「경로별」은 사이드바 항목 자체(/admin/usage)다.
  { pattern: "/admin/usage/storages", label: "스토리지별", parent: "/admin/usage" },
  { pattern: "/admin/usage/breakdown", label: "소속별", parent: "/admin/usage" },
  // 정책의 하위 화면(탭, 2026-12-22) -- 라벨은 탭(PolicyTabs)과 같은 문자열. /admin/policies 자체는 dsync 로 옮긴다(router.tsx).
  { pattern: "/admin/policies/dsync", label: "dsync", parent: "/admin/policies" },
  { pattern: "/admin/policies/nsync", label: "nsync", parent: "/admin/policies" },
  { pattern: "/admin/policies/scan", label: "scan", parent: "/admin/policies" },
  { pattern: "/admin/policies/rm", label: "rm", parent: "/admin/policies" },
  { pattern: "/admin/policies/sync-pairs", label: "사용자 Sync 허용 쌍", parent: "/admin/policies" },
] as const;

// 사이드바 활성 항목: **최장 접두 일치 하나만**. NavLink 기본 판정(접두 일치)은
// /jobs/new 에서 /jobs(내 작업)까지 함께 켠다(형제가 접두 관계인 유일한 쌍) --
// end 를 달면 이번엔 상세(/jobs/:id, /admin/builds/history …)에서 부모 음영이
// 꺼진다. "가장 구체적인 항목 하나"가 두 경우를 모두 맞춘다.
export function activeNavPath(pathname: string): string | null {
  let best: string | null = null;
  const consider = (p: string | undefined) => {
    // 경계 '/' 필수: /jobs 가 /jobs-archive 류를 잘못 물지 않게.
    if (p !== undefined && (pathname === p || pathname.startsWith(p + "/"))) {
      if (best === null || p.length > best.length) best = p;
    }
  };
  for (const section of NAVIGATION) {
    consider(section.path);   // 미래의 단일 링크 섹션(NAS 등)도 같은 규칙
    for (const group of section.groups ?? []) {
      for (const item of group.items) consider(item.path);
    }
  }
  return best;
}

export interface Crumb { label: string; path?: string }

/** 경로 → 브레드크럼(HOME > 섹션 > 그룹 > 항목 [> 상세]). 미지 경로는 HOME 만. */
export function breadcrumbFor(pathname: string): Crumb[] {
  const home: Crumb = { label: "HOME", path: "/" };
  // 1) 사이드바 항목 직격을 먼저 스캔한다 -- /jobs/new 는 "/jobs/:requestId" 에도
  //    매칭되므로, 상세 패턴을 먼저 보면 "작업 제출"이 "요청 상세" 크럼을 단다.
  for (const section of NAVIGATION) {
    if (section.path !== undefined && matchPath(section.path, pathname) !== null)
      return [home, { label: section.label, path: section.path }];
    for (const group of section.groups ?? [])
      for (const item of group.items)
        if (matchPath(item.path, pathname) !== null)
          return [home, { label: section.label }, { label: group.label },
                  { label: item.label, path: item.path }];
  }
  // 2) 상세 라우트: 부모 항목의 크럼 사슬(부모는 링크 경로를 가진다) + 상세 라벨.
  for (const detail of DETAIL_ROUTES)
    if (matchPath(detail.pattern, pathname) !== null)
      return [...breadcrumbFor(detail.parent), { label: detail.label }];
  return [home];
}

/** 로그인 뒤 돌아갈 곳(2026-11-11). RequireRole 이 401 로 /login 에 보낼 때 location.state.from 에 원래 주소(pathname+search+
 *  hash)를 싣고, 로그인이 성공하면 이 값으로 replace 이동한다 -- 예전엔 늘 「/」라 공유받은 /jobs/<id> 딥링크·세션 만료 직전
 *  화면을 잃었다. 앱 내부 경로만 받는다: 「/」로 시작하고 「//」·「/\」(프로토콜 상대 URL -- 다른 출처로 읽힌다)가 아니며 /login
 *  자신이 아닐 때. 그 밖(없음·문자열 아님)은 「/」(Home 이 역할별로 보낸다). 관리자 화면이면 RequireRole 이 역할을 다시 본다. */
export function loginReturnPath(state: unknown): string {
  const from = typeof state === "object" && state !== null ? (state as { from?: unknown }).from : undefined;
  if (typeof from !== "string" || !from.startsWith("/") || from.startsWith("//") || from.startsWith("/\\")) return "/";
  if (/^\/login(?:[/?#]|$)/.test(from)) return "/";
  return from;
}
