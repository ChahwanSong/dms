import { useEffect, useRef } from "react";
import { useQuery, useMutation, useQueryClient, useInfiniteQuery } from "@tanstack/react-query";
import { ApiError, apiGet, apiSend } from "../../lib/api";
import { REQUEST_TERMINAL_STATES, isTerminal } from "../../lib/jobState";
import type { RequestRow, RequestDetail, DataJob, DeleteRequestsResult, PurgeStatus } from "../../lib/types";
import type { PvRef } from "../k8s/types";

export const useRequests = () =>
  useQuery({ queryKey: ["requests"], queryFn: () => apiGet<RequestRow[]>("/api/user/requests"),
            refetchInterval: 3000 });

// 전체 작업 화면(슬라이스 39): 커서 무한 스크롤 + 필터. 한 쪽 PAGE_SIZE 건,
// 다음 쪽은 마지막 행의 commit_order 를 before 로 넘긴다. refetchInterval 3s 는
// 구 useRequests 의 목록 폴링 계약을 잇는다(e2e E5) -- 첫 쪽이 재조회되어 새
// 제출이 위에 나타난다. 필터는 쿼리 키에 들어가 바뀌면 캐시가 갈린다.
// batch = 한 배치의 작업만(2026-10-11, 서버 batch_id 필터) -- 화면 주소의 ?batch=<id> 가 정한다(batchJobsPath).
// 검색칸(2026-10-25): requester·batchName·path 는 서버가 대소문자를 무시한 부분 일치(공백으로 나눈 단어는 AND)로
// 거른다 -- requester·batchName 은 관리자 전용(서버가 비관리자에겐 무시), path 는 누구나(화면 「대상」 표기).
export interface RequestFilters {
  operation?: string; state?: string; requester?: string; batch?: string; batchName?: string; path?: string;
}
export const REQUESTS_PAGE_SIZE = 50;
// 검색어가 있는 동안의 폴링 주기(2026-10-25). 부분 일치는 인덱스를 못 타 드문 검색어면 서버가 범위 전체를 한 번 훑는다
// (32만 행에서 0.3s 안팎 -- API 의 단일 DB 커넥션을 그동안 잡는다, RequestsRepository.list docstring). 3초마다 그
// 비용을 내지 않게 늦춘다. 검색어가 없으면 예전 3초 그대로(e2e E5 의 새 제출 반영 계약).
export const REQUESTS_REFETCH_MS = 3000;
export const SEARCH_REFETCH_MS = 10000;

const filled = (v: string | undefined): v is string => v !== undefined && v.trim() !== "";
/** 검색칸 중 하나라도 값이 있는가(폴링 주기를 가른다). */
export const hasSearch = (f: RequestFilters): boolean => filled(f.requester) || filled(f.batchName) || filled(f.path);

/** 한 배치의 작업만 거른 전체 작업 목록 주소 -- 배치 상세·배치 기록만 지워진 묶음 칸이 쓴다. 오래된 배치의 작업은
 *  무한 스크롤 수십 쪽 아래라 이 길이 없으면 배치 단위 삭제를 시작할 행을 찾을 수 없었다(2026-10-11 검증 지적). */
export const batchJobsPath = (batchId: string): string => `/jobs?batch=${encodeURIComponent(batchId)}`;

function requestsUrl(f: RequestFilters, before?: number): string {
  const p = new URLSearchParams({ limit: String(REQUESTS_PAGE_SIZE) });
  if (f.operation) p.set("operation", f.operation);
  if (f.state) p.set("state", f.state);
  if (filled(f.requester)) p.set("requester", f.requester.trim());
  if (filled(f.batchName)) p.set("batch_name", f.batchName.trim());
  if (filled(f.path)) p.set("path", f.path.trim());
  if (f.batch) p.set("batch_id", f.batch);
  if (before !== undefined) p.set("before", String(before));
  return `/api/user/requests?${p.toString()}`;
}

export const useInfiniteRequests = (filters: RequestFilters) =>
  useInfiniteQuery({
    queryKey: ["requests", "infinite", filters],
    queryFn: ({ pageParam }) =>
      apiGet<RequestRow[]>(requestsUrl(filters, pageParam as number | undefined)),
    initialPageParam: undefined as number | undefined,
    // 마지막 쪽이 꽉 찼을 때만 다음 커서가 있다 -- 덜 찼으면 끝(undefined).
    getNextPageParam: (lastPage) =>
      lastPage.length === REQUESTS_PAGE_SIZE
        ? lastPage[lastPage.length - 1].commit_order : undefined,
    refetchInterval: hasSearch(filters) ? SEARCH_REFETCH_MS : REQUESTS_REFETCH_MS,
  });

// 「최근 작업」(대시보드) 전용이던 useRecentRequests 는 그 카드와 함께 제거됐다
// (2026-08-23 사용자 결정 -- 전체 작업 화면과 중복).

// 요청 자신도 비종단인 동안 3초마다 다시 읽는다(2026-10-08) -- 예전엔 한 번 읽고 끝이라, 잡은 2초 폴링으로
// 끝났는데 요청 pill·전이 이력·사유는 들어올 때 모습 그대로 낡아 있었다. 종단이면 멈춘다(요청 종단 집합 --
// Conflict 포함). 이 키(["request", id])의 폴링은 잡 키(["request", id, "jobs"])를 건드리지 않는다(e2e E6:
// 종단 뒤 /jobs 요청 0건).
//
// 404(삭제됐거나 볼 수 없는 요청, 2026-10-08 작업 삭제)를 본 뒤에는 다시 읽지 않는다 -- 폴링·창 포커스·재연결 모두.
// 지워진 요청은 돌아오지 않고, 데이터 없는 쿼리의 재조회는 status 를 pending 으로 되돌려 「없는 요청」 화면이 로딩
// 골격으로 깜빡이고 그 틈에 잡 조회가 다시 켜진다(RequestDetail 은 404 동안 잡 조회를 끈다).
export const requestGone = (error: unknown): boolean => error instanceof ApiError && error.status === 404;
const goneQuery = (q: { state: { error: unknown } }) => requestGone(q.state.error);
export const useRequest = (id: string) =>
  useQuery({
    queryKey: ["request", id],
    queryFn: () => apiGet<RequestDetail>(`/api/user/requests/${id}`),
    refetchInterval: (q) => {
      if (goneQuery(q)) return false;
      const r = q.state.data as RequestDetail | undefined;
      return r && !REQUEST_TERMINAL_STATES.has(r.state) ? 3000 : false;
    },
    refetchOnWindowFocus: (q) => !goneQuery(q),
    refetchOnReconnect: (q) => !goneQuery(q),
  });

// enabled 기본 true(요청 상세는 늘 조회한다). 문을 연 이유: 배치 항목 펼침이
// 실행 도구를 이 응답에서 읽는데(배치 API 에는 tool 이 없다) 펼치기 전엔 부르지
// 않아야 한다(lazy — ItemScanStats 와 같은 계약). 쿼리키를 공유하므로 항목에서
// 요청 상세로 이동하면 캐시가 이미 따뜻하다.
//
// requestTerminal(요청 상세만 넘긴다): 잡이 0개여도 요청이 비종단이면 계속 돈다. `[].some()` 은 false 라, 제출
// 직후(플래너가 잡을 만들기 전) 들어온 상세는 잡이 영영 안 나타났다. 모르면(undefined -- 요청이 아직 안 왔거나
// 배치 호출부) 예전 규칙(비종단 잡이 있을 때만)이다.
//
// 데이터 없이 실패한 상태(잡 모름)면 2초 폴링을 멈춘다(2026-10-08 리뷰 V1, 스펙 §5.2 「잡 모름」 = 요청 3s 만) --
// 데이터 없는 쿼리는 재조회마다 pending 으로 돌아가 화면이 2초마다 로딩으로 흔들리고, 고장 난 행(500)을 2초마다
// 두드려도 나아지지 않는다. 다시 읽는 길은 오류 상자의 「다시 시도」다(옵저버가 상태가 바뀔 때마다 interval 을 다시
// 계산하므로 재시도가 pending 으로 바꾸면 폴링이 돌아오고, 또 실패하면 다시 멈춘다).
export const useRequestJobs = (id: string, enabled = true, opts?: { requestTerminal?: boolean }) =>
  useQuery({
    queryKey: ["request", id, "jobs"],
    queryFn: () => apiGet<DataJob[]>(`/api/user/requests/${id}/jobs`),
    enabled,
    refetchInterval: (q) => {
      // 요청이 지워졌다(404) -- 받아 둔 잡이 있어도 다시 읽을 것이 없다(펼쳐 둔 배치 항목의 자식이 지워진 경우, 2026-12-15).
      if (requestGone(q.state.error)) return false;
      const jobs = q.state.data as DataJob[] | undefined;
      if (jobs === undefined && q.state.status === "error") return false;
      const anyLive = Array.isArray(jobs) && jobs.some((j) => !isTerminal(j.state));
      return opts?.requestTerminal === false || anyLive ? 2000 : false;
    },
    refetchOnWindowFocus: (q) => !goneQuery(q),
    refetchOnReconnect: (q) => !goneQuery(q),
  });

export interface SubmitBody {
  operation: "sync" | "rm" | "scan";
  storage?: string; target?: string;
  source_storage?: string; source?: string;
  destination_storage?: string; destination?: string;
  // string 개방이 chmod/chown 을 싣는 유일한 관문이다(고급 sync 옵션 — 슬라이스 26).
  options: Record<string, boolean | number | string>;
  // 생략 = (정책 기본) — resolve_priority 가 정책 default_priority 로 해석(슬라이스 37).
  priority?: string;
  owner_username?: string;
  // root 실행(설계 D2): 모든 단건 작업이 root 라 SubmitJob 이 늘 명시 true 를 싣는다(서버는 생략도 root, 명시 false 는
  // 422 run_as_root_required -- 「root 아님」이라고 믿은 화면을 조용히 root 로 돌리지 않는다).
  run_as_root?: boolean;
  // PV 주소(dms-k8s 설계 §6): 쪽마다 storage 대신 PV(cluster·namespace·pvc) -- 하위경로는 target·source·destination.
  pv?: PvRef; source_pv?: PvRef; destination_pv?: PvRef;
  // PV 목적지 sync 의 결과 소유(2026-10-26): 특권 운영자가 「PV 루트 소유자」를 고른 때만 "pv_root" 를 싣는다. 생략 = 서버 기본
  // (목적지 스토리지 기본 소유자 -- 서버가 destination_pv.owner_rule:"storage" 를 박는다). 그 밖(scan·rm·직접 경로 목적지·chown
  // 지정)에 실으면 422 pv_owner_not_applicable, 면제자가 아니면 403 pv_owner_root_not_allowed.
  pv_owner?: "pv_root";
}
export const useSubmitRequest = () =>
  useMutation({
    mutationFn: (b: SubmitBody) =>
      apiSend<{ request_id: string; state: string }>("POST", "/api/user/requests", b),
  });

export function useConfirmJob(requestId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { jobId: string; fingerprint: string }) =>
      apiSend("POST", `/api/user/jobs/${v.jobId}:confirm`, { fingerprint: v.fingerprint }),
    // ["request", id] 무효화가 접두 매칭으로 ["request", id, "jobs"] 쿼리를 이미 포함한다 — tanstack 기본 partial matching.
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["request", requestId] });
    },
  });
}
export function useCancelJob(requestId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (jobId: string) => apiSend("POST", `/api/user/jobs/${jobId}:cancel`),
    // ["request", id] 무효화가 접두 매칭으로 ["request", id, "jobs"] 쿼리를 이미 포함한다 — tanstack 기본 partial matching.
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["request", requestId] });
    },
  });
}

export function useCancelRequest(requestId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiSend("POST", `/api/user/requests/${requestId}:cancel`),
    // ["request", id] 무효화가 접두 매칭으로 ["request", id, "jobs"] 쿼리를 이미 포함한다 — tanstack 기본 partial matching.
    // ["requests"](목록)는 ["request", id] 와 다른 키라 별도 무효화가 필요하다.
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["request", requestId] });
      qc.invalidateQueries({ queryKey: ["requests"] });
    },
  });
}

// 작업(요청) 선택 삭제(2026-10-08, 관리자 전용 -- 서버는 세션 관리자만: 공유 토큰 403 admin_session_required).
// 일괄 1회 POST 의 **부분 성공** 모델(items:rerun 관례): 전체 실패(403·422·503)는 isError, 항목별 제외는
// data.skipped(사유 코드)다 -- 판정은 서버만 정확히 한다(화면은 3초 낡은 스냅숏을 본다). 배치 단위(2026-10-10)는
// 같은 POST 의 batches 로 보내고 결과는 data.deleted_batches·skipped_batches 다(배치 하나는 전부 아니면 전무).
//
// 성공 시 지운 요청·잡의 캐시는 invalidate 가 아니라 **제거**한다(useDeleteBatches 와 같은 이유): 다시 읽으면
// 404 만 새로 받는다. ["request", id] 는 접두 매칭이라 ["request", id, "jobs"] 도 함께 지운다.
//
// onSettled 는 무효화 프라미스를 **돌려준다** -- 훅의 onSettled 가 끝나야 mutation 이 성공으로 바뀌므로, 결과 문구
// (「N개 삭제됨」)가 뜰 때 표에서 그 행은 이미 사라져 있다(useDeleteBatches 관례, 2026-08-15 사용자 보고).
// 사용량 분석·대시보드 잡 통계·감사 로그는 지운 행에서 계산되므로 함께 무효화한다(지운 scan 의 사용량 지점이
// 빠지고 기간 통계가 소급해 줄며 감사에 삭제 행이 생긴다). artifact-base 의 잠금 건수(잡 + 정리 대기)도 바뀐다.
// 배치 목록(["batches"])은 배치 단위 삭제가 배치 행까지 지우므로(2026-10-10) 함께 무효화한다. 사용량 분석의 미등록
// 스토리지 목록(["usage-unregistered"], 2026-10-12)과 스토리지 탭 요약(["usage-storages"], 2026-10-20 -- 탭의 대상 수·미등록
// 탭 자체)도 지운 scan 에서 센다.
export const DELETE_REQUESTS_INVALIDATES: readonly (readonly string[])[] = [
  ["requests"], ["request-purges"], ["usage-targets"], ["usage-storages"], ["usage-scan-storages"], ["usage-history"],
  ["usage-unregistered"], ["metrics", "jobs"], ["audit"], ["artifact-base"], ["batches"],
];
// 한 번의 POST 에 단건과 배치 단위를 함께 싣는다(2026-10-10). expected_request_count = 확인 창을 연 순간 서버가 센
// 그 배치의 자식 수 -- 삭제 CAS(다르면 batch_changed: 창을 연 뒤 재실행이 늘린 자식은 지우지 않는다).
// expected_max_commit_order(2026-11-19, 선택): 미리보기가 준 최대 commit_order -- 수와 함께 CAS(없으면 키를 싣지 않는다).
export interface DeleteSelection {
  request_ids: string[];
  batches: { batch_id: string; expected_request_count: number; expected_max_commit_order?: number }[];
}
// onDeleted(2026-10-26, 요청 상세의 단건 삭제): 결과와 함께 캐시 제거 함수(drop)를 받는 자리 -- 넘기면 **언제 지울지는 호출자가**
// 정한다. 상세 화면은 지운 요청의 쿼리가 붙어 있는 동안 제거하면 다시 렌더되며 지운 요청·잡을 재조회해 404 두 건을 남겼다(d6 실 Chrome;
// 화면 이동 렌더보다 먼저 도는 setTimeout 0 으로도 남았다 -- 라우터 전환이 트랜지션이다). 그래서 상세는 이동만 하고 **언마운트할 때**
// drop 한다. onDeleted 가 없으면(목록) 바로 지운다.
export function useDeleteRequests(opts: { onDeleted?: (r: DeleteRequestsResult, drop: () => void) => void } = {}) {
  const qc = useQueryClient();
  // 지운 요청 하나의 캐시(상세·잡 목록·scan 통계)와 그 잡들의 캐시(아티팩트 목록·파일·로그)를 제거한다.
  const dropRequest = (rid: string) => {
    qc.removeQueries({ queryKey: ["request", rid] });
    qc.removeQueries({ queryKey: ["request-scan-stats", rid] });
  };
  const dropJob = (jid: string) => {
    for (const k of ["artifacts", "artifact", "joblogs"]) qc.removeQueries({ queryKey: [k, jid] });
  };
  return useMutation({
    mutationFn: (sel: DeleteSelection) =>
      apiSend<DeleteRequestsResult>("POST", "/api/admin/requests:delete", sel),
    onSuccess: (r) => {
      const drop = () => {
        for (const d of r.deleted) {
          dropRequest(d.request_id);
          d.job_ids.forEach(dropJob);
        }
        // 배치 단위: 배치 상세(지워져 404)와 자식 전부의 요청·잡 캐시. 옛 응답(키 없음)은 빈 목록이다.
        for (const b of r.deleted_batches ?? []) {
          qc.removeQueries({ queryKey: ["batch", b.batch_id] });
          b.request_ids.forEach(dropRequest);
          b.job_ids.forEach(dropJob);
        }
      };
      if (opts.onDeleted) opts.onDeleted(r, drop);
      else drop();
    },
    onSettled: () => Promise.all(
      DELETE_REQUESTS_INVALIDATES.map((k) => qc.invalidateQueries({ queryKey: [...k] }))),
  });
}

// 정리 대기 현황(결과 파일·파드 정리, 컨트롤러 request-purge 루프). 대기가 있으면 5초, 없으면 30초 -- 삭제 직후의
// 진행을 따라가되 평소엔 거의 쉰다. enabled = 관리자 화면에서만(일반 사용자는 403 이라 부르지 않는다).
// 2026-11-19: 백그라운드 배치 단위 삭제(batch_deletions)가 진행 중이어도 5초 -- 「배치 삭제 중 k건」과 끝(목록 무효화)을 따라간다.
export const usePurgeStatus = (enabled: boolean) =>
  useQuery({
    queryKey: ["request-purges"],
    queryFn: () => apiGet<PurgeStatus>("/api/admin/request-purges"),
    enabled,
    refetchInterval: (q) => {
      const d = q.state.data as PurgeStatus | undefined;
      return (d?.pending ?? 0) > 0 || (d?.batch_deletions?.length ?? 0) > 0 ? 5000 : 30000;
    },
  });

/** 백그라운드 배치 삭제가 끝나면(정리 현황의 batch_deletions 에서 빠지면) 삭제와 같은 쿼리 집합 + 그 배치 상세·스케줄 목록을
 *  무효화한다(2026-11-19 -- 자식 행은 목록 3초 폴링이 저절로 줄이지만 배치 목록·사용량·스케줄은 그렇지 않다). */
export function useBatchDeletionsDone(purge: PurgeStatus | undefined) {
  const qc = useQueryClient();
  const seen = useRef<Set<string> | null>(null);
  useEffect(() => {
    if (purge === undefined) return;
    const now = new Set((purge.batch_deletions ?? []).map((d) => d.batch_id));
    const before = seen.current;
    seen.current = now;
    if (before === null) return;
    const done = [...before].filter((b) => !now.has(b));
    if (done.length === 0) return;
    for (const k of DELETE_REQUESTS_INVALIDATES) void qc.invalidateQueries({ queryKey: [...k] });
    void qc.invalidateQueries({ queryKey: ["batch-schedules"] });
    for (const b of done) void qc.invalidateQueries({ queryKey: ["batch", b] });
  }, [purge, qc]);
}
