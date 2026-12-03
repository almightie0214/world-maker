import type { CopyJob } from '../pages/media/generate/genForm';

export interface Output {
  name: string; sha256?: string; bytes?: number; remote?: string; verified?: boolean;
  arm?: number | null; axis?: string; value?: unknown; trashed_at?: string; purging?: boolean;
}
export interface OutputJob extends CopyJob {
  id: string; kind: string; state: string; outputs: Output[]; updated_at?: string; error_code?: string | null;
  result?: { inputs_verified?: boolean };
  conditions?: NonNullable<CopyJob['conditions']> & {
    template_sha256?: string; file_params?: string[]; files?: Record<string, string>; prompt_edited?: boolean;
  } | null;
}
export interface OutputItem { job: OutputJob; out: Output }
export interface OutputRef { job: string; name: string }
// 서버 remote.DISCONNECTED — 작업 탓이 아니라 Colab 런타임에 닿지 못해 끝난 작업
export const disconnected = (job: OutputJob) => job.state === 'failed' && job.error_code === 'disconnected';
export const IMAGE = /\.(png|jpe?g|webp|gif)$/i;
export const VIDEO = /\.(mp4|webm)$/i;
export const outLabel = (out: Output) => /\d{4}-\d{3,}\.[a-z0-9]+$/i.test(out.name) ? out.name : out.remote || out.name;
export const outputKey = (item: OutputRef) => JSON.stringify([item.job, item.name]);
export const outputItem = ({ job, out }: OutputItem): OutputRef => ({ job: job.id, name: out.name });
export const canEditOutputs = (role: string) => role === 'user' || role === 'agent';
// 서버 World._trashable과 같은 작업 자격. 출력 파일 형식이나 보관 여부로 줄이지 않는다.
export const canTrashOutput = (job: OutputJob, role: string) => canEditOutputs(role)
  && ['gen.image', 'gen.ab'].includes(job.kind) && ['succeeded', 'failed', 'cancelled'].includes(job.state);
export const fmtVal = (value: unknown): string => value == null ? '—' : typeof value === 'string' ? value : JSON.stringify(value);
export const fmtSize = (n?: number) => n == null ? '?' : n < 1024 ? `${n} B` : n < 1 << 20 ? `${(n / 1024).toFixed(0)} KiB` : `${(n / (1 << 20)).toFixed(1)} MiB`;
export const unknownReason = (job: OutputJob) => job.conditions === null ? '그래프 직접 지정' : '이전 버전에서 만든 작업 — 조건 기록 없음';
export function outputConditions(job: OutputJob, out: Output) {
  const c = job.conditions;
  if (!c) return null;
  const values = c.axis ? { ...c.fixed, [c.axis]: out.arm != null ? out.value : undefined } : { ...c.values };
  const compare: Record<string, unknown> = { '(템플릿)': c.template_sha256?.slice(0, 12) };
  for (const [key, value] of Object.entries(values)) {
    const sha = c.file_params?.includes(key) && typeof value === 'string' ? c.files?.[value] : undefined;
    compare[key] = sha ? `${value} @${sha.slice(0, 12)}` : value;
  }
  return { workflow: c.workflow, values, compare };
}

export function loadCompare(): OutputRef[] {
  try {
    const refs: unknown = JSON.parse(localStorage.getItem('wm.compare') || '[]');
    if (!Array.isArray(refs)) return [];
    const unique = new Map<string, OutputRef>();
    for (const ref of refs) {
      if (ref && typeof ref.job === 'string' && typeof ref.name === 'string' && IMAGE.test(ref.name)) {
        const item = { job: ref.job, name: ref.name };
        unique.set(outputKey(item), item);
      }
    }
    return [...unique.values()].slice(0, 6);
  } catch { return []; }
}
export function removeViewerItems(viewer: { items: OutputItem[]; index: number } | undefined, removed: Set<string>) {
  if (!viewer) return viewer;
  const keep = (item: OutputItem) => !removed.has(outputKey(outputItem(item)));
  const items = viewer.items.filter(keep);
  if (items.length === viewer.items.length) return viewer;
  if (!items.length) return undefined;
  const current = viewer.items[viewer.index];
  const index = keep(current) ? items.indexOf(current) : viewer.items.slice(0, viewer.index).filter(keep).length % items.length;
  return { items, index };
}
