import { useState } from "react";
import { Card } from "../../components/ui/Card";
import { Button } from "../../components/ui/Button";
import { Table } from "../../components/ui/Table";
import { StatusPill } from "../../components/ui/StatusPill";
import { ApiError, reasonText } from "../../lib/api";
import { kstStamp, kstStampOrDash } from "../../lib/datetime";
import { shortDigest, splitImageRef, withoutDigest } from "../../lib/imageRef";
import type { Release, ReleaseTarget, SecurityDriftItem } from "../../lib/types";
import { RELEASE_ACTIVE_STATES, releasePillVariant, useRefreshTargetsOnSettle,
         useReleases, useReleaseTargets, useSubmitReleases } from "./useReleases";

const field = "w-full rounded-lg border border-black/10 px-3 py-2";

/** 설계 §8: 컨트롤러를 갱신하면 롤아웃을 수행하던 파드 자신이 죽는다. 운영자가
 *  자기유발 정지를 장애로 오해하면 안 되므로 조건 없이 항상 보인다 -- 고른 뒤가
 *  아니라 고르기 전에 읽혀야 하는 문구다. targets가 느릴 때(최악 30초)의 로딩
 *  화면에도 같이 띄운다. */
function ControllerCaution({ strong }: { strong: boolean }) {
  return (
    <p className={`rounded-lg px-3 py-2 text-sm ${strong
        ? "bg-badbg text-bad font-medium" : "bg-busybg text-busy"}`}>
      컨트롤러를 갱신하면 컨트롤러가 재시작되어 롤아웃 추적이 잠시 끊깁니다 — 화면이 멈춘 것은 장애가 아닙니다.
    </p>
  );
}

/** "<reg>:5000/dms:d22@sha256:…" -> "d22"(공용 lib/imageRef -- 포트 콜론·digest 콜론을 태그로 읽지 않는다). */
function currentTagOf(image: string | null): string | null {
  return image ? splitImageRef(image).tag : null;
}

/** 현재 태그를 다시 고른 행의 안내(2026-12-12 같은 태그 재배포). 배포본에 고정된 digest 와 레지스트리의 지금 digest 를 **둘 다** 알 때만
 *  같다·다르다를 말하고, 하나라도 모르면(고정 안 된 배포본·레지스트리 무응답·옛 서버) 무엇을 하는지만 말한다(모름을 「같음」으로
 *  접지 않는다). job-image 는 워크로드가 아니라 다음 잡이 쓸 이미지라 파드 재시작이 없다. */
export function redeployHint(t: Pick<ReleaseTarget, "component" | "live_digest" | "tag_digest">): string {
  const known = typeof t.live_digest === "string" && typeof t.tag_digest === "string";
  const same = known && t.live_digest === t.tag_digest;
  if (t.component === "job-image") {
    return !known ? "같은 태그 재배포 — 다음 잡부터 레지스트리의 지금 이미지를 씁니다(파드 재시작 없음)."
      : same ? "레지스트리의 이미지가 지금 쓰는 이미지와 같습니다 — 다음 잡도 같은 이미지를 씁니다(파드 재시작 없음)."
      : "다시 빌드된 이미지가 있습니다 — 다음 잡부터 새 이미지를 씁니다(파드 재시작 없음).";
  }
  return !known ? "같은 태그 재배포 — 레지스트리의 지금 이미지로 고정하고 파드를 다시 만듭니다."
    : same ? "레지스트리의 이미지가 지금 배포본과 같습니다 — 파드만 다시 시작합니다."
    : "다시 빌드된 이미지가 있습니다 — 새 이미지로 고정하고 파드를 다시 만듭니다.";
}

/** 지금 배포된 태그를 모르는 행(관측 실패 -- 현재 이미지 「—」)에서 태그를 골랐을 때. 서버는 같은 태그일 수 있다고 보고 재배포로 처리한다
 *  (_may_be_live) -- 다른 태그를 골랐는데 이력에 「재배포」로 남는 이유를 먼저 말한다. */
export function unknownLiveHint(component: string): string {
  return "지금 배포된 태그를 확인하지 못했습니다 — 같은 태그일 수 있어 재배포로 처리합니다"
    + (component === "job-image" ? "." : "(파드를 다시 만듭니다).");
}

/** 드롭다운 항목 글자: 태그 + 「(현재)」 + 이 리포를 push 한 최근 성공 빌드면 「· 최근 빌드 MM-DD HH:MM」(KST).
 *  값(value)은 늘 태그 그대로다. 빌드 시각을 못 읽으면 날짜 없이 「· 최근 빌드」만(지어내지 않는다). */
export function optionLabel(tag: string, curTag: string | null, built: Record<string, string> | undefined): string {
  const base = tag === curTag ? `${tag} (현재)` : tag;
  // 페이로드가 어긋나도(null·배열) 화면 전체가 죽지 않게 -- 렌더 전에 모양을 확인한다.
  const ok = built !== null && typeof built === "object" && !Array.isArray(built);
  const at = ok && Object.prototype.hasOwnProperty.call(built, tag) ? built[tag] : undefined;
  if (typeof at !== "string") return base;
  return Number.isNaN(Date.parse(at)) ? `${base} · 최근 빌드` : `${base} · 최근 빌드 ${kstStamp(at).slice(5, 16)}`;
}

/** securityContext 값 표기: null = 「없음」(선언 안 함), 목록 = 쉼표로 잇는다. */
export function scValue(v: unknown): string {
  if (v === null || v === undefined) return "없음";
  if (Array.isArray(v)) return v.length > 0 ? v.join(",") : "없음";
  return String(v);
}

/** 보안 설정(securityContext) 드리프트 배지 + 다른 필드(2026-10-26, BACKLOG 「securityContext 드리프트는 배지가 못 본다」).
 *  이미지 드리프트와 다르다: 포탈 롤아웃은 이미지만 patch 하므로 롤아웃 직후에도 생기지 않는다 -- 뜨면 이 사이트가 40/41 을
 *  apply 하지 않았거나 누가 손으로 바꿨다는 뜻이라(예: 옛 65532 로 굴러 3홉 쓰기 실패) 운영자 행동색(action)이다. 서버가
 *  모른다(null)·같다([])고 하면 아무것도 그리지 않는다 -- 모름을 경보로 꾸미지 않는다. 항목 모양이 어긋나면 그 항목만 버린다. */
export function SecurityDrift({ drift }: { drift: SecurityDriftItem[] | null | undefined }) {
  const items = Array.isArray(drift)
    ? drift.filter((d) => d !== null && typeof d === "object" && typeof d.field === "string") : [];
  if (items.length === 0) return null;
  return (
    <div className="mt-1 space-y-1">
      <StatusPill state="보안 설정 드리프트" variant="action" />
      <ul className="text-xs text-attn">
        {items.map((d) => (
          // 한 항목 = 한 텍스트 노드(테스트·스크린리더가 한 줄로 읽는다).
          <li key={d.field}>{`${d.field}: 라이브 ${scValue(d.live)} · 매니페스트 ${scValue(d.manifest)}`}</li>
        ))}
      </ul>
      <p className="text-xs text-muted">
        포탈 롤아웃은 이미지만 바꿉니다 — 매니페스트(40-api·41-controller)를 kubectl apply 해야 맞춰집니다
      </p>
    </div>
  );
}

export function ReleasesPage() {
  const targetsQ = useReleaseTargets();
  const releasesQ = useReleases();
  const submit = useSubmitReleases();
  const [picks, setPicks] = useState<Record<string, string>>({});

  // 배열이 아닌 페이로드가 SPA 전체를 흰 화면으로 만든 전례가 있다 -- 렌더 전에
  // 전부 정규화한다.
  const targets: ReleaseTarget[] =
    Array.isArray(targetsQ.data?.targets) ? targetsQ.data.targets : [];
  const history: Release[] =
    Array.isArray(releasesQ.data?.history) ? releasesQ.data.history : [];
  const current: Record<string, Release> = releasesQ.data?.current ?? {};
  const active = history.some((r) => RELEASE_ACTIVE_STATES.has(r.state));
  useRefreshTargetsOnSettle(active, releasesQ.isSuccess);

  // 제출 순서는 서버가 ROLLOUT_ORDER로 강제한다 -- 운영자는 "무엇을"만 고른다.
  // items를 picks가 아니라 targets 순서로 만드는 이유: 선택 순서가 요청 본문에
  // 새어 나가지 않고, 목록에서 사라진 컴포넌트를 실수로 보내지도 않는다.
  const items = targets
    .map((t) => ({ component: t.component, tag: picks[t.component] ?? "" }))
    .filter((i) => i.tag !== "");
  const controllerPicked = items.some((i) => i.component === "dms-controller");

  const pick = (component: string, tag: string) =>
    setPicks((prev) => ({ ...prev, [component]: tag }));

  const start = () => {
    // 202를 받으면 선택을 비운다 -- 같은 배치를 두 번 눌러 rollout_in_progress를
    // 자초하지 않게. 실패면 선택을 남겨 고쳐서 다시 낼 수 있게 둔다.
    submit.mutate({ items }, { onSuccess: () => setPicks({}) });
  };

  // 대상 목록이 오기 전에는 고를 것이 없다 -- 화면 뼈대만 먼저 그리면 운영자가 빈
  // 표를 "컴포넌트가 없다"로 읽는다. 경고는 이 동안에도 보여준다.
  if (targetsQ.isLoading) {
    return (
      <section className="space-y-4">
        <ControllerCaution strong={false} />
        <p className="text-muted">불러오는 중…</p>
      </section>
    );
  }

  return (
    <section className="space-y-4">
      <div className="flex items-center gap-2">
        <h1 className="text-2xl font-bold">릴리스</h1>
        {active && (
          <span className="inline-flex rounded-full bg-busybg px-2.5 py-0.5 text-xs font-semibold text-busy">
            진행 중
          </span>
        )}
      </div>

      <Card>
        <div className="space-y-3 text-sm">
          {/* dms-controller를 고른 순간 이 경고는 "참고"가 아니라 "지금 일어날 일"이
              된다 -- 문구를 두 번 쓰지 않고 강조만 바꾼다. */}
          <ControllerCaution strong={controllerPicked} />
          {/* job-image 행(슬라이스 35): 워크로드가 아니라 "다음 잡 파드가 쓸
              이미지"의 오버라이드다 -- 적용 즉시(재시작·파드 교체 없음) 다음
              잡부터 반영된다. 이 구분을 말하지 않으면 "왜 얘만 롤아웃이 안
              보이지"가 된다. */}
          <p className="text-muted text-xs">
            job-image 는 잡 실행 이미지(dms-mpifileutils)입니다 — 적용 즉시 다음
            잡부터 반영되며 파드 재시작이 없습니다.
          </p>
          {targetsQ.data && targetsQ.data.registry_ok === false && (
            <p className="text-bad">{reasonText("registry_unreachable")}</p>
          )}
          {/* 태그 목록은 비싼 조회라 자동으로 자주 읽지 않는다 -- 빌드 직후 새 태그를 바로 보려면
              여기서 다시 읽는다(2026-10-08 리뷰 R3). */}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <Button variant="ghost" onClick={() => void targetsQ.refetch()} disabled={targetsQ.isFetching}>
              태그 목록 새로고침
            </Button>
            {targetsQ.isFetching && <span className="text-xs text-ink/70" role="status">다시 읽는 중…</span>}
          </div>

          {targetsQ.isError ? (
            <p className="text-bad">{(targetsQ.error as ApiError).message}</p>
          ) : (
            <Table>
              <thead>
                <tr className="text-muted">
                  <th className="py-2">컴포넌트</th><th>현재 이미지</th>
                  <th>새 태그</th><th>상태</th>
                </tr>
              </thead>
              <tbody>
                {targets.map((t) => {
                  const cur = current[t.component];
                  const curTag = currentTagOf(t.current_image);
                  // 고정 digest: 서버가 준 값, 없으면(옛 서버) 이미지 글자에서.
                  const pinned = t.live_digest ?? (t.current_image ? splitImageRef(t.current_image).digest : null);
                  const redeploying = curTag !== null && picks[t.component] === curTag;
                  return (
                    <tr key={t.component} className="border-t border-black/5">
                      <td className="py-2">{t.component}</td>
                      <td className="text-muted">
                        {t.current_image ? withoutDigest(t.current_image) : "—"}
                        {pinned !== null && (
                          <span className="block font-mono text-xs" title={pinned}>{`고정 ${shortDigest(pinned)}`}</span>
                        )}
                        <SecurityDrift drift={t.security_drift} />
                      </td>
                      <td className="py-2">
                        {/* 순서를 고르는 UI는 없다 -- 서버가 강제하므로 고르게 하면
                            지켜지지 않는 약속을 화면이 하는 셈이 된다. */}
                        <select aria-label={t.component} className={field}
                                value={picks[t.component] ?? ""}
                                onChange={(e) => pick(t.component, e.target.value)}>
                          <option value="">변경 없음</option>
                          {(t.tags ?? []).map((tag) => (
                            // 현재 태그도 고를 수 있다(2026-12-12 같은 태그 재배포) -- 무엇이
                            // 일어나는지는 아래 안내(redeployHint)가 말한다.
                            // 순서는 서버가 정한다(최근 빌드 → 숫자 고려 내림차순) -- 다시 정렬하지 않는다.
                            <option key={tag} value={tag}>
                              {optionLabel(tag, curTag, t.built)}
                            </option>
                          ))}
                        </select>
                        {redeploying && <p className="mt-1 text-xs text-ink/70">{redeployHint(t)}</p>}
                        {/* job-image 의 null 은 못 읽은 것이 아니라 설정된 적이 없는 것이다(워크로드 관측이 아니다) -- 보통 릴리스다. */}
                        {curTag === null && picks[t.component] && !(t.component === "job-image" && t.current_image === null) ? (
                          <p className="mt-1 text-xs text-ink/70">{unknownLiveHint(t.component)}</p>
                        ) : null}
                        {t.tags_truncated === true && (
                          <p className="mt-1 text-xs text-ink/70">
                            레지스트리 태그가 많아 목록 일부만 보입니다 — 최근 빌드 태그는 맨 위에 있고, 태그 존재 확인은 건너뜁니다.
                          </p>
                        )}
                      </td>
                      <td>
                        {cur ? (
                          <span className="inline-flex items-center gap-2">
                            <StatusPill state={cur.state} variant={releasePillVariant(cur.state)} />
                            <span className="text-muted">{reasonText(cur.reason_code)}</span>
                          </span>
                        ) : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </Table>
          )}

          {submit.isError && <p className="text-bad">{(submit.error as ApiError).message}</p>}
          {/* fail-open 비침묵화(슬라이스 28): 서버가 태그 존재를 검증하지 못한 채
              접수했다 -- 202 라서 성공처럼 보이는 바로 그 순간에 보여야 한다.
              레지스트리 전면 다운이면 드롭다운이 비어 여기까지 못 오고, 이 배너가
              잡는 실 창은 목록 로드 후 제출 전 장애(TOCTOU)와 리포별 부분 침묵, 그리고 잘린 태그
              목록(tags_truncated)에 없는 최근 빌드 태그다 -- 문구가 두 사유를 함께 말한다(2026-11-11). */}
          {submit.data?.tag_verified === false && (
            <p className="rounded-lg bg-busybg px-3 py-2 text-busy">
              {reasonText("tag_unverified")}
            </p>
          )}
          {/* digest 고정 실패(2026-12-12): digest 를 레지스트리에서도 이력에서도 얻지 못한 다른 태그는 서버가 태그만으로 접수한다 -- 그 사실과 대상을 말한다. */}
          {Array.isArray(submit.data?.unpinned) && submit.data.unpinned.length > 0 && (
            <p role="status" className="rounded-lg bg-attnbg px-3 py-2 text-ink">
              {`${reasonText("release_unpinned")} (대상: ${submit.data.unpinned.join(", ")})`}
            </p>
          )}
          <div className="flex justify-end pt-2">
            <Button onClick={start} disabled={items.length === 0 || submit.isPending}>
              롤아웃 시작
            </Button>
          </div>
        </div>
      </Card>

      <section className="space-y-2">
        <h2 className="text-base font-semibold">이력</h2>
        {/* 설계대로 롤백은 없다 -- 한 배치가 중간에 실패해도 앞 컴포넌트는 새
            이미지로 남는다. 그 혼합 상태를 운영자가 행 단위로 읽어야 한다. */}
        <p className="text-muted text-sm">
          롤아웃이 중간에 실패해도 이미 적용된 앞 컴포넌트는 되돌리지 않습니다 — 컴포넌트별 상태를 각각 확인하세요.
        </p>
        {releasesQ.isLoading ? (
          <p className="text-muted">불러오는 중…</p>
        ) : releasesQ.isError ? (
          <p className="text-bad">{(releasesQ.error as ApiError).message}</p>
        ) : (
          <Table>
            <thead>
              <tr className="text-muted">
                <th className="py-2">시각</th><th>컴포넌트</th><th>태그</th>
                <th>상태</th><th>사유</th><th>actor</th>
              </tr>
            </thead>
            <tbody>
              {history.map((r) => (
                <tr key={r.id} className="border-t border-black/5">
                  {/* 시각 칸은 nowrap(9fbef86 규약, 2026-11-04 기능 점검 #3 같은 부류) -- 좁은 폭에서 시각이 여러 줄로 쪼개지지 않게. */}
                  <td className="py-2 whitespace-nowrap">{kstStampOrDash(r.applied_at)}</td>
                  <td>{r.component}</td>
                  <td>
                    {r.tag ?? "—"}
                    {r.redeploy === true && (
                      <span className="ml-1.5 whitespace-nowrap rounded bg-infobg px-1.5 py-0.5 text-xs text-ink">재배포</span>
                    )}
                    {typeof r.digest === "string" && r.digest !== "" && (
                      <span className="block whitespace-nowrap font-mono text-xs text-ink/70" title={r.digest}>{shortDigest(r.digest)}</span>
                    )}
                  </td>
                  <td><StatusPill state={r.state} variant={releasePillVariant(r.state)} /></td>
                  <td className="text-muted">{reasonText(r.reason_code) || "—"}</td>
                  <td className="text-muted">{r.actor ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </section>
    </section>
  );
}
