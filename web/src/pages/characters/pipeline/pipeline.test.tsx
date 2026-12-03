import { useEffect, useState } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { worldMakerTheme } from '../../../core/theme';
import { createApi, EventHub, useCore } from '../../../core';
import { RouteContext, type Route } from '../../../nav/route';
import { mockFetch } from '../../../test/fetch';
import { mockMatchMedia } from '../../../test/matchMedia';
import Characters from '../Characters';
import type { Bake, PipelineRow, PipelineRun } from './model';

vi.mock('../../../core', async importOriginal => ({ ...await importOriginal<typeof import('../../../core')>(), useCore: vi.fn() }));
let fetcher: ReturnType<typeof mockFetch>;
let events: EventHub;
let media: ReturnType<typeof mockMatchMedia>;
let rows: PipelineRow[];
const toast = vi.fn();
const run = (patch: Partial<PipelineRun> = {}): PipelineRun => ({ job: 'pipeline-job', state: 'running', through: 'character', slots: {}, world: null, model: null, gpu: null, step: 'canon', stop: null, ...patch });
const bake = (patch: Partial<Bake> = {}): Bake => ({ run: 'last-run', job: 'bake-job', round: 2, model: 'model-a', gpu: 'A100', verified: true, pass: true, ...patch });
const row = (patch: Partial<PipelineRow> = {}): PipelineRow => ({ pack: 'teto', name: '테토', token: 'ch_teto', version: 'v1', character: 'ready', stale: [], run: null, bake: null, open_bake: null, ...patch });
const posts = () => fetcher.requests.filter(request => request.method === 'POST');
// Shell 계약은 가짜 메뉴로 두고, 화면은 실제 주소 인자를 받는다.
const view = { id: 'test', label: '시험', param: true, load: async () => ({ default: Characters }) };
const menu = { id: 'test', label: '시험', views: [view], mobile: true, icon: null };
function Harness() {
  const [hash, setHash] = useState(location.hash);
  useEffect(() => { const change = () => setHash(location.hash); window.addEventListener('hashchange', change); return () => window.removeEventListener('hashchange', change); }, []);
  const param = hash.split('/')[3];
  const route: Route = { menu, view, param: param ? decodeURIComponent(param) : undefined };
  return <Theme theme={worldMakerTheme} mode="light"><RouteContext value={route}><Characters /></RouteContext></Theme>;
}
async function mount(param?: string) {
  history.replaceState(null, '', `#/characters/list${param ? `/${encodeURIComponent(param)}` : ''}`);
  const result = render(<Harness />);
  await waitFor(() => expect(screen.queryByRole('progressbar', { name: '읽는 중…' })).not.toBeInTheDocument());
  return result;
}
async function choose(label: string, option: string) {
  await userEvent.click(screen.getByRole('combobox', { name: label }));
  await userEvent.click(await screen.findByRole('option', { name: option }));
}
async function openNew() { await userEvent.click(screen.getByRole('button', { name: '새 캐릭터' })); }
function start() { return screen.getByRole('button', { name: '시작' }); }
function submitStart() { act(() => { fireEvent.submit(start().closest('form')!); }); }
async function closeNew() { await userEvent.click(within(screen.getByRole('dialog', { name: '새 캐릭터' })).getByRole('button', { name: /닫기|Close/i })); }
beforeEach(() => {
  media = mockMatchMedia(false); history.replaceState(null, '', location.pathname);
  rows = [row()]; toast.mockClear(); fetcher = mockFetch(); events = new EventHub();
  vi.mocked(useCore).mockReturnValue({ api: createApi(() => 'token', vi.fn()), events, toast, role: 'user', build: undefined, hidden: false, setHidden: vi.fn() });
  fetcher.on('/pipeline', () => Response.json(rows));
  fetcher.json('/packs', [{ id: 'teto', name: '테토', token: 'ch_teto', stages: { S1: '확정', S2: '재실행 필요', S5: '미시작' }, stale: ['canon.md'] }]);
  fetcher.json('/jobs?limit=1000', []);
  fetcher.json('/pack-registry/_worlds.json', { worlds: [{ id: 'harbor', name: '항구', genre: '판타지', cast: { teto: 'home' } }] });
  fetcher.json('/kiln/profile', { models: ['model-a', 'model-b'], gpus: ['A100', 'T4'], default_model: 'model-a', default_gpu: 'A100' });
  fetcher.json('/jobs', { id: 'accepted' }, 202, 'POST');
  fetcher.json('/jobs/pipeline-job/cancel', {}, 202, 'POST');
  fetcher.json('/visual/profile', { default_style: 'krea2', styles: {
    krea2: { workflow: 'krea-txt2img', trainer: 'ai-toolkit', train_blocked: null },
    h3: { workflow: 'h3-image-t2i', trainer: 'ai-toolkit', train_blocked: 'LoKr 자리가 없습니다' } } });
});
afterEach(() => { cleanup(); fetcher.restore(); media.restore(); });

describe('캐릭터 목록과 진행 상세', () => {
  it.each([false, true])('카드의 이름·세계·단계·다음 동작과 위험 끝 칸을 보존한다 (휴대폰=%s)', async mobile => {
    media.setMobile(mobile); rows = [row({ run: run(), stale: ['canon.md'] })];
    await mount();
    expect(screen.getByRole('heading', { level: 1, name: '캐릭터' })).toBeVisible();
    expect(screen.getByText('1명')).toBeVisible();
    const card = screen.getByRole('region', { name: '테토' });
    expect(within(card).getByRole('img', { name: '테토' })).toBeVisible();
    expect(within(card).getByText('ch_teto · v1 · 소속 · 항구')).toBeVisible();
    expect(within(card).getByRole('progressbar', { name: '컨셉 확정' })).toHaveAttribute('aria-valuenow', '100');
    expect(within(card).getByRole('progressbar', { name: '정본 진행 중' })).toBeVisible();
    expect(within(card).getByRole('progressbar', { name: '데이터 미시작' })).toBeVisible();
    expect(within(card).getByRole('progressbar', { name: '학습 없음' })).toBeVisible();
    const slot = within(card).getByRole('button', { name: '취소' }).parentElement!;
    expect(slot.parentElement!.lastElementChild).toBe(slot);
    rows = [row({ character: 'partial' })]; await act(async () => events.emit({ type: 'job' }));
    await waitFor(() => expect(within(card).queryByRole('button', { name: '취소' })).not.toBeInTheDocument());
    expect(slot).toBeEmptyDOMElement();
    expect(within(card).getByRole('progressbar', { name: '정본 재실행 필요' })).toBeVisible();
    expect(within(card).getByRole('button', { name: '이어 가기' }).parentElement).not.toBe(slot);
  });
  it.each([
    ['합격 (2회차)', bake(), 'ready', '리포트', '학습 통과'],
    ['불합격 (2회차)', bake({ pass: false }), 'ready', '이어서 더 학습', '학습 미통과'],
    ['판정 없음 (2회차)', bake({ verified: false, pass: null }), 'ready', '다시 학습', '학습 미통과'],
    ['생성 미완', null, 'partial', '이어 가기', '학습 없음'],
    ['생성 끝 · 학습 전', null, 'ready', '학습까지 보내기', '학습 없음'],
  ] as const)('상태 %s는 기존 줄 규칙에 맞는 다음 동작 하나를 보인다', async (text, lastBake, character, action, stage) => {
    rows = [row({ bake: lastBake, character })]; await mount(); const card = screen.getByRole('region', { name: '테토' });
    expect(within(card).getByText(text, { exact: true })).toBeVisible();
    expect(within(card).getAllByRole('button').map(button => button.textContent)).toEqual([action]);
    expect(within(card).getByRole('progressbar', { name: stage })).toBeVisible();
  });
  it.each(Object.entries({ concept: '컨셉 만드는 중', canon: '설정 문서 만드는 중', coverage: '학습 계획표 만드는 중', items: '질문·답 만드는 중', eval: '시험 문항 만드는 중', audit: '전체 검사 중', repair: '검사에 걸린 질문·답 고치는 중', 'bake-wait': '학습 차례 대기', bake: '학습 중' }))('열린 실행 %s의 상태와 취소를 보인다', async (step, label) => {
    rows = [row({ run: run({ step }) })]; await mount(); const card = screen.getByRole('region', { name: '테토' });
    expect(within(card).getByText(label)).toBeVisible(); expect(within(card).getByRole('button', { name: '취소' })).toBeVisible();
  });
  it.each([
    ['succeeded', 'bake', '학습 중', '실행 완료 · 마지막 단계: 학습'],
    ['failed', 'canon', '설정 문서 만드는 중', '실행 실패 · 마지막 단계: 설정 문서 생성'],
    ['cancelled', 'concept', '컨셉 만드는 중', '실행 취소 · 마지막 단계: 컨셉 생성'],
    ['succeeded', null, '설정 문서 만드는 중', '실행 완료 · 단계 기록 없음'],
    ['cancelled', 'unknown-step', '설정 문서 만드는 중', '실행 취소 · 마지막 단계: unknown-step'],
  ] as const)('진행 탭은 %s 실행의 마지막 단계 %s를 현재 진행형과 구분한다', async (state, step, activeLabel, summary) => {
    rows = [row({ character: 'partial', run: run({ through: 'bake', step: step === null || step === 'unknown-step' ? 'canon' : step }) })];
    const mounted = await mount('teto');
    const progress = () => within(screen.getByRole('tabpanel', { name: '진행' }));
    expect(progress().getByText(activeLabel)).toBeVisible();
    rows = [row({ character: state === 'succeeded' ? 'ready' : 'partial',
      bake: state === 'succeeded' && step === 'bake' ? bake() : null,
      run: run({ state: state!, through: 'bake', step, stop: state === 'failed' ? { at: step!, reason: '생성 실패', job: 'reason-job' } : null }) })];
    await act(async () => events.emit({ type: 'job', id: 'pipeline-job' }));
    expect(await progress().findByText(summary!)).toBeVisible();
    expect(progress().queryByText(activeLabel, { exact: true })).not.toBeInTheDocument();
    if (state === 'failed') expect(progress().getByText('생성에서 멈춤 — 생성 실패')).toBeVisible();
    expect(progress().getByRole('button', { name: '로그' })).toBeVisible();
    mounted.unmount(); await mount('teto');
    expect(progress().getByText(summary!)).toBeVisible();
    expect(progress().queryByText(activeLabel, { exact: true })).not.toBeInTheDocument();
  });
  it('팩 없는 실행도 카드로 보이고 주소의 rowKey로 진행만 연다', async () => {
    rows = [row({ pack: null, name: null, token: null, version: null, character: 'none', run: run({ state: 'queued', world: 'harbor' }) })];
    await mount(); const card = screen.getByRole('region', { name: '새 캐릭터 · 항구' });
    expect(within(card).getByText('차례 대기')).toBeVisible();
    fireEvent.keyDown(card, { key: 'Enter' });
    expect(await screen.findByRole('heading', { level: 1, name: '새 캐릭터 · 항구' })).toBeVisible();
    expect(location.hash).toBe('#/characters/list/job%3Apipeline-job');
    expect(screen.getAllByRole('tab')).toHaveLength(1);
    expect(screen.getByRole('tab', { name: '진행' })).toHaveAttribute('aria-selected', 'true');
    const progress = within(screen.getByRole('tabpanel', { name: '진행' }));
    for (const label of ['컨셉', '정본', '데이터', '학습']) expect(progress.getByText(label)).toBeVisible();
    expect(progress.getByRole('button', { name: '로그' })).toBeVisible();
    expect(screen.queryByRole('button', { name: '공장에서 보기' })).not.toBeInTheDocument();
    expect(posts()).toHaveLength(0);
  });
  it('팩 없는 실행에 팩이 배정되어도 같은 실행의 상세와 로그를 유지하고 팩 주소로 전환한다', async () => {
    const currentRun = run({ step: 'concept' });
    rows = [row({ pack: null, name: null, token: null, version: null, character: 'none', run: currentRun })];
    fetcher.on('/jobs/pipeline-job/logs?offset=0', () => new Response('같은 실행의 로그'));
    await mount('job:pipeline-job');
    expect(screen.getByRole('heading', { level: 1, name: '새 캐릭터 · 세계 미지정' })).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: '로그' }));
    expect(await screen.findByText('같은 실행의 로그')).toBeVisible();
    rows = [row({ character: 'partial', run: { ...currentRun, step: 'canon' } })];
    await act(async () => events.emit({ type: 'job', id: 'pipeline-job' }));
    expect(await screen.findByRole('heading', { level: 1, name: '테토' })).toBeVisible();
    await waitFor(() => expect(location.hash).toBe('#/characters/list/teto'));
    expect(screen.queryByText('캐릭터를 찾을 수 없습니다.')).not.toBeInTheDocument();
    expect(screen.getByText('같은 실행의 로그')).toBeVisible();
    expect(screen.getByRole('tabpanel', { name: '진행' })).toHaveTextContent('pipeline-job');
    expect(screen.getByRole('button', { name: '로그' })).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: '취소' }));
    await userEvent.click(within(screen.getByRole('dialog', { name: '실행을 취소할까요?' })).getByRole('button', { name: '실행 취소' }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(new URL(posts()[0].url).pathname).toBe('/jobs/pipeline-job/cancel');
  });
  it.each(['목록', '상세'])('pack 이벤트 없이 감사 작업만 끝나도 %s의 S5 단계가 갱신된다', async surface => {
    let audited = false;
    rows = [row({ character: 'partial' })];
    fetcher.on('/packs', () => Response.json([{ id: 'teto', name: '테토', token: 'ch_teto',
      stages: { S1: '확정', S2: '확정', S5: audited ? '확정' : '진행 중' }, stale: [] }]));
    await mount(surface === '목록' ? undefined : 'teto');
    if (surface === '목록') expect(await screen.findByRole('progressbar', { name: '데이터 진행 중' })).toBeVisible();
    else expect(screen.getByRole('list', { name: '캐릭터 단계' })).toHaveTextContent('데이터 진행 중');
    const before = fetcher.requests.filter(request => new URL(request.url).pathname === '/packs').length;
    // factory.audit는 원본을 바꾸지 않는다. 완료 알림은 job 이벤트 하나뿐이다.
    audited = true; rows = [row({ run: run({ state: 'succeeded', step: 'audit' }) })];
    fetcher.json('/jobs/audit-job', { id: 'audit-job', kind: 'factory.audit', state: 'succeeded', params: { pack: 'teto' }, created_at: '2026-11-18T00:00:00Z', outputs: [] });
    await act(async () => events.emit({ type: 'job', id: 'audit-job' }));
    if (surface === '목록') {
      expect(await screen.findByRole('progressbar', { name: '데이터 확정' })).toHaveAttribute('aria-valuenow', '100');
      expect(screen.queryByRole('progressbar', { name: '데이터 진행 중' })).not.toBeInTheDocument();
    } else {
      await waitFor(() => expect(screen.getByRole('list', { name: '캐릭터 단계' })).toHaveTextContent('데이터 확정'));
      const progress = within(screen.getByRole('tabpanel', { name: '진행' }));
      expect(progress.getByText('데이터').parentElement).toHaveTextContent('확정');
    }
    expect(fetcher.requests.filter(request => new URL(request.url).pathname === '/packs').length).toBeGreaterThan(before);
  });
  it('열린 재학습은 과거 파이프라인 실패보다 카드·상세·다음 할 일에서 우선한다', async () => {
    const failedRun = run({ state: 'failed', through: 'bake', step: 'bake', stop: { at: 'bake', reason: '이전 학습 불합격', job: 'bake-job' } });
    rows = [row({ run: failedRun, bake: bake({ pass: false }) })];
    await mount('teto');
    expect(screen.getByRole('list', { name: '캐릭터 단계' })).toHaveTextContent('학습 실패');
    await userEvent.click(screen.getByRole('link', { name: '← 캐릭터' }));
    const card = await screen.findByRole('region', { name: '테토' });
    fetcher.on('/jobs', () => {
      rows = [row({ run: failedRun, bake: bake({ pass: false }), open_bake: 'retry-job' })];
      return Response.json({ id: 'retry-job' });
    }, 'POST');
    await userEvent.click(within(card).getByRole('button', { name: '이어서 더 학습' }));
    await waitFor(() => expect(within(card).getByRole('progressbar', { name: '학습 진행 중' })).toBeVisible());
    expect(rows[0].run?.state).toBe('failed');
    expect(await posts()[0].json()).toEqual({ kind: 'kiln.bake', params: { pack: 'teto', model: 'model-a', gpu: 'A100', resume: 'last-run' } });
    await userEvent.click(within(card).getByRole('heading'));
    expect(await screen.findByRole('heading', { level: 1, name: '테토' })).toBeVisible();
    expect(screen.getByRole('list', { name: '캐릭터 단계' })).toHaveTextContent('학습 진행 중');
    expect(screen.getByRole('list', { name: '캐릭터 단계' })).not.toHaveTextContent('학습 실패');
    const progress = within(screen.getByRole('tabpanel', { name: '진행' }));
    expect(progress.getByText('학습').parentElement).toHaveTextContent('진행 중');
    expect(progress.queryByText('실패')).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: '다음 할 일' })).toHaveTextContent('학습 중');
    expect(screen.getByRole('region', { name: '다음 할 일' })).not.toHaveTextContent('멈춤');
  });
  it('카드 누름으로 상세 머리·Stepper·다음 할 일·다섯 탭을 같은 상세에서 본다', async () => {
    rows = [row({ character: 'partial', stale: ['canon.md'] })]; await mount();
    await userEvent.click(within(screen.getByRole('region', { name: '테토' })).getByRole('heading'));
    expect(await screen.findByRole('heading', { level: 1, name: '테토' })).toBeVisible();
    expect(screen.getByRole('list', { name: '캐릭터 단계' })).toHaveTextContent('정본 재실행 필요');
    expect(screen.getByRole('region', { name: '다음 할 일' })).toHaveTextContent('재실행 필요: canon.md');
    expect(screen.getByRole('tabpanel', { name: '진행' })).toBeVisible();
    expect(screen.getAllByRole('tab')).toHaveLength(5);
    for (const label of ['진행', '원본', '그림', '작업 기록', '학습']) expect(screen.getByRole('tab', { name: label })).toBeVisible();
    expect(screen.queryByRole('button', { name: '공장에서 보기' })).not.toBeInTheDocument();
    expect(location.hash).toBe('#/characters/list/teto');
  });
  it('주소가 바뀌면 이전 팩 로그·리포트를 보이지 않는다', async () => {
    rows = [row({ bake: bake() }), row({ pack: 'other', name: '다른 캐릭터', bake: null })];
    fetcher.on('/jobs/bake-job/outputs/report.md', () => new Response('# 테토 리포트'));
    await mount('teto');
    await userEvent.click(within(screen.getByRole('tabpanel', { name: '진행' })).getByRole('button', { name: '리포트' }));
    expect(await screen.findByRole('heading', { name: '테토 리포트' })).toBeVisible();
    await act(async () => { location.hash = '#/characters/list/other'; });
    expect(await screen.findByRole('heading', { level: 1, name: '다른 캐릭터' })).toBeVisible();
    expect(screen.queryByRole('heading', { name: '테토 리포트' })).not.toBeInTheDocument();
  });
  it('이어 가기는 이전 출발점·단계·학습 조건으로 접수하고 멈춘 근거 로그를 읽는다', async () => {
    rows = [row({ pack: null, name: null, character: 'partial', run: run({ state: 'failed', through: 'bake', world: 'harbor', model: 'model-a', gpu: 'A100', stop: { at: 'bake-wait', reason: '서버 종료', job: 'reason-job' } }) })];
    fetcher.on('/jobs/reason-job/logs?offset=0', () => new Response('중단 로그'));
    await mount('job:pipeline-job');
    expect(screen.getByRole('region', { name: '다음 할 일' })).toHaveTextContent('학습에서 멈춤 — 서버 종료');
    await userEvent.click(screen.getByRole('button', { name: '이어 가기' }));
    await waitFor(() => expect(posts()).toHaveLength(1)); expect(await posts()[0].json()).toEqual({ kind: 'pipeline.run', params: { world: 'harbor', through: 'bake', model: 'model-a', gpu: 'A100' } });
    await userEvent.click(screen.getByRole('button', { name: '이유 보기' }));
    expect(await screen.findByText('중단 로그')).toBeVisible();
    expect(within(screen.getByRole('region', { name: '리포트 · 멈춘 이유' })).getByRole('button', { name: /copy|복사/i })).toBeVisible();
  });
  it.each([['다시 학습', bake({ verified: false, pass: null }), {}], ['이어서 더 학습', bake({ pass: false }), { resume: 'last-run' }]] as const)('%s은 마지막 런 조건으로 한 회차를 접수한다', async (label, lastBake, extra) => {
    rows = [row({ bake: lastBake })]; await mount(); await userEvent.click(screen.getByRole('button', { name: label }));
    await waitFor(() => expect(posts()).toHaveLength(1)); expect(await posts()[0].json()).toEqual({ kind: 'kiln.bake', params: { pack: 'teto', model: 'model-a', gpu: 'A100', ...extra } });
  });
  it('리포트 동작은 상세 진행 탭에서 근거 파일과 읽기 오류를 보인다', async () => {
    rows = [row({ bake: bake() })]; fetcher.on('/jobs/bake-job/outputs/report.md', () => new Response('# 이름 테스트 리포트'));
    await mount(); await userEvent.click(screen.getByRole('button', { name: '리포트' }));
    expect(await screen.findByRole('heading', { name: '이름 테스트 리포트' })).toBeVisible();
    await userEvent.click(screen.getByRole('tab', { name: '원본' }));
    expect(screen.getByRole('tabpanel', { name: '원본' })).toBeVisible();
    fetcher.json('/jobs/bake-job/outputs/report.md', { detail: '리포트 없음' }, 404);
    await userEvent.click(within(screen.getByRole('region', { name: '다음 할 일' })).getByRole('button', { name: '리포트' }));
    expect(screen.getByRole('tab', { name: '진행' })).toHaveAttribute('aria-selected', 'true');
    expect(await within(screen.getByRole('region', { name: '리포트 · 멈춘 이유' })).findByRole('alert')).toHaveTextContent('리포트 없음');
  });
  it('취소는 확인 뒤에 보내고 확인 창의 취소는 요청하지 않는다', async () => {
    rows = [row({ run: run() })]; await mount(); await userEvent.click(screen.getByRole('button', { name: '취소' }));
    const dialog = screen.getByRole('dialog', { name: '실행을 취소할까요?' });
    expect(within(dialog).getByRole('button', { name: '취소' })).toHaveFocus(); expect(posts()).toHaveLength(0);
    await userEvent.click(within(dialog).getByRole('button', { name: '취소' })); expect(posts()).toHaveLength(0);
    await userEvent.click(screen.getByRole('button', { name: '취소' })); await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: '실행 취소' }));
    await waitFor(() => expect(posts()).toHaveLength(1)); expect(new URL(posts()[0].url).pathname).toBe('/jobs/pipeline-job/cancel');
  });
  it('읽는 중·빈 목록·목록 오류를 구별한다', async () => {
    let release!: (response: Response) => void;
    fetcher.on('/pipeline', () => new Promise<Response>(resolve => { release = resolve; }));
    render(<Harness />); expect(screen.getByRole('progressbar', { name: '읽는 중…' })).toBeVisible();
    await waitFor(() => expect(release).toBeTypeOf('function')); await act(async () => release(Response.json([])));
    expect(await screen.findByText('아직 캐릭터가 없습니다.')).toBeVisible();
    fetcher.json('/pipeline', { detail: '목록 없음' }, 500); await act(async () => events.emit({ type: 'job' }));
    expect(await within(screen.getByRole('region', { name: '캐릭터' })).findByRole('alert')).toHaveTextContent('진행 상황 읽기 실패: 목록 없음');
  });
});

describe('새 캐릭터 대화상자와 접수 잠금', () => {
  it('새 출발은 확인 창 없이 같은 잠금으로 한 번만 접수한다', async () => {
    let release!: (response: Response) => void; fetcher.on('/jobs', () => new Promise<Response>(resolve => { release = resolve; }), 'POST');
    await mount(); await openNew(); submitStart(); submitStart();
    await waitFor(() => expect(posts()).toHaveLength(1)); expect(await posts()[0].json()).toEqual({ kind: 'pipeline.run', params: { slots: {}, through: 'character' } });
    expect(screen.getAllByRole('dialog')).toHaveLength(1);
    await act(async () => release(Response.json({ id: 'accepted' }))); await waitFor(() => expect(screen.queryByRole('dialog', { name: '새 캐릭터' })).not.toBeInTheDocument());
  });
  it.each(['새 캐릭터', '있는 캐릭터'])('%s 학습까지는 선택한 조건과 CU 경고를 쓴다', async origin => {
    await mount(); await openNew();
    if (origin === '있는 캐릭터') { await choose('출발', origin); await choose('팩', '테토 · ch_teto'); } else await choose('세계', '항구 · 판타지');
    await choose('어디까지', '학습까지'); expect(screen.getByText('학습은 확인 없이 바로 진행되고 CU가 나갑니다')).toBeVisible();
    await choose('모델', 'model-b'); await choose('GPU', 'T4'); submitStart();
    await waitFor(() => expect(posts()).toHaveLength(1)); expect(await posts()[0].json()).toEqual({ kind: 'pipeline.run', params: { ...(origin === '있는 캐릭터' ? { pack: 'teto' } : { world: 'harbor' }), through: 'bake', model: 'model-b', gpu: 'T4' } });
  });
  it('그림 단계는 학습까지 되는 작풍만 고르고 고른 작풍을 함께 접수한다', async () => {
    await mount(); await openNew();
    await userEvent.click(screen.getByRole('combobox', { name: '그림 단계' }));
    expect(screen.queryByRole('option', { name: /h3/ })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole('option', { name: /krea2/ }));
    expect(screen.getByText('레퍼런스 생성과 정체성 LoRA 학습이 확인 없이 진행되고 CU가 나갑니다')).toBeVisible();
    submitStart();
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(await posts()[0].json()).toEqual({ kind: 'pipeline.run', params: { slots: {}, through: 'character', style: 'krea2' } });
  });
  it('접수 실패는 알리고 잠금을 풀어 다시 접수한다', async () => {
    fetcher.json('/jobs', { detail: '접수 실패' }, 400, 'POST'); await mount(); await openNew(); submitStart();
    await waitFor(() => expect(toast).toHaveBeenCalledWith('접수 실패')); expect(start()).not.toHaveAttribute('aria-disabled', 'true');
    submitStart(); await waitFor(() => expect(posts()).toHaveLength(2));
  });
  it('세계 404는 빈 선택이며 프로필 오류는 학습 접수만 끈다', async () => {
    fetcher.json('/pack-registry/_worlds.json', { detail: '없음' }, 404); fetcher.json('/kiln/profile', { detail: '프로필 없음' }, 500);
    await mount(); await openNew(); expect(screen.getByRole('combobox', { name: '세계' })).toHaveTextContent('세계 미지정 — 자유롭게');
    expect(within(screen.getByRole('dialog', { name: '새 캐릭터' })).getByRole('alert')).toHaveTextContent('학습 프로필 읽기 실패: 프로필 없음');
    expect(start()).not.toHaveAttribute('aria-disabled', 'true'); await choose('어디까지', '학습까지'); expect(start()).toHaveAttribute('aria-disabled', 'true');
  });
  it('메뉴·대화상자 왕복과 이벤트 갱신 뒤에도 작성값과 접수 잠금이 남는다', async () => {
    let release!: (response: Response) => void; fetcher.on('/jobs', () => new Promise<Response>(resolve => { release = resolve; }), 'POST');
    const first = await mount(); await openNew(); await choose('세계', '항구 · 판타지'); await choose('어디까지', '학습까지'); await choose('모델', 'model-b'); await choose('GPU', 'T4'); submitStart();
    await waitFor(() => expect(posts()).toHaveLength(1)); first.unmount(); await mount(); await openNew();
    expect(start()).toHaveAttribute('aria-disabled', 'true'); submitStart(); expect(posts()).toHaveLength(1);
    rows = [row({ version: 'v2' })]; await act(async () => events.emit({ type: 'pack' }));
    expect(screen.getByRole('combobox', { name: '모델' })).toHaveTextContent('model-b');
    await act(async () => release(Response.json({ id: 'accepted' }))); await waitFor(() => expect(start()).not.toHaveAttribute('aria-disabled', 'true'));
    await closeNew(); await openNew();
    expect(screen.getByRole('combobox', { name: '세계' })).toHaveTextContent('항구 · 판타지');
  });
  it('기존 팩 폼과 카드 학습 동작은 같은 pack 접수 잠금을 공유한다', async () => {
    rows = [row({ bake: bake({ pass: false }) })]; let release!: (response: Response) => void;
    fetcher.on('/jobs', () => new Promise<Response>(resolve => { release = resolve; }), 'POST');
    await mount(); await openNew(); await choose('출발', '있는 캐릭터'); await choose('팩', '테토 · ch_teto'); submitStart();
    await waitFor(() => expect(posts()).toHaveLength(1)); await closeNew();
    const more = screen.getByRole('button', { name: '이어서 더 학습' }); expect(more).toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(more); expect(posts()).toHaveLength(1);
    expect(await posts()[0].json()).toEqual({ kind: 'pipeline.run', params: { pack: 'teto', through: 'character' } });
    await act(async () => release(Response.json({ id: 'accepted' }))); await waitFor(() => expect(more).not.toHaveAttribute('aria-disabled', 'true'));
    await userEvent.click(more); await waitFor(() => expect(posts()).toHaveLength(2));
    await openNew(); expect(start()).toHaveAttribute('aria-disabled', 'true'); submitStart(); expect(posts()).toHaveLength(2);
    await act(async () => release(Response.json({ id: 'accepted2' })));
  });
  it.each(['queued', 'running', 'open-bake'])('열린 %s 실행·학습은 카드와 기존 팩 폼의 추가 접수를 막는다', async state => {
    rows = [row(state === 'open-bake' ? { open_bake: 'open-bake' } : { run: run({ state }) })]; await mount();
    const card = screen.getByRole('region', { name: '테토' }); expect(within(card).queryByRole('button', { name: /이어 가기|학습까지 보내기|다시 학습/ })).not.toBeInTheDocument();
    await openNew(); await choose('출발', '있는 캐릭터'); await choose('팩', '테토 · ch_teto'); expect(start()).toHaveAttribute('aria-disabled', 'true'); submitStart(); expect(posts()).toHaveLength(0);
    rows = [row()]; await act(async () => events.emit({ type: 'job' })); await waitFor(() => expect(start()).not.toHaveAttribute('aria-disabled', 'true'));
  });
  it('컨셉부터의 후보 생성·채택은 pipeline.run 없이 새 팩 상세로 간다', async () => {
    const job = { id: 'concept-job', kind: 'factory.generate', state: 'succeeded', params: { target: 'concept', mode: 'semi' }, conditions: { mode: 'semi' }, created_at: '2026-11-18T00:00:00Z', outputs: [{ name: 'concepts.json' }] };
    fetcher.json('/jobs?limit=1000', [job]);
    fetcher.json('/jobs/accepted', { ...job, id: 'accepted', state: 'queued' });
    fetcher.json('/jobs/concept-job/outputs/concepts.json', [{ concept: { name: '후보 팩', identity: '목소리', place: '항구', seeds: ['하나', '둘'] }, token: 'ch_cand' }]);
    fetcher.on('/packs', async () => { rows = [row({ pack: 'candidate', name: '후보 팩' })]; return Response.json({ id: 'candidate' }); }, 'POST');
    await mount(); await openNew(); await choose('출발', '컨셉부터');
    await userEvent.type(screen.getByRole('textbox', { name: '장르' }), '판타지');
    await userEvent.type(screen.getByRole('textbox', { name: '세계' }), '항구');
    await userEvent.click(screen.getByRole('button', { name: '컨셉 후보 생성' }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(await posts()[0].json()).toEqual({ kind: 'factory.generate', params: { target: 'concept', mode: 'semi', slots: { genre: '판타지', world: '항구' }, count: 1 } });
    await userEvent.click(await screen.findByRole('button', { name: 'concept-job · 컨셉 후보 보기' }));
    await userEvent.click(await screen.findByRole('button', { name: '이 후보로 새 팩 만들기' }));
    expect(await screen.findByRole('heading', { level: 1, name: '후보 팩' })).toBeVisible();
    expect(location.hash).toBe('#/characters/list/candidate');
    expect(screen.queryByRole('dialog', { name: '새 캐릭터' })).not.toBeInTheDocument();
    expect(posts()).toHaveLength(2);
    expect(await posts()[1].json()).toMatchObject({ token: 'ch_cand', mode: 'semi', from_job: 'concept-job' });
  });
  it('컨셉부터의 수동 팩 생성은 pipeline.run 없이 대화상자를 닫고 새 상세로 간다', async () => {
    fetcher.on('/packs', async () => { rows = [row({ pack: 'new', name: '새 팩' })]; return Response.json({ id: 'new' }); }, 'POST');
    await mount(); await openNew(); await choose('출발', '컨셉부터');
    fireEvent.change(screen.getByRole('textbox', { name: '컨셉 JSON (name·identity·place·seeds 2~3개)' }), { target: { value: '{"name":"새 팩"}' } });
    await userEvent.type(screen.getByRole('textbox', { name: '토큰 (ch_ + 이름에서 도출한 3~6자)' }), 'ch_new');
    await userEvent.click(screen.getByRole('button', { name: '수동 팩 만들기' }));
    expect(await screen.findByRole('heading', { level: 1, name: '새 팩' })).toBeVisible();
    expect(location.hash).toBe('#/characters/list/new'); expect(screen.queryByRole('dialog', { name: '새 캐릭터' })).not.toBeInTheDocument();
    expect(posts().filter(request => new URL(request.url).pathname === '/jobs')).toHaveLength(0);
  });
});
