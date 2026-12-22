import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider, QueryClient } from "@tanstack/react-query";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { beforeAll, afterAll, afterEach, test, expect } from "vitest";
import { StorageDialog } from "./StorageDialog";
import { Button } from "../../components/ui/Button";
import type { Storage } from "../../lib/types";
const server = setupServer();
beforeAll(() => server.listen()); afterEach(() => server.resetHandlers()); afterAll(() => server.close());
function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}
/** 필수 칸 Site 를 채운다(2026-12-22 -- 비면 저장이 잠긴다). */
const fillSite = (v = "본사") => userEvent.type(screen.getByLabelText("Site (위치)"), v);

test("create posts the fields", async () => {
  let body: any = null;
  server.use(http.post("/api/admin/storages", async ({ request }) => {
    body = await request.json(); return HttpResponse.json(body, { status: 201 }); }));
  wrap(<StorageDialog mode="create" trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  await userEvent.type(screen.getByLabelText("스토리지 이름"), "s1");
  await fillSite();
  await userEvent.type(screen.getByLabelText("마운트 경로"), "/s1");
  await userEvent.type(screen.getByLabelText("관리 루트"), "/s1/dms");
  await userEvent.selectOptions(screen.getByLabelText("백엔드"), "cephfs");
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  await screen.findByText(/./);
  // 사용 범위 기본 = 전체 사용(2026-09-30) -- 두 플래그가 명시로 실린다.
  // 종류는 늘 싣는다(기본 파일시스템 -- 2026-10-26 k8s 신원 모드 전용).
  expect(body).toEqual({ storage_name: "s1", mount_path: "/s1", managed_root: "/s1/dms", backend_type: "cephfs",
                         site: "본사", enabled: true, user_enabled: true, kind: "filesystem" });
});

test("edit seeds from storage, disables name, and PUTs the updated body", async () => {
  const S: Storage = {
    storage_name: "cephfs", mount_path: "/cephfs", managed_root: "/cephfs/dms",
    backend_type: "ceph", enabled: 1, status: "Healthy", status_detail: null, site: "DC1",
  };
  let body: any = null;
  let urlName = "";
  server.use(http.put("/api/admin/storages/:name", async ({ request, params }) => {
    body = await request.json(); urlName = params.name as string;
    return HttpResponse.json({ ...S, ...body }, { status: 200 });
  }));
  wrap(<StorageDialog mode="edit" storage={S} trigger={<Button>수정</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "수정" }));

  const nameInput = screen.getByLabelText("스토리지 이름");
  expect(nameInput).toBeDisabled();
  expect(nameInput).toHaveValue(S.storage_name);
  const mountInput = screen.getByLabelText("마운트 경로");
  expect(mountInput).toHaveValue(S.mount_path);
  expect(screen.getByLabelText("관리 루트")).toHaveValue(S.managed_root);
  expect(screen.getByLabelText("백엔드")).toHaveValue(S.backend_type);

  await userEvent.clear(mountInput);
  await userEvent.type(mountInput, "/cephfs-new");
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  await screen.findByText(/./);

  expect(urlName).toBe(S.storage_name);
  expect(body).toEqual({
    mount_path: "/cephfs-new", managed_root: S.managed_root, backend_type: S.backend_type, enabled: true,
    user_enabled: true, kind: "filesystem", site: "DC1",
  });
});


test("백엔드는 표시명으로 고르고 서버 식별자로 보낸다 -- 'IBM GPFS' 자유 입력 사고 재발 방지", async () => {
  let body: any = null;
  server.use(http.post("/api/admin/storages", async ({ request }) => {
    body = await request.json(); return HttpResponse.json(body, { status: 201 }); }));
  wrap(<StorageDialog mode="create" trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  await userEvent.type(screen.getByLabelText("스토리지 이름"), "gpu1");
  await fillSite();
  await userEvent.type(screen.getByLabelText("마운트 경로"), "/home/gpu1");
  await userEvent.type(screen.getByLabelText("관리 루트"), "/home/gpu1");
  const select = screen.getByLabelText("백엔드") as HTMLSelectElement;
  expect(select.tagName).toBe("SELECT");
  await userEvent.selectOptions(select, "IBM GPFS (Storage Scale)");
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  await screen.findByText(/./);
  expect(body).toEqual({ storage_name: "gpu1", mount_path: "/home/gpu1", managed_root: "/home/gpu1",
                         backend_type: "gpfs", site: "본사", enabled: true, user_enabled: true, kind: "filesystem" });
});


test("추가 백엔드(DDN Lustre·Pure Storage·NetApp)도 표시명으로 고르고 식별자로 보낸다", async () => {
  let body: any = null;
  server.use(http.post("/api/admin/storages", async ({ request }) => {
    body = await request.json(); return HttpResponse.json(body, { status: 201 }); }));
  wrap(<StorageDialog mode="create" trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  const select = screen.getByLabelText("백엔드") as HTMLSelectElement;
  const labels = Array.from(select.options).map((o) => o.textContent);
  expect(labels).toEqual(expect.arrayContaining(
    ["DDN Lustre (EXAScaler)", "Pure Storage (FlashBlade)", "NetApp (ONTAP)"]));
  await userEvent.type(screen.getByLabelText("스토리지 이름"), "lfs1");
  await fillSite();
  await userEvent.type(screen.getByLabelText("마운트 경로"), "/lustre");
  await userEvent.type(screen.getByLabelText("관리 루트"), "/lustre/dms");
  await userEvent.selectOptions(select, "DDN Lustre (EXAScaler)");
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  await screen.findByText(/./);
  expect(body).toEqual({ storage_name: "lfs1", mount_path: "/lustre", managed_root: "/lustre/dms",
                         backend_type: "lustre", site: "본사", enabled: true, user_enabled: true, kind: "filesystem" });
});


// 사용 범위(2026-09-30 사용자 요청: 완전 비활성 / 사용자에게만 비활성) -------------------

test("등록 때 관리자 전용을 고르면 user_enabled: false 로 보낸다", async () => {
  let body: any = null;
  server.use(http.post("/api/admin/storages", async ({ request }) => {
    body = await request.json(); return HttpResponse.json(body, { status: 201 }); }));
  wrap(<StorageDialog mode="create" trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  expect(screen.getByLabelText("전체 사용")).toBeChecked();          // 기본
  await userEvent.type(screen.getByLabelText("스토리지 이름"), "s2");
  await fillSite();
  await userEvent.type(screen.getByLabelText("마운트 경로"), "/s2");
  await userEvent.type(screen.getByLabelText("관리 루트"), "/s2");
  await userEvent.selectOptions(screen.getByLabelText("백엔드"), "cephfs");
  await userEvent.click(screen.getByLabelText("관리자 전용"));
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  await screen.findByText(/./);
  expect(body).toMatchObject({ storage_name: "s2", enabled: true, user_enabled: false });
});

test("수정: 관리자 전용 행은 그 라디오로 시작하고, 완전 비활성은 user_enabled 를 생략한다", async () => {
  // 생략 = 서버가 현재 값 유지 -- 다시 켤 때 관리자 전용 설정이 그대로 돌아온다.
  const S: Storage = {
    storage_name: "s3", mount_path: "/s3", managed_root: "/s3", backend_type: "cephfs",
    enabled: 1, user_enabled: 0, status: "Ready", status_detail: null, site: "DC1",
  };
  let body: any = null;
  server.use(http.put("/api/admin/storages/:name", async ({ request }) => {
    body = await request.json(); return HttpResponse.json({ ...S, ...body }, { status: 200 }); }));
  wrap(<StorageDialog mode="edit" storage={S} trigger={<Button>수정</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "수정" }));
  expect(screen.getByLabelText("관리자 전용")).toBeChecked();
  await userEvent.click(screen.getByLabelText("완전 비활성"));
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  await screen.findByText(/./);
  expect(body).toEqual({ mount_path: "/s3", managed_root: "/s3", backend_type: "cephfs", enabled: false, kind: "filesystem",
                         site: "DC1" });
});


// ---- 스토리지 종류(dms-k8s 설계 D11) ----------------------------------------------------------------

test("백엔드 선택지에 onefs·nfs 가 있다(서버 _BACKENDS 와 같은 셋 -- 공용 줄)", async () => {
  wrap(<StorageDialog mode="create" trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  const select = screen.getByLabelText("백엔드") as HTMLSelectElement;
  expect(Array.from(select.options).map((o) => o.value)).toEqual(
    ["", "cephfs", "gpfs", "wekafs", "lustre", "purestorage", "netapp", "onefs", "nfs"]);
  // 종류 라디오는 늘 있다(옛 ldap 모드의 「종류 없음」 화면은 2026-10-26 에 지웠다)
  expect(screen.getByRole("group", { name: "종류" })).toBeInTheDocument();
});

test("등록: 종류 라디오(파일시스템 / PV / 둘 다), PV·둘 다면 백엔드 프리셋을 읽기 전용으로, 바디에 kind", async () => {
  let body: any = null;
  server.use(http.post("/api/admin/storages", async ({ request }) => {
    body = await request.json(); return HttpResponse.json(body, { status: 201 }); }));
  wrap(<StorageDialog mode="create" trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  const kinds = screen.getByRole("group", { name: "종류" });
  expect(within(kinds).getByLabelText("파일시스템")).toBeChecked();
  expect(within(kinds).getByText(/직접 경로\(스토리지 \+ 관리 디렉토리 아래 상대경로\)로만 씁니다/)).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("스토리지 이름"), "k8s-pv-gpfs");
  await fillSite();
  await userEvent.type(screen.getByLabelText("마운트 경로"), "/k8s_pv/gpfs");
  await userEvent.type(screen.getByLabelText("관리 루트"), "/k8s_pv/gpfs");
  await userEvent.click(within(kinds).getByLabelText("둘 다"));
  expect(within(kinds).getByText("백엔드를 고르면 PV 경로 규칙(프리셋)이 보입니다.")).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText("백엔드"), "gpfs");
  expect(within(kinds).getByText("{volume}/{volume}-data", { selector: "code" })).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText("백엔드"), "onefs");
  expect(within(kinds).getByText("data/csi/{volume}", { selector: "code" })).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText("백엔드"), "nfs");
  expect(within(kinds).getByText("{subdir}", { selector: "code" })).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText("백엔드"), "wekafs");
  expect(within(kinds).getByText(/StorageClass 화면에서 템플릿 지정 필요/)).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText("백엔드"), "gpfs");
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  await screen.findByText(/./);
  // PV·둘 다 종류면 기본 소유(기본 0:0)도 싣는다(2026-10-26).
  await waitFor(() => expect(body).toEqual({ storage_name: "k8s-pv-gpfs", mount_path: "/k8s_pv/gpfs",
    managed_root: "/k8s_pv/gpfs", backend_type: "gpfs", site: "본사", enabled: true, user_enabled: true, kind: "both",
    default_uid: 0, default_gid: 0 }));
});

test("수정: 지금 종류로 시작하고 연결된 StorageClass 를 보이며, 바꾼 종류를 싣는다", async () => {
  const S = { storage_name: "k8s-pv-nfs", mount_path: "/k8s_pv/nfs", managed_root: "/k8s_pv/nfs", backend_type: "nfs",
              enabled: 1, status: "Ready", status_detail: null, kind: "pv", site: "DC2" } as unknown as Storage;
  let body: any = null;
  server.use(
    http.put("/api/admin/storages/:name", async ({ request }) => {
      body = await request.json(); return HttpResponse.json(S); }),
    http.get("/api/admin/k8s/storage-classes", () => HttpResponse.json([
      { cluster: "dmsk8s", name: "tb-nfs", storage_name: "k8s-pv-nfs" },
      { cluster: "dmsk8s", name: "tb-gpfs", storage_name: "k8s-pv-gpfs" }])),
  );
  wrap(<StorageDialog mode="edit" storage={S} trigger={<Button>수정</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "수정" }));
  const kinds = screen.getByRole("group", { name: "종류" });
  expect(within(kinds).getByLabelText("PV")).toBeChecked();
  expect(await within(kinds).findByText("연결된 StorageClass: tb-nfs (dmsk8s)")).toBeInTheDocument();
  await userEvent.click(within(kinds).getByLabelText("둘 다"));
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  // 기본 소유 키가 없는 응답(옛 서버)은 0:0 으로 시작한다(서버가 NULL 을 0 = root 로 읽는다).
  await waitFor(() => expect(body).toEqual({ mount_path: "/k8s_pv/nfs", managed_root: "/k8s_pv/nfs", backend_type: "nfs",
    enabled: true, user_enabled: true, kind: "both", default_uid: 0, default_gid: 0, site: "DC2" }));
});


// ---- 기본 소유 uid·gid(2026-10-26 -- PV 목적지 sync 결과 소유) -----------------------------------------------------------

test("기본 소유 칸은 PV·둘 다 종류에만 보이고, 파일시스템이면 바디에 싣지 않는다", async () => {
  let body: any = null;
  server.use(http.post("/api/admin/storages", async ({ request }) => {
    body = await request.json(); return HttpResponse.json(body, { status: 201 }); }));
  wrap(<StorageDialog mode="create" trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  const kinds = screen.getByRole("group", { name: "종류" });
  expect(screen.queryByLabelText("기본 소유 uid")).toBeNull();          // 파일시스템(기본)
  await userEvent.click(within(kinds).getByLabelText("PV"));
  // 종류 구획이 아니라 자기 구획(기본 소유)에 산다
  const owner = screen.getByRole("group", { name: "기본 소유(uid:gid)" });
  expect(within(owner).getByLabelText("기본 소유 uid")).toHaveValue("0");      // 기본 0:0 = root:root
  expect(within(owner).getByLabelText("기본 소유 gid")).toHaveValue("0");
  expect(within(kinds).queryByLabelText("기본 소유 uid")).toBeNull();
  await userEvent.click(within(kinds).getByLabelText("파일시스템"));
  expect(screen.queryByLabelText("기본 소유 uid")).toBeNull();
  await userEvent.type(screen.getByLabelText("스토리지 이름"), "fs1");
  await fillSite();
  await userEvent.type(screen.getByLabelText("마운트 경로"), "/fs1");
  await userEvent.type(screen.getByLabelText("관리 루트"), "/fs1");
  await userEvent.selectOptions(screen.getByLabelText("백엔드"), "cephfs");
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(body).not.toBeNull());
  expect(body).not.toHaveProperty("default_uid");
  expect(body).not.toHaveProperty("default_gid");
});

test("PV 등록: 기본 소유를 적으면 숫자로 싣고, 0..4294967294 정수가 아니면 오류 문구와 함께 저장을 잠근다", async () => {
  let body: any = null;
  server.use(http.post("/api/admin/storages", async ({ request }) => {
    body = await request.json(); return HttpResponse.json(body, { status: 201 }); }));
  wrap(<StorageDialog mode="create" trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  await userEvent.click(within(screen.getByRole("group", { name: "종류" })).getByLabelText("PV"));
  await userEvent.type(screen.getByLabelText("스토리지 이름"), "k8s-pv-nfs");
  await fillSite();
  await userEvent.type(screen.getByLabelText("마운트 경로"), "/k8s_pv/nfs");
  await userEvent.type(screen.getByLabelText("관리 루트"), "/k8s_pv/nfs");
  await userEvent.selectOptions(screen.getByLabelText("백엔드"), "nfs");
  const uid = screen.getByLabelText("기본 소유 uid");
  const gid = screen.getByLabelText("기본 소유 gid");
  for (const bad of ["-1", "4294967295", "1.5", "abc", ""]) {
    await userEvent.clear(uid);
    if (bad !== "") await userEvent.type(uid, bad);
    expect(screen.getByText("uid·gid 는 0~4294967294 정수여야 합니다")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "저장" })).toBeDisabled();
  }
  await userEvent.clear(uid); await userEvent.type(uid, "1500");
  await userEvent.clear(gid); await userEvent.type(gid, "4294967294");
  expect(screen.queryByText("uid·gid 는 0~4294967294 정수여야 합니다")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(body).toEqual({ storage_name: "k8s-pv-nfs", mount_path: "/k8s_pv/nfs", managed_root: "/k8s_pv/nfs",
    backend_type: "nfs", site: "본사", enabled: true, user_enabled: true, kind: "pv", default_uid: 1500, default_gid: 4294967294 }));
});

test("PV 수정: 지금 기본 소유로 시작하고(0 도 값), 바꾼 값을 싣는다", async () => {
  const S = { storage_name: "k8s-pv-gpfs", mount_path: "/k8s_pv/gpfs", managed_root: "/k8s_pv/gpfs", backend_type: "gpfs",
              enabled: 1, status: "Ready", status_detail: null, kind: "both", default_uid: 0, default_gid: 1500,
              default_owner: "0:1500", site: "DC1" } as unknown as Storage;
  let body: any = null;
  server.use(
    http.put("/api/admin/storages/:name", async ({ request }) => {
      body = await request.json(); return HttpResponse.json(S); }),
    http.get("/api/admin/k8s/storage-classes", () => HttpResponse.json([])),
  );
  wrap(<StorageDialog mode="edit" storage={S} trigger={<Button>수정</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "수정" }));
  expect(screen.getByLabelText("기본 소유 uid")).toHaveValue("0");
  expect(screen.getByLabelText("기본 소유 gid")).toHaveValue("1500");
  await userEvent.clear(screen.getByLabelText("기본 소유 uid"));
  await userEvent.type(screen.getByLabelText("기본 소유 uid"), "2000");
  await userEvent.click(screen.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(body).toEqual({ mount_path: "/k8s_pv/gpfs", managed_root: "/k8s_pv/gpfs", backend_type: "gpfs",
    enabled: true, user_enabled: true, kind: "both", default_uid: 2000, default_gid: 1500, site: "DC1" }));
});

test("연결된 StorageClass: 어느 클러스터에도 없는 매핑(cluster null)은 「(null)」이 아니라 사람 말로(2026-11-11)", async () => {
  const S = { storage_name: "k8s-pv-nfs", mount_path: "/k8s_pv/nfs", managed_root: "/k8s_pv/nfs", backend_type: "nfs",
              enabled: 1, status: "Ready", status_detail: null, kind: "pv", site: "DC2" } as unknown as Storage;
  server.use(http.get("/api/admin/k8s/storage-classes", () => HttpResponse.json([
    { cluster: "dmsk8s", name: "tb-nfs", storage_name: "k8s-pv-nfs" },
    { cluster: null, name: "old-sc", storage_name: "k8s-pv-nfs" }])));
  wrap(<StorageDialog mode="edit" storage={S} trigger={<Button>수정</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "수정" }));
  expect(await screen.findByText("연결된 StorageClass: tb-nfs (dmsk8s), old-sc (어느 클러스터에도 없음)")).toBeInTheDocument();
  expect(screen.queryByText(/\(null\)/)).toBeNull();
});


// ---- Site(위치) 필수(2026-12-22 사용자 요청 「스토리지를 등록할 때, Site (위치) 를 필수적으로 같이 등록하게 할것」) -------------------------
const row = (storage_name: string, site?: string | null): Storage => ({ storage_name, mount_path: `/${storage_name}`,
  managed_root: `/${storage_name}`, backend_type: "cephfs", enabled: 1, user_enabled: 1, status: "Ready", status_detail: null, site });
const save = () => screen.getByRole("button", { name: "저장" });

test("등록: Site 가 비면 저장할 수 없고 칸 밑에서 말한다 — 채우면 앞뒤·연속 공백을 정리한 값을 싣는다", async () => {
  let body: any = null;
  let posts = 0;
  server.use(http.post("/api/admin/storages", async ({ request }) => {
    posts += 1; body = await request.json(); return HttpResponse.json(body, { status: 201 }); }));
  wrap(<StorageDialog mode="create" trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  const site = screen.getByRole("textbox", { name: "Site (위치)" });
  // 이름 바로 다음 칸이다(키보드 순서도)
  expect(screen.getAllByRole("textbox").indexOf(site)).toBe(screen.getAllByRole("textbox").indexOf(screen.getByLabelText("스토리지 이름")) + 1);
  expect(site).toHaveAttribute("aria-required", "true");
  await userEvent.type(screen.getByLabelText("스토리지 이름"), "s1");
  await userEvent.type(screen.getByLabelText("마운트 경로"), "/s1");
  await userEvent.type(screen.getByLabelText("관리 루트"), "/s1");
  await userEvent.selectOptions(screen.getByLabelText("백엔드"), "cephfs");
  expect(save()).toBeDisabled();
  expect(screen.getByText("Site(위치)를 입력해야 저장할 수 있습니다")).toBeInTheDocument();
  await userEvent.type(site, "   ");                                  // 공백만도 빈칸이다
  expect(save()).toBeDisabled();
  // Enter 암묵 제출도 막힌다(버튼만 잠그면 form 이 그대로 나간다)
  await userEvent.type(screen.getByLabelText("스토리지 이름"), "{Enter}");
  expect(posts).toBe(0);
  await userEvent.type(site, "본사   3층  ");
  expect(screen.queryByText("Site(위치)를 입력해야 저장할 수 있습니다")).toBeNull();
  await userEvent.click(save());
  await waitFor(() => expect(body).toMatchObject({ storage_name: "s1", site: "본사 3층" }));
});

test("등록: 64자 초과·숨은 글자는 서버와 같은 문구로 말하고 저장을 잠근다", async () => {
  wrap(<StorageDialog mode="create" trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  const site = screen.getByLabelText("Site (위치)");
  for (const bad of ["가".repeat(65), "DC\u200b1"]) {
    await userEvent.clear(site);
    await userEvent.click(site);
    await userEvent.paste(bad);
    expect(screen.getByText(/Site\(위치\)는 줄바꿈 같은 제어 문자 없이 64자 이하여야 합니다/)).toHaveClass("text-bad");
    expect(site).toHaveAttribute("aria-invalid", "true");
    expect(save()).toBeDisabled();
  }
  await userEvent.clear(site);
  await userEvent.type(site, "DC1/A동 (본관)");
  expect(site).not.toHaveAttribute("aria-invalid");
  expect(save()).toBeEnabled();
});

test("서버가 거부한 Site(422 storage_site_required)도 사람 말로 보인다", async () => {
  server.use(http.post("/api/admin/storages", () => HttpResponse.json({ detail: "storage_site_required" }, { status: 422 })));
  wrap(<StorageDialog mode="create" trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  await fillSite("DC1");
  await userEvent.click(save());
  expect(await screen.findByText(/Site\(위치\)를 입력하세요/)).toHaveClass("text-bad");
});

test("수정: 옛 행(site null·빈칸·키 없음)은 빈칸으로 시작하고 채워야 저장된다 — 다른 칸만 고쳐도", async () => {
  for (const site of [null, "", undefined]) {
    let body: any = null;
    server.use(
      http.get("/api/admin/k8s/storage-classes", () => HttpResponse.json([])),
      http.put("/api/admin/storages/:name", async ({ request }) => {
        body = await request.json(); return HttpResponse.json(row("old", "DC2")); }));
    const view = wrap(<StorageDialog mode="edit" storage={row("old", site)} trigger={<Button>수정</Button>} />);
    await userEvent.click(screen.getByRole("button", { name: "수정" }));
    expect(screen.getByLabelText("Site (위치)")).toHaveValue("");
    expect(screen.getByText(/^아직 Site\(위치\)가 없는 스토리지입니다 — 입력해야 저장할 수 있습니다$/)).toHaveClass("text-attn");
    await userEvent.click(screen.getByLabelText("관리자 전용"));
    expect(save()).toBeDisabled();
    // 잠긴 저장 버튼 옆에서도 까닭을 말한다(칸은 맨 위라 아래에선 안 보인다)
    expect(screen.getByText("위의 「Site (위치)」 칸을 채워야 저장됩니다")).toBeInTheDocument();
    await fillSite("DC2");
    expect(screen.queryByText("위의 「Site (위치)」 칸을 채워야 저장됩니다")).toBeNull();
    await userEvent.click(save());
    await waitFor(() => expect(body).toMatchObject({ site: "DC2", user_enabled: false }));
    view.unmount();
  }
});

test("이미 등록된 Site 를 눌러 고른다 — 중복 없이, 미지정은 빼고, 고른 것은 눌린 모양", async () => {
  let body: any = null;
  server.use(http.post("/api/admin/storages", async ({ request }) => {
    body = await request.json(); return HttpResponse.json(body, { status: 201 }); }));
  wrap(<StorageDialog mode="create" storages={[row("a", "본사"), row("b", "DC1"), row("c", "본사"), row("d", null)]}
                      trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  const picks = screen.getByRole("group", { name: "등록된 Site" });
  expect(within(picks).getAllByRole("button").map((b) => b.textContent)).toEqual(["본사", "DC1"]);
  await userEvent.click(within(picks).getByRole("button", { name: "DC1" }));
  expect(screen.getByLabelText("Site (위치)")).toHaveValue("DC1");
  expect(within(picks).getByRole("button", { name: "DC1" })).toHaveAttribute("aria-pressed", "true");
  expect(within(picks).getByRole("button", { name: "본사" })).toHaveAttribute("aria-pressed", "false");
  expect(body).toBeNull();                                            // 고르기가 form 을 제출하지 않는다(type="button")
  expect(screen.queryByText(/이미 「/)).toBeNull();                   // 있는 이름을 그대로 쓰는 것은 안내할 일이 아니다
});

test("대소문자·공백만 다른 Site 가 이미 있으면 알려 주되 막지 않는다 · 등록된 Site 가 없으면 고르기 줄도 없다", async () => {
  const first = wrap(<StorageDialog mode="create" storages={[row("a", "DC1")]} trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  await fillSite("dc 1");
  expect(screen.getByText(/이미 「DC1」 이 있습니다/)).toHaveClass("text-attn");
  expect(save()).toBeEnabled();
  await userEvent.clear(screen.getByLabelText("Site (위치)"));
  await fillSite("DC2");
  expect(screen.queryByText(/이미 「/)).toBeNull();
  first.unmount();

  wrap(<StorageDialog mode="create" storages={[row("a", null)]} trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  expect(screen.queryByRole("group", { name: "등록된 Site" })).toBeNull();
});

test("수정: 자기 혼자 쓰던 Site 의 표기를 고치는 것은 중복이 아니다(다른 스토리지의 Site 만 견준다)", async () => {
  const mine = row("mine", "dc1");
  wrap(<StorageDialog mode="edit" storage={mine} storages={[mine, row("other", "본사")]} trigger={<Button>수정</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "수정" }));
  const site = screen.getByLabelText("Site (위치)");
  expect(site).toHaveValue("dc1");
  await userEvent.clear(site);
  await fillSite("DC1");
  expect(screen.queryByText(/이미 「/)).toBeNull();
  expect(within(screen.getByRole("group", { name: "등록된 Site" })).getAllByRole("button").map((b) => b.textContent)).toEqual(["본사"]);
});

test("도움말은 Site 가 어디에 쓰이고 언제부터 적용되는지 말한다(칸의 설명으로 이어진다)", async () => {
  wrap(<StorageDialog mode="create" trigger={<Button>등록</Button>} />);
  await userEvent.click(screen.getByRole("button", { name: "등록" }));
  expect(screen.getByLabelText("Site (위치)")).toHaveAccessibleDescription(
    /nsync 의 Site 쌍별 추가 한도\(관리 → 정책 → nsync\)가 이 값으로 걸리고, 바꾸면 이후 계획되는 작업부터 적용됩니다/);
});
