import { useEffect, useState } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { createApi, EventHub, type Api } from '../../../core';
import { mockMatchMedia } from '../../../test/matchMedia';
import Characters from '../Characters';
import { RouteContext, type Route } from '../../../nav/route';
import { sourceUrl, type Pack } from './factoryState';
import { editors, getEditor, notifyEditors } from './editors';
import { PackEditor } from './PackEditor';
import { sha256 } from './sha256';
import { newPackState, notifyNewPack } from './newPackState';
import { ConceptCandidates } from './NewPack';
import { ConceptStart } from './ConceptStart';
import type { JobPack } from './jobs/Kiln';

let api: Api;
let hub: EventHub;
const toast = vi.fn();
vi.mock('../../../core', async original => ({
  ...await original<typeof import('../../../core')>(),
  useCore: () => ({ api, events: hub, toast, role: 'user' }),
}));
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
const pack = (id: string): Pack => ({ id, name: id, token: `ch_${id}`, version: 'v1',
  stages: { S1: '확정', S2: '재실행 필요', S3: '미시작', S4: '미시작', S5: '미시작' }, stale: ['canon.md'],
  files: { 'concept.json': { sha256: 'base-sha', mode: 'manual', edited: false },
    'canon.md': { sha256: 'canon-sha', mode: 'semi', edited: true } } });
let files: Map<string, { text: string; sha: string }>;
let fetcher: ReturnType<typeof vi.fn<(path: string, init?: RequestInit) => Promise<Response>>>;
let conflict: boolean;
let failPut: boolean;
let media: ReturnType<typeof mockMatchMedia>;
let conceptJobs: object[];
let detailedPacks: Record<string, JobPack>;
const view = { id: 'test', label: '시험', param: true, load: async () => ({ default: Characters }) };
const menu = { id: 'test', label: '시험', views: [view], mobile: true, icon: null };
function Harness() {
  const [hash, setHash] = useState(location.hash);
  useEffect(() => { const change = () => setHash(location.hash); window.addEventListener('hashchange', change); return () => window.removeEventListener('hashchange', change); }, []);
  const param = hash.split('/')[3];
  const route: Route = { menu, view, param: param ? decodeURIComponent(param) : undefined };
  return <Theme theme={neutralTheme} mode="light"><RouteContext value={route}><Characters /></RouteContext></Theme>;
}
function page() { return render(<Harness />); }
async function navigate(id = 'aaa') {
  await act(async () => { location.hash = `#/characters/list/${id}`; });
  await screen.findByRole('heading', { name: id, level: 1 });
  await userEvent.click(screen.getByRole('tab', { name: '원본' }));
  await screen.findByRole('region', { name: '원본 목록' });
}
async function closeDrawer(name = '원본 편집기') {
  const drawer = screen.queryByRole('dialog', { name });
  if (drawer) await userEvent.click(within(drawer).getByRole('button', { name: /닫기|Close/i }));
}
async function registry() {
  await closeDrawer();
  await act(async () => { location.hash = '#/characters/list'; });
  await userEvent.click(await screen.findByRole('button', { name: '공통 레지스트리' }));
  await screen.findByRole('tab', { name: '_tags.json' });
}
const created = vi.fn();
function conceptPage() { return render(<Theme theme={neutralTheme} mode="light"><ConceptStart onCreated={created} /></Theme>); }
function input() { return screen.getByRole('textbox', { name: '작성값 (초안은 고쳐서 채택 가능)' }); }
function edit(value: string) { fireEvent.change(input(), { target: { value } }); }
async function openSource(path = 'concept.json') {
  await navigate();
  await closeDrawer();
  await userEvent.click(await screen.findByRole('button', { name: path }));
  expect(screen.getByRole('dialog', { name: '원본 편집기' })).toBeVisible();
  await waitFor(() => expect(input()).toHaveValue(path === 'concept.json' ? 'original' : 'canon'));
}
function puts() { return fetcher.mock.calls.filter(([, init]) => init?.method === 'PUT'); }
async function settle() { await act(async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); }); }
beforeEach(() => {
  created.mockClear();
  newPackState.drafts.clear(); newPackState.results.clear(); newPackState.selectedJob = undefined; notifyNewPack();
  editors.clear(); notifyEditors(); history.replaceState(null, '', '#/characters/list'); hub = new EventHub(); conflict = false; failPut = false; conceptJobs = [];
  detailedPacks = { aaa: pack('aaa'), bbb: pack('bbb') };
  files = new Map([
    [sourceUrl('aaa', 'concept.json'), { text: 'original', sha: 'base-sha' }],
    [sourceUrl('aaa', 'canon.md'), { text: 'canon', sha: 'canon-sha' }],
    ['/pack-registry/_tags.json', { text: '{}', sha: 'registry-sha' }],
    ['/pack-registry/_boundary.json', { text: 'boundary', sha: 'boundary-sha' }],
    [sourceUrl('bbb', 'concept.json'), { text: 'bbb original', sha: 'bbb-sha' }],
  ]);
  media = mockMatchMedia(false);
  // jsdom은 TextEncoder만 Node 것을 쓴다. 브라우저처럼 현재 realm의 바이트를 반환한다.
  vi.stubGlobal('TextEncoder', class extends TextEncoder {
    encode(text?: string) { return new Uint8Array(super.encode(text)); }
  });
  fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    if (path === '/packs' && init?.method === 'POST') return json({ id: 'ccc' }, 201);
    if (path === '/packs') return json([pack('aaa'), pack('bbb')]);
    if (path === '/pipeline') return json(['aaa', 'bbb'].map(id => ({
      pack: id, name: id, token: `ch_${id}`, version: 'v1', character: 'partial',
      stale: [], run: null, bake: null, open_bake: null,
    })));
    if (path === '/kiln/profile') return json({ models: [], gpus: [], default_model: '', default_gpu: '' });
    if (path === '/pack-registry/_worlds.json') return json({ worlds: [] });
    if (/^\/packs\/[a-z]+$/.test(path)) return json(detailedPacks[path.split('/')[2]]);
    if (path === '/jobs?limit=1000') return json(conceptJobs);
    if (path === '/jobs/concept-job') return json(conceptJobs[0]);
    if (path === '/jobs/concept-job/outputs/concepts.json') return json([{ token: 'ch_new', concept: { name: '후보' } }]);
    const url = path.split('?')[0];
    if (init?.method === 'PUT') {
      if (failPut) return json({ detail: '저장 실패' }, 500);
      if (conflict) return json({ detail: '원본 변경' }, 409);
      files.set(url, { text: new TextDecoder().decode(init.body as Uint8Array), sha: new Headers(init.headers).get('X-Sha256')! });
      return json({});
    }
    const source = files.get(url);
    return source ? new Response(source.text, { headers: { 'X-Sha256': source.sha } }) : json({ detail: '없음' }, 404);
  });
  vi.stubGlobal('fetch', fetcher);
  api = createApi(() => 'token', () => {});
});
afterEach(() => { cleanup(); media.restore(); vi.unstubAllGlobals(); });

it.each([false, true])('주소의 팩 상세 원본 탭은 조회 실패도 그 자리에서 알린다 (조회 실패=%s)', async fail => {
  if (fail) {
    const originalFetch = fetcher.getMockImplementation()!;
    fetcher.mockImplementation(async (path, init) => path === '/packs/aaa' ? json({ detail: '상세 조회 실패' }, 500) : originalFetch(path, init));
  }
  history.replaceState(null, '', '#/characters/list/aaa'); page();
  expect(await screen.findByRole('heading', { name: 'aaa', level: 1 })).toBeVisible();
  expect(screen.queryByRole('radiogroup', { name: '캐릭터 보기' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('tab', { name: '원본' }));
  const panel = screen.getByRole('tabpanel', { name: '원본' });
  if (fail) expect(await within(panel).findByText(/읽기 실패: 상세 조회 실패/)).toBeVisible();
  else expect(await within(panel).findByRole('region', { name: '원본 목록' })).toBeVisible();
});

it.each([false, true])('감사 접수는 진행 탭·팩·화면 왕복에도 팩별 잠금과 결과를 유지한다 (실패=%s)', async fail => {
  const original = fetcher.getMockImplementation()!;
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let waiting = true;
  const accepted = (id: string) => ({ id: `audit-${id}`, kind: 'factory.audit', state: 'queued',
    params: { pack: id }, created_at: '2026-11-18T00:00:00Z', outputs: [] });
  fetcher.mockImplementation(async (path, init) => {
    if (path === '/jobs' && init?.method === 'POST') {
      const request = JSON.parse(init.body as string);
      if (request.kind === 'factory.audit') {
        if (request.params.pack === 'aaa' && waiting) {
          await gate;
          if (fail) return json({ detail: 'aaa 감사 접수 실패' }, 500);
        }
        return json(accepted(request.params.pack), 201);
      }
    }
    if (path === '/jobs/audit-aaa') return json(accepted('aaa'));
    if (path === '/jobs/audit-bbb') return json(accepted('bbb'));
    return original(path, init);
  });
  const submissions = (id: string) => fetcher.mock.calls.filter(([path, init]) => path === '/jobs' && init?.method === 'POST'
    && JSON.parse(init.body as string).kind === 'factory.audit' && JSON.parse(init.body as string).params.pack === id);
  const auditButton = () => screen.getByRole('button', { name: '감사 실행' });
  try {
    const mounted = page(); await navigate();
    await userEvent.click(auditButton());
    expect(submissions('aaa')).toHaveLength(1);
    expect(auditButton()).toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(screen.getByRole('tab', { name: '진행' }));
    expect(screen.queryByRole('button', { name: '감사 실행' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: '원본' }));
    expect(auditButton()).toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(auditButton()); expect(submissions('aaa')).toHaveLength(1);
    await navigate('bbb');
    expect(auditButton()).not.toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(auditButton());
    await waitFor(() => expect(submissions('bbb')).toHaveLength(1));
    await waitFor(() => expect(auditButton()).not.toHaveAttribute('aria-disabled', 'true'));
    expect(screen.queryByText('aaa 감사 접수 실패')).not.toBeInTheDocument();
    await navigate();
    expect(auditButton()).toHaveAttribute('aria-disabled', 'true');
    mounted.unmount(); page(); await navigate();
    expect(auditButton()).toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(auditButton()); expect(submissions('aaa')).toHaveLength(1);
    await navigate('bbb');
    await act(async () => { waiting = false; release(); }); await settle();
    expect(screen.queryByText('aaa 감사 접수 실패')).not.toBeInTheDocument();
    await navigate();
    await waitFor(() => expect(auditButton()).not.toHaveAttribute('aria-disabled', 'true'));
    if (fail) expect(screen.getByText('aaa 감사 접수 실패')).toBeVisible();
    else expect(screen.queryByText('aaa 감사 접수 실패')).not.toBeInTheDocument();
    expect(submissions('aaa')).toHaveLength(1);
    await userEvent.click(auditButton());
    await waitFor(() => expect(submissions('aaa')).toHaveLength(2));
    await waitFor(() => expect(auditButton()).not.toHaveAttribute('aria-disabled', 'true'));
    expect(screen.queryByText('aaa 감사 접수 실패')).not.toBeInTheDocument();
  } finally {
    await act(async () => { waiting = false; release(); }); await settle();
  }
});

it('상세 조회 실패는 오류 영역의 다시 시도로 주소를 유지하며 복구한다', async () => {
  const original = fetcher.getMockImplementation()!;
  let failed = true;
  fetcher.mockImplementation(async (path, init) => path === '/packs/aaa' && failed
    ? json({ detail: '일시적인 상세 조회 실패' }, 500) : original(path, init));
  history.replaceState(null, '', '#/characters/list/aaa'); page();
  await userEvent.click(await screen.findByRole('tab', { name: '원본' }));
  const panel = screen.getByRole('tabpanel', { name: '원본' });
  expect(await within(panel).findByText(/읽기 실패: 일시적인 상세 조회 실패/)).toBeVisible();
  expect(within(panel).queryByRole('region', { name: '원본 목록' })).not.toBeInTheDocument();
  const reads = () => fetcher.mock.calls.filter(([path]) => path === '/packs/aaa').length;
  expect(reads()).toBe(1);
  failed = false;
  await userEvent.click(within(panel).getByRole('button', { name: '다시 시도' }));
  expect(await within(panel).findByRole('region', { name: '원본 목록' })).toBeVisible();
  expect(reads()).toBe(2);
  expect(location.hash).toBe('#/characters/list/aaa');
  expect(within(panel).queryByText(/읽기 실패: 일시적인 상세 조회 실패/)).not.toBeInTheDocument();
});

it.each(['원본', '레지스트리'])('두 해시 헤더: %s의 GET 기준과 실제 PUT 본문의 SHA-256을 보낸다', async target => {
  page(); await openSource();
  if (target === '레지스트리') {
    await registry();
    await waitFor(() => expect(input()).toHaveValue('{}'));
  }
  edit('abc');
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(puts()).toHaveLength(1));
  const [path, init] = puts()[0];
  expect(path).toBe(target === '원본' ? '/packs/aaa/files/concept.json?mode=manual' : '/pack-registry/_tags.json');
  expect(new Headers(init!.headers).get('X-Base-Sha256')).toBe(target === '원본' ? 'base-sha' : 'registry-sha');
  expect(new Headers(init!.headers).get('X-Sha256')).toBe('ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
  expect(new TextDecoder().decode(init!.body as Uint8Array)).toBe('abc');
  await waitFor(() => expect(screen.queryByText(/미저장/)).not.toBeInTheDocument());
});

it('409는 기준 유지: 최신 원본은 비교만 하고 재저장도 같은 기준을 쓴다', async () => {
  page(); await openSource(); edit('my draft'); conflict = true;
  files.set(sourceUrl('aaa', 'concept.json'), { text: 'server changed', sha: 'new-sha' });
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  expect(await screen.findByRole('textbox', { name: '현재 원본 (읽기 전용)' })).toHaveValue('server changed');
  expect(input()).toHaveValue('my draft');
  expect(input()).toHaveAttribute('aria-invalid', 'true');
  expect(within(screen.getByRole('dialog', { name: '원본 편집기' })).getByText(/충돌: 작성값을 복사/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(puts()).toHaveLength(2));
  expect(puts().map(([, init]) => new Headers(init!.headers).get('X-Base-Sha256'))).toEqual(['base-sha', 'base-sha']);
});

it.each(['pack', 'hello', 'resync'])('이벤트가 작성값을 안 덮음: %s 뒤 변경 표시와 비교만 갱신한다', async type => {
  page(); await openSource(); edit('unsaved'); input().focus();
  files.set(sourceUrl('aaa', 'concept.json'), { text: 'changed', sha: 'changed-sha' });
  act(() => hub.emit({ type, id: 'aaa' }));
  expect(await screen.findByText(/서버 원본 변경됨/)).toBeVisible();
  expect(input()).toHaveValue('unsaved'); expect(input()).toHaveFocus();
  expect(screen.getByRole('textbox', { name: '현재 원본 (읽기 전용)' })).toHaveValue('changed');
});

it('버리기는 확인 뒤: 취소는 요청하지 않고 확인하면 최신 GET 기준으로 바뀐다', async () => {
  page(); await openSource(); edit('unsaved');
  files.set(sourceUrl('aaa', 'concept.json'), { text: 'latest', sha: 'latest-sha' });
  const before = fetcher.mock.calls.filter(([path]) => path === sourceUrl('aaa', 'concept.json')).length;
  await userEvent.click(screen.getByRole('button', { name: '최신 원본 다시 읽기' }));
  const dialog = screen.getByRole('dialog', { name: '작성값 버리고 다시 읽기' });
  expect(within(dialog).getByRole('button', { name: '취소' })).toHaveFocus();
  expect(fetcher.mock.calls.filter(([path]) => path === sourceUrl('aaa', 'concept.json'))).toHaveLength(before);
  await userEvent.click(within(dialog).getByRole('button', { name: '취소' }));
  expect(input()).toHaveValue('unsaved');
  await userEvent.click(screen.getByRole('button', { name: '최신 원본 다시 읽기' }));
  await userEvent.click(within(screen.getByRole('dialog', { name: '작성값 버리고 다시 읽기' })).getByRole('button', { name: '작성값 버리고 다시 읽기' }));
  await waitFor(() => expect(input()).toHaveValue('latest'));
  edit('saved'); await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(puts()).toHaveLength(1));
  expect(new Headers(puts()[0][1]!.headers).get('X-Base-Sha256')).toBe('latest-sha');
});

it.each([
  ['', 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'],
  ['abc', 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'],
  ['abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq', '248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1'],
  ['안녕', 'e8f817f346d1d411cc59d5bdda64fab3763890e1f0f8f4c15805cf78874d68bf'],
])('JS SHA-256: Web Crypto 없이 알려진 입력 %s을 해시한다', async (text, expected) => {
  vi.stubGlobal('crypto', {});
  expect(await sha256(new TextEncoder().encode(text))).toBe(expected);
});

it('팩·원본·레지스트리별 작성값을 전환과 화면 재진입 뒤에도 보존한다', async () => {
  let view = page(); await openSource(); edit('concept draft');
  await closeDrawer();
  await userEvent.click(screen.getByRole('button', { name: 'canon.md' }));
  await waitFor(() => expect(input()).toHaveValue('canon')); edit('canon draft');
  await registry();
  await waitFor(() => expect(input()).toHaveValue('{}')); edit('registry draft');
  files.set('/pack-registry/_tags.json', { text: '{"axes":{}}', sha: 'new-registry' });
  act(() => hub.emit({ type: 'registry', name: '_tags.json' }));
  expect(await screen.findByText(/서버 원본 변경됨/)).toBeVisible();
  expect(input()).toHaveValue('registry draft');
  await closeDrawer('공통 레지스트리');
  await navigate('bbb');
  expect(screen.queryByRole('textbox', { name: '작성값 (초안은 고쳐서 채택 가능)' })).not.toBeInTheDocument();
  await navigate('aaa');
  await userEvent.click(await screen.findByRole('button', { name: 'concept.json' }));
  await waitFor(() => expect(input()).toHaveValue('concept draft'));
  view.unmount(); view = page(); await navigate();
  await userEvent.click(await screen.findByRole('button', { name: 'canon.md' }));
  await waitFor(() => expect(input()).toHaveValue('canon draft'));
});

it('원본 표는 서버 단계·모드·수정됨·상태를 표시하고 selection 경로를 검증한다', async () => {
  page(); await navigate();
  const list = await screen.findByRole('region', { name: '원본 목록' });
  const row = within(list).getByRole('button', { name: 'canon.md' }).closest('tr')!;
  expect(within(row).getByText('semi')).toBeVisible();
  expect(within(row).getByText('수정됨')).toBeVisible();
  expect(within(row).getByText('재실행 필요')).toBeVisible();
  expect(within(list).getAllByRole('row')).toHaveLength(9);
  expect(within(list).getAllByRole('columnheader').map(cell => cell.textContent)).toEqual(['원본', '모드', '수정됨', '상태']);
  const selection = screen.getByRole('textbox', { name: '추가 선정 원본 경로' });
  fireEvent.change(selection, { target: { value: 'identity/../selection.json' } });
  const before = fetcher.mock.calls.length;
  await userEvent.click(screen.getByRole('button', { name: '선정 원본 열기' }));
  expect(selection).toHaveAttribute('aria-invalid', 'true'); expect(fetcher).toHaveBeenCalledTimes(before);
  fireEvent.change(selection, { target: { value: 'identity/style_1/selection.json' } });
  await userEvent.click(screen.getByRole('button', { name: '선정 원본 열기' }));
  await waitFor(() => expect(input()).toHaveValue(''));
  edit('{}'); await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(puts()).toHaveLength(1));
  expect(puts()[0][0]).toBe('/packs/aaa/files/identity/style_1/selection.json?mode=manual');
  expect(new Headers(puts()[0][1]!.headers).get('X-Base-Sha256')).toBe('');
});

it('수동 팩과 수정한 컨셉 후보는 기존 POST 형식으로 만든다', async () => {
  conceptJobs = [{ id: 'concept-job', kind: 'factory.generate', state: 'succeeded', params: { target: 'concept' }, conditions: { mode: 'semi' } }];
  conceptPage();
  const concept = screen.getByRole('textbox', { name: '컨셉 JSON (name·identity·place·seeds 2~3개)' });
  fireEvent.change(concept, { target: { value: '{bad' } });
  await userEvent.click(screen.getByRole('button', { name: '수동 팩 만들기' }));
  expect(concept).toHaveAttribute('aria-invalid', 'true');
  expect(fetcher.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0);
  fireEvent.change(concept, { target: { value: '{"name":"수동"}' } });
  fireEvent.change(screen.getByRole('textbox', { name: '토큰 (ch_ + 이름에서 도출한 3~6자)' }), { target: { value: ' ch_manual ' } });
  await userEvent.click(screen.getByRole('button', { name: '수동 팩 만들기' }));
  await userEvent.click(await screen.findByRole('button', { name: 'concept-job · 컨셉 후보 보기' }));
  fireEvent.change(await screen.findByRole('textbox', { name: '컨셉 후보 (수정 가능)' }), { target: { value: '{"name":"수정 후보"}' } });
  fireEvent.change(screen.getByRole('textbox', { name: '토큰' }), { target: { value: 'ch_edit' } });
  await userEvent.click(screen.getByRole('button', { name: '이 후보로 새 팩 만들기' }));
  await waitFor(() => expect(fetcher.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(2));
  const bodies = fetcher.mock.calls.filter(([, init]) => init?.method === 'POST').map(([, init]) => JSON.parse(init!.body as string));
  expect(bodies).toEqual([{ concept: { name: '수동' }, token: 'ch_manual' },
    { concept: { name: '수정 후보' }, token: 'ch_edit', mode: 'semi', from_job: 'concept-job' }]);
  expect(created.mock.calls).toEqual([['ccc'], ['ccc']]);
});

it('새 팩 수동 작성값은 대화상자를 떠나 재진입해도 보존한다', async () => {
  const view = conceptPage();
  const conceptLabel = '컨셉 JSON (name·identity·place·seeds 2~3개)';
  const tokenLabel = '토큰 (ch_ + 이름에서 도출한 3~6자)';
  fireEvent.change(screen.getByRole('textbox', { name: conceptLabel }), { target: { value: '{"name":"왕복 중"}' } });
  fireEvent.change(screen.getByRole('textbox', { name: tokenLabel }), { target: { value: 'ch_keep' } });
  view.unmount(); conceptPage();
  expect(screen.getByRole('textbox', { name: conceptLabel })).toHaveValue('{"name":"왕복 중"}');
  expect(screen.getByRole('textbox', { name: tokenLabel })).toHaveValue('ch_keep');
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(fetcher.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0);
});

it('새 팩 후보 선택과 수정값은 대화상자를 떠나 재진입해도 보존한다', async () => {
  conceptJobs = [{ id: 'concept-job', kind: 'factory.generate', state: 'succeeded', params: { target: 'concept' }, conditions: { mode: 'semi' } }];
  const view = conceptPage();
  await userEvent.click(await screen.findByRole('button', { name: 'concept-job · 컨셉 후보 보기' }));
  fireEvent.change(await screen.findByRole('textbox', { name: '컨셉 후보 (수정 가능)' }), { target: { value: '{"name":"수정 보관"}' } });
  fireEvent.change(screen.getByRole('textbox', { name: '토큰' }), { target: { value: 'ch_keep' } });
  view.unmount(); conceptPage();
  expect(await screen.findByRole('button', { name: 'concept-job · 컨셉 후보 보기' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('textbox', { name: '컨셉 후보 (수정 가능)' })).toHaveValue('{"name":"수정 보관"}');
  expect(screen.getByRole('textbox', { name: '토큰' })).toHaveValue('ch_keep');
  await userEvent.click(screen.getByRole('button', { name: '이 후보로 새 팩 만들기' }));
  const posts = fetcher.mock.calls.filter(([, init]) => init?.method === 'POST');
  expect(posts).toHaveLength(1);
  expect(JSON.parse(posts[0][1]!.body as string)).toEqual({ concept: { name: '수정 보관' }, token: 'ch_keep', mode: 'semi', from_job: 'concept-job' });
});

it('새 팩 후보 작성값은 작업·후보별로 분리해 전환 뒤 복원한다', async () => {
  const candidates = [{ concept: { name: '하나' }, token: 'ch_one' }, { concept: { name: '둘' }, token: 'ch_two' }];
  const show = (job: string) => <Theme theme={neutralTheme} mode="light"><ConceptCandidates job={job} candidates={candidates} onCreated={() => {}} /></Theme>;
  const view = render(show('first-job'));
  fireEvent.change(screen.getAllByRole('textbox', { name: '컨셉 후보 (수정 가능)' })[0], { target: { value: '{"name":"첫 수정"}' } });
  fireEvent.change(screen.getAllByRole('textbox', { name: '토큰' })[1], { target: { value: 'ch_second' } });
  view.rerender(show('second-job'));
  expect(screen.getAllByRole('textbox', { name: '컨셉 후보 (수정 가능)' })[0]).toHaveValue(JSON.stringify({ name: '하나' }, null, 2));
  fireEvent.change(screen.getAllByRole('textbox', { name: '토큰' })[0], { target: { value: 'ch_other' } });
  view.rerender(show('first-job'));
  expect(screen.getAllByRole('textbox', { name: '컨셉 후보 (수정 가능)' })[0]).toHaveValue('{"name":"첫 수정"}');
  expect(screen.getAllByRole('textbox', { name: '토큰' }).map(element => (element as HTMLInputElement).value)).toEqual(['ch_one', 'ch_second']);
});

it('새 팩 접수 중 재진입은 전송 잠금과 실패 작성값을 같은 폼에 유지한다', async () => {
  const originalFetch = fetcher.getMockImplementation()!;
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  fetcher.mockImplementation(async (path, init) => {
    if (path === '/packs' && init?.method === 'POST') { await gate; return json({ detail: '새 팩 접수 실패' }, 500); }
    return originalFetch(path, init);
  });
  const view = conceptPage();
  const conceptLabel = '컨셉 JSON (name·identity·place·seeds 2~3개)';
  const tokenLabel = '토큰 (ch_ + 이름에서 도출한 3~6자)';
  fireEvent.change(screen.getByRole('textbox', { name: conceptLabel }), { target: { value: '{"name":"접수 중"}' } });
  fireEvent.change(screen.getByRole('textbox', { name: tokenLabel }), { target: { value: 'ch_wait' } });
  await userEvent.click(screen.getByRole('button', { name: '수동 팩 만들기' }));
  view.unmount(); conceptPage();
  expect(screen.getByRole('textbox', { name: conceptLabel })).toHaveValue('{"name":"접수 중"}');
  expect(screen.getByRole('textbox', { name: conceptLabel })).toHaveAttribute('aria-disabled', 'true');
  await userEvent.click(screen.getByRole('button', { name: '수동 팩 만들기' }));
  expect(fetcher.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1);
  await act(async () => release());
  expect(screen.getByRole('textbox', { name: tokenLabel })).toHaveValue('ch_wait');
  expect(screen.getByRole('textbox', { name: tokenLabel })).toHaveAttribute('aria-invalid', 'true');
  // 두 칸의 상태 문구만 센다. 디자인 시스템의 공용 알림 영역(aria-live)은 타이머로 같은 문구를 읽어 줄 수 있다.
  expect(screen.getAllByText('새 팩 접수 실패').filter(element => !element.closest('[aria-live]'))).toHaveLength(2);
  expect(screen.getByRole('textbox', { name: conceptLabel })).not.toHaveAttribute('aria-disabled', 'true');
});

it('새 팩 후보를 읽는 중 재진입해도 선택과 요청 결과를 유지한다', async () => {
  conceptJobs = [{ id: 'concept-job', kind: 'factory.generate', state: 'succeeded', params: { target: 'concept' }, conditions: { mode: 'semi' } }];
  const originalFetch = fetcher.getMockImplementation()!;
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const path = '/jobs/concept-job/outputs/concepts.json';
  fetcher.mockImplementation(async (url, init) => { if (url === path) await gate; return originalFetch(url, init); });
  const view = conceptPage();
  await userEvent.click(await screen.findByRole('button', { name: 'concept-job · 컨셉 후보 보기' }));
  view.unmount(); conceptPage();
  await userEvent.click(await screen.findByRole('button', { name: 'concept-job · 컨셉 후보 보기' }));
  expect(fetcher.mock.calls.filter(([url]) => url === path)).toHaveLength(1);
  expect(screen.getByRole('progressbar', { name: 'concept-job 결과 읽는 중…' })).toBeVisible();
  await act(async () => release());
  expect(await screen.findByRole('textbox', { name: '컨셉 후보 (수정 가능)' })).toHaveValue(JSON.stringify({ name: '후보' }, null, 2));
  expect(screen.getByRole('button', { name: 'concept-job · 컨셉 후보 보기' })).toHaveAttribute('aria-pressed', 'true');
});

it('저장 실패는 작성값 아래에 남고 재시도로 복구한다', async () => {
  page(); await openSource(); edit('keep me'); failPut = true;
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  expect(await within(screen.getByRole('dialog', { name: '원본 편집기' })).findByText('저장 실패')).toBeVisible();
  expect(input()).toHaveValue('keep me'); expect(input()).toHaveAttribute('aria-invalid', 'true');
  failPut = false; await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(puts()).toHaveLength(2));
  await waitFor(() => expect(screen.queryByText(/미저장/)).not.toBeInTheDocument());
  expect(input()).not.toHaveAttribute('aria-invalid', 'true');
  expect(within(screen.getByRole('dialog', { name: '원본 편집기' })).queryByText('저장 실패')).not.toBeInTheDocument();
});

it('저장 중 새 편집·다른 대상 전환은 성공 응답으로 지워지지 않는다', async () => {
  page(); await openSource(); edit('sent');
  const originalFetch = fetcher.getMockImplementation()!;
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  fetcher.mockImplementation(async (path, init) => { if (init?.method === 'PUT') await gate; return originalFetch(path, init); });
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(puts()).toHaveLength(1));
  edit('new edit');
  await registry();
  await waitFor(() => expect(input()).toHaveValue('{}')); edit('registry edit');
  await act(async () => release()); await settle();
  expect(input()).toHaveValue('registry edit');
  await closeDrawer('공통 레지스트리'); await navigate();
  await userEvent.click(screen.getByRole('button', { name: 'concept.json' }));
  await waitFor(() => expect(input()).toHaveValue('new edit'));
  expect(screen.getByText(/미저장/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(puts()).toHaveLength(2));
  expect(new Headers(puts()[1][1]!.headers).get('X-Base-Sha256')).toBe(await sha256(new TextEncoder().encode('sent')));
});

it('초안 다시 읽기는 확인 뒤 수동 편집기로 이동하고 초안은 보관한다', async () => {
  const draft = getEditor(sourceUrl('aaa', 'concept.json'), 'concept.json', { job: 'draft-job', text: 'draft text' });
  const open = vi.fn();
  render(<Theme theme={neutralTheme} mode="light"><PackEditor packId="aaa" editor={draft} onOpenEditor={open} /></Theme>);
  await waitFor(() => expect(input()).toHaveValue('draft text'));
  await waitFor(() => expect(input()).not.toHaveAttribute('aria-disabled', 'true'));
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(puts()).toHaveLength(1));
  expect(puts()[0][0]).toBe('/packs/aaa/files/concept.json?mode=semi&from_job=draft-job');
  edit('draft retained');
  await userEvent.click(screen.getByRole('button', { name: '최신 원본 다시 읽기' }));
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: '작성값 버리고 다시 읽기' }));
  await waitFor(() => expect(open).toHaveBeenCalledWith(sourceUrl('aaa', 'concept.json'), 'concept.json'));
  expect(draft.text).toBe('draft retained'); expect(draft.dirty).toBe(true);
  expect(getEditor(sourceUrl('aaa', 'concept.json'), 'concept.json').fromJob).toBeUndefined();
});

it('초기 원본 읽기 중 이벤트는 읽기가 끝난 뒤 보충 관찰한다', async () => {
  page(); await navigate();
  const originalFetch = fetcher.getMockImplementation()!;
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let intercepted = false;
  fetcher.mockImplementation(async (path, init) => {
    const response = await originalFetch(path, init);
    if (path === sourceUrl('aaa', 'concept.json') && !intercepted) { intercepted = true; await gate; }
    return response;
  });
  await userEvent.click(await screen.findByRole('button', { name: 'concept.json' }));
  await waitFor(() => expect(intercepted).toBe(true));
  files.set(sourceUrl('aaa', 'concept.json'), { text: 'newer', sha: 'newer-sha' });
  act(() => hub.emit({ type: 'pack', id: 'aaa' })); await settle();
  await act(async () => release());
  expect(await screen.findByText(/서버 원본 변경됨/)).toBeVisible();
  expect(input()).toHaveValue('original');
  expect(screen.getByRole('textbox', { name: '현재 원본 (읽기 전용)' })).toHaveValue('newer');
});

it.each([false, true])('늦은 이벤트 읽기가 저장 뒤 기준이나 비교를 되돌리지 않는다 (읽기 실패=%s)', async failRead => {
  page(); await openSource(); edit('new text');
  const originalFetch = fetcher.getMockImplementation()!;
  let release!: () => void, releaseFollowup!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const followup = new Promise<void>(resolve => { releaseFollowup = resolve; });
  let reads = 0;
  fetcher.mockImplementation(async (path, init) => {
    const response = await originalFetch(path, init);
    if (path === sourceUrl('aaa', 'concept.json')) {
      reads++;
      if (reads === 1) { await gate; if (failRead) throw new Error('늦은 읽기 실패'); }
      else await followup;
    }
    return response;
  });
  act(() => hub.emit({ type: 'pack', id: 'aaa' }));
  await waitFor(() => expect(reads).toBe(1));
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(puts()).toHaveLength(1));
  await waitFor(() => expect(screen.queryByText(/미저장/)).not.toBeInTheDocument());
  await act(async () => release());
  await waitFor(() => expect(reads).toBe(2));
  // 보충 읽기가 잘못된 중간 표시를 고치기 전에 검사한다.
  expect(input()).toHaveValue('new text');
  expect(screen.queryByText(/서버 원본 변경됨/)).not.toBeInTheDocument();
  expect(within(screen.getByRole('dialog', { name: '원본 편집기' })).queryByText('늦은 읽기 실패')).not.toBeInTheDocument();
  expect(screen.queryByRole('textbox', { name: '현재 원본 (읽기 전용)' })).not.toBeInTheDocument();
  await act(async () => releaseFollowup()); await settle();
});

it('열린 원본 편집기는 주소의 팩이 바뀌면 닫히고 다른 팩 작성값을 보이지 않는다', async () => {
  page(); await openSource(); edit('aaa 미저장');
  await navigate('bbb');
  expect(location.hash).toBe('#/characters/list/bbb');
  expect(screen.queryByRole('dialog', { name: '원본 편집기' })).not.toBeInTheDocument();
  expect(screen.queryByDisplayValue('aaa 미저장')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'concept.json' }));
  await waitFor(() => expect(input()).toHaveValue('bbb original'));
  await navigate();
  await userEvent.click(screen.getByRole('button', { name: 'concept.json' }));
  await waitFor(() => expect(input()).toHaveValue('aaa 미저장'));
});

it('공통 레지스트리 서랍의 두 탭은 편집값을 파일별로 보존하고 저장한다', async () => {
  page(); await registry();
  const drawer = screen.getByRole('dialog', { name: '공통 레지스트리' });
  expect(within(drawer).getAllByRole('tab')).toHaveLength(2);
  expect(within(drawer).getByRole('tab', { name: '_tags.json' })).toHaveAttribute('aria-selected', 'true');
  expect(within(drawer).getByRole('tab', { name: '_boundary.json' })).toHaveAttribute('aria-selected', 'false');
  await waitFor(() => expect(input()).toHaveValue('{}')); edit('tags draft');
  await userEvent.click(within(drawer).getByRole('tab', { name: '_boundary.json' }));
  await waitFor(() => expect(input()).toHaveValue('boundary')); edit('boundary draft');
  await userEvent.click(within(drawer).getByRole('tab', { name: '_tags.json' }));
  await waitFor(() => expect(input()).toHaveValue('tags draft'));
  await closeDrawer('공통 레지스트리'); await registry();
  await waitFor(() => expect(input()).toHaveValue('tags draft'));
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitFor(() => expect(puts()).toHaveLength(1));
  expect(puts()[0][0]).toBe('/pack-registry/_tags.json');
});

it.each(['작업 기록', '학습'])('주소가 바뀌면 %s 탭은 그 팩의 기록·런·감사만 보이고 늦은 결과가 새지 않는다', async tab => {
  conceptJobs = ['aaa', 'bbb'].map(id => ({ id: `${id}-job`, kind: 'factory.generate', state: 'succeeded',
    params: { pack: id, target: 'canon', mode: 'auto' }, created_at: '2026-11-18T00:00:00Z', outputs: [{ name: 'canon.md' }] }));
  for (const id of ['aaa', 'bbb']) {
    detailedPacks[id].runs = [{ run: `${id}-run`, job: `${id}-bake`, model: `${id}-model`, gpu: 'A100',
      at: '2026-11-18T00:00:00Z', pack_version: `${id}-version`, dataset_version: `${id}-dataset`, verified: true, pass: true }];
    detailedPacks[id].last_audit = { job: `${id}-audit`, pack_version: `${id}-audit-version`, ok: true };
  }
  const original = fetcher.getMockImplementation()!;
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  fetcher.mockImplementation(async (path, init) => {
    if (path === '/jobs/aaa-job/outputs/canon.md' || path === '/jobs/aaa-bake/outputs/report.md') {
      await gate; return new Response('aaa 전용 결과');
    }
    if (path.endsWith('/outputs/audit.json')) {
      const id = path.includes('aaa-audit') ? 'aaa' : 'bbb';
      return json({ pack_version: `${id}-audit-version`, ok: true, cells: {}, errors: [`${id} 감사 오류`], warnings: [] });
    }
    return original(path, init);
  });
  page(); await navigate();
  await userEvent.click(screen.getByRole('tab', { name: tab }));
  if (tab === '작업 기록') {
    expect(await screen.findByText(/aaa-job ·/)).toBeVisible();
    expect(screen.queryByText(/bbb-job ·/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '결과·초안 보기' }));
  } else {
    expect(await screen.findByText('aaa-model')).toBeVisible();
    expect(await screen.findByText('aaa 감사 오류')).toBeVisible();
    expect(screen.queryByText('bbb-model')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '리포트 보기' }));
  }
  await waitFor(() => expect(fetcher.mock.calls.some(([path]) => path === (tab === '작업 기록'
    ? '/jobs/aaa-job/outputs/canon.md' : '/jobs/aaa-bake/outputs/report.md'))).toBe(true));
  await navigate('bbb');
  await userEvent.click(screen.getByRole('tab', { name: tab }));
  await act(async () => release()); await settle();
  expect(screen.queryByText('aaa 전용 결과')).not.toBeInTheDocument();
  expect(screen.queryByText('aaa 감사 오류')).not.toBeInTheDocument();
  expect(screen.queryByText('aaa-model')).not.toBeInTheDocument();
  expect(screen.queryByText(/aaa-job ·/)).not.toBeInTheDocument();
  if (tab === '작업 기록') expect(await screen.findByText(/bbb-job ·/)).toBeVisible();
  else {
    expect(await screen.findByText('bbb-model')).toBeVisible();
    expect(await screen.findByText('bbb 감사 오류')).toBeVisible();
  }
});

it('미저장 작성값의 닫기 보호는 캐릭터 상세를 떠나도 유지한다', async () => {
  const view = page(); await openSource(); edit('keep'); view.unmount();
  const event = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(event); expect(event.defaultPrevented).toBe(true);
});

it('GET에 기준 해시가 없으면 임의 빈 기준으로 저장하지 않는다', async () => {
  const originalFetch = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => path === sourceUrl('aaa', 'concept.json')
    ? new Response('no hash') : originalFetch(path, init));
  page(); await navigate();
  await userEvent.click(await screen.findByRole('button', { name: 'concept.json' }));
  expect(await within(screen.getByRole('dialog', { name: '원본 편집기' })).findByText('X-Sha256 헤더가 없습니다')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  expect(puts()).toHaveLength(0);
});
