import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { CoreProvider } from '../../../core';
import { createEventStream } from '../../../test/eventStream';
import { mockMatchMedia } from '../../../test/matchMedia';
import Generate from '../Generate';
import { fillFormFrom, genForm, type Workflow } from './genForm';
import type { FormPreset } from './Presets';

const workflows: Workflow[] = [
  { name: 'picture', description: '', params: {
    prompt: { type: 'text', default: '원래 글' }, image: { type: 'image', optional: true },
    model: { type: 'choice', choices: ['base', 'other'], default: 'base' },
    lora: { type: 'lora', optional: true }, steps: { type: 'int', default: 20 },
    strength: { type: 'float', default: 1 },
  } },
  { name: 'motion', description: '', params: { frames: { type: 'int', default: 16 } } },
];
const values = { model: 'other', lora: null, steps: 7, strength: 0.5 };
const preset = (patch: Partial<FormPreset> = {}): FormPreset => ({
  id: 'p1', name: '표준', workflow: 'picture', values, revision: 3,
  updated_at: '2026-11-17T00:00:00Z', updated_by: 'user', ...patch,
});
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
let media: ReturnType<typeof mockMatchMedia>;
let streams: ReturnType<typeof createEventStream>[];
let fetcher: ReturnType<typeof vi.fn<(path: string, options?: RequestInit) => Promise<Response>>>;
let presets: FormPreset[];
let failure: number;
const calls = (path: string, method = 'GET') => fetcher.mock.calls.filter(([p, o]) => p === path && (o?.method ?? 'GET') === method);
const body = (path: string, method: string) => JSON.parse(calls(path, method).at(-1)![1]!.body as string);
const presetButton = () => screen.getByRole('button', { name: /^프리셋:/ });
function openPresets() { fireEvent.click(presetButton()); }
async function presetAction(action: string) {
  openPresets();
  const menu = await screen.findByRole('menu');
  await waitFor(() => expect(menu).toContainElement(document.activeElement as HTMLElement));
  fireEvent.click(await screen.findByRole('menuitem', { name: action }));
}
async function choose(label: string, option: string) {
  if (label === '프리셋') {
    openPresets(); fireEvent.click(await screen.findByRole('menuitemradio', { name: option }));
  } else {
    fireEvent.click(screen.getByRole('combobox', { name: label }));
    // LoRA 선택지는 이름 뒤에 출처 설명이 붙는다.
    await screen.findAllByRole('option');
    fireEvent.click(screen.queryByRole('option', { name: option }) ?? screen.getByRole('option', { name: n => n.startsWith(option) }));
  }
}
function mount() { return render(<Theme theme={neutralTheme} mode="light"><CoreProvider><Generate /></CoreProvider></Theme>); }
async function ready() { const view = mount(); await screen.findByRole('textbox', { name: '프롬프트' }); await waitFor(() => expect(calls('/form-presets').length).toBeGreaterThan(0)); return view; }
async function send(type: string) { await act(async () => { streams.at(-1)!.send({ type }); }); }
function openAdvanced() { const b = screen.queryByRole('button', { name: '고급', expanded: false }); if (b) fireEvent.click(b); }
function nameField() { return screen.getByRole('textbox', { name: '프리셋 이름' }); }
async function nameDialog(action = '지금 값을 프리셋으로 저장') {
  await presetAction(action);
  return within(await screen.findByRole('dialog', { name: action }));
}

beforeEach(() => {
  genForm.reset(); localStorage.clear(); localStorage.setItem('wm.token', 'test');
  media = mockMatchMedia(false); streams = []; presets = [preset(), preset({ id: 'p2', name: '영상', workflow: 'motion', values: { frames: 8 } })]; failure = 0;
  vi.stubGlobal('fetch', fetcher = vi.fn(async (path, options) => {
    const method = options?.method ?? 'GET';
    if (path === '/me') return json({ role: 'user' });
    if (path === '/ui-build') return json({ ok: true });
    if (path === '/events') { const stream = createEventStream(options?.signal ?? undefined); streams.push(stream); return stream.response; }
    if (path === '/workflows') return json(workflows);
    if (path === '/loras') return json([{ name: 'fast-4steps.safetensors' }]);
    if (path === '/models') return json({ bundles: {} });
    if (path === '/state') return json({ sessions: [], billing: {} });
    if (path.startsWith('/outputs?')) return json([]);
    if (path === '/sessions' || path === '/prompt-models' || path.startsWith('/jobs?')) return json([]);
    if (path === '/form-presets' && method === 'GET') return json(presets);
    if (path.startsWith('/form-presets') && method !== 'GET') {
      if (failure) return json({ detail: failure === 409 ? '다른 곳에서 바뀌었습니다 — 목록을 다시 읽으세요.' : '저장 실패' }, failure);
      if (method === 'DELETE') { presets = presets.filter(p => p.id !== 'p1'); return new Response(null, { status: 204 }); }
      const data = JSON.parse(options!.body as string);
      const item = method === 'POST' ? preset({ ...data, id: 'new', revision: 1 }) : { ...presets[0], ...data, revision: presets[0].revision + 1 };
      presets = method === 'POST' ? [...presets, item] : presets.map(p => p.id === item.id ? item : p);
      return json(item, method === 'POST' ? 201 : 200);
    }
    throw new Error(`예상하지 못한 요청: ${method} ${path}`);
  }));
});
afterEach(() => { cleanup(); media.restore(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('프리셋 선택: 워크플로별 목록·알려진 키·없는 선택지 안내와 steps 수동값을 보존한다', async () => {
  presets[0] = preset({ values: { ...values, model: 'removed', removed: 9, toString: '없는 키', prompt: '덮지 않음', image: 'input:bad' } });
  await ready();
  openPresets();
  expect(await screen.findByRole('menuitemradio', { name: '표준' })).toBeVisible();
  expect(screen.getByRole('menuitemradio', { name: '(없음)' })).toBeVisible();
  expect(screen.queryByRole('menuitemradio', { name: '영상' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('menuitemradio', { name: '표준' }));
  expect(genForm.getSnapshot().values).toMatchObject({ model: 'base', lora: '', steps: '7', strength: '0.5', prompt: '원래 글' });
  expect(genForm.getSnapshot().values).not.toHaveProperty('removed');
  expect(Object.hasOwn(genForm.getSnapshot().values, 'toString')).toBe(false);
  expect(genForm.getSnapshot().images).toEqual({});
  expect(screen.getByText('조건을 채웠습니다 — 여기 없는 값: model=removed, removed=9, toString=없는 키, prompt=덮지 않음, image=input:bad')).toBeVisible();
  openAdvanced(); await choose('LoRA', 'fast-4steps');
  expect(screen.getByRole('textbox', { name: '스텝' })).toHaveValue('7');
  fireEvent.click(screen.getByRole('checkbox', { name: 'motion' }));
  openPresets();
  expect(await screen.findByRole('menuitemradio', { name: '영상' })).toBeVisible();
  expect(screen.queryByRole('menuitemradio', { name: '표준' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('menuitemradio', { name: '영상' }));
  expect(genForm.getSnapshot().values.frames).toBe('8');
});

it.each([
  { optional: true, value: null, accepted: true },
  { optional: true, value: '', accepted: true },
  { optional: true, value: 'removed', accepted: false },
  { optional: false, value: null, accepted: false },
  { optional: false, value: '', accepted: false },
])('프리셋 choice: optional=$optional의 $value는 비사용과 사라진 선택지를 구별한다', async ({ optional, value, accepted }) => {
  const original = fetcher.getMockImplementation()!;
  const catalog = workflows.map(w => w.name === 'picture' ? { ...w, params: {
    ...w.params, filter: { type: 'choice' as const, optional, choices: ['base', 'other'], default: 'base' },
  } } : w);
  fetcher.mockImplementation((path, options) => path === '/workflows' ? Promise.resolve(json(catalog)) : original(path, options));
  presets[0] = preset({ values: { ...values, filter: value } });
  await ready(); openAdvanced();
  expect(screen.getByRole('combobox', { name: 'filter' })).toHaveTextContent('base');
  await choose('프리셋', '표준');
  expect(genForm.getSnapshot().values.filter).toBe(accepted ? '' : 'base');
  if (accepted) {
    expect(screen.getByRole('combobox', { name: 'filter' })).not.toHaveTextContent('base');
    expect(screen.getByText('조건을 채웠습니다 — 바꿀 것만 고쳐 큐에 넣으세요')).toBeVisible();
    expect(screen.queryByText(/여기 없는 값/)).not.toBeInTheDocument();
    expect(presetButton()).toHaveTextContent('프리셋: 표준 · 0곳 바뀜');
  } else {
    expect(screen.getByRole('combobox', { name: 'filter' })).toHaveTextContent('base');
    expect(screen.getByText(`조건을 채웠습니다 — 여기 없는 값: filter=${value}`)).toBeVisible();
  }
});

it('프리셋 저장: prompt·image·레퍼런스는 빼고 형 변환한 값으로 POST하며 저장한 이름을 고른다', async () => {
  await ready();
  act(() => { genForm.set({ images: { image: { ref: 'input:keep' } }, references: [{ ref: 'input:ref', aspects: ['style'] }] }); });
  openAdvanced(); fireEvent.change(screen.getByRole('textbox', { name: '스텝' }), { target: { value: '12' } });
  const dialog = await nameDialog();
  fireEvent.change(nameField(), { target: { value: '  새 프리셋  ' } });
  fireEvent.click(dialog.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(body('/form-presets', 'POST')).toEqual({ name: '새 프리셋', workflow: 'picture', values: { model: 'base', lora: null, steps: 12, strength: 1 } });
  expect(presetButton()).toHaveTextContent('프리셋: 새 프리셋 · 0곳 바뀜');
  expect(genForm.getSnapshot().images).toEqual({ image: { ref: 'input:keep' } });
  expect(genForm.getSnapshot().values.prompt).toBe('원래 글');
  expect(calls('/jobs', 'POST')).toHaveLength(0);
  expect(calls('/inputs', 'POST')).toHaveLength(0);
});

it('프리셋 고치기·이름 바꾸기: revision과 해당 필드만 PUT하고 작성값을 다시 적용하지 않는다', async () => {
  await ready(); await choose('프리셋', '표준'); openAdvanced();
  fireEvent.change(screen.getByRole('textbox', { name: '스텝' }), { target: { value: '9' } });
  await presetAction('프리셋 고치기');
  await waitFor(() => expect(calls('/form-presets')).toHaveLength(2));
  expect(body('/form-presets/p1', 'PUT')).toEqual({ base_revision: 3, values: { ...values, steps: 9 } });
  const dialog = await nameDialog('이름 바꾸기');
  expect(nameField()).toHaveValue('표준');
  fireEvent.change(nameField(), { target: { value: '바꾼 이름' } });
  fireEvent.click(dialog.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(body('/form-presets/p1', 'PUT')).toEqual({ base_revision: 4, name: '바꾼 이름' });
  expect(presetButton()).toHaveTextContent('프리셋: 바꾼 이름 · 0곳 바뀜');
  expect(genForm.getSnapshot().values.steps).toBe('9');
});

it.each(['프리셋 고치기', '이름 바꾸기', '지우기'])('프리셋 충돌: %s의 409는 목록을 다시 읽고 작성값을 보존한다', async action => {
  await ready(); await choose('프리셋', '표준'); openAdvanced();
  fireEvent.change(screen.getByRole('textbox', { name: '스텝' }), { target: { value: '11' } });
  const before = genForm.getSnapshot();
  presets[0] = preset({ name: '다른 PC', revision: 4, values: { ...values, steps: 40 } }); failure = 409;
  await presetAction(action);
  if (action !== '프리셋 고치기') {
    const dialog = within(await screen.findByRole('dialog'));
    if (action === '이름 바꾸기') fireEvent.change(nameField(), { target: { value: '내 이름' } });
    fireEvent.click(dialog.getByRole('button', { name: action === '지우기' ? '지우기' : '저장' }));
  }
  const surface = within(action === '프리셋 고치기'
    ? screen.getByRole('region', { name: '생성' }) : screen.getByRole('dialog'));
  expect(await surface.findByText('다른 곳에서 바뀌었습니다 — 목록을 다시 읽었습니다')).toBeVisible();
  expect(surface.queryByText('다른 곳에서 바뀌었습니다 — 목록을 다시 읽으세요.')).not.toBeInTheDocument();
  if (action !== '프리셋 고치기') expect(screen.getByRole('dialog')).toBeVisible();
  expect(calls('/form-presets')).toHaveLength(2);
  expect(genForm.getSnapshot().values).toEqual(before.values);
  expect(genForm.getSnapshot().images).toEqual(before.images);
  expect(presetButton()).toHaveTextContent('프리셋: 다른 PC · 1곳 바뀜');
  if (action === '이름 바꾸기') {
    expect(nameField()).toHaveValue('내 이름');
    expect(nameField()).toHaveAttribute('aria-invalid', 'true');
    expect(nameField()).toHaveAccessibleDescription('다른 곳에서 바뀌었습니다 — 목록을 다시 읽었습니다');
  }
});

it('프리셋 지우기: 취소는 요청이 없고 확인은 base_revision으로 한 번만 DELETE한다', async () => {
  await ready(); await choose('프리셋', '표준');
  const before = genForm.getSnapshot().values;
  await presetAction('지우기');
  let dialog = within(await screen.findByRole('dialog', { name: '프리셋 지우기' }));
  await waitFor(() => expect(dialog.getByRole('button', { name: '취소' })).toHaveFocus());
  fireEvent.click(dialog.getByRole('button', { name: '취소' }));
  expect(fetcher.mock.calls.filter(([, o]) => o?.method === 'DELETE')).toHaveLength(0);
  await presetAction('지우기');
  dialog = within(await screen.findByRole('dialog', { name: '프리셋 지우기' }));
  const confirm = dialog.getByRole('button', { name: '지우기' });
  fireEvent.click(confirm); fireEvent.click(confirm);
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(calls('/form-presets/p1?base_revision=3', 'DELETE')).toHaveLength(1);
  expect(presetButton()).toHaveTextContent('프리셋: 없음 · 0곳 바뀜');
  expect(genForm.getSnapshot().values).toEqual(before);
  expect(screen.getByRole('button', { name: '고급', expanded: false })).toBeVisible();
});

it.each(['preset', 'hello', 'resync'])('프리셋 이벤트: %s가 목록을 다시 읽되 현재 작성값은 바꾸지 않는다', async type => {
  await ready(); await choose('프리셋', '표준');
  const before = genForm.getSnapshot().values;
  presets[0] = preset({ name: '휴대폰 이름', revision: 4, values: { ...values, steps: 30 } });
  await send(type);
  await waitFor(() => expect(presetButton()).toHaveTextContent('프리셋: 휴대폰 이름 · 1곳 바뀜'));
  expect(calls('/form-presets')).toHaveLength(2);
  expect(genForm.getSnapshot().values).toEqual(before);
  expect(screen.getByRole('button', { name: '고급', expanded: false })).toBeVisible();
});

it('프리셋 메뉴 제목: 선택·수정·되돌림·없음과 메뉴 재진입·조건 복제를 따라간다', async () => {
  const view = await ready(); await choose('프리셋', '표준');
  expect(presetButton()).toHaveTextContent('프리셋: 표준 · 0곳 바뀜');
  openAdvanced();
  fireEvent.change(screen.getByRole('textbox', { name: '스텝' }), { target: { value: '10' } });
  fireEvent.change(screen.getByRole('textbox', { name: '프롬프트' }), { target: { value: '제목 비교 제외' } });
  fireEvent.click(screen.getByRole('button', { name: '고급', expanded: true }));
  expect(presetButton()).toHaveTextContent('프리셋: 표준 · 1곳 바뀜');
  view.unmount(); await ready();
  expect(await screen.findByRole('button', { name: '프리셋: 표준 · 1곳 바뀜' })).toBeVisible();
  openAdvanced(); fireEvent.change(screen.getByRole('textbox', { name: '스텝' }), { target: { value: '7' } });
  expect(presetButton()).toHaveTextContent('프리셋: 표준 · 0곳 바뀜');
  await choose('프리셋', '(없음)');
  expect(presetButton()).toHaveTextContent('프리셋: 없음 · 0곳 바뀜');
  expect(genForm.getSnapshot().values.steps).toBe('7');
  await choose('프리셋', '표준');
  act(() => fillFormFrom({ conditions: { workflow: 'picture', values: { steps: 2 } } }));
  expect(presetButton()).toHaveTextContent('프리셋: 없음 · 0곳 바뀜');
});

it('프리셋 되돌리기는 선택한 값만 다시 적용하고 프롬프트·이미지는 지키며 요청하지 않는다', async () => {
  await ready(); await choose('프리셋', '표준');
  act(() => {
    genForm.setValue('steps', '19'); genForm.setValue('prompt', '지킬 글');
    genForm.setImage('image', { ref: 'input:keep' });
  });
  expect(presetButton()).toHaveTextContent('프리셋: 표준 · 1곳 바뀜');
  await presetAction('되돌리기');
  expect(genForm.getSnapshot().values).toMatchObject({ steps: '7', prompt: '지킬 글' });
  expect(genForm.getSnapshot().images).toEqual({ image: { ref: 'input:keep' } });
  expect(presetButton()).toHaveTextContent('프리셋: 표준 · 0곳 바뀜');
  expect(fetcher.mock.calls.filter(([, options]) => options?.method && options.method !== 'GET')).toHaveLength(0);
});

it('프리셋 이름 오류: 잘못된 이름과 서버 실패를 필드에 남기고 재시도·취소에서 정리한다', async () => {
  await ready(); const dialog = await nameDialog();
  fireEvent.click(dialog.getByRole('button', { name: '저장' }));
  expect(nameField()).toHaveAttribute('aria-invalid', 'true');
  expect(nameField()).toHaveAccessibleDescription('이름은 앞뒤 공백을 뺀 1~80자여야 합니다');
  expect(calls('/form-presets', 'POST')).toHaveLength(0);
  fireEvent.change(nameField(), { target: { value: '보존할 이름' } }); failure = 503;
  fireEvent.click(dialog.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(nameField()).toHaveAccessibleDescription('저장 실패'));
  expect(nameField()).toHaveValue('보존할 이름'); failure = 0;
  fireEvent.click(dialog.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  await nameDialog(); expect(nameField()).not.toHaveAttribute('aria-invalid', 'true');
});

it('프리셋 이름 Enter: 프리셋만 저장하고 생성 작업을 접수하지 않는다', async () => {
  await ready(); await nameDialog();
  fireEvent.change(nameField(), { target: { value: '키보드 저장' } });
  fireEvent.keyDown(nameField(), { key: 'Enter' });
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(calls('/form-presets', 'POST')).toHaveLength(1);
  expect(calls('/jobs', 'POST')).toHaveLength(0);
});

it('프리셋 조회 실패: 폼 작성값을 보존하며 다시 읽을 수 있다', async () => {
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, options) => path === '/form-presets' ? Promise.resolve(json({ detail: '파일 오류' }, 503)) : original(path, options));
  await ready();
  const page = within(screen.getByRole('region', { name: '생성' }));
  expect(await page.findByRole('alert')).toHaveTextContent('프리셋 읽기 실패: 파일 오류');
  fireEvent.change(screen.getByRole('textbox', { name: '프롬프트' }), { target: { value: '보존' } });
  fetcher.mockImplementation(original); fireEvent.click(screen.getByRole('button', { name: '다시 시도' }));
  await waitFor(() => expect(page.queryByRole('alert')).not.toBeInTheDocument());
  expect(screen.getByRole('textbox', { name: '프롬프트' })).toHaveValue('보존');
});
