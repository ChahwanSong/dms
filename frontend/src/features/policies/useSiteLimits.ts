import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { apiGet, apiSend } from "../../lib/api";

// nsync Site 쌍별 추가 한도(2026-12-22 사용자 요청: 「nsync 의 경우, source 와 destination 스토리지의 Site 가 특정 pair 인 경우
// 실행 한도를 추가적으로 거는 것」). 규칙 원문은 서버 repositories/nsync_site_limits.py 와 placement.resolve_fanout 이다: 방향이
// 있고(소스 → 목적지), 노드는 면당, null = 그 칸은 한도 없음, 정책 단계(기본값 / 배치 지정 상한) 뒤에 min 으로 걸린다.
export interface NsyncSiteLimit {
  source_site: string; destination_site: string;
  max_nodes: number | null; procs_per_node: number | null;
  created_at?: string | null; created_by?: string | null;
  updated_at?: string | null; updated_by?: string | null;
}
export type SitePairKey = Pick<NsyncSiteLimit, "source_site" | "destination_site">;
export type NsyncSiteLimitBody = Pick<NsyncSiteLimit, "source_site" | "destination_site" | "max_nodes" | "procs_per_node">;

const PATH = "/api/admin/nsync-site-limits";
const KEY = ["nsync-site-limits"];

export const useSiteLimits = () =>
  useQuery({ queryKey: KEY, queryFn: () => apiGet<NsyncSiteLimit[]>(PATH) });

// 성공·실패 모두 다시 읽는다(실패 = 다른 관리자가 먼저 바꿨을 수 있다 -- useSyncPairs 와 같은 이유). promise 를 돌려줘 창이
// 닫힐 때(mutate 의 onSuccess)는 목록이 이미 새 값이다.
const refresh = (qc: QueryClient) => qc.invalidateQueries({ queryKey: KEY });

/** 추가·수정(전체 치환). 두 숫자 칸은 늘 싣는다 -- 비움은 null 로 명시한다(부재도 서버에선 「한도 없음」이지만 뜻을 남긴다). */
export const useSaveSiteLimit = () => {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (b: NsyncSiteLimitBody) => apiSend<NsyncSiteLimit>("PUT", PATH, b),
                       onSettled: () => refresh(qc) });
};

/** 삭제. Site 이름에는 「/」가 들어갈 수 있어 경로가 아니라 쿼리로 보낸다. */
export const useRemoveSiteLimit = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (k: SitePairKey) => apiSend("DELETE",
      `${PATH}?source_site=${encodeURIComponent(k.source_site)}&destination_site=${encodeURIComponent(k.destination_site)}`),
    onSettled: () => refresh(qc) });
};
