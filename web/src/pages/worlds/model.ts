import { readResource, type Api, type ResourceEvent, type EventHub } from '../../core';
import { sha256 } from './sha256';

export interface World { id: string; name: string; genre: string; lore: string; cast: Record<string, 'home' | 'cameo'> }
export interface Pack { id: string; name: string; token: string; identity_styles?: string[] }
interface Form { id: string | null; name: string; genre: string; lore: string; cast: World['cast'] }
interface Pending { id: string; mode: 'semi' | 'auto'; target: number }
interface State {
  worlds: World[]; packs: Pack[]; sha: string; form: Form; castPinned: boolean;
  saving: boolean; submitting: boolean; job: Pending | null; loaded: boolean;
  readError: string; nameError: string;
}
const empty = (): Form => ({ id: null, name: '', genre: '', lore: '', cast: {} });
const message = (error: unknown) => error instanceof Error ? error.message : String(error);
const status = (error: unknown) => (error as { status?: number })?.status;
const registry = '/pack-registry/_worlds.json';
let sequence = 0;

// 모델 수명은 로그인 세션(API)의 수명이다. 메뉴를 떠나도 폼과 job 결과를 보존한다.
const models = new WeakMap<Api, WorldsModel>();
export function worldsModel(api: Api, events: EventHub, toast: (message: string) => void) {
  let model = models.get(api);
  if (!model) { model = new WorldsModel(api, events, toast); models.set(api, model); }
  return model;
}
class WorldsModel {
  private key = `worlds:${++sequence}`;
  private listeners = new Set<() => void>();
  private started = false;
  private target = 0;
  private revision = 0;
  private epoch = 0;
  private state: State = { worlds: [], packs: [], sha: '', form: empty(), castPinned: false,
    saving: false, submitting: false, job: null, loaded: false, readError: '', nameError: '' };
  constructor(private api: Api, private events: EventHub, private toast: (message: string) => void) {}
  snapshot = () => this.state;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    if (!this.started) {
      this.started = true;
      // hello/resync는 EventHub가 모든 처리기에 전달한다.
      this.events.on('registry', this.onListEvent);
      this.events.on('pack', this.onListEvent);
      this.events.on('job', this.onJobEvent);
    }
    return () => { this.listeners.delete(listener); };
  };
  private patch(update: Partial<State>) {
    this.state = { ...this.state, ...update };
    this.listeners.forEach(listener => listener());
  }
  private onListEvent = (event: ResourceEvent) => {
    if (this.listeners.size && (event.type !== 'registry' || event.name === '_worlds.json')) void this.refresh();
  };
  private onJobEvent = (event: ResourceEvent) => {
    if (event.type !== 'job' || event.id === this.state.job?.id) void this.checkJob();
  };
  refresh = () => readResource(this.key, async () => {
    const epoch = this.epoch;
    try {
      const [record, packs] = await Promise.all([this.readWorlds(), this.api<Pack[]>('/packs')]);
      if (epoch !== this.epoch) return;
      const current = record.worlds.find(world => world.id === this.state.form.id);
      this.patch({ ...record, packs, loaded: true, readError: '',
        ...(!this.state.castPinned && current ? { form: { ...this.state.form, cast: { ...current.cast } } } : {}) });
    } catch (error) {
      this.patch({ readError: `세계 읽기 실패: ${message(error)} — 탭을 다시 열면 재시도합니다.` });
    }
  });
  private async readWorlds() {
    try {
      const response = await this.api(registry, { raw: true });
      return { worlds: ((await response.json()) as { worlds: World[] }).worlds, sha: response.headers.get('X-Sha256') ?? '' };
    } catch (error) { if (status(error) === 404) return { worlds: [], sha: '' }; throw error; }
  }
  edit = (world?: World) => {
    if (this.state.saving) return;
    this.target++; this.revision++;
    this.patch({ form: world ? { ...world, cast: { ...world.cast } } : empty(), castPinned: false, nameError: '' });
  };
  change = (field: 'name' | 'genre' | 'lore', value: string) => {
    if (this.state.saving) return;
    this.revision++;
    this.patch({ form: { ...this.state.form, [field]: value }, ...(field === 'name' ? { nameError: '' } : {}) });
  };
  cast = (id: string, role: string) => {
    if (this.state.saving) return;
    const cast = { ...this.state.form.cast };
    if (role === 'home' || role === 'cameo') cast[id] = role; else delete cast[id];
    this.revision++;
    this.patch({ form: { ...this.state.form, cast }, castPinned: true });
  };
  save = async () => {
    if (this.state.saving || !this.state.loaded) return;
    const { form, worlds } = this.state;
    const existing = worlds.some(world => world.id === form.id);
    const world: World = { id: existing ? form.id! : 'w_' + [...crypto.getRandomValues(new Uint8Array(3))]
      .map(b => b.toString(16).padStart(2, '0')).join(''), name: form.name.trim(), genre: form.genre.trim(), lore: form.lore.trim(), cast: { ...form.cast } };
    if (!world.name) { this.patch({ nameError: '이름을 입력하세요.' }); return; }
    if (worlds.some(other => other.id !== world.id && other.name === world.name)) {
      this.patch({ nameError: '같은 이름의 세계가 있습니다.' }); return;
    }
    const others = worlds.filter(other => other.id !== world.id).map(other => ({ ...other,
      cast: Object.fromEntries(Object.entries(other.cast).filter(([id, role]) => !(role === 'home' && world.cast[id] === 'home'))) }));
    await this.write(existing ? worlds.map(other => other.id === world.id ? world : others.find(item => item.id === other.id)!) : [...others, world], world.id);
  };
  remove = async (id: string) => {
    if (!this.state.worlds.some(world => world.id === id)) return;
    await this.write(this.state.worlds.filter(world => world.id !== id), null);
  };
  private async write(worlds: World[], editing: string | null) {
    if (this.state.saving) return;
    const revision = this.revision, base = this.state.sha;
    // 저장을 시도한 폼이 출연 snapshot을 소유한다. 실패·충돌 뒤에도 명시적으로
    // 세계를 다시 열기 전까지 진행 중/예약된 모든 조회는 목록만 갱신한다.
    this.patch({ saving: true, castPinned: true });
    try {
      const body = Uint8Array.from(new TextEncoder().encode(JSON.stringify({ worlds }, null, 2)));
      const sha = await sha256(body);
      await this.api(registry, { method: 'PUT', body, headers: { 'X-Sha256': sha, 'X-Base-Sha256': base } });
      this.epoch++;
      this.patch({ worlds, sha, saving: false, nameError: '' });
      if (revision === this.revision) this.edit(worlds.find(world => world.id === editing));
      this.toast('저장됨');
    } catch (error) {
      this.toast(message(error));
      if (status(error) === 409) await this.refresh(); // 폼을 다시 열지 않는다.
      throw error;
    } finally { this.patch({ saving: false }); }
  }
  generate = async (mode: 'semi' | 'auto') => {
    if (this.state.job || this.state.submitting || this.state.saving || !this.state.loaded) return;
    const { form, worlds } = this.state, target = this.target;
    const slots = Object.fromEntries(Object.entries({ genre: form.genre.trim(), world: form.name.trim(), lore: form.lore.trim() }).filter(([, value]) => value));
    this.patch({ submitting: true });
    try {
      const job = await this.api<{ id: string }>('/jobs', { method: 'POST', body: { kind: 'factory.generate', params: {
        target: 'world', mode, slots, ...(mode === 'auto' && worlds.some(world => world.id === form.id) ? { world: form.id } : {}) } } });
      this.patch({ job: { id: job.id, mode, target } });
      void this.checkJob(); // 접수 응답 전에 끝난 작업도 놓치지 않는다.
    } catch (error) { this.toast(message(error)); }
    finally { this.patch({ submitting: false }); }
  };
  private checkJob = () => readResource(`${this.key}:job`, async () => {
    const pending = this.state.job;
    if (!pending) return;
    try {
      const job = await this.api<{ state: string; error?: string; result: { written: string[]; rejected?: { reasons: string[] }[] } }>(`/jobs/${pending.id}`);
      if (this.state.job !== pending || !['succeeded', 'failed', 'cancelled'].includes(job.state)) return;
      if (job.state !== 'succeeded') {
        this.patch({ job: null }); this.toast(job.error || '세계관 생성이 취소되었습니다.'); return;
      }
      if (pending.mode === 'auto') {
        if (!job.result.written.length) {
          this.patch({ job: null });
          this.toast(`저장하지 못했습니다: ${(job.result.rejected || []).flatMap(item => item.reasons).join('; ')}`); return;
        }
        const revision = this.revision;
        await this.refresh();
        if (this.state.readError) throw new Error(this.state.readError);
        if (pending.target === this.target && revision === this.revision) this.edit(this.state.worlds.find(world => world.id === job.result.written[0]));
        this.toast('세계관을 써서 저장했습니다.');
      } else {
        const revision = this.revision;
        const draft = await this.api<{ name?: string; genre?: string; lore?: string }>(`/jobs/${pending.id}/outputs/world.json`);
        if (!draft || typeof draft.lore !== 'string') {
          this.patch({ job: null }); this.toast('초안에 세계관이 없습니다. 작업 로그를 확인하세요.'); return;
        }
        if (pending.target === this.target && revision === this.revision) {
          const { form } = this.state;
          this.revision++;
          this.patch({ form: { ...form, lore: draft.lore,
            name: !form.name.trim() && typeof draft.name === 'string' ? draft.name : form.name,
            genre: !form.genre.trim() && typeof draft.genre === 'string' ? draft.genre : form.genre } });
          this.toast('초안을 폼에 넣었습니다. 고쳐서 저장하세요.');
        }
      }
      this.patch({ job: null });
    } catch (error) { this.toast(message(error)); } // 다음 job/hello/resync에서 다시 읽는다.
  });
}
