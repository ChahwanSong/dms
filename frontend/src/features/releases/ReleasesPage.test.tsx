import { describe, it, expect, beforeAll, afterEach, afterAll, vi } from "vitest";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { ReleasesPage } from "./ReleasesPage";

const TARGETS = {
  registry_ok: true,
  targets: [
    { component: "dms-agent", kind: "DaemonSet", workload: "dms-agent",
      container: "agent", repository: "dms-agent",
      current_image: "pkg-01:5000/dms-agent:dev5", tags: ["dev5", "dev6"] },
    { component: "dms-api", kind: "Deployment", workload: "dms-api",
      container: "api", repository: "dms",
      current_image: "pkg-01:5000/dms:d22", tags: ["d22", "d23"] },
    { component: "job-image", kind: "ConfigOverride", workload: "control_state",
      container: "-", repository: "dms-mpifileutils",
      current_image: "pkg-01:5000/dms-mpifileutils:d53", tags: ["d53", "d80"] },
    { component: "dms-controller", kind: "Deployment", workload: "dms-controller",
      container: "controller", repository: "dms",
      current_image: "pkg-01:5000/dms:d22", tags: ["d22", "d23"] },
  ],
};
const HISTORY = {
  current: {
    "dms-api": { id: 1, component: "dms-api", image: "pkg-01:5000/dms:d22",
                 tag: "d22", digest: null, state: "Applied", reason_code: null,
                 actor: "ops", applied_at: "2026-08-06T00:00:00Z" },
  },
  history: [
    { id: 1, component: "dms-api", image: "pkg-01:5000/dms:d22", tag: "d22",
      digest: null, state: "Applied", reason_code: null, actor: "ops",
      applied_at: "2026-08-06T00:00:00Z" },
    { id: 2, component: "dms-agent", image: "pkg-01:5000/dms-agent:dev4",
      tag: "dev4", digest: null, state: "Failed",
      reason_code: "rollout_timeout", actor: "ops",
      applied_at: "2026-08-05T00:00:00Z" },
  ],
};

const server = setupServer(
  http.get("/api/admin/releases/targets", () => HttpResponse.json(TARGETS)),
  http.get("/api/admin/releases", () => HttpResponse.json(HISTORY)),
);
beforeAll(() => server.listen());
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

const wrap = (ui: React.ReactNode) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>);
};

describe("ReleasesPage", () => {
  it("세 컴포넌트와 현재 이미지를 렌더한다", async () => {
    wrap(<ReleasesPage />);
    expect(await screen.findByRole("heading", { name: "릴리스" })).toBeInTheDocument();
    expect(screen.getByText("pkg-01:5000/dms-agent:dev5")).toBeInTheDocument();
    expect(screen.getByLabelText("dms-controller")).toBeInTheDocument();
  });

  it("로드된 화면에 컨트롤러 재시작 경고가 있다", async () => {
    // findByText만 쓰면 targets 로딩 중 렌더에 걸려 통과해 버린다 -- 그 상태에서는
    // Card 안의 경고가 아직 존재하지도 않는다. 표가 그려진 뒤에 단언해야
    // "Card에서 경고를 지웠다"는 회귀가 잡힌다(설계 §8: 조건 없이 항상 보인다).
    wrap(<ReleasesPage />);
    await screen.findByRole("heading", { name: "릴리스" });
    expect(screen.getByLabelText("dms-controller")).toBeInTheDocument();
    expect(screen.getByText(/컨트롤러가 재시작되어 롤아웃 추적이 잠시 끊깁니다/))
      .toBeInTheDocument();
  });

  it("targets를 기다리는 로딩 화면에도 경고가 있다", async () => {
    // targets는 최악 30초다(컴포넌트 3종 × 10초 타임아웃). 그 동안 경고가 없으면
    // 운영자는 고르기 전에 읽어야 할 문구를 못 읽는다.
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    server.use(http.get("/api/admin/releases/targets", async () => {
      await gate;
      return HttpResponse.json(TARGETS);
    }));
    wrap(<ReleasesPage />);
    expect(await screen.findByText("불러오는 중…")).toBeInTheDocument();
    expect(screen.getByText(/컨트롤러가 재시작되어 롤아웃 추적이 잠시 끊깁니다/))
      .toBeInTheDocument();
    release();
    await screen.findByRole("heading", { name: "릴리스" });
  });

  it("선택이 없으면 제출이 비활성이고, 선택한 것만 한 배치로 보낸다", async () => {
    let posted: unknown = null;
    server.use(http.post("/api/admin/releases", async ({ request }) => {
      posted = await request.json();
      return HttpResponse.json({ items: [] }, { status: 202 });
    }));
    wrap(<ReleasesPage />);
    await screen.findByRole("heading", { name: "릴리스" });
    expect(screen.getByRole("button", { name: "롤아웃 시작" })).toBeDisabled();
    await userEvent.selectOptions(screen.getByLabelText("dms-agent"), "dev6");
    await userEvent.click(screen.getByRole("button", { name: "롤아웃 시작" }));
    await waitFor(() => expect(posted).toEqual({
      items: [{ component: "dms-agent", tag: "dev6" }] }));
  });

  it("서버 거절을 한국어로 보여준다", async () => {
    // 2026-12-12: 옛 예시 same_tag(현재 태그 거부)는 없어졌다 -- 같은 태그도 다시 배포한다. 같은 태그인데 digest 를 못 읽으면 거부다.
    server.use(http.post("/api/admin/releases", () =>
      HttpResponse.json({ detail: "release_digest_unavailable" }, { status: 409 })));
    wrap(<ReleasesPage />);
    await screen.findByRole("heading", { name: "릴리스" });
    await userEvent.selectOptions(screen.getByLabelText("dms-agent"), "dev5");
    await userEvent.click(screen.getByRole("button", { name: "롤아웃 시작" }));
    expect(await screen.findByText(/이미지 정보\(digest\)를 읽지 못해 배포하지 않았습니다/)).toBeInTheDocument();
    expect(screen.getByLabelText("dms-agent")).toHaveValue("dev5");   // 실패하면 선택을 남겨 다시 낼 수 있다
  });

  it("지금 배포된 태그를 모르는 행은 태그를 고르면 재배포로 처리된다고 말한다", async () => {
    server.use(http.get("/api/admin/releases/targets", () => HttpResponse.json({ registry_ok: true, targets: [
      { component: "dms-api", current_image: null, tags: ["d23", "d22"], built: {}, live_digest: null, tag_digest: null },
      { component: "dms-agent", current_image: "r:5000/dms-agent", tags: ["d23"], built: {}, live_digest: null, tag_digest: null },
      { component: "job-image", current_image: null, tags: ["d23"], built: {}, live_digest: null, tag_digest: null }] })));
    wrap(<ReleasesPage />);
    await userEvent.selectOptions(await screen.findByLabelText("dms-api"), "d23");
    expect(screen.getByText("지금 배포된 태그를 확인하지 못했습니다 — 같은 태그일 수 있어 재배포로 처리합니다(파드를 다시 만듭니다).")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("dms-api"), "");
    expect(screen.queryByText(/지금 배포된 태그를 확인하지 못했습니다/)).toBeNull();
    await userEvent.selectOptions(screen.getByLabelText("job-image"), "d23");      // 잡 이미지의 null = 설정된 적 없음(모름이 아니다)
    expect(screen.queryByText(/지금 배포된 태그를 확인하지 못했습니다/)).toBeNull();
    await userEvent.selectOptions(screen.getByLabelText("dms-agent"), "d23");      // 태그 없는 이미지도 무엇인지 모른다
    expect(screen.getByText(/지금 배포된 태그를 확인하지 못했습니다/)).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("dms-agent"), "");
    expect(screen.queryByText(/파드를 다시 만듭니다/)).toBeNull();
  });

  it("이력의 사유 코드를 번역한다", async () => {
    wrap(<ReleasesPage />);
    expect(await screen.findByText("롤아웃이 제한 시간을 넘겨 실패했습니다"))
      .toBeInTheDocument();
  });

  it("진행 중이면 배지를 보여준다", async () => {
    server.use(http.get("/api/admin/releases", () => HttpResponse.json({
      current: {},
      history: [{ id: 3, component: "dms-agent", image: "i", tag: "t",
                  digest: null, state: "Applying", reason_code: null,
                  actor: "ops", applied_at: "2026-08-06T01:00:00Z" }] })));
    wrap(<ReleasesPage />);
    expect(await screen.findByText("진행 중")).toBeInTheDocument();
  });

  it("이력이 전부 종단이면 배지가 없다", async () => {
    // 반대 증거가 없으면 active를 상수 true로 바꿔도 아무것도 빨간불이 되지 않는다.
    // 기본 HISTORY는 Applied + Failed 두 행뿐이다.
    wrap(<ReleasesPage />);
    await screen.findByRole("heading", { name: "릴리스" });
    await screen.findByText("롤아웃이 제한 시간을 넘겨 실패했습니다");   // 이력이 그려졌다
    expect(screen.queryByText("진행 중")).toBeNull();
  });

  it("진행 중이면 폴링하고, 종단이 되면 멈추고 targets를 한 번 다시 읽는다", async () => {
    // 설계 §8의 세 요구를 한 시나리오로 고정한다: (1) 진행 중 폴링 시작,
    // (2) 종단 전이에서 targets 재조회(useRefreshTargetsOnSettle), (3) 폴링 정지.
    // targets는 비싼 엔드포인트라 (2)가 없으면 롤아웃이 끝나도 "현재 이미지"가 옛
    // 값으로 남아 운영자가 적용 여부를 화면에서 확인할 수 없다.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let releasesCalls = 0;
      let targetsCalls = 0;
      let state = "Applying";
      server.use(
        http.get("/api/admin/releases/targets", () => {
          targetsCalls += 1;
          return HttpResponse.json(TARGETS);
        }),
        http.get("/api/admin/releases", () => {
          releasesCalls += 1;
          return HttpResponse.json({ current: {}, history: [
            { id: 3, component: "dms-agent", image: "i", tag: "t", digest: null,
              state, reason_code: null, actor: "ops",
              applied_at: "2026-08-06T01:00:00Z" }] });
        }),
      );
      wrap(<ReleasesPage />);
      await screen.findByText("진행 중");
      expect(targetsCalls).toBe(1);
      const afterFirstLoad = releasesCalls;

      // (1) 진행 중이면 5초마다 다시 읽는다
      await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
      await waitFor(() => expect(releasesCalls).toBeGreaterThan(afterFirstLoad));

      // (2) 종단으로 바뀌는 순간 targets를 다시 읽는다
      state = "Applied";
      await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
      await waitFor(() => expect(screen.queryByText("진행 중")).toBeNull());
      await waitFor(() => expect(targetsCalls).toBe(2));

      // (3) 그 뒤로는 폴링이 멈춘다
      const afterSettle = releasesCalls;
      await act(async () => { await vi.advanceTimersByTimeAsync(20000); });
      expect(releasesCalls).toBe(afterSettle);
      expect(targetsCalls).toBe(2);        // 재조회는 전이 순간 1회뿐이다
    } finally {
      vi.useRealTimers();
    }
  });

  it("레지스트리가 죽어도 화면이 산다", async () => {
    server.use(http.get("/api/admin/releases/targets", () =>
      HttpResponse.json({ registry_ok: false,
                          targets: TARGETS.targets.map(t => ({ ...t, tags: [] })) })));
    wrap(<ReleasesPage />);
    // 2026-11-11 B66: registry_ok=false 는 리포 하나라도 조회 실패면 선다 -- 전체 「연결할 수 없음」이 아니라 「읽지 못한 리포가 있다」.
    expect(await screen.findByText(/태그 목록을 읽지 못한 리포가 있습니다/)).toBeInTheDocument();
    expect(screen.queryByText(/레지스트리에 연결할 수 없어/)).toBeNull();
    expect(screen.getByRole("heading", { name: "릴리스" })).toBeInTheDocument();
  });

  it("응답이 배열이 아니어도 흰 화면이 되지 않는다", async () => {
    server.use(
      http.get("/api/admin/releases/targets", () => HttpResponse.json({ oops: 1 })),
      http.get("/api/admin/releases", () => HttpResponse.json(null)),
    );
    wrap(<ReleasesPage />);
    expect(await screen.findByRole("heading", { name: "릴리스" })).toBeInTheDocument();
  });

  it("미검증 제출(tag_verified=false)은 경고 배너를 띄운다", async () => {
    // 레지스트리 전면 다운이면 드롭다운이 비어 UI 제출 자체가 불가하다 --
    // 이 배너가 잡는 실 창은 "목록 로드 후 제출 전 장애"(TOCTOU)와 리포별
    // 부분 침묵이다. msw 로 그 결과(202 + tag_verified:false)만 재현한다.
    server.use(http.post("/api/admin/releases", () =>
      HttpResponse.json({ items: [], tag_verified: false }, { status: 202 })));
    wrap(<ReleasesPage />);
    await screen.findByRole("heading", { name: "릴리스" });
    await userEvent.selectOptions(screen.getByLabelText("dms-api"), "d23");
    await userEvent.click(screen.getByRole("button", { name: "롤아웃 시작" }));
    // 2026-11-11 B66: 미검증 사유는 무응답 또는 잘린 목록 -- 응답이 사유를 싣지 않으니 둘 다 말한다(무응답 단정 금지).
    const banner = await screen.findByText(/태그 존재를 확인하지 못한 채/);
    expect(banner).toHaveTextContent(/응답하지 않았거나 태그 목록이 잘려/);
  });

  it("검증된 제출(tag_verified=true)에는 경고 배너가 없다", async () => {
    server.use(http.post("/api/admin/releases", () =>
      HttpResponse.json({ items: [], tag_verified: true }, { status: 202 })));
    wrap(<ReleasesPage />);
    await screen.findByRole("heading", { name: "릴리스" });
    await userEvent.selectOptions(screen.getByLabelText("dms-api"), "d23");
    await userEvent.click(screen.getByRole("button", { name: "롤아웃 시작" }));
    // 성공 시 선택이 비워지는 기존 거동을 settle 신호로 쓴다.
    await waitFor(() => expect(screen.getByLabelText("dms-api")).toHaveValue(""));
    expect(screen.queryByText(/태그 존재를 확인하지 못한 채/)).toBeNull();
  });
});

// 2026-10-08 리뷰 R3·R4: 새로 빌드한 태그가 목록 중간에 묻히거나(문자열 순서) 빌드 전에 읽은 목록이
// 남아 안 보였다. 순서는 서버가 정하고(최근 빌드 → 숫자 고려 내림차순) 화면은 그대로 그린다.
describe("태그 목록 순서·최근 빌드·새로고침", () => {
  const ordered = {
    registry_ok: true,
    targets: TARGETS.targets.map((t) => t.component !== "dms-api" ? t : {
      ...t, tags: ["b1a2b3c4d", "d100", "d99", "d22"],
      built: { b1a2b3c4d: "2026-10-08T04:42:00Z" }, tags_truncated: true,
    }),
  };

  it("서버 순서 그대로, 최근 빌드 태그엔 KST 빌드 시각, 잘린 목록 안내", async () => {
    server.use(http.get("/api/admin/releases/targets", () => HttpResponse.json(ordered)));
    wrap(<ReleasesPage />);
    const select = await screen.findByLabelText("dms-api");
    const labels = Array.from((select as HTMLSelectElement).options).map((o) => o.textContent);
    expect(labels).toEqual(["변경 없음", "b1a2b3c4d · 최근 빌드 10-08 13:42", "d100", "d99", "d22 (현재)"]);
    expect(Array.from((select as HTMLSelectElement).options).map((o) => o.value))
      .toEqual(["", "b1a2b3c4d", "d100", "d99", "d22"]);   // 값은 태그 그대로
    expect(screen.getByText(/레지스트리 태그가 많아 목록 일부만 보입니다/)).toBeInTheDocument();
  });

  it("「태그 목록 새로고침」은 태그 목록을 다시 읽는다", async () => {
    let calls = 0;
    server.use(http.get("/api/admin/releases/targets", () => { calls += 1; return HttpResponse.json(TARGETS); }));
    wrap(<ReleasesPage />);
    await screen.findByLabelText("dms-api");
    const before = calls;
    await userEvent.click(screen.getByRole("button", { name: "태그 목록 새로고침" }));
    await waitFor(() => expect(calls).toBe(before + 1));
  });

  it("optionLabel: 현재·최근 빌드 표시, 빌드 시각을 못 읽으면 날짜 없이", async () => {
    const { optionLabel } = await import("./ReleasesPage");
    expect(optionLabel("d1", "d1", { d1: "2026-10-08T04:42:00Z" })).toBe("d1 (현재) · 최근 빌드 10-08 13:42");
    expect(optionLabel("d1", null, { d1: "bogus" })).toBe("d1 · 최근 빌드");
    expect(optionLabel("d1", null, undefined)).toBe("d1");
    expect(optionLabel("toString", null, {})).toBe("toString");   // 프로토타입 키를 빌드로 오인하지 않는다
    // 어긋난 페이로드(null·배열)에도 화면이 죽지 않는다
    expect(optionLabel("d1", null, null as unknown as Record<string, string>)).toBe("d1");
    expect(optionLabel("0", null, ["x"] as unknown as Record<string, string>)).toBe("0");
  });
  // securityContext 드리프트(2026-10-26, BACKLOG 「securityContext 드리프트는 배지가 못 본다」).
  const withDrift = (api: unknown, controller: unknown) => ({
    ...TARGETS,
    targets: TARGETS.targets.map((t) =>
      t.component === "dms-api" ? { ...t, security_drift: api }
        : t.component === "dms-controller" ? { ...t, security_drift: controller }
        : { ...t, security_drift: null }),
  });

  it("보안 설정 드리프트: 다른 필드를 라이브·매니페스트 값과 함께 보인다", async () => {
    server.use(http.get("/api/admin/releases/targets", () => HttpResponse.json(withDrift([
      { field: "runAsUser", live: 65532, manifest: 0 },
      { field: "runAsNonRoot", live: true, manifest: null },
      { field: "capabilities.drop", live: null, manifest: ["ALL"] },
    ], []))));
    wrap(<ReleasesPage />);
    await screen.findByLabelText("dms-api");
    // 이미지 드리프트와 다른 배지 -- 행 하나(dms-api)에만. dms-controller 는 [](같음)이라 없다.
    expect(screen.getAllByText("보안 설정 드리프트")).toHaveLength(1);
    expect(screen.getByText("runAsUser: 라이브 65532 · 매니페스트 0")).toBeInTheDocument();
    expect(screen.getByText("runAsNonRoot: 라이브 true · 매니페스트 없음")).toBeInTheDocument();
    expect(screen.getByText("capabilities.drop: 라이브 없음 · 매니페스트 ALL")).toBeInTheDocument();
    expect(screen.getByText(/포탈 롤아웃은 이미지만 바꿉니다/)).toBeInTheDocument();
    // 배지는 dms-api 행 안에 있다
    const row = screen.getByLabelText("dms-api").closest("tr")!;
    expect(row.textContent).toContain("보안 설정 드리프트");
  });

  it("보안 설정 드리프트: 모름(null)·같음([])·구 서버(필드 없음)는 아무것도 띄우지 않는다", async () => {
    server.use(http.get("/api/admin/releases/targets", () => HttpResponse.json(withDrift(null, []))));
    wrap(<ReleasesPage />);
    await screen.findByLabelText("dms-api");
    expect(screen.queryByText("보안 설정 드리프트")).not.toBeInTheDocument();
    expect(screen.queryByText(/포탈 롤아웃은 이미지만 바꿉니다/)).not.toBeInTheDocument();
  });

  it("보안 설정 드리프트: 어긋난 페이로드에도 화면이 죽지 않는다", async () => {
    server.use(http.get("/api/admin/releases/targets", () => HttpResponse.json(withDrift(
      [null, "x", { live: 1 }, { field: "runAsGroup", live: null, manifest: 0 }], { field: "x" }))));
    wrap(<ReleasesPage />);
    await screen.findByLabelText("dms-api");
    expect(screen.getAllByText("보안 설정 드리프트")).toHaveLength(1);   // 모양이 맞는 항목만 남는다
    expect(screen.getByText("runAsGroup: 라이브 없음 · 매니페스트 0")).toBeInTheDocument();
  });

  it("scValue: null·빈 목록은 「없음」, 목록은 쉼표로 잇는다", async () => {
    const { scValue } = await import("./ReleasesPage");
    expect(scValue(null)).toBe("없음");
    expect(scValue([])).toBe("없음");
    expect(scValue(["ALL", "NET_RAW"])).toBe("ALL,NET_RAW");
    expect(scValue(false)).toBe("false");
    expect(scValue(0)).toBe("0");                 // 0 은 정상값(root) -- 「없음」으로 뭉개지 않는다
  });
});

// 같은 태그 재배포(2026-12-12 사용자 요청 「릴리스 시 같은 이미지 버전태그라도 다시 배포할수있도록」). 릴리스는 digest 로 고정된다.
describe("같은 태그 재배포", () => {
  const A = `sha256:${"a1".repeat(32)}`;
  const B = `sha256:${"b2".repeat(32)}`;
  const pinned = (over: Record<string, Record<string, unknown>>) => ({
    ...TARGETS,
    targets: TARGETS.targets.map((t) => ({ ...t, live_digest: null, tag_digest: null, ...(over[t.component] ?? {}) })),
  });
  const rowOf = (component: string) => screen.getByLabelText(component).closest("tr")!;

  it("현재 이미지 칸: repo:tag + 고정 digest 앞 12자(전체는 title), 고정 안 된 행은 둘째 줄 없음", async () => {
    server.use(http.get("/api/admin/releases/targets", () => HttpResponse.json(pinned({
      "dms-api": { current_image: `reg.example:5000/dms:d22@${A}`, live_digest: A, tag_digest: A },
    }))));
    wrap(<ReleasesPage />);
    await screen.findByLabelText("dms-api");
    expect(rowOf("dms-api")).toHaveTextContent("reg.example:5000/dms:d22");
    expect(rowOf("dms-api").textContent).not.toContain(A);
    expect(screen.getByText("고정 sha256:a1a1a1a1a1a1")).toHaveAttribute("title", A);
    // digest 가 붙어도 현재 태그를 알아본다(예전 파서는 digest 를 태그로 읽어 「(현재)」가 사라졌다)
    expect(screen.getByLabelText("dms-api")).toHaveTextContent("d22 (현재)");
    expect(rowOf("dms-agent").textContent).not.toContain("고정");
  });

  it("현재 태그를 다시 고르면 행마다 무엇이 일어나는지 말한다 — 같음·다름·모름·job-image, 다른 태그엔 안내 없음", async () => {
    server.use(http.get("/api/admin/releases/targets", () => HttpResponse.json(pinned({
      "dms-agent": { current_image: `reg.example:5000/dms-agent:dev5@${A}`, live_digest: A, tag_digest: A },
      "dms-api": { current_image: `reg.example:5000/dms:d22@${A}`, live_digest: A, tag_digest: B },
      // dms-controller 는 고정 안 된 배포본(live_digest null) -- 레지스트리 digest 를 알아도 같다고도 다르다고도 하지 않는다
      "dms-controller": { tag_digest: B },
    }))));
    wrap(<ReleasesPage />);
    await screen.findByLabelText("dms-api");
    for (const [c, tag] of [["dms-agent", "dev5"], ["dms-api", "d22"], ["dms-controller", "d22"], ["job-image", "d53"]]) {
      await userEvent.selectOptions(screen.getByLabelText(c), tag);
    }
    expect(rowOf("dms-agent")).toHaveTextContent("레지스트리의 이미지가 지금 배포본과 같습니다 — 파드만 다시 시작합니다.");
    expect(rowOf("dms-api")).toHaveTextContent("다시 빌드된 이미지가 있습니다 — 새 이미지로 고정하고 파드를 다시 만듭니다.");
    expect(rowOf("dms-controller")).toHaveTextContent("같은 태그 재배포 — 레지스트리의 지금 이미지로 고정하고 파드를 다시 만듭니다.");
    // job-image 는 파드를 다시 만들지 않는다 -- 워크로드 문구를 쓰면 거짓이다
    expect(rowOf("job-image")).toHaveTextContent("다음 잡부터 레지스트리의 지금 이미지를 씁니다(파드 재시작 없음).");
    expect(rowOf("job-image").textContent).not.toMatch(/파드를 다시 만듭니다/);
    await userEvent.selectOptions(screen.getByLabelText("dms-api"), "d23");
    expect(rowOf("dms-api").textContent).not.toMatch(/다시 빌드된 이미지|재배포/);
  });

  it("redeployHint: job-image 도 digest 를 둘 다 알면 같음·다름을 말하고, 옛 서버(부재)는 모름이다", async () => {
    const { redeployHint } = await import("./ReleasesPage");
    expect(redeployHint({ component: "job-image", live_digest: A, tag_digest: A })).toMatch(/지금 쓰는 이미지와 같습니다/);
    expect(redeployHint({ component: "job-image", live_digest: A, tag_digest: B })).toMatch(/다음 잡부터 새 이미지를 씁니다/);
    expect(redeployHint({ component: "dms-api" })).toMatch(/^같은 태그 재배포/);
    expect(redeployHint({ component: "dms-api", live_digest: A, tag_digest: null })).toMatch(/^같은 태그 재배포/);
    // 둘 다 모름(null === null)은 「같음」이 아니다
    expect(redeployHint({ component: "dms-api", live_digest: null, tag_digest: null })).toMatch(/^같은 태그 재배포/);
  });

  it("같은 태그도 그대로 제출되고, 고정하지 못한 컴포넌트가 있으면 경고가 대상을 말한다(빈 목록·부재면 없음)", async () => {
    const posted: unknown[] = [];
    let unpinned: string[] | undefined = ["dms-api", "dms-agent"];
    server.use(http.post("/api/admin/releases", async ({ request }) => {
      posted.push(await request.json());
      return HttpResponse.json({ items: [], tag_verified: true, ...(unpinned ? { unpinned } : {}) }, { status: 202 });
    }));
    wrap(<ReleasesPage />);
    await screen.findByLabelText("dms-api");
    const submit = async () => {
      await userEvent.selectOptions(screen.getByLabelText("dms-api"), "d22");
      await userEvent.click(screen.getByRole("button", { name: "롤아웃 시작" }));
      await waitFor(() => expect(screen.getByLabelText("dms-api")).toHaveValue(""));
    };
    await submit();
    expect(posted[0]).toEqual({ items: [{ component: "dms-api", tag: "d22" }] });
    expect(await screen.findByText(/태그만으로 배포합니다.*\(대상: dms-api, dms-agent\)/)).toHaveAttribute("role", "status");
    unpinned = [];
    await submit();
    expect(screen.queryByText(/태그만으로 배포합니다/)).toBeNull();
    unpinned = undefined;
    await submit();
    expect(screen.queryByText(/태그만으로 배포합니다/)).toBeNull();
  });

  it("이력: 재배포 표시와 digest 앞 12자 — 예전 행(digest null·redeploy 없음)은 태그만", async () => {
    server.use(http.get("/api/admin/releases", () => HttpResponse.json({ current: {}, history: [
      { id: 9, component: "dms-api", image: `reg.example:5000/dms:d22@${A}`, tag: "d22", digest: A, redeploy: true,
        state: "Applied", reason_code: null, actor: "ops", applied_at: "2026-12-12T00:00:00Z" },
      { id: 8, component: "dms-agent", image: "reg.example:5000/dms-agent:dev5", tag: "dev5", digest: null, redeploy: false,
        state: "Applied", reason_code: null, actor: "ops", applied_at: "2026-12-11T00:00:00Z" },
    ] })));
    wrap(<ReleasesPage />);
    const badge = await screen.findByText("재배포");
    const row = badge.closest("tr")!;
    expect(row).toHaveTextContent("dms-api");
    expect(screen.getByText("sha256:a1a1a1a1a1a1")).toHaveAttribute("title", A);
    expect(screen.getAllByText("재배포")).toHaveLength(1);
    expect(screen.getByText("dev5", { selector: "td" })).toBeInTheDocument();
  });
});
