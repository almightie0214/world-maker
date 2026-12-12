import { useSyncExternalStore } from 'react';
import { compilePrompt, type PromptSchema } from './fieldMeta';

export interface ParamSpec {
  type: 'text' | 'choice' | 'image' | 'int' | 'float' | 'lora';
  default?: string | number; optional?: boolean; choices?: string[]; min?: number; max?: number;
  repeat?: boolean; repeat_of?: string;
}
export interface ModelFile { file: string; label?: string | null }
export interface Workflow {
  name: string; description: string; params: Record<string, ParamSpec>;
  ui?: { menu?: string; title?: string; prompt?: string }; models?: ModelFile[];
}
export interface Catalog {
  /** about·workflows는 우리가 학습한 파일에만 있다 (서버가 이름으로 출처를 찾는다). */
  workflows: Workflow[]; loras: { name: string; about?: string; workflows?: string[] }[];
  bundles: Record<string, { files?: { dest: string; label?: string }[] }>;
}
/** 워크플로가 놓일 만들기 화면. ui.menu가 없으면 그림이다. */
export const menuOf = (w: Workflow) => w.ui?.menu ?? 'image';
export const pathOfMenu = (menu: string) => menu === 'video' ? '#/media/clip' : '#/media/media';
export interface ImageValue { file?: File; ref?: string }
export interface Reference { ref: string; aspects: string[] }
export interface DraftReference { ref?: string; file?: File; aspects: string[] }
export interface PromptUndo { text: string; job?: string; applied: boolean; referenceRevision: number }
export interface PromptRequest {
  mode: 'write' | 'apply'; epoch: number; revision: number; referenceRevision: number; hasReferences: boolean;
  before: PromptUndo;
}
export interface CopyJob {
  conditions?: {
    workflow: string; values?: Record<string, unknown>; fixed?: Record<string, unknown>;
    axis?: string; arms?: unknown[]; references?: Reference[]; prompt_job?: string;
  } | null;
}
export interface CopyOutput { arm?: number | null; value?: unknown }
/** 작풍 → 그 작풍의 그림 워크플로와 정체성 LoKr 자리 (GET /visual/profile). */
export type Styles = Record<string, { workflow: string; lora_param: string | null }>;
/** 세계·캐릭터에서 넘어온 장면: 고른 캐릭터의 정체성 LoKr·트리거는 접수 때 서버가 채운다. */
export interface Scene { world: string; characters: string[]; style: string; open: boolean }
const emptyScene = (): Scene => ({ world: '', characters: [], style: '', open: false });
interface FormState {
  catalog?: Catalog; workflow: string; values: Record<string, string>; images: Record<string, ImageValue>;
  sessionId: string; ab: boolean; axis: string; arms: string; stepsTouched: boolean; presetId?: string;
  promptJob?: string; references: DraftReference[];
  promptModel: string; promptApplied: boolean; promptUndo?: PromptUndo; promptRequest?: PromptRequest;
  promptPendingId?: string; promptError: string; promptEpoch: number; promptRevision: number; referenceRevision: number;
  busy: boolean; errors: Record<string, string>; notice: string;
  /** 구조로 쓰기 칸과, 그 칸으로 마지막에 써 넣은 프롬프트(같으면 칸과 연결된 상태). */
  promptFields: Record<string, string>; promptCompiled: string;
  pendingCopy?: { job: CopyJob; out?: CopyOutput };
  scene: Scene; styles?: Styles;
  /** startScene이 고른 작풍의 워크플로로 옮겨 가야 한다 (카탈로그·작풍 프로필이 다 오면). */
  sceneSwitch: boolean;
}
const empty = (): FormState => ({ workflow: '', values: {}, images: {}, sessionId: '', ab: false,
  axis: '', arms: '', stepsTouched: false, references: [], busy: false, errors: {}, notice: '', promptFields: {}, promptCompiled: '',
  promptModel: '', promptApplied: false, promptError: '', promptEpoch: 0, promptRevision: 0, referenceRevision: 0,
  scene: emptyScene(), sceneSwitch: false });
let state = empty();
const listeners = new Set<() => void>();
export const WEIGHT_FILE = /\.(safetensors|gguf|ckpt|pt|sft)$/i;
export const baseName = (path: string) => path.split('/').pop()!;
export function groupParams(w: Workflow) {
  const groups: Record<'input' | 'model' | 'slot' | 'setting', string[]> = { input: [], model: [], slot: [], setting: [] };
  const slots = new Set(Object.keys(w.params).filter(k => w.params[k].optional && ['text', 'lora'].includes(w.params[k].type)));
  for (const [k, p] of Object.entries(w.params)) {
    if (slots.has(k)) groups.slot.push(k);
    else if (k.endsWith('_strength') && slots.has(k.slice(0, -9))) continue;
    else if (p.type === 'image' || k === 'prompt') groups.input.push(k);
    else if (p.type === 'text' && WEIGHT_FILE.test(String(p.default ?? ''))) groups.model.push(k);
    else groups.setting.push(k);
  }
  groups.input.sort((a, b) => Number(w.params[b].type === 'image') - Number(w.params[a].type === 'image'));
  return groups;
}
// repeat 칸: 템플릿에는 한 칸만 있고, 화면이 필요할 때 base_2, base_3 … 칸(과 세기)을 만든다. 서버가 같은 번호로 노드를 늘린다.
const slotNumber = (base: string, key: string) => {
  const m = key.startsWith(`${base}_`) ? /^(\d+)(?:_|$)/.exec(key.slice(base.length + 1)) : null;
  return m ? Number(m[1]) : 0;
};
/** keys가 쓰는 번호까지 repeat 칸을 늘린 워크플로. 늘릴 것이 없으면 w 그대로. */
export function withSlots(w: Workflow, keys: string[]): Workflow {
  let params: Record<string, ParamSpec> | undefined;
  for (const [base, spec] of Object.entries(w.params)) {
    if (!spec.repeat) continue;
    const want = Math.max(1, ...keys.map(k => slotNumber(base, k)));
    for (let n = 2; n <= want; n++) {
      if (w.params[`${base}_${n}`]) continue;
      params ??= { ...w.params };
      params[`${base}_${n}`] = { ...spec, repeat: undefined, repeat_of: base };
      if (w.params[`${base}_strength`]) params[`${base}_${n}_strength`] = { ...w.params[`${base}_strength`], repeat_of: base };
    }
  }
  return params ? { ...w, params } : w;
}
const withoutSlots = (w: Workflow): Workflow => Object.values(w.params).some(p => p.repeat_of)
  ? { ...w, params: Object.fromEntries(Object.entries(w.params).filter(([, p]) => !p.repeat_of)) } : w;
function replaceWorkflow(w: Workflow) {
  if (state.catalog) genForm.set({ catalog: { ...state.catalog, workflows: state.catalog.workflows.map(x => x.name === w.name ? w : x) } });
}
export function modelFiles(catalog: Catalog) {
  return [...new Set(Object.values(catalog.bundles).flatMap(b => (b.files ?? []).map(f => f.dest)))];
}
export function optionsFor(w: Workflow, name: string, catalog: Catalog): string[] | undefined {
  const p = w.params[name], groups = groupParams(w), files = modelFiles(catalog);
  if (groups.model.includes(name)) {
    const dir = files.find(f => baseName(f) === p.default)?.split('/')[0];
    return dir ? files.filter(f => f.startsWith(`${dir}/`)).map(baseName) : [String(p.default)];
  }
  // 출처를 아는 LoRA는 맞는 모델에서만 보인다. 출처 모를 파일(직접 넣은 것)은 어디서나 보인다.
  if (groups.slot.includes(name)) return ['', ...(p.type === 'lora'
    ? catalog.loras.filter(l => !l.workflows || l.workflows.includes(w.name)).map(l => l.name)
    : files.filter(f => f.startsWith('loras/')).map(baseName))];
  return p.type === 'choice' ? p.choices ?? [] : undefined;
}
function autoSteps(w: Workflow, values: Record<string, string>) {
  if (!w.params.steps || state.stepsTouched) return values;
  const match = groupParams(w).slot.map(k => values[k]?.match(/(\d+)[-_ ]?steps?(?![a-z])/i)).find(Boolean);
  return { ...values, steps: match?.[1] ?? String(w.params.steps.default ?? '') };
}
export const genForm = {
  getSnapshot: () => state,
  subscribe: (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; },
  set(patch: Partial<FormState>) {
    const promptChanged = patch.values && patch.values.prompt !== state.values.prompt;
    const refsChanged = patch.references && patch.references !== state.references;
    state = { ...state,
      ...(promptChanged ? { promptRevision: state.promptRevision + 1 } : {}),
      ...(refsChanged ? { referenceRevision: state.referenceRevision + 1, promptApplied: false } : {}),
      ...patch };
    listeners.forEach(l => l());
  },
  reset() { state = empty(); listeners.forEach(l => l()); },
  setCatalog(catalog: Catalog) {
    // 다시 읽은 목록에도 지금 작성 중인 워크플로의 늘린 칸을 유지한다.
    genForm.set({ catalog: { ...catalog, workflows: catalog.workflows.map(w => w.name === state.workflow ? withSlots(w, Object.keys(state.values)) : w) } });
    const pending = state.pendingCopy;
    if (!catalog.workflows.some(w => w.name === state.workflow)) genForm.selectWorkflow(catalog.workflows[0]?.name ?? '');
    if (pending) { genForm.set({ pendingCopy: undefined }); applyCopy(pending.job, pending.out); }
    switchToScene();
  },
  setStyles(styles: Styles) { genForm.set({ styles }); switchToScene(); },
  setScene(patch: Partial<Scene>) { genForm.set({ scene: { ...state.scene, ...patch }, errors: {} }); },
  selectWorkflow(name: string) {
    genForm.set({ promptEpoch: state.promptEpoch + 1, promptJob: undefined, promptApplied: false, promptUndo: undefined, presetId: undefined });
    const found = state.catalog?.workflows.find(w => w.name === name);
    const w = found && withoutSlots(found);
    if (w && w !== found) replaceWorkflow(w);
    if (!w) { genForm.set({ workflow: '', values: {}, images: {} }); return; }
    const values: Record<string, string> = {};
    for (const [k, p] of Object.entries(w.params)) {
      values[k] = String(p.default ?? (p.type === 'choice' ? p.choices?.[0] ?? '' : ''));
      if (groupParams(w).slot.includes(k)) {
        let saved = ''; try { saved = localStorage.getItem(`wm.slot.${name}.${k}`) ?? ''; } catch { /* 저장소 사용 불가 */ }
        values[k] = optionsFor(w, k, state.catalog!)?.includes(saved) ? saved : '';
      }
    }
    const axis = state.axis && w.params[state.axis]?.type !== 'image' && w.params[state.axis] ? state.axis
      : 'lokr_strength' in w.params ? 'lokr_strength'
      : Object.keys(w.params).find(k => ['int', 'float'].includes(w.params[k].type))
        ?? Object.keys(w.params).find(k => w.params[k].type !== 'image') ?? '';
    genForm.set({ workflow: name, values, images: {}, axis, stepsTouched: false, promptJob: undefined, errors: {}, notice: '' });
    genForm.set({ values: autoSteps(w, values) });
  },
  setValue(name: string, value: string) {
    const w = state.catalog?.workflows.find(w => w.name === state.workflow);
    if (!w) return;
    const slot = groupParams(w).slot.includes(name);
    if (slot) { try { localStorage.setItem(`wm.slot.${w.name}.${name}`, value); } catch { /* 저장소 사용 불가 */ } }
    if (name === 'steps') genForm.set({ stepsTouched: true });
    const values = { ...state.values, [name]: value };
    genForm.set({ values: slot ? autoSteps(w, values) : values, errors: {} });
  },
  /** repeat 칸 base의 다음 번호 칸을 만든다. */
  addSlot(base: string) {
    const w = state.catalog?.workflows.find(w => w.name === state.workflow);
    if (!w?.params[base]?.repeat) return;
    const next = Math.max(1, ...Object.keys(w.params).map(k => slotNumber(base, k))) + 1;
    const grown = withSlots(w, [`${base}_${next}`]);
    replaceWorkflow(grown);
    const strength = grown.params[`${base}_${next}_strength`];
    genForm.set({ values: { ...state.values, [`${base}_${next}`]: '',
      ...(strength ? { [`${base}_${next}_strength`]: String(strength.default ?? '') } : {}) } });
  },
  setImage(name: string, image: ImageValue) { genForm.set({ images: { ...state.images, [name]: image }, errors: {} }); },
  /** 구조 칸을 바꾼다. 프롬프트가 비었거나 칸에서 쓴 그대로면 합친 문장으로 다시 쓰고, 직접 고쳤으면 건드리지 않는다. */
  setPromptField(schema: PromptSchema, key: string, value: string) {
    const fields = { ...state.promptFields, [key]: value };
    const prompt = state.values.prompt ?? '';
    if (prompt.trim() && prompt !== state.promptCompiled) { genForm.set({ promptFields: fields }); return; }
    const compiled = compilePrompt(schema, fields);
    genForm.set({ promptFields: fields, promptCompiled: compiled, values: { ...state.values, prompt: compiled }, errors: {} });
  },
  rewritePrompt(schema: PromptSchema) {
    const compiled = compilePrompt(schema, state.promptFields);
    genForm.set({ promptCompiled: compiled, values: { ...state.values, prompt: compiled }, errors: {} });
  },
};
/** 지금 워크플로에서 장면이 쓰는 작풍과 LoKr 자리. 캐릭터를 쓸 수 없는 워크플로면 undefined. */
export function sceneStyle(s: { scene: Scene; styles?: Styles }, w: Workflow | undefined) {
  if (!w || !s.styles) return undefined;
  const fits = ([, st]: [string, Styles[string]]) => st.workflow === w.name && !!st.lora_param && !!w.params[st.lora_param];
  const entries = Object.entries(s.styles);
  const found = entries.find(e => e[0] === s.scene.style && fits(e)) ?? entries.find(fits);
  return found && { style: found[0], slot: found[1].lora_param! };
}
/** 캐릭터들이 차례로 맡는 LoKr 칸 이름 (lokr, lokr_2 …). */
export const sceneSlots = (slot: string, count: number) => Array.from({ length: count }, (_, i) => i ? `${slot}_${i + 1}` : slot);
function switchToScene() {
  const { scene, styles, catalog } = state;
  if (!state.sceneSwitch || !styles || !catalog) return;
  genForm.set({ sceneSwitch: false });
  const target = styles[scene.style]?.workflow;
  if (target && target !== state.workflow && catalog.workflows.some(w => w.name === target)) genForm.selectWorkflow(target);
}
/** 세계·캐릭터 화면에서 장면 만들기로: 그림 화면으로 가서 캐릭터·세계를 채우고, 작풍의 워크플로를 고른다. */
export function startScene(scene: { world?: string; characters: string[]; style?: string }) {
  genForm.set({ scene: { world: scene.world ?? '', characters: [...scene.characters], style: scene.style ?? '', open: true },
    sceneSwitch: true, errors: {}, notice: '' });
  switchToScene();
  window.location.hash = '#/media/media';
}
export function useGenForm() { return useSyncExternalStore(genForm.subscribe, genForm.getSnapshot); }

// 폼을 아직 열지 않은 휴대폰 결과 화면에서도 복제를 요청할 수 있다.
// 템플릿 조회는 Generate가 맡고, 도착한 카탈로그로 같은 복제 경로를 실행한다.
export function fillFormFrom(job: CopyJob, out?: CopyOutput) {
  if (!state.catalog) { genForm.set({ pendingCopy: { job, out } }); window.location.hash = '#/media/media'; }
  else applyCopy(job, out);
  document.getElementById('gen-form')?.scrollIntoView({ behavior: 'smooth' });
}
function applyCopy(job: CopyJob, out?: CopyOutput) {
  const c = job.conditions, catalog = state.catalog!;
  const w = catalog.workflows.find(w => w.name === c?.workflow);
  if (!c || !w) {
    genForm.set({ notice: '이 작업의 조건을 폼에서 쓸 수 없습니다 (그래프 직접 지정 또는 없는 템플릿)' }); return;
  }
  // 영상 워크플로의 조건이면 영상 화면으로 간다. 해시를 먼저 바꿔 그림 화면이 워크플로를 되돌리지 않게 한다.
  if (window.location.hash !== pathOfMenu(menuOf(w))) window.location.hash = pathOfMenu(menuOf(w));
  genForm.selectWorkflow(w.name);
  const source0 = c.axis ? { ...c.fixed, [c.axis]: null } : c.values ?? {};
  const grownCopy = withSlots(state.catalog!.workflows.find(x => x.name === w.name)!, Object.keys(source0));
  replaceWorkflow(grownCopy);
  const values = { ...state.values }, images: Record<string, ImageValue> = {}, missing: string[] = [];
  const source = c.axis ? { ...c.fixed, [c.axis]: out?.arm != null ? out.value : undefined } : c.values ?? {};
  for (const [name, p] of Object.entries(grownCopy.params)) {
    const v = source[name];
    if (p.type === 'image') { if (typeof v === 'string' && v.startsWith('input:')) images[name] = { ref: v }; continue; }
    if (v == null) { if (p.optional) values[name] = ''; continue; }
    const options = optionsFor(grownCopy, name, catalog);
    if (options && !options.includes(String(v))) { missing.push(`${name}=${v}`); continue; }
    values[name] = String(v);
  }
  genForm.set({ values, images, ab: !!c.axis && !out, stepsTouched: true,
    ...(c.axis ? { axis: c.axis, arms: formatArms(c.arms ?? []) } : {}),
    references: (c.references ?? []).map(r => ({ ref: r.ref, aspects: [...r.aspects] })), promptJob: c.prompt_job,
    promptApplied: !!c.references?.length,
    notice: missing.length ? `조건을 채웠습니다 — 여기 없는 값: ${missing.join(', ')}` : '조건을 채웠습니다 — 바꿀 것만 고쳐 큐에 넣으세요' });
}
// 프리셋은 입력 그림·프롬프트를 소유하지 않으므로 현재 작성값에 설정만 합친다.
export function applyPreset(id: string, source: Record<string, unknown>) {
  const catalog = state.catalog, found = catalog?.workflows.find(w => w.name === state.workflow);
  if (!catalog || !found) return;
  const w = withSlots(found, Object.keys(source));
  if (w !== found) replaceWorkflow(w);
  const values = { ...state.values }, missing: string[] = [];
  for (const [name, value] of Object.entries(source)) {
    const p = Object.hasOwn(w.params, name) ? w.params[name] : undefined;
    if (!p || name === 'prompt' || p.type === 'image') { missing.push(`${name}=${value}`); continue; }
    // 비사용 값은 선택지 목록의 항목이 아니라 optional 파라미터의 정상 값이다.
    if (p.optional && (value === null || value === '')) { values[name] = ''; continue; }
    const raw = String(value);
    const options = optionsFor(w, name, catalog);
    if (options && !options.includes(raw)) { missing.push(`${name}=${value}`); continue; }
    values[name] = raw;
  }
  genForm.set({ presetId: id, values, stepsTouched: true, errors: {},
    notice: missing.length ? `조건을 채웠습니다 — 여기 없는 값: ${missing.join(', ')}` : '조건을 채웠습니다 — 바꿀 것만 고쳐 큐에 넣으세요' });
}

export function presetValues(w: Workflow, values: Record<string, string>) {
  return Object.fromEntries(Object.entries(w.params)
    .filter(([name, p]) => name !== 'prompt' && p.type !== 'image')
    .map(([name, p]) => {
      try { return [name, castValue(p, values[name] ?? '')]; }
      catch (error) { throw new Error(`${name}: ${(error as Error).message}`, { cause: error }); }
    }));
}

export function formatArms(arms: unknown[]) { return arms.every(a => typeof a === 'number') ? arms.join(', ') : JSON.stringify(arms); }

export function castValue(spec: ParamSpec, raw: unknown): string | number | null {
  if (spec.optional && (raw === null || raw === '')) return null;
  if (spec.type === 'int' || spec.type === 'float') {
    // parseInt/parseFloat는 '0.6oops'도 받아 잘못된 비교 조건을 접수한다.
    const valid = typeof raw === 'number' || typeof raw === 'string' && /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(raw.trim());
    const n = Number(raw);
    if (!valid || !Number.isFinite(n) || spec.type === 'int' && !Number.isInteger(n)) throw new Error(`${spec.type} 값이 아닙니다: ${String(raw)}`);
    if (spec.min != null && n < spec.min || spec.max != null && n > spec.max) throw new Error(`${spec.min ?? '…'}~${spec.max ?? '…'} 범위여야 합니다`);
    return n;
  }
  if (typeof raw !== 'string') throw new Error('문자열이어야 합니다');
  if (spec.type === 'choice' && !spec.choices?.includes(raw)) throw new Error('목록에서 값을 고르세요');
  return raw;
}
export function parseArms(text: string, spec: ParamSpec) {
  let arms: unknown[];
  try { arms = text.trim().startsWith('[') ? JSON.parse(text.trim()) : text.split(',').map(v => v.trim()); }
  catch { throw new Error('값 목록은 JSON 배열이어야 합니다'); }
  if (!Array.isArray(arms) || arms.length < 2 || arms.length > 16) throw new Error('값은 2~16개의 목록이어야 합니다');
  return arms.map(v => castValue(spec, v));
}
