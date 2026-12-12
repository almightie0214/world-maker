import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { worldMakerTheme } from '../../core/theme';
import { createApi, EventHub } from '../../core';
import Worlds from './Worlds';
import type { World } from './model';
import { sha256 } from './sha256';

const registry = '/pack-registry/_worlds.json';
let worlds: World[], base: string, missing: boolean, conflict: boolean;
let jobState: string, result: object, draft: object;
let fetcher: ReturnType<typeof vi.fn<(path: string, options?: RequestInit) => Promise<Response>>>;
let core: { api: ReturnType<typeof createApi>; events: EventHub; toast: ReturnType<typeof vi.fn> };
vi.mock('../../core', async importOriginal => {
  const original = await importOriginal<typeof import('../../core')>();
  return { ...original, useCore: () => core };
});
const json = (value: unknown, status = 200, headers = {}) => new Response(JSON.stringify(value), { status, headers });
const calls = (path: string, method = 'GET') => fetcher.mock.calls.filter(([url, options]) => url === path && (options?.method || 'GET') === method);
const display = () => render(<Theme theme={worldMakerTheme} mode="light"><Worlds /></Theme>);
async function ready() { await screen.findByRole('button', { name: '첫 세계' }); }
async function settle() { await act(async () => { for (let i = 0; i < 15; i++) await Promise.resolve(); }); }
const name = () => screen.getByRole('textbox', { name: /^이름/ });
const genre = () => screen.getByRole('textbox', { name: '장르' });
const lore = () => screen.getByRole('textbox', { name: '세계관' });
const castRadio = (pack: string, role: string) => within(screen.getByRole('radiogroup', { name: `${pack} 출연` })).getByRole('radio', { name: role });

beforeEach(() => {
  vi.stubGlobal('matchMedia', vi.fn((query: string) => ({
    matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn(),
  })));
  worlds = [
    { id: 'w_one', name: '첫 세계', genre: '판타지', lore: '처음 설정', cast: { alpha: 'home', beta: 'cameo' } },
    { id: 'w_two', name: '다른 세계', genre: 'SF', lore: '', cast: {} },
  ];
  base = 'base-hash'; missing = false; conflict = false; jobState = 'running'; result = { written: [], rejected: [] };
  draft = { name: '초안 이름', genre: '초안 장르', lore: '생성된 세계관' };
  fetcher = vi.fn(async (path: string, options?: RequestInit) => {
    if (path === registry && options?.method === 'PUT') {
      const bytes = options.body as Uint8Array;
      expect(bytes).toBeInstanceOf(Uint8Array);
      const headers = new Headers(options.headers);
      expect(headers.get('X-Sha256')).toBe(await sha256(Uint8Array.from(bytes)));
      expect(headers.get('X-Base-Sha256')).toBe(missing ? '' : base);
      if (conflict) return json({ detail: '서버 원본 변경됨' }, 409);
      worlds = JSON.parse(new TextDecoder().decode(bytes)).worlds;
      base = headers.get('X-Sha256')!; missing = false;
      return json({});
    }
    if (path === registry) return missing ? json({ detail: '없음' }, 404) : json({ worlds }, 200, { 'X-Sha256': base });
    if (path === '/packs') return json([{ id: 'alpha', name: '알파', token: 'ch_alpha' }, { id: 'beta', name: '베타', token: 'ch_beta' }]);
    if (path === '/jobs' && options?.method === 'POST') return json({ id: 'job_world' });
    if (path === '/jobs/job_world') return json({ state: jobState, result, error: jobState === 'failed' ? '생성 실패' : null });
    if (path === '/jobs/job_world/outputs/world.json') return json(draft);
    throw new Error(`예상하지 못한 요청: ${path}`);
  });
  vi.stubGlobal('fetch', fetcher);
  core = { api: createApi(() => 'test', vi.fn()), events: new EventHub(), toast: vi.fn() };
});
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

it('세계 화면은 페이지 제목·목록·편집 폼과 읽은 세계관을 보인다', async () => {
  display(); await ready();
  expect(screen.getByRole('heading', { name: '세계', level: 1 })).toBeVisible();
  const list = screen.getByRole('region', { name: '세계 목록' });
  const editor = screen.getByRole('region', { name: '세계 편집' });
  for (const label of [/^이름/, /^장르$/, /^세계관$/]) expect(within(editor).getByRole('textbox', { name: label })).toBeVisible();
  expect(within(list).getByText('판타지 · 소속 1명')).toBeVisible();
  expect(within(list).getByText('SF · 소속 0명')).toBeVisible();
  expect(within(list).queryByText('처음 설정')).not.toBeInTheDocument();
  await userEvent.setup().click(within(list).getByRole('button', { name: '첫 세계' }));
  expect(lore()).toHaveValue('처음 설정');
  expect(within(list).getByRole('button', { name: '첫 세계' })).toHaveAttribute('aria-pressed', 'true');
  expect(within(list).queryByRole('alert')).not.toBeInTheDocument();
});

it('목록을 읽는 동안 이름 붙은 진행 표시를 보이고 읽은 뒤 없앤다', async () => {
  let release!: (response: Response) => void;
  fetcher.mockImplementationOnce(async () => new Promise<Response>(resolve => { release = resolve; }));
  display();
  expect(within(screen.getByRole('region', { name: '세계 목록' })).getByRole('progressbar', { name: '불러오는 중…' })).toBeVisible();
  expect(screen.getByRole('button', { name: '저장' })).toHaveAttribute('aria-disabled', 'true');
  await waitFor(() => expect(release).toBeTypeOf('function'));
  await act(async () => release(json({ worlds }, 200, { 'X-Sha256': base })));
  await ready();
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
});

it('화면 폭이 바뀌어도 작성값과 초점을 보존한다', async () => {
  const media = Object.assign(new EventTarget(), { matches: false });
  vi.stubGlobal('matchMedia', vi.fn(() => media));
  const user = userEvent.setup(); display(); await ready();
  await user.type(name(), '폭이 바뀌어도 남길 이름');
  await user.type(lore(), '남길 세계관');
  const textarea = lore(); textarea.focus();
  act(() => { media.matches = true; media.dispatchEvent(new Event('change')); });
  expect(name()).toHaveValue('폭이 바뀌어도 남길 이름');
  expect(lore()).toBe(textarea); expect(lore()).toHaveValue('남길 세계관'); expect(lore()).toHaveFocus();
  act(() => { media.matches = false; media.dispatchEvent(new Event('change')); });
  expect(lore()).toBe(textarea); expect(lore()).toHaveFocus();
  expect(calls(registry, 'PUT')).toHaveLength(0);
});

it('삭제 자리의 끝 칸은 새 세계에서도 비워 두고 저장 버튼이 차지하지 않는다', async () => {
  const user = userEvent.setup(); display(); await ready();
  const save = screen.getByRole('button', { name: '저장' });
  const actions = screen.getByRole('contentinfo', { name: '세계 저장' });
  const safeSlot = save.parentElement!;
  const dangerSlot = actions.lastElementChild!;
  expect(actions.firstElementChild).toBe(safeSlot);
  expect(dangerSlot).not.toBe(save);
  expect(dangerSlot).toBeEmptyDOMElement();
  expect(dangerSlot).toHaveStyle({ minHeight: '44px' });
  await user.click(screen.getByRole('button', { name: '첫 세계' }));
  expect(actions.lastElementChild).toBe(dangerSlot);
  expect(within(dangerSlot as HTMLElement).getByRole('button', { name: '삭제' })).toBeVisible();
  await user.click(screen.getByRole('button', { name: '새 세계' }));
  expect(actions.firstElementChild).toBe(safeSlot);
  expect(actions.lastElementChild).toBe(dangerSlot);
  expect(dangerSlot).toBeEmptyDOMElement();
});

it('삭제는 확인 뒤: 취소는 요청 없이 돌아가고 확인하면 해시 조건으로 쓴다', async () => {
  const user = userEvent.setup(); display(); await ready();
  await user.click(screen.getByRole('button', { name: '첫 세계' }));
  const remove = screen.getByRole('button', { name: '삭제' });
  await user.click(remove);
  let dialog = screen.getByRole('dialog', { name: '세계 삭제' });
  expect(within(dialog).getByText(/'첫 세계' 세계를 지울까요\? 캐릭터는 남고 이 세계와의 소속·까메오만 사라집니다\./)).toBeVisible();
  expect(within(dialog).getByRole('button', { name: '취소' })).toHaveFocus();
  expect(calls(registry, 'PUT')).toHaveLength(0);
  await user.click(within(dialog).getByRole('button', { name: '취소' }));
  expect(calls(registry, 'PUT')).toHaveLength(0);
  expect(screen.getByRole('button', { name: '삭제' })).toBe(remove);
  await user.click(remove); dialog = screen.getByRole('dialog', { name: '세계 삭제' });
  await user.click(within(dialog).getByRole('button', { name: '삭제' }));
  await waitFor(() => expect(calls(registry, 'PUT')).toHaveLength(1));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(worlds.map(world => world.id)).toEqual(['w_two']);
  expect(name()).toHaveValue('');
});

it.each([
  { eventType: null, beforeSave: false },
  { eventType: 'registry', beforeSave: false },
  { eventType: 'pack', beforeSave: false },
  { eventType: 'hello', beforeSave: false },
  { eventType: 'resync', beforeSave: false },
  { eventType: 'registry', beforeSave: true },
  { eventType: 'pack', beforeSave: true },
])('409는 폼 유지: $eventType 이벤트와 겹쳐도 목록만 갱신한다 (선행 조회=$beforeSave)', async ({ eventType, beforeSave }) => {
  const user = userEvent.setup(); const view = display(); await ready();
  await user.click(screen.getByRole('button', { name: '첫 세계' }));
  await user.clear(name()); await user.type(name(), '내 작성값');
  await user.clear(genre()); await user.type(genre(), '새 장르');
  await user.clear(lore()); await user.type(lore(), '고치는 세계관');
  const textbox = lore(); textbox.focus();
  worlds = [{ ...worlds[0], name: '서버 이름', cast: { beta: 'home' } }, worlds[1]];
  conflict = true;
  const before = calls(registry).length;
  const original = fetcher.getMockImplementation()!;
  let release!: (response: Response) => void;
  let recoveryStarted = false;
  fetcher.mockImplementation(async (path, options) => {
    if (path === registry && !options?.method && !recoveryStarted) {
      recoveryStarted = true;
      return new Promise<Response>(resolve => { release = resolve; });
    }
    return original(path, options);
  });
  if (beforeSave && eventType) {
    act(() => core.events.emit({ type: eventType, name: '_worlds.json' }));
    await waitFor(() => expect(recoveryStarted).toBe(true));
  }
  // 키보드 제출로 작성 중인 textarea의 노드와 초점도 보존되는지 확인한다.
  act(() => { textbox.closest('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); });
  await waitFor(() => expect(core.toast).toHaveBeenCalledWith('서버 원본 변경됨'));
  await waitFor(() => expect(recoveryStarted).toBe(true));
  expect(screen.getByRole('button', { name: '저장' })).toHaveAttribute('aria-disabled', 'true');
  // 409의 보충 GET을 막아 둔 사이 이벤트 읽기를 직렬화 큐에 예약한다.
  if (eventType && !beforeSave) act(() => core.events.emit({ type: eventType, name: '_worlds.json' }));
  await act(async () => release(json({ worlds }, 200, { 'X-Sha256': base })));
  await screen.findByRole('button', { name: '서버 이름' });
  await waitFor(() => expect(screen.getByRole('button', { name: '저장' })).not.toHaveAttribute('aria-disabled', 'true'));
  expect(calls(registry)).toHaveLength(before + (eventType ? 2 : 1));
  expect(calls(registry, 'PUT')).toHaveLength(1);
  expect(name()).toHaveValue('내 작성값'); expect(genre()).toHaveValue('새 장르');
  expect(lore()).toBe(textbox); expect(lore()).toHaveValue('고치는 세계관'); expect(lore()).toHaveFocus();
  expect(castRadio('알파', '소속')).toBeChecked();
  expect(castRadio('베타', '까메오')).toBeChecked();
  // 복구 완료 후 이벤트와 메뉴 재진입도 같은 폼 소유 규칙을 따른다.
  act(() => core.events.emit({ type: 'registry', name: '_worlds.json' })); await settle();
  expect(name()).toHaveValue('내 작성값'); expect(lore()).toHaveValue('고치는 세계관');
  expect(castRadio('알파', '소속')).toBeChecked();
  view.unmount(); display(); await settle();
  expect(name()).toHaveValue('내 작성값'); expect(genre()).toHaveValue('새 장르');
  expect(lore()).toHaveValue('고치는 세계관');
  expect(castRadio('알파', '소속')).toBeChecked();
  expect(castRadio('베타', '까메오')).toBeChecked();
  // 명시적으로 다시 열면 서버의 최신 출연을 채택하고 이후 자동 관찰도 재개한다.
  await user.click(screen.getByRole('button', { name: '서버 이름' }));
  expect(name()).toHaveValue('서버 이름');
  expect(castRadio('알파', '안 나옴')).toBeChecked();
  expect(castRadio('베타', '소속')).toBeChecked();
  worlds[0] = { ...worlds[0], cast: { alpha: 'cameo' } };
  act(() => core.events.emit({ type: 'pack', id: 'alpha' })); await settle();
  expect(castRadio('알파', '까메오')).toBeChecked();
});

it('같은 이름 거절: 공백을 다듬은 이름이 겹치면 필드에 오류를 남기고 요청하지 않는다', async () => {
  const user = userEvent.setup(); display(); await ready();
  await user.type(name(), '  첫 세계  ');
  await user.click(screen.getByRole('button', { name: '저장' }));
  expect(name()).toHaveAttribute('aria-invalid', 'true');
  expect(name()).toHaveAccessibleDescription('같은 이름의 세계가 있습니다.');
  expect(within(screen.getByRole('region', { name: '세계 편집' })).getByText('같은 이름의 세계가 있습니다.')).toBeVisible();
  expect(calls(registry, 'PUT')).toHaveLength(0);
  await user.clear(name()); await user.type(name(), '새 이름');
  expect(name()).not.toHaveAttribute('aria-invalid', 'true');
  await user.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(worlds).toHaveLength(3));
  expect(worlds[2].id).toMatch(/^w_[0-9a-f]{6}$/);
});

it.each(['name', 'genre', 'neither'] as const)('초안 받기 결과: job 이벤트로 세계관과 빈 칸만 채운다 (%s 보존)', async keep => {
  const user = userEvent.setup(); display(); await ready();
  if (keep === 'name') await user.type(name(), '내 이름');
  if (keep === 'genre') await user.type(genre(), '내 장르');
  await user.type(lore(), '씨앗 설정');
  await user.click(screen.getByRole('button', { name: '초안 받기' }));
  expect(JSON.parse(calls('/jobs', 'POST')[0][1]!.body as string)).toEqual({ kind: 'factory.generate', params: {
    target: 'world', mode: 'semi', slots: { lore: '씨앗 설정', ...(keep === 'name' ? { world: '내 이름' } : keep === 'genre' ? { genre: '내 장르' } : {}) },
  } });
  expect(screen.getByRole('button', { name: '초안 받기' })).toHaveAttribute('aria-disabled', 'true');
  expect(screen.getByRole('button', { name: '자동으로 쓰기' })).toHaveAttribute('aria-disabled', 'true');
  await settle();
  expect(lore()).toHaveValue('씨앗 설정');
  act(() => core.events.emit({ type: 'job', id: 'unrelated' })); await settle();
  expect(calls('/jobs/job_world')).toHaveLength(1);
  jobState = 'succeeded';
  act(() => core.events.emit({ type: 'job', id: 'job_world' }));
  await waitFor(() => expect(lore()).toHaveValue('생성된 세계관'));
  expect(name()).toHaveValue(keep === 'name' ? '내 이름' : '초안 이름');
  expect(genre()).toHaveValue(keep === 'genre' ? '내 장르' : '초안 장르');
  expect(screen.getByRole('button', { name: '초안 받기' })).not.toHaveAttribute('aria-disabled', 'true');
  expect(calls(registry, 'PUT')).toHaveLength(0);
});

it('메뉴 밖 job 결과를 받고 재진입 때 작성값과 결과를 유지한다', async () => {
  const user = userEvent.setup(); const view = display(); await ready();
  await user.type(name(), '남길 이름');
  await user.click(screen.getByRole('button', { name: '초안 받기' })); await settle();
  view.unmount();
  jobState = 'succeeded';
  act(() => core.events.emit({ type: 'job', id: 'job_world' })); await settle();
  expect(calls('/jobs/job_world/outputs/world.json')).toHaveLength(1);
  display();
  expect(name()).toHaveValue('남길 이름'); expect(lore()).toHaveValue('생성된 세계관');
  expect(screen.getByRole('button', { name: '자동으로 쓰기' })).not.toHaveAttribute('aria-disabled', 'true');
});

it('대상을 바꾼 뒤 도착한 초안은 새 폼을 덮지 않는다', async () => {
  const user = userEvent.setup(); display(); await ready();
  await user.click(screen.getByRole('button', { name: '초안 받기' })); await settle();
  await user.click(screen.getByRole('button', { name: '첫 세계' }));
  jobState = 'succeeded'; act(() => core.events.emit({ type: 'job', id: 'job_world' })); await settle();
  expect(lore()).toHaveValue('처음 설정'); expect(name()).toHaveValue('첫 세계');
});

it('출연 소속 이동은 이전 소속만 빼고 다른 세계의 까메오는 남긴다', async () => {
  const user = userEvent.setup(); display(); await ready();
  expect(screen.getByText('판타지 · 소속 1명')).toBeVisible();
  await user.click(screen.getByRole('button', { name: '다른 세계' }));
  expect(screen.getByText('지금 소속: 첫 세계')).toBeVisible();
  await user.click(castRadio('알파', '소속'));
  await user.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(calls(registry, 'PUT')).toHaveLength(1));
  expect(worlds[0].cast).toEqual({ beta: 'cameo' }); expect(worlds[1].cast).toEqual({ alpha: 'home' });
});

it.each([false, true])('출연 전환과 저장 줄: 변경·저장 중·저장 완료를 보이고 요청 중에는 출연을 고정한다 (휴대폰=%s)', async mobile => {
  vi.stubGlobal('matchMedia', vi.fn((query: string) => ({
    matches: query === '(max-width: 768px)' && mobile, media: query,
    addEventListener: vi.fn(), removeEventListener: vi.fn(),
  })));
  const user = userEvent.setup(); const view = display(); await ready();
  await user.click(screen.getByRole('button', { name: '첫 세계' }));
  const bar = screen.getByRole('contentinfo', { name: '세계 저장' });
  expect(within(bar).getByText('바뀐 내용 없음')).toBeVisible();
  expect(castRadio('알파', '소속')).toBeChecked();
  expect(castRadio('베타', '까메오')).toBeChecked();
  await user.click(castRadio('알파', '안 나옴'));
  expect(castRadio('알파', '안 나옴')).toBeChecked();
  expect(within(bar).getByText('저장하지 않은 변경')).toBeVisible();
  await user.click(castRadio('알파', '소속'));
  expect(within(bar).getByText('바뀐 내용 없음')).toBeVisible();
  await user.click(castRadio('알파', '까메오'));
  await user.click(castRadio('베타', '안 나옴'));
  expect(calls(registry, 'PUT')).toHaveLength(0);

  const original = fetcher.getMockImplementation()!;
  let release!: () => void;
  fetcher.mockImplementation(async (path, options) => {
    if (path === registry && options?.method === 'PUT') await new Promise<void>(resolve => { release = resolve; });
    return original(path, options);
  });
  await user.click(within(bar).getByRole('button', { name: '저장' }));
  await waitFor(() => expect(release).toBeTypeOf('function'));
  expect(within(bar).getByText('저장 중…')).toBeVisible();
  expect(within(bar).getByRole('button', { name: '저장' })).toHaveAttribute('aria-disabled', 'true');
  expect(within(bar).getByRole('button', { name: '삭제' })).toHaveAttribute('aria-disabled', 'true');
  expect(screen.getByRole('radiogroup', { name: '알파 출연' })).toHaveAttribute('aria-disabled', 'true');
  await user.click(castRadio('알파', '소속'));
  expect(castRadio('알파', '까메오')).toBeChecked();
  await act(async () => release());
  await waitFor(() => expect(within(bar).getByText('바뀐 내용 없음')).toBeVisible());
  expect(worlds[0].cast).toEqual({ alpha: 'cameo' });
  expect(screen.getByText('판타지 · 소속 0명')).toBeVisible();
  view.unmount(); display(); await ready();
  expect(castRadio('알파', '까메오')).toBeChecked();
  expect(castRadio('베타', '안 나옴')).toBeChecked();
  expect(screen.getByText('바뀐 내용 없음')).toBeVisible();
});

it('저장 줄은 이름·장르·세계관의 변경과 되돌림, 새 세계의 빈 폼을 구분한다', async () => {
  const user = userEvent.setup(); display(); await ready();
  await user.click(screen.getByRole('button', { name: '첫 세계' }));
  for (const field of [name, genre, lore]) {
    const previous = (field() as HTMLInputElement | HTMLTextAreaElement).value;
    await user.type(field(), ' 변경');
    expect(screen.getByText('저장하지 않은 변경')).toBeVisible();
    await user.clear(field()); await user.type(field(), previous);
    expect(screen.getByText('바뀐 내용 없음')).toBeVisible();
  }
  await user.click(screen.getByRole('button', { name: '새 세계' }));
  expect(screen.getByText('바뀐 내용 없음')).toBeVisible();
  await user.type(name(), '새 세계 이름');
  expect(screen.getByText('저장하지 않은 변경')).toBeVisible();
  await user.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(worlds).toHaveLength(3));
  expect(await screen.findByText('바뀐 내용 없음')).toBeVisible();
});

it('자동으로 쓰기는 기존 세계 id와 씨앗을 보내고 저장된 세계를 다시 연다', async () => {
  const user = userEvent.setup(); display(); await ready();
  await user.click(screen.getByRole('button', { name: '첫 세계' }));
  await user.click(screen.getByRole('button', { name: '자동으로 쓰기' })); await settle();
  expect(JSON.parse(calls('/jobs', 'POST')[0][1]!.body as string).params).toEqual({ target: 'world', mode: 'auto', world: 'w_one',
    slots: { genre: '판타지', world: '첫 세계', lore: '처음 설정' } });
  worlds[0] = { ...worlds[0], genre: '자동 장르', lore: '자동 세계관' };
  result = { written: ['w_one'], rejected: [] }; jobState = 'succeeded';
  act(() => core.events.emit({ type: 'job', id: 'job_world' }));
  await waitFor(() => expect(lore()).toHaveValue('자동 세계관'));
  expect(genre()).toHaveValue('자동 장르'); expect(calls(registry, 'PUT')).toHaveLength(0);
});

it.each(['failed', 'cancelled', 'rejected', 'invalid'] as const)('생성 실패·거절·빈 초안은 폼을 유지하고 두 버튼을 다시 켠다 (%s)', async outcome => {
  const user = userEvent.setup(); display(); await ready();
  await user.type(lore(), '내 설정');
  await user.click(screen.getByRole('button', { name: outcome === 'rejected' ? '자동으로 쓰기' : '초안 받기' })); await settle();
  jobState = outcome === 'failed' || outcome === 'cancelled' ? outcome : 'succeeded';
  result = { written: [], rejected: [{ reasons: ['이름 중복'] }] }; draft = { name: '세계관 없음' };
  act(() => core.events.emit({ type: 'job', id: 'job_world' })); await settle();
  expect(lore()).toHaveValue('내 설정');
  expect(core.toast).toHaveBeenCalledWith(outcome === 'failed' ? '생성 실패' : outcome === 'cancelled' ? '세계관 생성이 취소되었습니다.'
    : outcome === 'rejected' ? '저장하지 못했습니다: 이름 중복' : '초안에 세계관이 없습니다. 작업 로그를 확인하세요.');
  for (const label of ['초안 받기', '자동으로 쓰기']) expect(screen.getByRole('button', { name: label })).not.toHaveAttribute('aria-disabled', 'true');
});

it('registry·pack·hello·resync만 목록을 보충하고 폼은 유지한다', async () => {
  const user = userEvent.setup(); display(); await ready();
  await user.type(name(), '작성 중');
  const initial = calls(registry).length;
  act(() => core.events.emit({ type: 'registry', name: '_tags.json' })); await settle();
  expect(calls(registry)).toHaveLength(initial);
  for (const event of [{ type: 'registry', name: '_worlds.json' }, { type: 'pack', id: 'alpha' }, { type: 'hello' }, { type: 'resync' }]) {
    const before = calls(registry).length;
    act(() => core.events.emit(event)); await settle();
    expect(calls(registry)).toHaveLength(before + 1); expect(name()).toHaveValue('작성 중');
  }
  vi.useFakeTimers(); const count = fetcher.mock.calls.length;
  await act(async () => { await vi.advanceTimersByTimeAsync(120000); });
  expect(fetcher).toHaveBeenCalledTimes(count);
});

it('없는 레지스트리는 빈 목록이고 새 세계 저장은 빈 기준 해시를 보낸다', async () => {
  missing = true; const user = userEvent.setup(); display();
  await screen.findByText('아직 세계가 없습니다. 새 세계를 만들어 보세요.');
  await user.type(name(), '새 세계 이름'); await user.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(worlds).toHaveLength(1));
  expect(worlds[0].id).toMatch(/^w_[0-9a-f]{6}$/);
});

it('접수 중 연속 클릭은 작업 하나만 보내고 접수 실패 뒤 다시 켠다', async () => {
  const user = userEvent.setup(); display(); await ready();
  let release!: (response: Response) => void;
  fetcher.mockImplementationOnce(async () => new Promise<Response>(resolve => { release = resolve; }));
  await user.click(screen.getByRole('button', { name: '초안 받기' }));
  await user.click(screen.getByRole('button', { name: '자동으로 쓰기' }));
  expect(calls('/jobs', 'POST')).toHaveLength(1);
  await act(async () => release(json({ detail: '생성 명령 미설정' }, 400)));
  expect(core.toast).toHaveBeenCalledWith('생성 명령 미설정');
  expect(screen.getByRole('button', { name: '초안 받기' })).not.toHaveAttribute('aria-disabled', 'true');
  expect(screen.getByRole('button', { name: '자동으로 쓰기' })).not.toHaveAttribute('aria-disabled', 'true');
});

it('결과 조회 실패는 다음 job 이벤트에서 재시도하며 늦은 응답이 새 편집을 덮지 않는다', async () => {
  const user = userEvent.setup(); display(); await ready();
  await user.click(screen.getByRole('button', { name: '초안 받기' })); await settle();
  const original = fetcher.getMockImplementation()!;
  let failOutput = true;
  let release!: (response: Response) => void;
  fetcher.mockImplementation(async (path, options) => {
    if (path.endsWith('/outputs/world.json')) {
      if (failOutput) return json({ detail: '일시적인 조회 실패' }, 503);
      return new Promise<Response>(resolve => { release = resolve; });
    }
    return original(path, options);
  });
  jobState = 'succeeded';
  act(() => core.events.emit({ type: 'job', id: 'job_world' })); await settle();
  expect(core.toast).toHaveBeenCalledWith('일시적인 조회 실패');
  expect(screen.getByRole('button', { name: '초안 받기' })).toHaveAttribute('aria-disabled', 'true');
  failOutput = false;
  act(() => core.events.emit({ type: 'job', id: 'job_world' })); await settle();
  expect(calls('/jobs/job_world/outputs/world.json')).toHaveLength(2);
  await user.type(lore(), '늦게 쓴 작성값');
  await act(async () => release(json(draft)));
  expect(lore()).toHaveValue('늦게 쓴 작성값');
  expect(screen.getByRole('button', { name: '초안 받기' })).not.toHaveAttribute('aria-disabled', 'true');
});

it('목록 읽기 실패를 보이고 메뉴 재진입에서 재시도한다', async () => {
  fetcher.mockImplementationOnce(async () => json({ detail: '목록 오류' }, 503));
  const view = display();
  expect(await within(screen.getByRole('region', { name: '세계 목록' })).findByRole('alert')).toHaveTextContent('세계 읽기 실패: 목록 오류');
  expect(screen.getByRole('button', { name: '저장' })).toHaveAttribute('aria-disabled', 'true');
  view.unmount(); display(); await ready();
  expect(within(screen.getByRole('region', { name: '세계 목록' })).queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '저장' })).not.toHaveAttribute('aria-disabled', 'true');
});

it('Web Crypto 없는 HTTP에서도 긴 한글 본문의 SHA-256을 정확히 계산한다', async () => {
  vi.stubGlobal('crypto', { getRandomValues: crypto.getRandomValues.bind(crypto) });
  const vectors = [
    ['', 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'],
    ['abc', 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'],
    ['세계관 한글과 🪐'.repeat(100), 'dd3b45486ff5a69f3b0f05843806d7cbdaae9c45f537ce26fd672f94ed164688'],
  ];
  for (const [text, expected] of vectors) expect(await sha256(new TextEncoder().encode(text))).toBe(expected);
});

it('장면 만들기: 저장된 출연진 중 정체성 LoRA가 있는 캐릭터를 골라 그림 화면으로 넘긴다', async () => {
  const { genForm } = await import('../media/generate/genForm');
  genForm.reset();
  fetcher.mockImplementation(async (path: string) => {
    if (path === registry) return json({ worlds }, 200, { 'X-Sha256': base });
    if (path === '/packs') return json([{ id: 'alpha', name: '알파', token: 'ch_alpha', identity_styles: ['krea2', 'moss'] },
      { id: 'beta', name: '베타', token: 'ch_beta', identity_styles: ['moss'] }, { id: 'gamma', name: '감마', token: 'ch_gamma' }]);
    throw new Error(`예상하지 못한 요청: ${path}`);
  });
  worlds[0].cast = { alpha: 'home', beta: 'cameo', gamma: 'cameo' };
  display(); await ready();
  await userEvent.click(screen.getByRole('button', { name: '첫 세계' }));
  const section = await screen.findByRole('region', { name: '장면 만들기' });
  expect(within(section).getByText(/정체성 LoRA가 없는 출연자: 감마/)).toBeVisible();
  await userEvent.click(within(section).getByRole('checkbox', { name: '알파 · ch_alpha' }));
  await userEvent.click(within(section).getByRole('checkbox', { name: '베타 · ch_beta' }));
  await userEvent.click(within(section).getByRole('button', { name: '2명으로 그림 만들기' }));
  // 알파·베타가 같이 가진 작풍은 moss뿐이다.
  expect(genForm.getSnapshot().scene).toEqual({ world: 'w_one', characters: ['alpha', 'beta'], style: 'moss', open: true });
  expect(window.location.hash).toBe('#/media/media');
  genForm.reset();
});
