export interface Probe {
  checked_at?: string;
  comfy?: boolean;
  vram_total?: number;
  vram_free?: number;
  sidecar?: {
    models?: string[]; llms?: string[]; fetching?: string[];
    fetch_errors?: Record<string, string>;
    gpu_proc?: { error?: string };
  } | null;
}
export interface Session {
  id: string; name: string; state: string; created_at: string;
  gpu?: string; comfy_url: string; has_sidecar?: boolean; probe?: Probe;
  direct_use_at?: string | null; direct_use_error?: string; idle_stop_after?: number;
  cu_start?: number | null; cu_end?: number | null;
  stopped_at?: string | null; archived?: boolean;
}
export interface Billing {
  ok: boolean; balance: number; rate_per_hr: number; active_assignments: number;
  checked_at?: string; error?: string;
}
export interface Bundle { files?: { dest: string }[]; llm?: string }
export interface Models { gpus: string[]; bundles: Record<string, Bundle> }
export interface StartStage {
  step: 'gpu' | 'deliver' | 'register';
  since: string;
  gpu_retries: number;
  resends: number;
  /** 요청한 GPU — 경주면 순위 전체, 잡히면 잡힌 하나. */
  gpus?: string[];
}
export interface StartJob {
  id: string; state: string; created_at: string; updated_at: string;
  params?: { gpu?: string };
  session_id?: string; error?: string; archived?: boolean;
  start_stage?: StartStage;
}
export const OPEN = ['queued', 'awaiting_confirm', 'running'];
/** 여는 중인 세션의 GPU 표기. 경주 전(대기열)에는 작업이 요구한 GPU만 안다. */
export const startGpus = (job?: { start_stage?: { gpus?: string[] }; params?: { gpu?: unknown } }) => job?.start_stage?.gpus?.join('·') || (typeof job?.params?.gpu === 'string' && job.params.gpu) || 'GPU';
export const message = (error: unknown) => error instanceof Error ? error.message : String(error);

export function bundleStatus(session: Session, bundles: Models['bundles']) {
  const status = session.probe?.sidecar;
  if (!status) return '모델 상태 확인 중';
  const present = new Set([...(status.models ?? []), ...(status.llms ?? []).map(name => `llm/${name}`)]);
  const fetching = new Set(status.fetching ?? []);
  const have: string[] = [], receiving: string[] = [];
  for (const [name, bundle] of Object.entries(bundles)) {
    const keys = [...(bundle.files ?? []).map(file => file.dest), ...(bundle.llm ? [`llm/${bundle.llm}`] : [])];
    if (keys.length && keys.every(key => present.has(key))) have.push(name);
    else if (keys.some(key => fetching.has(key))) receiving.push(name);
  }
  return [have.length ? `있는 묶음: ${have.join(', ')}` : '있는 묶음 없음',
    receiving.length ? `받는 중: ${receiving.join(', ')}` : '',
    ...Object.entries(status.fetch_errors ?? {}).map(([key, error]) => `${key}: ${error}`)].filter(Boolean).join(' · ');
}
