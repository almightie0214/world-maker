import { useCallback, useState } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { createApi, EventHub, useResource, type Api } from '../../../../core';
import { Button } from '@astryxdesign/core/Button';
import { Heading } from '@astryxdesign/core/Heading';
import { mockMatchMedia } from '../../../../test/matchMedia';
import FactoryJobs from '../FactoryJobs';
import { Generate } from './Generate';
import { Kiln } from './Kiln';
import { PackEditor, type OpenEditor } from '../PackEditor';
import { ConceptStart } from '../ConceptStart';
import { NoPackJobs } from '../NoPackJobs';
import { sourceUrl } from '../factoryState';
import { editors, getEditor, type Editor } from '../editors';
import type { JobPack, Run } from './Kiln';
import type { FactoryJob } from './history';
import { jobStepLabel, type Job } from '../../../../jobs/types';

let api: Api;
let hub: EventHub;
let role = 'user';
const toast = vi.fn();
vi.mock('../../../../core', async original => ({ ...await original<typeof import('../../../../core')>(), useCore: () => ({ api, events: hub, toast, role }) }));
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
const makePack = (id: string): JobPack => ({ id, name: id, token: `ch_${id}`, version: 'v1', stages: { S5: '미시작' }, stale: [], files: {}, runs: [] });
const makeJob = (id: string, kind = 'factory.generate', params: Record<string, unknown> = { pack: 'aaa', target: 'canon', mode: 'semi' }): FactoryJob => ({ id, kind, params, state: 'queued', created_at: '2026-11-16T00:00:00Z', outputs: [] });
const makeRun = (verified?: boolean, pass?: boolean | null): Run => ({ run: 'run-a', job: 'bake', at: '2026-11-16T00:00:00Z', model: 'model-a', gpu: 'T4', pack_version: 'v1', dataset_version: 'ds-hash-1', verified, pass });
let packs: Record<string, JobPack>;
let jobs: FactoryJob[];
const status = (id: string) => jobStepLabel(jobs.find(job => job.id === id)! as Job);
let fetcher: ReturnType<typeof vi.fn<(path: string, init?: RequestInit) => Promise<Response>>>;
let media: ReturnType<typeof mockMatchMedia>;
// 주소 해석은 부모 화면 시험이 맡는다. 이 fixture는 받은 id가 바뀌는 부품 수명만 재현한다.
let fixtureId = 'aaa';
function WorkspaceFixture() {
  const [id, setId] = useState(fixtureId);
  const [editor, setEditor] = useState<{ id: string; value: Editor }>();
  const loadPacks = useCallback(() => api<JobPack[]>('/packs'), []);
  const packList = useResource('test:packs', loadPacks, ['pack', 'registry'], hub);
  const loadPack = useCallback(() => api<JobPack>(`/packs/${id}`), [id]);
  const detail = useResource(`test:pack:${id}`, loadPack, ['pack', 'registry'], hub);
  const pack = detail.data?.id === id ? detail.data : null;
  const openEditor: OpenEditor = (url, path, draft) => setEditor({ id, value: getEditor(url, path, draft) });
  const submit = async (kind: string, params: Record<string, unknown>) => {
    const job = await api<FactoryJob>('/jobs', { method: 'POST', body: { kind, params } });
    hub.emit({ type: 'job', id: job.id });
  };
  return <>
    {packList.data?.map(item => <Button key={item.id} label={`${item.name} · ${item.token}`} onClick={() => { fixtureId = item.id; setId(item.id); }} />)}
    <Heading level={2}>{pack ? `${pack.name} · ${pack.token} · ${pack.version}` : id}</Heading>
    <Button label="canon.md" onClick={() => openEditor(sourceUrl(id, 'canon.md'), 'canon.md')} />
    <PackEditor packId={id} key={editor?.value.key ?? 'none'} editor={editor?.id === id ? editor.value : undefined} onOpenEditor={openEditor} />
    <Generate id={id} submit={submit} />
    <Kiln id={id} pack={pack} submit={submit} />
    <FactoryJobs id={id} section="history" pack={pack} openEditor={openEditor} refreshPack={detail.refresh} refreshPacks={packList.refresh} />
  </>;
}
function page() { return render(<Theme theme={neutralTheme} mode="light"><WorkspaceFixture /></Theme>); }
function posts() { return fetcher.mock.calls.filter(([, init]) => init?.method === 'POST'); }
function bodies() { return posts().filter(([path]) => path === '/jobs').map(([, init]) => JSON.parse(init!.body as string)); }
function reads(path: string) { return fetcher.mock.calls.filter(([url, init]) => url === path && !init?.method).length; }
async function settle() { await act(async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); }); }
async function choose(id = 'aaa') { await userEvent.click(await screen.findByRole('button', { name: `${id} · ch_${id}` })); await screen.findByRole('heading', { name: new RegExp(`${id} · ch_${id} · v1`) }); }
async function select(label: string, option: string) {
  await userEvent.click(screen.getByRole('combobox', { name: label }));
  await userEvent.click(await screen.findByRole('option', { name: option }));
}
beforeEach(() => {
  fixtureId = 'aaa'; editors.clear(); hub = new EventHub(); role = 'user'; toast.mockClear();
  packs = { aaa: makePack('aaa'), bbb: makePack('bbb') }; jobs = [];
  media = mockMatchMedia(false);
  fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    if (path === '/packs') return json(Object.values(packs));
    if (packs[path.slice('/packs/'.length)] && path.startsWith('/packs/')) return json(packs[path.slice('/packs/'.length)]);
    if (path === '/kiln/profile') return json({ models: ['model-a', 'model-b'], gpus: ['T4', 'A100'], default_model: 'model-a', default_gpu: 'T4' });
    if (path === '/prompt-models') return json([{ name: 'judge-a', note: null, judge: true }, { name: 'text-only', note: null, judge: false }, { name: 'unavailable', note: '키 없음', judge: true }]);
    if (path === '/jobs?limit=1000') return json(jobs);
    if (path === '/jobs' && init?.method === 'POST') {
      const request = JSON.parse(init.body as string); const job = makeJob(`new-${posts().length}`, request.kind, request.params); jobs.push(job); return json(job, 201);
    }
    if (path.endsWith('/cancel')) return json({});
    const job = jobs.find(job => path === `/jobs/${job.id}`); if (job) return json(job);
    if (path.endsWith('/outputs/report.md')) return new Response('# 이름 테스트\n\n이름 테스트 리포트');
    if (path.endsWith('/outputs/audit.json')) return json({ pack_version: 'v1', ok: false, cells: { A: { '시연': { got: 1, want: 2 } } }, errors: ['항목 부족'], warnings: ['경계 확인'] });
    if (path.endsWith('/outputs/canon.md')) return new Response('생성한 정본');
    if (path.endsWith('/files/canon.md')) return new Response('현재 정본', { headers: { 'X-Sha256': 'base' } });
    return json({ detail: '없음' }, 404);
  });
  vi.stubGlobal('fetch', fetcher); api = createApi(() => 'token', () => {});
});
afterEach(() => { cleanup(); media.restore(); vi.unstubAllGlobals(); });

it('굽기 버튼 조건: S5 확정과 읽은 프로필이 필요하며 고른 모델·GPU로 접수한다', async () => {
  page(); await choose(); await settle();
  const button = screen.getByRole('button', { name: '학습 접수' });
  expect(button).toHaveAttribute('aria-disabled', 'true'); await userEvent.click(button); expect(bodies()).toEqual([]);
  packs.aaa.stages.S5 = '확정'; act(() => hub.emit({ type: 'pack', id: 'aaa' }));
  await waitFor(() => expect(button).not.toHaveAttribute('aria-disabled', 'true'));
  await select('모델', 'model-b'); await select('GPU', 'A100');
  expect(screen.getByText('접수하면 확인 없이 바로 실행되고 CU가 나갑니다.')).toBeVisible();
  await userEvent.click(button);
  await waitFor(() => expect(bodies()).toEqual([{ kind: 'kiln.bake', params: { pack: 'aaa', model: 'model-b', gpu: 'A100' } }]));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  packs.aaa.stages.S5 = '재실행 필요'; act(() => hub.emit({ type: 'registry', name: '_tags.json' }));
  await waitFor(() => expect(button).toHaveAttribute('aria-disabled', 'true'));
});

it.each([[false, true, '판정 없음'], [undefined, true, '판정 없음'], [true, null, '판정 없음'], [true, undefined, '판정 없음'], [true, true, '합격'], [true, false, '불합격']] as const)(
  '판정 문구: verified=%s pass=%s는 제목과 런 표에서 %s', async (verified, pass, verdict) => {
    packs.aaa.last_run = makeRun(verified, pass); packs.aaa.runs = [packs.aaa.last_run];
    page(); await choose();
    const heading = screen.getByRole('heading', { name: new RegExp(`학습 마지막 이름 테스트 · ${verdict}`) });
    expect(within(heading).getByText(`마지막 이름 테스트 · ${verdict}`)).toBeVisible();
    const table = screen.getByRole('region', { name: '학습 런 목록' });
    expect(within(table).getByText(verdict)).toBeVisible();
    expect(within(table).getAllByRole('row')).toHaveLength(2);
    expect(within(table).getAllByRole('columnheader')).toHaveLength(7);
    await userEvent.click(within(table).getByRole('button', { name: '리포트 보기' }));
    expect(await screen.findByText('이름 테스트 리포트')).toBeVisible();
    expect(reads('/packs/aaa/runs/run-a/report')).toBe(1);
    expect(reads('/jobs/bake/outputs/report.md')).toBe(1);
    expect(within(screen.getByRole('region', { name: '학습 리포트' })).getByRole('heading', { name: '이름 테스트' })).toBeVisible();
    await choose('bbb'); expect(screen.queryByText(/마지막 이름 테스트/)).not.toBeInTheDocument();
    packs.bbb.last_run = makeRun(true, false); act(() => hub.emit({ type: 'pack', id: 'bbb' }));
    expect(await screen.findByText('마지막 이름 테스트 · 불합격')).toBeVisible();
  });

it('다시 굽기: 실패한 작업 params를 현재 선택값이 아닌 원래 값 그대로 접수한다', async () => {
  const failed = makeJob('failed-bake', 'kiln.bake', { pack: 'aaa', model: 'old-model', gpu: 'old-gpu', resume: 'older-run' }); failed.state = 'failed'; jobs = [failed];
  page(); await choose(); await userEvent.click(await screen.findByRole('button', { name: '같은 조건으로 다시 학습' }));
  await waitFor(() => expect(bodies()).toEqual([{ kind: 'kiln.bake', params: failed.params }]));
});

it('기록 갱신: job 이벤트는 해당 작업만 읽고 관련 감사·학습만 팩을 갱신한다', async () => {
  jobs = [makeJob('one'), makeJob('two')]; page(); await choose(); await settle();
  const list = reads('/jobs?limit=1000'), detail = reads('/packs/aaa'), packList = reads('/packs');
  jobs[0].state = 'succeeded'; act(() => hub.emit({ type: 'job', id: 'one' })); await settle();
  expect(reads('/jobs/one')).toBeGreaterThan(0); expect(reads('/jobs/two')).toBe(0);
  expect(reads('/jobs?limit=1000')).toBe(list); expect(reads('/packs/aaa')).toBe(detail); expect(reads('/packs')).toBe(packList);
  const one = document.querySelector('[data-job="one"]')!; expect(within(one as HTMLElement).getByText(status('one'))).toBeVisible();
  jobs.push(makeJob('audit', 'factory.audit')); packs.aaa.stages.S5 = '확정'; packs.aaa.last_run = makeRun(true, true); packs.aaa.runs = [packs.aaa.last_run]; packs.aaa.last_audit = { job: 'audit', ok: false, pack_version: 'v1' };
  act(() => hub.emit({ type: 'job', id: 'audit' }));
  expect(await screen.findByText('마지막 이름 테스트 · 합격')).toBeVisible();
  expect(await screen.findByText('1/2')).toBeVisible(); expect(screen.getByText('항목 부족')).toBeVisible(); expect(screen.getByText('경계 확인')).toBeVisible();
  const auditTable = within(screen.getByRole('region', { name: '감사 셀 표' }));
  expect(auditTable.getAllByRole('row')).toHaveLength(2);
  expect(auditTable.getByRole('rowheader', { name: 'A' })).toBeVisible();
  expect(auditTable.getAllByRole('columnheader').map(cell => cell.textContent)).toEqual(['요소', '시연']);
  expect(screen.getByRole('button', { name: '학습 접수' })).not.toHaveAttribute('aria-disabled', 'true');
  expect(reads('/packs/aaa')).toBe(detail + 1); expect(reads('/packs')).toBe(packList + 1); expect(reads('/jobs?limit=1000')).toBe(list);
  jobs.push(makeJob('other-pack', 'kiln.bake', { pack: 'bbb' })); act(() => hub.emit({ type: 'job', id: 'other-pack' })); await settle();
  expect(reads('/packs/aaa')).toBe(detail + 1); expect(reads('/packs')).toBe(packList + 2);
});

it('학습 작업 갱신은 제목·S5·런을 갱신해도 생성 폼과 원본 작성값을 보존한다', async () => {
  jobs = [makeJob('bake', 'kiln.bake')]; page(); await choose();
  await userEvent.click(screen.getByRole('button', { name: 'canon.md' }));
  const editor = await screen.findByRole('textbox', { name: '작성값 (초안은 고쳐서 채택 가능)' });
  await waitFor(() => expect(editor).toHaveValue('현재 정본'));
  fireEvent.change(editor, { target: { value: '미저장 정본' } });
  await select('단계', 'S5 학습 항목');
  const cells = screen.getByRole('textbox', { name: '셀 JSON (비우면 빈 셀 전부)' });
  fireEvent.change(cells, { target: { value: '[{"element":"B"}]' } });
  jobs[0].state = 'succeeded'; packs.aaa.stages.S5 = '확정';
  packs.aaa.last_run = makeRun(true, false); packs.aaa.runs = [packs.aaa.last_run];
  act(() => hub.emit({ type: 'job', id: 'bake' }));
  expect(await screen.findByText('마지막 이름 테스트 · 불합격')).toBeVisible();
  expect(within(screen.getByRole('region', { name: '학습 런 목록' })).getByText('불합격')).toBeVisible();
  expect(screen.getByRole('button', { name: '학습 접수' })).not.toHaveAttribute('aria-disabled', 'true');
  expect(editor).toHaveValue('미저장 정본'); expect(cells).toHaveValue('[{"element":"B"}]');
});

it('개별 작업 조회 실패는 현재 기록을 유지하고 다음 이벤트에서 재시도한다', async () => {
  jobs = [makeJob('one')]; page(); await choose(); await settle();
  const list = reads('/jobs?limit=1000'), detail = reads('/packs/aaa');
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => path === '/jobs/one' ? json({ detail: '개별 기록 실패' }, 500) : original(path, init));
  act(() => hub.emit({ type: 'job', id: 'one' }));
  expect(await within(screen.getByRole('heading', { name: '생성·감사·학습 기록' }).parentElement!).findByText('읽기 실패: 개별 기록 실패 — 캐릭터 상세를 다시 열면 재시도합니다.')).toBeVisible();
  expect(within(document.querySelector('[data-job="one"]') as HTMLElement).getByText(status('one'))).toBeVisible();
  expect(reads('/jobs?limit=1000')).toBe(list); expect(reads('/packs/aaa')).toBe(detail);
  fetcher.mockImplementation(original); jobs[0].state = 'succeeded';
  act(() => hub.emit({ type: 'job', id: 'one' }));
  await waitFor(() => expect(within(document.querySelector('[data-job="one"]') as HTMLElement).getByText(status('one'))).toBeVisible());
  expect(within(screen.getByRole('heading', { name: '생성·감사·학습 기록' }).parentElement!).queryByRole('alert')).not.toBeInTheDocument();
});

it('늦은 개별 기록이 보충 목록보다 최신이면 목록 응답이 상태를 되돌리지 않는다', async () => {
  jobs = [makeJob('one')]; page(); await choose(); await settle();
  const original = fetcher.getMockImplementation()!; let release!: () => void; const gate = new Promise<void>(resolve => { release = resolve; });
  let waiting = false;
  fetcher.mockImplementation(async (path, init) => { const response = await original(path, init); if (path === '/jobs?limit=1000') { waiting = true; await gate; } return response; });
  act(() => hub.emit({ type: 'resync' })); await waitFor(() => expect(waiting).toBe(true));
  jobs[0].state = 'succeeded'; act(() => hub.emit({ type: 'job', id: 'one' })); await settle();
  await act(async () => release()); await settle();
  expect(within(document.querySelector('[data-job="one"]') as HTMLElement).getByText(status('one'))).toBeVisible();
});

it('기록 조회 실패를 알리고 다시 진입하면 재시도한다', async () => {
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => path === '/jobs?limit=1000' ? json({ detail: '기록 실패' }, 500) : original(path, init));
  const view = page(); expect(await within(screen.getByRole('heading', { name: '생성·감사·학습 기록' }).parentElement!).findByText('읽기 실패: 기록 실패 — 캐릭터 상세를 다시 열면 재시도합니다.')).toBeVisible();
  view.unmount(); fetcher.mockImplementation(original); jobs = [makeJob('recovered')]; page(); await choose();
  expect(await screen.findByText(/recovered ·/)).toBeVisible();
});

it('선택 변경 중 늦은 감사와 리포트는 다른 팩을 덮지 않는다', async () => {
  packs.aaa.last_audit = { job: 'audit', pack_version: 'v1', ok: false }; packs.aaa.runs = [makeRun(true, true)];
  const original = fetcher.getMockImplementation()!; let release!: () => void; const gate = new Promise<void>(resolve => { release = resolve; });
  fetcher.mockImplementation(async (path, init) => { if (path.endsWith('/outputs/audit.json') || path.endsWith('/outputs/report.md')) await gate; return original(path, init); });
  page(); await choose(); await userEvent.click(screen.getByRole('button', { name: '리포트 보기' })); await choose('bbb');
  await act(async () => release()); await settle();
  expect(screen.queryByText('항목 부족')).not.toBeInTheDocument(); expect(screen.queryByText('이름 테스트 리포트')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '학습 접수' })).toHaveAttribute('aria-disabled', 'true');
});

it('원본 생성은 items 셀 JSON과 모드를 보존하고 잘못된 JSON은 보내지 않는다', async () => {
  page(); await choose();
  await userEvent.click(screen.getByRole('combobox', { name: '단계' }));
  expect(screen.queryByRole('option', { name: 'S1 컨셉 후보' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('option', { name: 'S5 학습 항목' }));
  await select('모드', '자동 (통과분만 원본에 쓰기)');
  const cells = screen.getByRole('textbox', { name: '셀 JSON (비우면 빈 셀 전부)' }); fireEvent.change(cells, { target: { value: '{bad' } });
  await userEvent.click(screen.getByRole('button', { name: '생성 접수' })); expect(cells).toHaveAttribute('aria-invalid', 'true'); expect(bodies()).toHaveLength(0);
  fireEvent.change(cells, { target: { value: '[{"element":"A","format":"시연"}]' } });
  await userEvent.click(screen.getByRole('button', { name: '생성 접수' }));
  await waitFor(() => expect(bodies()[0]).toEqual({ kind: 'factory.generate', params: { target: 'items', mode: 'auto', pack: 'aaa', cells: [{ element: 'A', format: '시연' }] } }));
});

it('프로필 실패는 S5 확정이어도 접수를 막고 재진입으로 재시도한다', async () => {
  packs.aaa.stages.S5 = '확정';
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => path === '/kiln/profile' ? json({ detail: '프로필 실패' }, 500) : original(path, init));
  const view = page(); await choose();
  expect(await screen.findByText('학습 프로필 읽기 실패: 프로필 실패 — 탭을 다시 열면 재시도합니다.')).toBeVisible();
  const button = screen.getByRole('button', { name: '학습 접수' }); expect(button).toHaveAttribute('aria-disabled', 'true');
  await userEvent.click(button); expect(bodies()).toHaveLength(0);
  view.unmount(); fetcher.mockImplementation(original); page();
  await waitFor(() => expect(screen.getByRole('button', { name: '학습 접수' })).not.toHaveAttribute('aria-disabled', 'true'));
});

it('학습 접수 중 메뉴 왕복은 모델·GPU와 잠금을 보존하고 실패 뒤 재시도한다', async () => {
  packs.aaa.stages.S5 = '확정';
  const original = fetcher.getMockImplementation()!; let release!: () => void; const gate = new Promise<void>(resolve => { release = resolve; });
  fetcher.mockImplementation(async (path, init) => { if (path === '/jobs' && init?.method === 'POST') { await gate; return json({ detail: '접수 실패' }, 500); } return original(path, init); });
  const view = page(); await choose(); await select('모델', 'model-b'); await select('GPU', 'A100');
  await userEvent.click(screen.getByRole('button', { name: '학습 접수' })); view.unmount(); page(); await settle();
  expect(screen.getByRole('combobox', { name: '모델' })).toHaveTextContent('model-b'); expect(screen.getByRole('combobox', { name: 'GPU' })).toHaveTextContent('A100');
  expect(screen.getByRole('button', { name: '학습 접수' })).toHaveAttribute('aria-disabled', 'true');
  await userEvent.click(screen.getByRole('button', { name: '학습 접수' })); expect(bodies()).toHaveLength(1);
  await act(async () => release());
  const kilnForm = screen.getByRole('button', { name: '학습 접수' }).closest('form')!;
  expect(await within(kilnForm).findByRole('alert')).toHaveTextContent('접수 실패');
  fetcher.mockImplementation(original); await userEvent.click(screen.getByRole('button', { name: '학습 접수' }));
  await waitFor(() => expect(bodies()).toHaveLength(2)); expect(bodies()[1]).toEqual({ kind: 'kiln.bake', params: { pack: 'aaa', model: 'model-b', gpu: 'A100' } });
});

it('늦게 읽은 이전 팩 작업은 새 팩 상세를 다시 읽거나 이전 팩 기록을 표시하지 않는다', async () => {
  jobs = [makeJob('old-audit', 'factory.audit')]; page(); await choose(); await settle();
  const list = reads('/jobs?limit=1000');
  const original = fetcher.getMockImplementation()!; let release!: () => void; const gate = new Promise<void>(resolve => { release = resolve; });
  fetcher.mockImplementation(async (path, init) => { if (path === '/jobs/old-audit') await gate; return original(path, init); });
  act(() => hub.emit({ type: 'job', id: 'old-audit' })); await waitFor(() => expect(reads('/jobs/old-audit')).toBeGreaterThan(0));
  await choose('bbb'); const before = reads('/packs/bbb'); await act(async () => release()); await settle();
  expect(reads('/jobs?limit=1000')).toBe(list); expect(reads('/packs/bbb')).toBe(before);
  expect(document.querySelector('[data-job="old-audit"]')).not.toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'bbb · ch_bbb · v1' })).toBeVisible();
});

it('작업 뒤 팩 상세를 읽는 중 선택이 바뀌면 늦은 상세는 새 제목·S5·런에 반영하지 않는다', async () => {
  jobs = [makeJob('audit', 'factory.audit')]; page(); await choose(); await settle();
  const original = fetcher.getMockImplementation()!; let release!: () => void; const gate = new Promise<void>(resolve => { release = resolve; });
  let waiting = false;
  packs.aaa.stages.S5 = '확정'; packs.aaa.last_run = makeRun(true, true); packs.aaa.runs = [packs.aaa.last_run];
  fetcher.mockImplementation(async (path, init) => {
    const response = await original(path, init);
    if (path === '/packs/aaa') { waiting = true; await gate; }
    return response;
  });
  act(() => hub.emit({ type: 'job', id: 'audit' })); await waitFor(() => expect(waiting).toBe(true));
  await choose('bbb'); await act(async () => release()); await settle();
  expect(screen.getByRole('heading', { name: 'bbb · ch_bbb · v1' })).toBeVisible();
  expect(screen.queryByText(/마지막 이름 테스트/)).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: '학습 런 목록' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '학습 접수' })).toHaveAttribute('aria-disabled', 'true');
});

it('반자동 결과는 현재 원본과 초안을 나란히 열고 기존 편집기로 채택한다', async () => {
  const job = makeJob('draft'); job.state = 'succeeded'; job.conditions = { mode: 'semi' }; job.outputs = [{ name: 'canon.md' }]; jobs = [job];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => path.endsWith('/outputs/canon.md') ? json({ detail: '초안 읽기 실패' }, 500) : original(path, init));
  page(); await choose(); await userEvent.click(await screen.findByRole('button', { name: '결과·초안 보기' }));
  expect(await screen.findByText('읽기 실패: 초안 읽기 실패')).toBeVisible();
  fetcher.mockImplementation(original); await userEvent.click(screen.getByRole('button', { name: '결과·초안 보기' }));
  const result = within(screen.getByRole('region', { name: 'draft 결과' }));
  const disclosure = await result.findByRole('button', { name: 'canon.md' });
  expect(disclosure).toHaveAttribute('aria-expanded', 'false');
  expect(result.queryByRole('textbox', { name: '현재 원본' })).not.toBeInTheDocument();
  expect(result.queryByText('생성한 정본')).not.toBeInTheDocument();
  await userEvent.click(disclosure);
  expect(disclosure).toHaveAttribute('aria-expanded', 'true');
  expect(await screen.findByRole('textbox', { name: '현재 원본' })).toHaveValue('현재 정본'); expect(screen.getByRole('textbox', { name: '생성 초안' })).toHaveValue('생성한 정본');
  await userEvent.click(disclosure);
  expect(result.queryByRole('textbox', { name: '현재 원본' })).not.toBeInTheDocument();
  await userEvent.click(disclosure);
  expect(result.getByRole('textbox', { name: '현재 원본' })).toHaveValue('현재 정본');
  await userEvent.click(screen.getByRole('button', { name: '초안을 편집·채택' }));
  expect(await screen.findByRole('textbox', { name: '작성값 (초안은 고쳐서 채택 가능)' })).toHaveValue('생성한 정본');
  expect(screen.getByText(/반자동 채택 · draft/)).toBeVisible();
});

it('작업 결과의 report.md는 처음 닫히고 펼친 동안만 Markdown 리포트를 그린다', async () => {
  const job = makeJob('report', 'kiln.bake');
  job.state = 'succeeded'; job.outputs = [{ name: 'report.md' }]; jobs = [job];
  page(); await choose();
  await userEvent.click(await screen.findByRole('button', { name: '결과·초안 보기' }));
  const result = within(screen.getByRole('region', { name: 'report 결과' }));
  const disclosure = await result.findByRole('button', { name: 'report.md' });
  expect(disclosure).toHaveAttribute('aria-expanded', 'false');
  expect(result.queryByRole('heading', { name: '이름 테스트' })).not.toBeInTheDocument();
  await userEvent.click(disclosure);
  expect(result.getByRole('heading', { name: '이름 테스트' })).toBeVisible();
  expect(result.getByText('이름 테스트 리포트')).toBeVisible();
  await userEvent.click(disclosure);
  expect(result.queryByText('이름 테스트 리포트')).not.toBeInTheDocument();
});

it.each(['factory.generate', 'factory.audit', 'kiln.bake'])('공장 기록 로그: %s 카드의 로그를 펼치면 /jobs/:id/logs를 읽어 보인다', async kind => {
  jobs = [makeJob('logged', kind), makeJob('other')];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => {
    if (path === '/jobs/logged/logs?offset=0') return new Response('작업 시작\n', { headers: { 'X-Log-Offset': '14' } });
    if (path === '/jobs/logged/logs?offset=14') return new Response('작업 진행\n', { headers: { 'X-Log-Offset': '28' } });
    return original(path, init);
  });
  page(); await choose(); await settle();
  const card = within(document.querySelector('[data-job="logged"]') as HTMLElement);
  expect(reads('/jobs/logged/logs?offset=0')).toBe(0);
  const log = card.getByRole('button', { name: '로그' });
  expect(log).toHaveAttribute('aria-expanded', 'false');
  await userEvent.click(log);
  expect(log).toHaveAttribute('aria-expanded', 'true');
  expect(await card.findByText('작업 시작')).toBeVisible();
  expect(reads('/jobs/logged/logs?offset=0')).toBe(1);
  act(() => hub.emit({ type: 'job.log', id: 'logged' }));
  await waitFor(() => expect(card.getByText('작업 시작').closest('code')).toHaveTextContent('작업 시작작업 진행'));
  expect(reads('/jobs/logged/logs?offset=14')).toBe(1);
  expect(fetcher.mock.calls.some(([path]) => path.startsWith('/jobs/other/logs'))).toBe(false);
});

it.each(['user', 'agent'])('공장 기록 보관: 끝난 작업의 보관은 user만 보이고 archive 요청 뒤 기록에서 빠진다. 열린 작업에는 보관이 없다 (%s)', async currentRole => {
  role = currentRole;
  const states = ['queued', 'awaiting_confirm', 'running', 'succeeded', 'failed', 'cancelled'];
  jobs = states.map((state, index) => ({ ...makeJob(state, ['factory.generate', 'factory.audit', 'kiln.bake'][index % 3]), state }));
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => {
    const job = jobs.find(job => path === `/jobs/${job.id}/archive?archived=true`);
    if (job && init?.method === 'POST') { job.archived = true; return json(job); }
    return original(path, init);
  });
  page(); await choose(); await settle();
  for (const state of states) {
    const element = document.querySelector(`[data-job="${state}"]`) as HTMLElement;
    expect(element).toBeInTheDocument();
    const archive = within(element).queryByRole('button', { name: '보관' });
    if (currentRole === 'agent' || ['queued', 'awaiting_confirm', 'running'].includes(state)) {
      expect(archive).not.toBeInTheDocument();
    } else {
      expect(archive).toBeVisible();
      await userEvent.click(archive!);
      await waitFor(() => expect(element).not.toBeInTheDocument());
      expect(reads(`/jobs/${state}`)).toBeGreaterThan(0);
    }
  }
  expect(posts().map(([path]) => path)).toEqual(currentRole === 'user'
    ? states.slice(3).map(state => `/jobs/${state}/archive?archived=true`) : []);
});

it('공장 기록 보관 실패는 카드를 유지하고 오류를 보이며 다시 시도할 수 있다', async () => {
  jobs = [{ ...makeJob('archive-failed'), state: 'failed' }];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => path === '/jobs/archive-failed/archive?archived=true'
    ? json({ detail: '보관 실패' }, 500) : original(path, init));
  page(); await choose();
  const element = document.querySelector('[data-job="archive-failed"]') as HTMLElement;
  const card = within(element);
  await userEvent.click(card.getByRole('button', { name: '보관' }));
  expect(await card.findByRole('alert')).toHaveTextContent('보관 실패');
  expect(element).toBeInTheDocument(); expect(reads('/jobs/archive-failed')).toBe(0);
  fetcher.mockImplementation(async (path, init) => {
    if (path === '/jobs/archive-failed/archive?archived=true') { jobs[0].archived = true; return json(jobs[0]); }
    return original(path, init);
  });
  await userEvent.click(card.getByRole('button', { name: '보관' }));
  await waitFor(() => expect(element).not.toBeInTheDocument());
  expect(posts().map(([path]) => path)).toEqual(Array(2).fill('/jobs/archive-failed/archive?archived=true'));
});

it.each(['user', 'agent'])('열린 굽기 취소는 %s도 확인하고 취소 선택 시 요청하지 않는다', async currentRole => {
  role = currentRole; jobs = [makeJob('bake', 'kiln.bake')]; page(); await choose();
  await userEvent.click(await screen.findByRole('button', { name: '취소·거절' }));
  let dialog = screen.getByRole('dialog'); expect(within(dialog).getByRole('button', { name: '취소' })).toHaveFocus();
  await userEvent.click(within(dialog).getByRole('button', { name: '취소' })); expect(posts()).toHaveLength(0);
  await userEvent.click(screen.getByRole('button', { name: '취소·거절' })); dialog = screen.getByRole('dialog');
  await userEvent.click(within(dialog).getByRole('button', { name: '취소·거절' }));
  await waitFor(() => expect(posts().map(([path]) => path)).toEqual(['/jobs/bake/cancel']));
});

it.each([['semi', '반자동 (초안 검토 후 채택)'], ['auto', '자동 (통과분만 원본에 쓰기)']])('컨셉부터는 작성값을 왕복 보존하고 pipeline 없이 컨셉 후보만 접수한다 (%s)', async (mode, label) => {
  const show = () => render(<Theme theme={neutralTheme} mode="light"><ConceptStart onCreated={() => {}} /></Theme>);
  const view = show();
  fireEvent.change(screen.getByRole('textbox', { name: '장르' }), { target: { value: '판타지' } });
  fireEvent.change(screen.getByRole('textbox', { name: '세계' }), { target: { value: '바다' } });
  fireEvent.change(screen.getByRole('textbox', { name: '후보 수' }), { target: { value: '2' } });
  await select('컨셉 생성 모드', label);
  view.unmount(); show();
  expect(screen.getByRole('textbox', { name: '세계' })).toHaveValue('바다');
  await userEvent.click(screen.getByRole('button', { name: '컨셉 후보 생성' }));
  await waitFor(() => expect(bodies()).toEqual([{ kind: 'factory.generate', params: { target: 'concept', mode, slots: { genre: '판타지', world: '바다' }, count: 2 } }]));
});

it('컨셉 생성 접수 중 왕복은 잠금을 공유하고 실패 입력을 보존한다', async () => {
  const original = fetcher.getMockImplementation()!;
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  fetcher.mockImplementation(async (path, init) => {
    if (path === '/jobs' && init?.method === 'POST') { await gate; return json({ detail: '컨셉 접수 실패' }, 500); }
    return original(path, init);
  });
  const show = () => render(<Theme theme={neutralTheme} mode="light"><ConceptStart onCreated={() => {}} /></Theme>);
  const view = show();
  fireEvent.change(screen.getByRole('textbox', { name: '세계' }), { target: { value: '보존 세계' } });
  await userEvent.click(screen.getByRole('button', { name: '컨셉 후보 생성' }));
  view.unmount(); show();
  expect(screen.getByRole('button', { name: '컨셉 후보 생성' })).toHaveAttribute('aria-disabled', 'true');
  await userEvent.click(screen.getByRole('button', { name: '컨셉 후보 생성' }));
  expect(bodies()).toHaveLength(1);
  await act(async () => release());
  const form = screen.getByRole('button', { name: '컨셉 후보 생성' }).closest('form')!;
  expect(await within(form).findByRole('alert')).toHaveTextContent('컨셉 접수 실패');
  expect(screen.getByRole('textbox', { name: '세계' })).toHaveValue('보존 세계');
});

it('팩 없는 생성 작업은 팩이 없어도 실행·실패·자동 탈락·세계 작업과 로그·결과·취소·보관을 보존한다', async () => {
  packs = {};
  jobs = [
    { ...makeJob('open-concept', 'factory.generate', { target: 'concept', mode: 'semi' }), state: 'running' },
    { ...makeJob('failed-concept', 'factory.generate', { target: 'concept', mode: 'semi' }), state: 'failed', error: '후보 실패' },
    { ...makeJob('auto-concept', 'factory.generate', { target: 'concept', mode: 'auto' }), state: 'succeeded', outputs: [{ name: 'rejected.json' }] },
    { ...makeJob('world', 'factory.generate', { target: 'world' }), state: 'succeeded' },
    makeJob('pack-job'),
    { ...makeJob('archived', 'factory.generate', { target: 'concept' }), archived: true },
  ];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => {
    if (path === '/jobs/open-concept/logs?offset=0') return new Response('컨셉 실행 로그', { headers: { 'X-Log-Offset': '23' } });
    if (path.endsWith('/outputs/rejected.json')) return json({ rejected: ['자동 탈락 후보'] });
    if (path === '/jobs/open-concept/cancel') { jobs[0].state = 'cancelled'; return json({}); }
    if (path === '/jobs/failed-concept/archive?archived=true') { jobs[1].archived = true; return json({}); }
    return original(path, init);
  });
  const show = () => render(<Theme theme={neutralTheme} mode="light"><NoPackJobs onCreated={() => {}} /></Theme>);
  let view = show();
  const toggle = await screen.findByRole('button', { name: '팩 없는 생성 작업 4' });
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await userEvent.click(toggle);
  const card = (id: string) => within(document.querySelector(`[data-job="${id}"]`) as HTMLElement);
  expect(card('open-concept').getByText(status('open-concept'))).toBeVisible();
  expect(card('failed-concept').getByRole('alert')).toHaveTextContent('후보 실패');
  expect(card('world').getByText(status('world'))).toBeVisible();
  expect(document.querySelector('[data-job="pack-job"]')).not.toBeInTheDocument();
  expect(document.querySelector('[data-job="archived"]')).not.toBeInTheDocument();
  await userEvent.click(card('open-concept').getByRole('button', { name: '로그' }));
  expect(await card('open-concept').findByText('컨셉 실행 로그')).toBeVisible();
  await userEvent.click(card('auto-concept').getByRole('button', { name: '결과·초안 보기' }));
  await userEvent.click(await screen.findByRole('button', { name: 'rejected.json' }));
  expect(screen.getByText(/자동 탈락 후보/)).toBeVisible();
  view.unmount(); view = show();
  await userEvent.click(await screen.findByRole('button', { name: '팩 없는 생성 작업 4' }));
  expect(card('failed-concept').getByText(status('failed-concept'))).toBeVisible();
  expect(card('auto-concept').getByText(status('auto-concept'))).toBeVisible();
  await userEvent.click(card('open-concept').getByRole('button', { name: '취소·거절' }));
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: '취소·거절' }));
  await waitFor(() => expect(card('open-concept').getByText(status('open-concept'))).toBeVisible());
  await userEvent.click(card('failed-concept').getByRole('button', { name: '보관' }));
  await screen.findByRole('button', { name: '팩 없는 생성 작업 3' });
  expect(document.querySelector('[data-job="failed-concept"]')).not.toBeInTheDocument();
});

it('주소 팩 prop과 탭을 바꾸면 생성·학습 작성값은 팩별로 격리되고 왕복 복원된다', async () => {
  const first = makePack('isolation-a'), second = makePack('isolation-b');
  first.stages.S5 = second.stages.S5 = '확정';
  const submit = vi.fn(async () => {});
  // FactoryJobs가 접수에 쓰는 API도 기록하므로 실제 pack 인자까지 검사한다.
  const refresh = async () => {};
  const show = (id: string, section: 'sources' | 'history' | 'training') => <Theme theme={neutralTheme} mode="light">
    <FactoryJobs id={id} section={section} pack={id === first.id ? first : second} openEditor={submit} refreshPack={refresh} refreshPacks={refresh} />
  </Theme>;
  const view = render(show(first.id, 'sources'));
  await select('단계', 'S5 학습 항목');
  await select('모드', '자동 (통과분만 원본에 쓰기)');
  fireEvent.change(screen.getByRole('textbox', { name: '셀 JSON (비우면 빈 셀 전부)' }), { target: { value: '[{"element":"A"}]' } });
  view.rerender(show(second.id, 'sources'));
  expect(screen.getByRole('combobox', { name: '단계' })).toHaveTextContent('S2 정본');
  expect(screen.queryByRole('textbox', { name: '셀 JSON (비우면 빈 셀 전부)' })).not.toBeInTheDocument();
  view.rerender(show(first.id, 'sources'));
  expect(screen.getByRole('textbox', { name: '셀 JSON (비우면 빈 셀 전부)' })).toHaveValue('[{"element":"A"}]');
  await userEvent.click(screen.getByRole('button', { name: '생성 접수' }));
  await waitFor(() => expect(bodies()).toEqual([{ kind: 'factory.generate', params: { pack: first.id, target: 'items', mode: 'auto', cells: [{ element: 'A' }] } }]));
  view.rerender(show(first.id, 'training'));
  await waitFor(() => expect(screen.getByRole('button', { name: '학습 접수' })).not.toHaveAttribute('aria-disabled', 'true'));
  await select('모델', 'model-b'); await select('GPU', 'A100');
  view.rerender(show(second.id, 'training'));
  expect(screen.getByRole('combobox', { name: '모델' })).toHaveTextContent('model-a');
  expect(screen.getByRole('combobox', { name: 'GPU' })).toHaveTextContent('T4');
  view.rerender(show(first.id, 'training'));
  expect(screen.getByRole('combobox', { name: '모델' })).toHaveTextContent('model-b');
  expect(screen.getByRole('combobox', { name: 'GPU' })).toHaveTextContent('A100');
  await userEvent.click(screen.getByRole('button', { name: '학습 접수' }));
  await waitFor(() => expect(bodies()[1]).toEqual({ kind: 'kiln.bake', params: { pack: first.id, model: 'model-b', gpu: 'A100' } }));
  expect(reads('/jobs?limit=1000')).toBe(1);
});

it('학습 팩 자료가 주소 id와 다르면 이전 런·감사·접수는 보이지 않는다', async () => {
  const pack = makePack('old'); pack.stages.S5 = '확정'; pack.runs = [makeRun(true, true)];
  pack.last_audit = { job: 'audit', pack_version: 'v1', ok: true };
  const submit = vi.fn(async () => {});
  render(<Theme theme={neutralTheme} mode="light"><Kiln id="current" pack={pack} submit={submit} /></Theme>);
  await settle();
  expect(screen.queryByRole('region', { name: '학습 런 목록' })).not.toBeInTheDocument();
  expect(screen.queryByText(/마지막 감사 audit/)).not.toBeInTheDocument();
  const button = screen.getByRole('button', { name: '학습 접수' });
  expect(button).toHaveAttribute('aria-disabled', 'true'); await userEvent.click(button);
  expect(submit).not.toHaveBeenCalled();
  expect(reads('/jobs/audit/outputs/audit.json')).toBe(0);
});

it('공장 기록은 고른 팩의 작업만 보이고 팩 없는 세계·컨셉 작업은 섞지 않는다', async () => {
  jobs = [makeJob('chosen'), makeJob('other', 'factory.generate', { pack: 'bbb' }), makeJob('concept', 'factory.generate', { target: 'concept' }), makeJob('world', 'factory.generate', { target: 'world' })];
  page(); await choose();
  expect(document.querySelector('[data-job="chosen"]')).toBeInTheDocument();
  for (const id of ['other', 'concept', 'world']) expect(document.querySelector(`[data-job="${id}"]`)).not.toBeInTheDocument();
});

it.each(['dpo', 'orpo'])('%s 학습은 현재 버전·모델의 검증 런만 이어받고 망각 평가 선택을 보존한다', async method => {
  const id = `method-${method}`; fixtureId = id;
  const pack = makePack(id); packs[id] = pack; pack.stages.S5 = '확정';
  pack.runs = [makeRun(true, false),
    { ...makeRun(true, true), run: 'old-version', pack_version: 'v0', dataset_version: 'v1' },
    { ...makeRun(true, true), run: 'other-model', model: 'model-b' },
    { ...makeRun(false, true), run: 'unverified' }];
  const view = page(); await choose(id);
  expect(screen.queryByRole('combobox', { name: '이어받을 런 (선택)' })).not.toBeInTheDocument();
  expect(screen.getByRole('checkbox', { name: '파국적 망각 평가' })).toBeChecked();
  await select('학습 방법', method.toUpperCase());
  await userEvent.click(screen.getByRole('combobox', { name: '이어받을 런 (선택)' }));
  expect(screen.getAllByRole('option').map(option => option.textContent)).toEqual(['없음 (dataset/dpo.jsonl만 사용)', 'run-a']);
  await userEvent.click(screen.getByRole('option', { name: 'run-a' }));
  await userEvent.click(screen.getByRole('checkbox', { name: '파국적 망각 평가' }));
  view.unmount(); page(); await choose(id);
  expect(screen.getByRole('combobox', { name: '학습 방법' })).toHaveTextContent(method.toUpperCase());
  expect(screen.getByRole('combobox', { name: '이어받을 런 (선택)' })).toHaveTextContent('run-a');
  expect(screen.getByRole('checkbox', { name: '파국적 망각 평가' })).not.toBeChecked();
  await userEvent.click(screen.getByRole('button', { name: '학습 접수' }));
  await waitFor(() => expect(bodies()).toEqual([{ kind: 'kiln.bake', params: { pack: id, model: 'model-a', gpu: 'T4', method, resume: 'run-a', forgetting: false } }]));
  await select('모델', 'model-b');
  expect(screen.getByRole('combobox', { name: '이어받을 런 (선택)' })).toHaveTextContent('없음');
  await select('이어받을 런 (선택)', 'other-model');
  pack.version = 'v2'; act(() => hub.emit({ type: 'pack', id }));
  await waitFor(() => expect(screen.getByRole('combobox', { name: '이어받을 런 (선택)' })).toHaveTextContent('없음'));
  await userEvent.click(screen.getByRole('checkbox', { name: '파국적 망각 평가' }));
  await userEvent.click(screen.getByRole('button', { name: '학습 접수' }));
  await waitFor(() => expect(bodies()[1]).toEqual({ kind: 'kiln.bake', params: { pack: id, model: 'model-b', gpu: 'T4', method } }));
  await select('학습 방법', 'SFT');
  expect(screen.queryByRole('combobox', { name: '이어받을 런 (선택)' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '학습 접수' }));
  await waitFor(() => expect(bodies()[2]).toEqual({ kind: 'kiln.bake', params: { pack: id, model: 'model-b', gpu: 'T4' } }));
});

it.each([
  ['drive', 'Google Drive'], ['s3', 'S3 / R2 (Presigned)'], ['hf', 'Hugging Face Hub'],
])('%s 아티팩트 전송은 프로필 생략 시에도 선택·보존되고 Sidecar로 돌아오면 기본 payload를 쓴다', async (transport, label) => {
  const id = `transport-${transport}`; fixtureId = id;
  packs[id] = { ...makePack(id), stages: { S5: '확정' } };
  const view = page(); await choose(id);
  expect(screen.getByRole('combobox', { name: '아티팩트 전송' })).toHaveTextContent('Sidecar (직접 전송)');
  await select('아티팩트 전송', label);
  view.unmount(); page(); await choose(id);
  expect(screen.getByRole('combobox', { name: '아티팩트 전송' })).toHaveTextContent(label);
  await userEvent.click(screen.getByRole('button', { name: '학습 접수' }));
  await waitFor(() => expect(bodies()).toEqual([
    { kind: 'kiln.bake', params: { pack: id, model: 'model-a', gpu: 'T4', transport } },
  ]));
  await select('아티팩트 전송', 'Sidecar (직접 전송)');
  await userEvent.click(screen.getByRole('button', { name: '학습 접수' }));
  await waitFor(() => expect(bodies()[1]).toEqual({ kind: 'kiln.bake', params: { pack: id, model: 'model-a', gpu: 'T4' } }));
});

it.each([
  ['drive', 'Google Drive'], ['s3', 'S3 / R2 (Presigned)'], ['hf', 'Hugging Face Hub'],
])('%s 내보내기 전송은 프로필 생략 시에도 선택할 수 있고 Sidecar만 payload에서 생략한다', async (transport, label) => {
  packs.aaa.runs = [makeRun(true, true)];
  page(); await choose();
  expect(screen.getByRole('combobox', { name: '내보내기 전송' })).toHaveTextContent('Sidecar (직접 전송)');
  await userEvent.click(screen.getByRole('button', { name: 'GGUF 내보내기' }));
  await waitFor(() => expect(bodies()).toEqual([
    { kind: 'kiln.export', params: { pack: 'aaa', run: 'run-a', quant: 'q4_k_m' } },
  ]));
  await select('내보내기 전송', label);
  await userEvent.click(screen.getByRole('button', { name: 'GGUF 내보내기' }));
  await waitFor(() => expect(bodies()[1]).toEqual({ kind: 'kiln.export', params: { pack: 'aaa', run: 'run-a', quant: 'q4_k_m', transport } }));
});

it('프로필의 전송 목록만 표시하고 Sidecar가 없으면 첫 전송을 학습·내보내기에 사용한다', async () => {
  const id = 'transport-subset'; fixtureId = id;
  packs[id] = { ...makePack(id), stages: { S5: '확정' }, runs: [makeRun(true, true)] };
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => path === '/kiln/profile'
    ? json({ models: ['model-a'], gpus: ['T4'], default_model: 'model-a', default_gpu: 'T4', transports: ['drive', 's3'] })
    : original(path, init));
  page(); await choose(id);
  for (const label of ['아티팩트 전송', '내보내기 전송']) {
    expect(screen.getByRole('combobox', { name: label })).toHaveTextContent('Google Drive');
    await userEvent.click(screen.getByRole('combobox', { name: label }));
    expect(screen.getAllByRole('option').map(option => option.textContent)).toEqual(['Google Drive', 'S3 / R2 (Presigned)']);
    await userEvent.click(screen.getByRole('option', { name: 'Google Drive' }));
  }
  await userEvent.click(screen.getByRole('button', { name: '학습 접수' }));
  await userEvent.click(screen.getByRole('button', { name: 'GGUF 내보내기' }));
  await waitFor(() => expect(bodies()).toEqual([
    { kind: 'kiln.bake', params: { pack: id, model: 'model-a', gpu: 'T4', transport: 'drive' } },
    { kind: 'kiln.export', params: { pack: id, run: 'run-a', quant: 'q4_k_m', transport: 'drive' } },
  ]));
  await select('아티팩트 전송', 'S3 / R2 (Presigned)');
  await select('내보내기 전송', 'S3 / R2 (Presigned)');
  await userEvent.click(screen.getByRole('button', { name: '학습 접수' }));
  await userEvent.click(screen.getByRole('button', { name: 'GGUF 내보내기' }));
  await waitFor(() => expect(bodies().slice(2)).toEqual([
    { kind: 'kiln.bake', params: { pack: id, model: 'model-a', gpu: 'T4', transport: 's3' } },
    { kind: 'kiln.export', params: { pack: id, run: 'run-a', quant: 'q4_k_m', transport: 's3' } },
  ]));
});

it('늦게 도착한 프로필은 Sidecar가 포함되어도 첫 전송을 내보내기 기본값으로 쓴다', async () => {
  packs.aaa.runs = [makeRun(true, true)];
  const original = fetcher.getMockImplementation()!;
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  fetcher.mockImplementation(async (path, init) => {
    if (path !== '/kiln/profile') return original(path, init);
    await gate;
    return json({ models: ['model-a'], gpus: ['T4'], default_model: 'model-a', default_gpu: 'T4', transports: ['drive', 'sidecar'] });
  });
  page(); await choose();
  expect(screen.getByRole('combobox', { name: '내보내기 전송' })).toHaveTextContent('Sidecar');
  await act(async () => release());
  await waitFor(() => expect(screen.getByRole('combobox', { name: '내보내기 전송' })).toHaveTextContent('Google Drive'));
  await userEvent.click(screen.getByRole('button', { name: 'GGUF 내보내기' }));
  await waitFor(() => expect(bodies()).toEqual([
    { kind: 'kiln.export', params: { pack: 'aaa', run: 'run-a', quant: 'q4_k_m', transport: 'drive' } },
  ]));
});

it('빈 전송 목록이면 학습·내보내기 접수를 막는다', async () => {
  const id = 'transport-empty'; fixtureId = id;
  packs[id] = { ...makePack(id), stages: { S5: '확정' }, runs: [makeRun(true, true)] };
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => path === '/kiln/profile'
    ? json({ models: ['model-a'], gpus: ['T4'], default_model: 'model-a', default_gpu: 'T4', transports: [] })
    : original(path, init));
  page(); await choose(id);
  for (const label of ['학습 접수', 'GGUF 내보내기']) {
    const button = screen.getByRole('button', { name: label });
    expect(button).toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(button);
  }
  expect(bodies()).toEqual([]);
});

it('런 표에서 사용 가능한 텍스트 심판과 GGUF 양자화를 골라 해당 런 작업을 접수한다', async () => {
  packs.aaa.runs = [makeRun(true, true), { ...makeRun(false, true), run: 'invalid' }];
  page(); await choose();
  const table = within(screen.getByRole('region', { name: '학습 런 목록' }));
  expect(table.getAllByRole('button', { name: '심판 평가' })).toHaveLength(1);
  expect(table.getAllByRole('button', { name: 'GGUF 내보내기' })).toHaveLength(1);
  await userEvent.click(table.getByRole('combobox', { name: '심판 모델' }));
  expect(screen.queryByRole('option', { name: 'unavailable' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('option', { name: 'text-only' }));
  await userEvent.click(table.getByRole('button', { name: '심판 평가' }));
  expect(await table.findByText('심판 평가 접수됨')).toBeVisible();
  await userEvent.click(table.getByRole('combobox', { name: 'GGUF 양자화' }));
  expect(screen.getAllByRole('option').map(option => option.textContent)).toEqual(['q4_k_m', 'q5_k_m', 'q8_0', 'f16']);
  await userEvent.click(screen.getByRole('option', { name: 'q8_0' }));
  await userEvent.click(table.getByRole('button', { name: 'GGUF 내보내기' }));
  expect(await table.findByText('GGUF 내보내기 접수됨')).toBeVisible();
  expect(bodies()).toEqual([
    { kind: 'kiln.judge', params: { pack: 'aaa', run: 'run-a', model: 'text-only' } },
    { kind: 'kiln.export', params: { pack: 'aaa', run: 'run-a', quant: 'q8_0' } },
  ]);
});

it('프로필의 학습 방법·양자화 목록을 따르고 사용할 심판이 없으면 평가를 막는다', async () => {
  fixtureId = 'profile-v2'; packs[fixtureId] = { ...makePack(fixtureId), runs: [makeRun(true, true)] };
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => {
    if (path === '/kiln/profile') return json({ models: ['model-a'], gpus: ['T4'], default_model: 'model-a', default_gpu: 'T4', methods: ['sft', 'orpo'], quant_formats: ['f16'] });
    if (path === '/prompt-models') return json([{ name: 'offline', note: '사용 불가', judge: true }]);
    return original(path, init);
  });
  page(); await choose(fixtureId);
  await userEvent.click(screen.getByRole('combobox', { name: '학습 방법' }));
  expect(screen.getAllByRole('option').map(option => option.textContent)).toEqual(['SFT', 'ORPO']);
  await userEvent.click(screen.getByRole('option', { name: 'ORPO' }));
  await userEvent.click(screen.getByRole('combobox', { name: 'GGUF 양자화' }));
  expect(screen.getAllByRole('option').map(option => option.textContent)).toEqual(['f16']);
  await userEvent.click(screen.getByRole('option', { name: 'f16' }));
  expect(screen.getByText('사용 가능한 심판 모델이 없습니다.')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '심판 평가' }));
  expect(screen.getByRole('button', { name: '심판 평가' })).toHaveAttribute('aria-disabled', 'true');
  await userEvent.click(screen.getByRole('button', { name: 'GGUF 내보내기' }));
  await waitFor(() => expect(bodies()).toEqual([{ kind: 'kiln.export', params: { pack: fixtureId, run: 'run-a', quant: 'f16' } }]));
});

it.each(['심판 평가', 'GGUF 내보내기'])('%s는 접수 중 중복을 막고 실패를 표시한 뒤 재시도한다', async label => {
  packs.aaa.runs = [makeRun(true, true)];
  const original = fetcher.getMockImplementation()!;
  let release!: () => void; const gate = new Promise<void>(resolve => { release = resolve; });
  fetcher.mockImplementation(async (path, init) => {
    if (path === '/jobs' && init?.method === 'POST') { await gate; return json({ detail: '런 작업 접수 실패' }, 500); }
    return original(path, init);
  });
  page(); await choose();
  const button = screen.getByRole('button', { name: label });
  await userEvent.click(button); await userEvent.click(button);
  expect(button).toHaveAttribute('aria-disabled', 'true'); expect(bodies()).toHaveLength(1);
  await act(async () => release());
  const table = within(screen.getByRole('region', { name: '학습 런 목록' }));
  expect(await table.findByRole('alert')).toHaveTextContent('런 작업 접수 실패');
  fetcher.mockImplementation(original); await userEvent.click(button);
  await waitFor(() => expect(bodies()).toHaveLength(2));
  expect(await table.findByText(`${label} 접수됨`)).toBeVisible();
  expect(table.queryByRole('alert')).not.toBeInTheDocument();
});

it('런의 방법·망각 유지율·심판 승률·내보낸 파일 배지를 표시한다', async () => {
  packs.aaa.runs = [{ ...makeRun(true, true), method: 'dpo',
    forgetting: { base: 1, adapter: 0.95, delta: -0.05, retention: 0.95, pass: true, count: 10 },
    judge: { model: 'judge-a', adapter_win_rate_pct: 70, adapter_non_loss_pct: 90, adapter_wins: 7, base_wins: 1, ties: 2 },
    exports: ['model-q4_k_m.gguf', 'Modelfile.q4_k_m'] },
    { ...makeRun(true, false), run: 'failed-forgetting', forgetting: { base: 1, adapter: 0.5, delta: -0.5, retention: 0.5, pass: false, count: 10 } },
    { ...makeRun(true, true), run: 'zero-base', forgetting: { base: 0, adapter: 0, delta: 0, retention: null, pass: true, count: 10 } }];
  page(); await choose();
  const table = within(screen.getByRole('region', { name: '학습 런 목록' }));
  for (const label of ['DPO', '망각 평가 통과 · 유지율 95.0%', '망각 평가 실패 · 유지율 50.0%', '망각 평가 통과 · 유지율 —', '심판 judge-a · 승률 70%', 'model-q4_k_m.gguf', 'Modelfile.q4_k_m']) {
    expect(table.getByText(label)).toBeVisible();
  }
  expect(table.getAllByRole('columnheader')).toHaveLength(7);
});

it('리포트 보기는 병합된 최신 런 리포트를 읽고 다시 클릭하면 갱신한다', async () => {
  packs.aaa.runs = [makeRun(true, true)];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => path === '/packs/aaa/runs/run-a/report'
    ? new Response(`# 심판 평가 결과\n\n승률 ${reads(path) === 1 ? 70 : 80}%`) : original(path, init));
  page(); await choose();
  await userEvent.click(screen.getByRole('button', { name: '리포트 보기' }));
  expect(await screen.findByRole('heading', { name: '심판 평가 결과' })).toBeVisible();
  expect(screen.getByText('승률 70%')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '리포트 보기' }));
  expect(await screen.findByText('승률 80%')).toBeVisible();
  expect(reads('/jobs/bake/outputs/report.md')).toBe(0);
});

it('런 리포트의 404 이외 오류는 오래된 출력으로 숨기지 않는다', async () => {
  packs.aaa.runs = [makeRun(true, true)];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => path === '/packs/aaa/runs/run-a/report' ? json({ detail: '최신 리포트 읽기 실패' }, 500) : original(path, init));
  page(); await choose();
  await userEvent.click(screen.getByRole('button', { name: '리포트 보기' }));
  expect(await within(screen.getByRole('region', { name: '학습 리포트' })).findByRole('alert')).toHaveTextContent('최신 리포트 읽기 실패');
  expect(reads('/jobs/bake/outputs/report.md')).toBe(0);
});

it('벤치마크는 요청할 때만 Markdown을 읽고 실패 후 재시도하며 팩 변경 시 숨긴다', async () => {
  packs.aaa.runs = [makeRun(true, true)];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path, init) => {
    if (path === '/packs/aaa/benchmark') return reads(path) === 1 ? json({ detail: '벤치마크 실패' }, 500)
      : json({ count: 1, runs: [], markdown: '# 런 비교\n\n| 런 | 승률 |\n| --- | --- |\n| run-a | 70% |' });
    return original(path, init);
  });
  page(); await choose(); await settle();
  expect(reads('/packs/aaa/benchmark')).toBe(0);
  await userEvent.click(screen.getByRole('button', { name: '벤치마크 보기' }));
  const result = within(screen.getByRole('region', { name: '벤치마크 결과' }));
  expect(await result.findByRole('alert')).toHaveTextContent('벤치마크 실패');
  await userEvent.click(screen.getByRole('button', { name: '벤치마크 보기' }));
  expect(await result.findByRole('heading', { name: '런 비교' })).toBeVisible();
  expect(result.getByRole('cell', { name: '70%' })).toBeVisible();
  expect(reads('/packs/aaa/benchmark')).toBe(2);
  await choose('bbb');
  expect(screen.queryByRole('button', { name: '벤치마크 보기' })).not.toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: '런 비교' })).not.toBeInTheDocument();
});

it('팩 전환 뒤 도착한 벤치마크는 새 팩 결과에 섞이지 않는다', async () => {
  packs.aaa.runs = packs.bbb.runs = [makeRun(true, true)];
  const original = fetcher.getMockImplementation()!;
  let release!: () => void; const gate = new Promise<void>(resolve => { release = resolve; });
  fetcher.mockImplementation(async (path, init) => {
    if (path === '/packs/aaa/benchmark') { await gate; return json({ count: 1, runs: [], markdown: '# 이전 팩 비교' }); }
    return original(path, init);
  });
  page(); await choose(); await userEvent.click(screen.getByRole('button', { name: '벤치마크 보기' }));
  await choose('bbb'); await act(async () => release()); await settle();
  expect(screen.queryByRole('heading', { name: '이전 팩 비교' })).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: '벤치마크 결과' })).not.toBeInTheDocument();
  expect(reads('/packs/bbb/benchmark')).toBe(0);
});

it.each(['kiln.judge', 'kiln.export'])('%s 이벤트는 현재 팩 상세와 목록을 갱신하고 다른 팩이면 목록만 갱신한다', async kind => {
  jobs = [makeJob('run-action', kind, { pack: 'aaa', run: 'run-a' })];
  page(); await choose(); await settle();
  const detail = reads('/packs/aaa'), list = reads('/packs'), history = reads('/jobs?limit=1000');
  packs.aaa.runs = [{ ...makeRun(true, true), exports: ['model-q8_0.gguf'] }];
  jobs[0].state = 'succeeded'; act(() => hub.emit({ type: 'job', id: 'run-action' }));
  expect(await screen.findByText('model-q8_0.gguf')).toBeVisible();
  expect(reads('/packs/aaa')).toBe(detail + 1); expect(reads('/packs')).toBe(list + 1);
  jobs.push(makeJob('other-action', kind, { pack: 'bbb', run: 'run-b' }));
  act(() => hub.emit({ type: 'job', id: 'other-action' })); await settle();
  expect(reads('/packs/aaa')).toBe(detail + 1); expect(reads('/packs')).toBe(list + 2);
  expect(reads('/jobs?limit=1000')).toBe(history);
});

describe('학습 결과 받기·대화 테스트', () => {
  const exported = (): Run => ({ ...makeRun(true, true), exports: ['model-q4_k_m.gguf', 'model-q8_0.gguf'] });
  let chats: { quant: string; messages: { role: string; content: string }[]; system?: string }[];
  let chatStatus: number;
  beforeEach(() => {
    chats = []; chatStatus = 200;
    const original = fetcher.getMockImplementation()!;
    fetcher.mockImplementation(async (path, init) => {
      if (path === '/character-chat') return json({ url: 'http://127.0.0.1:11434', ok: true, version: '0.33.3' });
      if (path === '/packs/aaa/runs/run-a/chat' && init?.method === 'POST') {
        const body = JSON.parse(init.body as string); chats.push(body);
        if (chatStatus !== 200) return json({ detail: 'Ollama 대화 실패' }, chatStatus);
        return json({ model: 'wm-aaa-run-a-q4_k_m', quant: body.quant, created: chats.length === 1, reply: `답: ${body.messages.at(-1).content}` });
      }
      if (path === '/packs/aaa/runs/run-a/adapter') return new Response('adapter');
      if (path.startsWith('/packs/aaa/runs/run-a/exports/')) return new Response('gguf');
      return original(path, init);
    });
  });

  it('검증된 런에서 어댑터·GGUF·Modelfile을 인증 요청으로 받는다', async () => {
    packs.aaa.runs = [exported(), { ...makeRun(false, true), run: 'invalid', exports: ['model-q4_k_m.gguf'] }];
    const createUrl = vi.spyOn(URL, 'createObjectURL').mockImplementation(() => 'blob:x');
    const names: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { names.push(this.download); });
    page(); await choose();
    const table = within(screen.getByRole('region', { name: '학습 런 목록' }));
    expect(table.getAllByRole('button', { name: '어댑터 받기' })).toHaveLength(1);
    expect(table.queryByRole('region', { name: 'invalid 받기' })).not.toBeInTheDocument();
    await userEvent.click(table.getByRole('button', { name: '어댑터 받기' }));
    await userEvent.click(table.getByRole('button', { name: 'GGUF 받기 (q8_0)' }));
    await userEvent.click(table.getByRole('button', { name: 'Modelfile 받기 (q4_k_m)' }));
    await waitFor(() => expect(names).toEqual(['aaa-run-a-adapter.tar', 'model-q8_0.gguf', 'Modelfile.q4_k_m']));
    expect(fetcher.mock.calls.map(([path]) => path).filter(path => path.startsWith('/packs/aaa/runs/run-a/'))).toEqual([
      '/packs/aaa/runs/run-a/adapter', '/packs/aaa/runs/run-a/exports/model-q8_0.gguf', '/packs/aaa/runs/run-a/exports/Modelfile.q4_k_m']);
    const headers = new Headers(fetcher.mock.calls.find(([path]) => path === '/packs/aaa/runs/run-a/adapter')![1]!.headers);
    expect(headers.get('Authorization')).toBe('Bearer token');
    expect(createUrl).toHaveBeenCalledTimes(3);
    click.mockRestore(); createUrl.mockRestore();
  });

  it('GGUF가 없는 런은 대화 테스트를 열 수 없다', async () => {
    packs.aaa.runs = [makeRun(true, true)];
    page(); await choose();
    const table = within(screen.getByRole('region', { name: '학습 런 목록' }));
    expect(table.getByRole('button', { name: '어댑터 받기' })).toBeVisible();
    expect(table.queryByRole('button', { name: '대화 테스트' })).not.toBeInTheDocument();
  });

  it('대화 테스트: 고른 GGUF로 이어지는 대화를 보내고 실패하면 입력을 돌려준다', async () => {
    packs.aaa.runs = [exported()];
    page(); await choose();
    await userEvent.click(screen.getByRole('button', { name: '대화 테스트' }));
    const panel = within(await screen.findByRole('region', { name: '캐릭터 대화 테스트' }));
    expect(await panel.findByText('Ollama 0.33.3 연결됨 (http://127.0.0.1:11434)')).toBeVisible();
    await userEvent.type(panel.getByRole('textbox', { name: '메시지' }), '안녕');
    await userEvent.click(panel.getByRole('button', { name: '보내기' }));
    expect(await panel.findByText('답: 안녕')).toBeVisible();
    expect(panel.getByText('Ollama에 wm-aaa-run-a-q4_k_m 모델을 등록했습니다.')).toBeVisible();
    await userEvent.type(panel.getByRole('textbox', { name: '시스템 프롬프트 (선택)' }), '너는 하늘');
    await userEvent.type(panel.getByRole('textbox', { name: '메시지' }), '뭐해');
    await userEvent.click(panel.getByRole('button', { name: '보내기' }));
    expect(await panel.findByText('답: 뭐해')).toBeVisible();
    expect(chats).toEqual([
      { quant: 'q4_k_m', messages: [{ role: 'user', content: '안녕' }] },
      { quant: 'q4_k_m', system: '너는 하늘', messages: [{ role: 'user', content: '안녕' }, { role: 'assistant', content: '답: 안녕' }, { role: 'user', content: '뭐해' }] },
    ]);
    chatStatus = 502;
    await userEvent.type(panel.getByRole('textbox', { name: '메시지' }), '실패');
    await userEvent.click(panel.getByRole('button', { name: '보내기' }));
    expect(await panel.findByText('Ollama 대화 실패')).toBeVisible();
    expect(panel.getByRole('textbox', { name: '메시지' })).toHaveValue('실패');
    expect(panel.queryByText('실패', { selector: 'span,p' })).toBeNull();
    await userEvent.click(panel.getByRole('button', { name: '대화 지우기' }));
    expect(panel.queryByText('답: 안녕')).not.toBeInTheDocument();
    await userEvent.click(panel.getByRole('button', { name: '닫기' }));
    expect(screen.queryByRole('region', { name: '캐릭터 대화 테스트' })).not.toBeInTheDocument();
  });

  it('대화 테스트: Ollama에 닿지 않으면 안내하고 보내기를 막는다', async () => {
    packs.aaa.runs = [exported()];
    const original = fetcher.getMockImplementation()!;
    fetcher.mockImplementation(async (path, init) => path === '/character-chat'
      ? json({ url: 'http://127.0.0.1:11434', ok: false, error: 'Ollama에 닿지 않습니다: refused' }) : original(path, init));
    page(); await choose();
    await userEvent.click(screen.getByRole('button', { name: '대화 테스트' }));
    const panel = within(await screen.findByRole('region', { name: '캐릭터 대화 테스트' }));
    expect(await panel.findByText(/ollama serve를 켜거나 WORLD_MAKER_OLLAMA_URL/)).toBeVisible();
    await userEvent.type(panel.getByRole('textbox', { name: '메시지' }), '안녕');
    expect(panel.getByRole('button', { name: '보내기' })).toHaveAttribute('aria-disabled', 'true');
    expect(chats).toEqual([]);
  });
});
