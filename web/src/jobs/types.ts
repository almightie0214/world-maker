import { IMAGE, VIDEO, disconnected, type OutputJob } from '../outputs';
import type { Session, StartStage } from '../pages/sessions/types';

export interface Job extends OutputJob {
  created_at: string;
  created_by: string;
  session_id?: string | null;
  archived?: boolean;
  start_stage?: StartStage;
  params?: Record<string, unknown>;
  gate?: { reason?: string };
  error?: string;
  inputs?: { param: string; ref?: string; name?: string; sha256?: string; remote_verified?: boolean }[];
  result?: OutputJob['result'] & { note?: string; billing_verified?: boolean; billing?: { balance?: number } };
}
export const OPEN = ['queued', 'awaiting_confirm', 'running'];
export const text = (value: unknown): string => value == null ? '' : typeof value === 'string' ? value : JSON.stringify(value);
export const jobLabel = (job: Job) => job.params?.workflow ? `${text(job.params.workflow)}${job.kind === 'gen.ab' ? ' A/B' : ''}` : job.kind;
const failWord = (job: Job) => disconnected(job) ? 'Colab 연결 해제' : '실패';
const mins = (a: string, b: string) => Math.max(0, Math.round((new Date(b).getTime() - new Date(a).getTime()) / 60000));

export function jobStepLabel(job: Job, session?: Session): string {
  const open = OPEN.includes(job.state), state = job.state;
  const updated = job.updated_at || job.created_at;
  if (job.kind === 'session.start') {
    const ready = session?.created_at || updated;
    return open ? state === 'queued' ? '시작 대기 중' : '런타임 준비 중 (보통 5~15분)'
      : state === 'succeeded' ? `런타임 준비 완료 (${mins(job.created_at, ready)}분)` : state === 'failed' ? '시작 실패' : '시작 취소됨';
  }
  if (job.kind === 'session.stop') {
    return open ? '종료 중 — 런타임 해제와 요금 확인' : state === 'succeeded'
      ? job.result?.billing_verified ? `종료 · 요금 0/hr 확인 · 잔액 ${text(job.result.billing?.balance)} CU` : '종료 · 요금은 확인하지 못함'
      : state === 'failed' ? '종료 실패' : '종료 취소됨';
  }
  if (job.kind === 'session.change_models') {
    const bundles = Array.isArray(job.params?.bundles) ? job.params.bundles.map(text).join(', ') : text(job.params?.bundles);
    const status = state === 'queued' || state === 'awaiting_confirm' ? '대기' : state === 'running' ? '진행 중'
      : state === 'succeeded' ? '완료' : state === 'failed' ? failWord(job) : '취소됨';
    return `모델 바꾸기 ${bundles} — ${status}`;
  }
  const name = jobLabel(job), arms = job.params?.arms;
  const videos = job.outputs.filter(out => VIDEO.test(out.name)).length, images = job.outputs.filter(out => IMAGE.test(out.name)).length;
  const count = [videos ? `영상 ${videos}개` : '', images ? `그림 ${images}개` : ''].filter(Boolean).join(' · ') || (job.outputs.length ? `파일 ${job.outputs.length}개` : '');
  return state === 'queued' ? `${name} 대기 중${session?.probe?.sidecar?.fetching?.length ? ' — 모델 받는 중' : ''}`
    : state === 'awaiting_confirm' ? `${name} 확인 대기 — ${text(job.gate?.reason)}`
      : state === 'running' ? `${name} 만드는 중${Array.isArray(arms) ? ` (${job.outputs.length}/${arms.length})` : ''}`
        : state === 'succeeded' ? [name, '완료', count].filter(Boolean).join(' · ') : `${name} ${state === 'failed' ? failWord(job) : '취소됨'}`;
}
