import { useSyncExternalStore } from 'react';
import type { Api } from '../../../core';
import type { PipelineRow, Profile, World } from './model';

export interface PipelineForm {
  origin: string; world: string; pack: string; through: string; model: string; gpu: string;
  /** 그림 단계(S3·S4)의 작풍. 빈 값이면 그림 단계 없이 간다. */
  style: string;
}
interface Snapshot { form: PipelineForm; pending: ReadonlySet<string> }
const emptyForm = (): PipelineForm => ({ origin: 'slots', world: '', pack: '', through: 'character', model: '', gpu: '', style: '' });

/** 작성값과 접수 잠금은 화면 왕복보다 오래 산다. 성공한 조회만 그 선택지를 정리한다. */
class PipelineDraft {
  private state: Snapshot = { form: emptyForm(), pending: new Set() };
  private listeners = new Set<() => void>();
  snapshot = () => this.state;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  private patch(next: Snapshot) {
    this.state = next;
    this.listeners.forEach((listener) => listener());
  }
  update = (key: keyof PipelineForm, value: string) => {
    this.patch({ ...this.state, form: { ...this.state.form, [key]: value } });
  };
  /** 조회에 없는 값은 접수하지 않는다. 읽는 중·실패는 선택 해제가 아니므로 건드리지 않는다. */
  choices(choices: { worlds?: World[]; rows?: PipelineRow[]; profile?: Profile; styles?: string[] }) {
    const form = { ...this.state.form };
    if (choices.worlds && !choices.worlds.some((world) => world.id === form.world)) form.world = '';
    if (choices.rows && !choices.rows.some((row) => row.pack === form.pack)) form.pack = '';
    if (choices.styles && form.style && !choices.styles.includes(form.style)) form.style = '';
    const profile = choices.profile;
    if (profile) {
      if (!profile.models.includes(form.model)) form.model = profile.default_model;
      if (!profile.gpus.includes(form.gpu)) form.gpu = profile.default_gpu;
    }
    if ((Object.keys(form) as (keyof PipelineForm)[]).some((key) => form[key] !== this.state.form[key])) {
      this.patch({ ...this.state, form });
    }
  }
  /**
   * 같은 키의 작업이 이미 진행 중이면 새로 시작하지 않는다.
   * 여러 키를 한 번에 잡아 폼 시작과 줄 동작이 같은 팩에서 교차 접수되지 않게 한다.
   */
  async operation(keys: string | string[], work: () => Promise<void>) {
    const wanted = typeof keys === 'string' ? [keys] : keys;
    if (wanted.some((key) => this.state.pending.has(key))) return;
    this.patch({ ...this.state, pending: new Set([...this.state.pending, ...wanted]) });
    try { await work(); }
    finally {
      const pending = new Set(this.state.pending);
      wanted.forEach((key) => pending.delete(key));
      this.patch({ ...this.state, pending });
    }
  }
}

const drafts = new WeakMap<Api, PipelineDraft>();
// 수명은 로그인 세션(API)의 수명이다. 메뉴를 떠나도 작성값과 접수 잠금을 보존한다.
export function usePipelineDraft(api: Api) {
  let draft = drafts.get(api);
  if (!draft) { draft = new PipelineDraft(); drafts.set(api, draft); }
  return { ...useSyncExternalStore(draft.subscribe, draft.snapshot), draft };
}
