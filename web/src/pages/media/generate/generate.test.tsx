import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { CoreProvider } from '../../../core';
import { jobStepLabel, type Job } from '../../../jobs/types';
import { OutputsProvider } from '../../../outputs';
import type { Session } from '../../sessions/types';
import { mockMatchMedia } from '../../../test/matchMedia';
import Generate from '../Generate';
import { fillFormFrom, genForm, startScene, type Catalog, type Workflow } from './genForm';

const workflows: Workflow[] = [
  { name: 'txt2img', description: '그림 만들기', params: {
    prompt: { type: 'text', default: '' },
    model: { type: 'text', default: 'base.safetensors' },
    lora: { type: 'text', optional: true },
    lora_strength: { type: 'float', default: 1 },
    lokr: { type: 'lora', optional: true, repeat: true }, lokr_strength: { type: 'float', default: 0.8 },
    width: { type: 'int', default: 864 }, height: { type: 'int', default: 1536 },
    steps: { type: 'int', default: 20, min: 1, max: 100 },
    seed: { type: 'int', default: 0 }, sampler: { type: 'choice', choices: ['euler', 'heun'], default: 'euler' },
  } },
  { name: 'i2v', description: '그림으로 영상 만들기', params: {
    image: { type: 'image' }, prompt: { type: 'text', default: 'motion' }, frames: { type: 'int', default: 16 },
  } },
];
let media: ReturnType<typeof mockMatchMedia>;
let fetcher: ReturnType<typeof vi.fn<(path: string, options?: RequestInit) => Promise<Response>>>;
let streams: ReadableStreamDefaultController<Uint8Array>[];
let sessions: Session[];
let start: Job[];
let uploadFails: boolean;
let loras: Catalog['loras'];
let jobs: Job[];
const OPEN_WORK = '/jobs?kind=gen.image&kind=gen.ab&state=queued&state=awaiting_confirm&state=running&limit=1000';
const FAILED_WORK = '/jobs?kind=gen.image&kind=gen.ab&state=failed&limit=1000';
const workJob = (id: string, state = 'running', kind = 'gen.image'): Job => ({
  id, state, kind, created_by: 'user', created_at: '2026-11-17T00:00:00Z', outputs: [],
});
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const posts = (path: string) => fetcher.mock.calls.filter(([p, o]) => p === path && o?.method === 'POST');
const jobBody = () => JSON.parse(posts('/jobs').at(-1)![1]!.body as string);
const submit = () => screen.getByRole('button', { name: /만들기$|큐에 넣기/ });
function mount() {
  return render(<Theme theme={neutralTheme} mode="light"><CoreProvider><OutputsProvider><Generate /></OutputsProvider></CoreProvider></Theme>);
}
async function ready() { mount(); await screen.findByRole('textbox', { name: '프롬프트' }); }
function openAdvanced() {
  const button = screen.queryByRole('button', { name: '고급', expanded: false });
  if (button) fireEvent.click(button);
}
function pickWorkflow(name: string) {
  fireEvent.click(screen.getByRole('checkbox', { name }));
}
const LABEL: Record<string, string> = { lora: 'LoRA', lokr: 'LoKr', lokr_strength: 'LoKr 세기', lora_strength: 'LoRA 세기' };
async function choose(label: string, option: string) {
  fireEvent.click(screen.getByRole('combobox', { name: label }));
  // LoRA 선택지는 이름 뒤에 출처 설명이 붙는다.
  await screen.findAllByRole('option');
  fireEvent.click(screen.queryByRole('option', { name: option }) ?? screen.getByRole('option', { name: n => n.startsWith(option) }));
}
function event(value: object) {
  act(() => streams.at(-1)!.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(value)}\n\n`)));
}
beforeEach(() => {
  genForm.reset(); localStorage.clear(); localStorage.setItem('wm.token', 'test');
  history.replaceState(null, '', '/');
  media = mockMatchMedia(false); streams = []; uploadFails = false; jobs = []; loras = [{ name: 'character.safetensors' }];
  sessions = [{ id: 's1', name: 'GPU 하나', state: 'active', gpu: 'L4', created_at: '2026-11-17T00:00:00Z', comfy_url: '' },
    { id: 's2', name: 'GPU 둘', state: 'active', gpu: 'A100', created_at: '2026-11-17T00:00:00Z', comfy_url: '' }];
  start = [];
  vi.stubGlobal('fetch', fetcher = vi.fn(async (path, options) => {
    if (path === '/me') return json({ role: 'user' });
    if (path === '/ui-build') return json({ ok: true });
    if (path === '/events') return new Response(new ReadableStream<Uint8Array>({ start(c) { streams.push(c); } }));
    if (path === '/workflows') return json(workflows);
    if (path === '/form-presets' && (options?.method ?? 'GET') === 'GET') return json([]);
    if (path === '/prompt-models') return json([]);
    if (path === '/loras') return json(loras);
    if (path === '/models') return json({ bundles: { base: { files: [
      { dest: 'checkpoints/base.safetensors' }, { dest: 'checkpoints/other.gguf' }, { dest: 'loras/fast-4steps.safetensors' },
    ] } } });
    if (path === '/state') return json({ sessions });
    if (path === '/jobs?kind=session.start&limit=1') return json(start);
    if (path === '/jobs?archived=false&limit=1000') return json(jobs.filter(job => !job.archived));
    if (path === '/jobs?archived=true&limit=1000') return json(jobs.filter(job => job.archived));
    if (/^\/jobs\/[^/]+\/outputs\//.test(path)) return new Response(new Blob(['image']));
    if (/^\/jobs\/[^/]+$/.test(path)) return json(jobs.find(job => path.endsWith(job.id)));
    if (path === OPEN_WORK || path === FAILED_WORK) {
      const q = new URL(path, 'http://test').searchParams;
      return json(jobs.filter(job => !job.archived && q.getAll('kind').includes(job.kind) && q.getAll('state').includes(job.state)).slice(0, 1000));
    }
    if (path === '/inputs') return uploadFails ? json({ detail: '업로드 실패' }, 500) : json({ ref: 'input:uploaded' });
    if (path.startsWith('/inputs/')) return new Response(new Blob(['image']));
    if (path === '/jobs' && options?.method === 'POST') return json({ id: 'new-job' });
    throw new Error(`예상하지 못한 요청: ${path}`);
  }));
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => 'blob:preview');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
});
afterEach(() => { cleanup(); media.restore(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it.each([0, 3, 1000])('최근 작업: %s개도 최신 작업부터 최대 12줄만 보인다', async count => {
  jobs = Array.from({ length: count }, (_, i) => ({ ...workJob(`j-${i}`, i % 2 ? 'failed' : 'queued'),
    created_at: new Date(Date.UTC(2026, 10, 17, 0, i)).toISOString() }));
  await ready();
  const list = await screen.findByRole('list', { name: '최근 작업 목록' });
  await waitFor(() => expect(within(list).queryAllByRole('listitem')).toHaveLength(Math.min(count, 12)));
  if (count) expect(within(list).getAllByRole('listitem')[0]).toHaveAccessibleName(`작업 j-${count - 1}`);
  else expect(await within(list).findByText('아직 없습니다')).toBeVisible();
  expect(screen.queryByRole('status', { name: '생성 작업 현황' })).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: /진행 중|실패/ })).not.toBeInTheDocument();
  expect(screen.getByRole('link', { name: '결과 전체 →' })).toHaveAttribute('href', '#/results/outputs');
});

it('최근 작업: A100 시작과 대기 작업이 섞여도 jobStepLabel만 보이며 job 이벤트로 바뀐다', async () => {
  start = [{ ...workJob('start', 'running', 'session.start'), params: { gpu: 'A100' },
    start_stage: { step: 'deliver', since: '2026-11-17T00:00:00Z', gpu_retries: 2, resends: 1 } }];
  jobs = ['queued', 'awaiting_confirm', 'running', 'failed'].map(state => ({ ...workJob(state, state), params: { workflow: 'txt2img', values: { prompt: `prompt-${state}` } }, error: state === 'failed' ? 'GPU 오류' : undefined }));
  await ready();
  for (const job of jobs) {
    const row = await screen.findByRole('listitem', { name: `작업 ${job.id}` });
    expect(within(row).getByText(jobStepLabel(job).trim())).toBeVisible();
    expect(within(row).getByText(`prompt-${job.state}`)).toBeVisible();
    expect(row).not.toHaveTextContent(/준비 스크립트|세션 여는 중|등록 대기/);
  }
  expect(screen.getByText('GPU 오류')).toBeVisible();
  jobs = []; event({ type: 'job', id: 'queued' });
  await waitFor(() => expect(screen.queryAllByRole('listitem')).toHaveLength(0));
});

it.each([0, 6, 11])('최근 결과: 작업 %s줄 뒤 최대 8개를 붙이며 보이는 결과끼리 크게 본다', async count => {
  jobs = [...Array.from({ length: count }, (_, i) => workJob(`pending-${i}`)),
    { ...workJob('done', 'succeeded'), conditions: { workflow: 'txt2img', values: { prompt: '완성한 그림' } },
      outputs: Array.from({ length: 10 }, (_, i) => ({ name: `result-${i}.png` })) }];
  await ready();
  const results = await screen.findAllByRole('button', { name: /크게 보기: result/ });
  const n = Math.min(8, 12 - count);
  expect(results).toHaveLength(n);
  expect(screen.getAllByRole('listitem')).toHaveLength(count + n);
  fireEvent.click(results[n - 1]);
  const viewer = await screen.findByRole('dialog', { name: '크게 보기' });
  expect(within(viewer).getByText(`${n} / ${n}`)).toBeVisible();
  expect(within(viewer).getByRole('heading', { name: `result-${n - 1}.png` })).toBeVisible();
});

it('최근 작업: 현황 읽기 실패를 표시하고 작성값을 유지한 채 다시 읽는다', async () => {
  const original = fetcher.getMockImplementation()!;
  let fail = true;
  fetcher.mockImplementation((path, options) => path === OPEN_WORK && fail ? Promise.resolve(json({ detail: '현황 오류' }, 500)) : original(path, options));
  await ready();
  const recent = within(screen.getByRole('complementary', { name: '최근 작업' }));
  expect(await recent.findByRole('alert')).toHaveTextContent('작업 현황 읽기 실패: 현황 오류');
  fireEvent.change(screen.getByRole('textbox', { name: '프롬프트' }), { target: { value: '작성 중' } });
  jobs = [workJob('retry')]; fail = false;
  fireEvent.click(screen.getByRole('button', { name: '다시 시도' }));
  expect(await screen.findByRole('listitem', { name: '작업 retry' })).toBeVisible();
  expect(recent.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.getByRole('textbox', { name: '프롬프트' })).toHaveValue('작성 중');
  expect(posts('/jobs')).toHaveLength(0);
});

it('파라미터 폼: 모델 카드를 바꾸면 템플릿의 묶음과 칸이 바뀌고 화면 제목은 없다', async () => {
  await ready();
  expect(screen.queryByRole('heading', { level: 1 })).not.toBeInTheDocument();
  expect(within(screen.getByRole('region', { name: '입력' })).getByRole('textbox', { name: '프롬프트' })).toBeVisible();
  expect(within(screen.getByRole('region', { name: '모델' })).getByRole('combobox', { name: '체크포인트' })).toBeVisible();
  pickWorkflow('i2v');
  expect(screen.getByRole('checkbox', { name: 'i2v' })).toBeChecked();
  expect(screen.getByLabelText('그림', { selector: 'input' })).toHaveAttribute('accept', 'image/*');
  expect(screen.getByRole('textbox', { name: '프롬프트' })).toHaveValue('motion');
  expect(screen.queryByRole('combobox', { name: '체크포인트' })).not.toBeInTheDocument();
  openAdvanced();
  expect(within(screen.getByRole('region', { name: '고급' })).getByRole('textbox', { name: 'frames' })).toHaveValue('16');
  expect(screen.queryByRole('textbox', { name: '시드' })).not.toBeInTheDocument();
});

it.each([false, true])('묶음: 휴대폰 %s에서도 LoRA·크기·생성 설정이 제 자리에 있고 권장값 표시와 되돌리기가 된다', async mobile => {
  act(() => media.setMobile(mobile));
  await ready();
  const lora = within(screen.getByRole('region', { name: 'LoRA' }));
  for (const name of ['LoRA', 'LoKr']) expect(lora.getByRole('combobox', { name })).toBeVisible();
  for (const name of ['LoRA 세기', 'LoKr 세기']) expect(lora.getByRole('textbox', { name })).toBeVisible();
  const size = within(screen.getByRole('region', { name: '크기' }));
  for (const name of ['너비', '높이']) expect(size.getByRole('textbox', { name })).toBeVisible();
  const settings = within(screen.getByRole('region', { name: '생성 설정' }));
  for (const name of ['스텝', '시드']) expect(settings.getByRole('textbox', { name })).toBeVisible();
  expect(settings.getByRole('combobox', { name: '샘플러' })).toBeVisible();
  expect(screen.queryByRole('button', { name: '고급' })).not.toBeInTheDocument();
  await choose('체크포인트', 'other');
  await choose('LoRA', 'fast-4steps');
  await choose('LoKr', 'character');
  fireEvent.change(settings.getByRole('textbox', { name: '스텝' }), { target: { value: '7' } });
  fireEvent.change(lora.getByRole('textbox', { name: 'LoRA 세기' }), { target: { value: '0.5' } });
  expect(settings.getByText('권장 20 · 1~100 · 바뀜')).toBeVisible();
  fireEvent.click(size.getByRole('button', { name: '1:1' }));
  expect(size.getByRole('textbox', { name: '너비' })).toHaveValue('1152');
  expect(size.getByRole('textbox', { name: '높이' })).toHaveValue('1152');
  fireEvent.click(settings.getByRole('button', { name: '권장값으로' }));
  expect(settings.getByRole('textbox', { name: '스텝' })).toHaveValue('20');
  expect(size.getByRole('textbox', { name: '너비' })).toHaveValue('864');
  expect(screen.getByRole('combobox', { name: '체크포인트' })).toHaveTextContent('other');
  expect(lora.getByRole('textbox', { name: 'LoRA 세기' })).toHaveValue('0.5');
  expect(posts('/jobs')).toHaveLength(0);
});

it('프롬프트 구조: 칸을 채우면 문장으로 합쳐 쓰고, 직접 고치면 덮어쓰지 않다가 다시 쓰기로 되돌린다', async () => {
  await ready();
  const structure = within(screen.getByRole('group', { name: '프롬프트 구조' }));
  fireEvent.change(structure.getByRole('textbox', { name: '인물·주제' }), { target: { value: '여성' } });
  fireEvent.change(structure.getByRole('textbox', { name: '행동·표정' }), { target: { value: '미소' } });
  fireEvent.change(structure.getByRole('textbox', { name: '장소·배경' }), { target: { value: '골목' } });
  const prompt = screen.getByRole('textbox', { name: '프롬프트' });
  expect(prompt).toHaveValue('여성, 미소. 골목.');
  fireEvent.change(prompt, { target: { value: '직접 쓴 글' } });
  fireEvent.change(structure.getByRole('textbox', { name: '화풍·질감' }), { target: { value: '필름' } });
  expect(prompt).toHaveValue('직접 쓴 글');
  fireEvent.click(screen.getByRole('button', { name: '칸 내용으로 다시 쓰기' }));
  expect(prompt).toHaveValue('여성, 미소. 골목. 필름.');
});

it.each(['ctrlKey', 'metaKey'])('접수 단축키: %s+Enter가 폼을 접수한다', async modifier => {
  await ready();
  fireEvent.keyDown(screen.getByRole('textbox', { name: '프롬프트' }), { key: 'Enter', [modifier]: true });
  await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
  expect(jobBody().kind).toBe('gen.image');
});

it.each([false, true])('세션 안내: 고른 세션의 GPU와 직접 사용(%s) 사실을 보인다', async direct => {
  if (direct) sessions[1].direct_use_at = '2026-11-17T00:00:00Z';
  await ready();
  await choose('세션', 'GPU 둘');
  expect(screen.getByText(`GPU 둘(A100)에서 만듭니다${direct ? ' · 직접 사용이 끝나면 만듭니다' : ''}`)).toBeVisible();
  expect(screen.queryByText(/작업에 맞는 GPU 세션이 없으면/)).not.toBeInTheDocument();
});

it.each(['없음', 'L4', '시작 중'])('세션 안내: 자동 선택 %s는 작업의 GPU·세션·즉시 실행을 단정하지 않는다', async state => {
  sessions = state === 'L4' ? [sessions[0]] : [];
  if (state === '시작 중') start = [{ ...workJob('starting', 'running', 'session.start'), params: { gpu: 'A100' } }];
  await ready();
  const prefix = state === 'L4' ? '켜진 세션: L4' : state === '시작 중' ? '켜진 세션 없음 · A100 여는 중' : '켜진 세션 없음';
  expect(await screen.findByText(`${prefix} · 작업에 맞는 GPU 세션이 없으면 자동으로 엽니다 (5~15분)`)).toBeVisible();
  expect(screen.queryByText(/바로 만듭니다|세션에서 만듭니다/)).not.toBeInTheDocument();
  expect(screen.queryByRole('combobox', { name: '세션' })).not.toBeInTheDocument();
});

it.each(['실패', '지연'])('세션 선택 정리: 시작 조회 %s와 무관하게 정상 갱신된 목록에 없는 세션은 제출하지 않는다', async state => {
  await ready();
  await choose('세션', 'GPU 둘');
  const original = fetcher.getMockImplementation()!;
  let release!: (response: Response) => void;
  const pending = new Promise<Response>(resolve => { release = resolve; });
  fetcher.mockImplementation((path, options) => path === '/jobs?kind=session.start&limit=1'
    ? state === '실패' ? Promise.resolve(json({ detail: '시작 조회 실패' }, 500)) : pending.then(response => response.clone()) : original(path, options));
  try {
    sessions = [sessions[0]];
    event({ type: 'job', id: 'start' });
    if (state === '실패') {
      const page = within(screen.getByRole('region', { name: '생성' }));
      expect(await page.findByRole('alert')).toHaveTextContent('시작 조회 실패');
    }
    await waitFor(() => expect(screen.queryByRole('combobox', { name: '세션' })).not.toBeInTheDocument());
    fireEvent.click(submit());
    await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
    expect(jobBody().params).not.toHaveProperty('session_id');
    expect(screen.getByText('켜진 세션: L4 · 작업에 맞는 GPU 세션이 없으면 자동으로 엽니다 (5~15분)')).toBeVisible();
  } finally { await act(async () => release(json([]))); }
});

it.each(['실패', '진행 중', '활성 유지'])('세션 선택 보존: 목록 조회 %s 동안 선택한 활성 세션을 유지한다', async state => {
  await ready();
  await choose('세션', 'GPU 둘');
  const original = fetcher.getMockImplementation()!;
  let release!: (response: Response) => void;
  const pending = new Promise<Response>(resolve => { release = resolve; });
  const before = fetcher.mock.calls.filter(([path]) => path === '/state').length;
  fetcher.mockImplementation((path, options) => path === '/state'
    ? state === '실패' ? Promise.resolve(json({ detail: '목록 조회 실패' }, 500)) : state === '진행 중' ? pending.then(response => response.clone()) : original(path, options)
    : original(path, options));
  try {
    event({ type: 'session', id: 's1' });
    await waitFor(() => expect(fetcher.mock.calls.filter(([path]) => path === '/state')).toHaveLength(before + 1));
    if (state === '실패') {
      const page = within(screen.getByRole('region', { name: '생성' }));
      expect(await page.findByRole('alert')).toHaveTextContent('목록 조회 실패');
    }
    expect(screen.getByRole('combobox', { name: '세션' })).toHaveTextContent('GPU 둘');
    fireEvent.click(submit());
    await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
    expect(jobBody().params).toHaveProperty('session_id', 's2');
    expect(screen.getByText('GPU 둘(A100)에서 만듭니다')).toBeVisible();
  } finally { await act(async () => release(json({ sessions }))); }
});

it('최근 실패: 다시 넣기는 같은 조건을 접수하고 보관하며 조건 복제도 제공한다', async () => {
  jobs = [{ ...workJob('broken', 'failed'), params: { workflow: 'txt2img', values: { prompt: 'retry prompt' } },
    conditions: { workflow: 'txt2img', values: { prompt: 'copied prompt' } } }];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, options) => path === '/jobs/broken/archive?archived=true' ? Promise.resolve(json({})) : original(path, options));
  await ready();
  const row = within(await screen.findByRole('listitem', { name: '작업 broken' }));
  fireEvent.click(row.getByRole('button', { name: '다시 넣기' }));
  await waitFor(() => expect(posts('/jobs/broken/archive?archived=true')).toHaveLength(1));
  expect(jobBody()).toEqual({ kind: 'gen.image', params: jobs[0].params });
  fireEvent.click(row.getByRole('button', { name: '조건 복제' }));
  expect(screen.getByRole('textbox', { name: '프롬프트' })).toHaveValue('copied prompt');
});

it('카탈로그 대기: 이름 붙은 진행 표시가 보이고 읽기가 끝나면 사라진다', async () => {
  const original = fetcher.getMockImplementation()!;
  let release!: (response: Response) => void;
  const pending = new Promise<Response>(resolve => { release = resolve; });
  fetcher.mockImplementation((path, options) => path === '/workflows' ? pending : original(path, options));
  mount();
  try {
    const page = within(await screen.findByRole('region', { name: '생성' }));
    expect(await page.findByRole('progressbar', { name: '불러오는 중…' })).toBeVisible();
  } finally { await act(async () => release(json(workflows))); }
  await screen.findByRole('textbox', { name: '프롬프트' });
  expect(screen.queryByRole('progressbar', { name: '불러오는 중…' })).not.toBeInTheDocument();
});

it.each(['/workflows', '/state'])('카탈로그·세션 실패: %s 오류를 알림으로 보인다', async endpoint => {
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, options) => path === endpoint
    ? Promise.resolve(json({ detail: '읽기 오류' }, 500)) : original(path, options));
  mount();
  const page = within(await screen.findByRole('region', { name: '생성' }));
  expect(await page.findByRole('alert')).toHaveTextContent('읽기 오류');
  expect(posts('/jobs')).toHaveLength(0);
});

it('단일 접수: 자동 세션은 session_id 없이 옛 POST 본문으로 접수하며 큐에 넣기 뒤 주소가 그대로다', async () => {
  history.replaceState(null, '', '/#/media/media');
  sessions = [];
  await ready();
  fireEvent.change(screen.getByRole('textbox', { name: '프롬프트' }), { target: { value: 'a cat' } });
  fireEvent.click(submit());
  await screen.findAllByText('접수: new-job');
  expect(jobBody()).toEqual({ kind: 'gen.image', params: { workflow: 'txt2img', values: {
    prompt: 'a cat', model: 'base.safetensors', lora_strength: 1, lokr_strength: 0.8, width: 864, height: 1536, steps: 20, seed: 0, sampler: 'euler',
  } } });
  expect(jobBody().params).not.toHaveProperty('session_id');
  expect(location.hash).toBe('#/media/media');
  expect(screen.getByRole('textbox', { name: '프롬프트' })).toHaveValue('a cat');
});

it('단일 접수: 명시 세션과 모델·LoRA 목록, 슬롯 기억 및 가속 steps를 유지한다', async () => {
  await ready();
  await choose('세션', 'GPU 둘');
  openAdvanced();
  await choose('체크포인트', 'other');
  await choose('LoRA', 'fast-4steps');
  await choose('LoKr', 'character');
  expect(localStorage.getItem('wm.slot.txt2img.lora')).toBe('fast-4steps.safetensors');
  expect(screen.getByRole('textbox', { name: '스텝' })).toHaveValue('4');
  fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
  expect(jobBody().params).toMatchObject({ session_id: 's2', values: { model: 'other.gguf', lora: 'fast-4steps.safetensors', lokr: 'character.safetensors', steps: 4 } });
  fireEvent.change(screen.getByRole('textbox', { name: '스텝' }), { target: { value: '7' } });
  await choose('LoRA', '(안 씀)');
  expect(screen.getByRole('textbox', { name: '스텝' })).toHaveValue('7');
  sessions = [];
  event({ type: 'session', id: 's2' });
  await waitFor(() => expect(genForm.getSnapshot().sessionId).toBe(''));
  expect(screen.queryByRole('combobox', { name: '세션' })).not.toBeInTheDocument();
});

it('A/B 값: 쉼표 숫자 셋은 숫자 배열이고 축은 values에서 빠진다', async () => {
  await ready();
  fireEvent.click(screen.getByRole('switch', { name: /A\/B 비교/ }));
  fireEvent.change(screen.getByRole('textbox', { name: '값들 (쉼표로 구분)' }), { target: { value: '0.6, 0.8, 1.0' } });
  openAdvanced();
  expect(screen.getByRole('textbox', { name: 'LoKr 세기' })).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
  expect(jobBody()).toMatchObject({ kind: 'gen.ab', params: { axis: 'lokr_strength', arms: [0.6, 0.8, 1] } });
  expect(jobBody().params.values).not.toHaveProperty('lokr_strength');
});

it.each(['0.6oops, 0.8', 'NaN, 1', 'Infinity, 1', '0.6, , 1', '[null, 1]', '[true, 1]', '[{}, 1]', '[0.6,', '0.6', ''])(
  'A/B 값: 잘못된 목록 %s는 접수하지 않고 필드 아래 오류와 원문을 남긴다', async text => {
  await ready();
  fireEvent.click(screen.getByRole('switch', { name: /A\/B 비교/ }));
  const arms = screen.getByRole('textbox', { name: '값들 (쉼표로 구분)' });
  fireEvent.change(arms, { target: { value: text } });
  fireEvent.click(submit());
  await waitFor(() => expect(arms).toHaveAttribute('aria-invalid', 'true'));
  expect(arms).toHaveValue(text);
  expect(arms).toHaveAccessibleDescription(/값|문자열|범위/);
  expect(posts('/jobs')).toHaveLength(0);
  fireEvent.change(arms, { target: { value: '0.6, 0.8' } });
  expect(arms).not.toHaveAttribute('aria-invalid', 'true');
  expect(arms).not.toHaveAccessibleDescription(/값이 아닙니다|목록이어야 합니다/);
});

it.each(['[null,"character.safetensors"]', '["","character.safetensors"]'])(
  'A/B 값: optional 축의 미사용 값 %s는 null로 접수한다', async text => {
  await ready();
  fireEvent.click(screen.getByRole('switch', { name: /A\/B 비교/ }));
  await choose('바꿀 것', 'LoKr');
  fireEvent.change(screen.getByRole('textbox', { name: '값들 (쉼표로 구분)' }), { target: { value: text } });
  fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
  expect(jobBody()).toMatchObject({ kind: 'gen.ab', params: { axis: 'lokr', arms: [null, 'character.safetensors'] } });
  expect(jobBody().params.values).not.toHaveProperty('lokr');
});

it('LoRA 목록: 출처를 아는 것은 맞는 워크플로에서만 보이고, 선택지와 칸 아래에 출처를 보여 준다', async () => {
  loras = [{ name: 'character.safetensors' },
    { name: 'sera-ab12-s2750.safetensors', about: '세라 데이터셋 · 인물 · 2750스텝', workflows: ['txt2img'] },
    { name: 'krea-only.safetensors', about: '다른 모델', workflows: ['krea-txt2img'] }];
  await ready();
  fireEvent.click(screen.getByRole('combobox', { name: 'LoKr' }));
  const names = (await screen.findAllByRole('option')).map(o => o.textContent);
  expect(names).toEqual(['(안 씀)', 'character출처 모름 — 이 모델에 맞는지 확인할 수 없는 파일',
    'sera-ab12-s2750세라 데이터셋 · 인물 · 2750스텝']);
  fireEvent.click(screen.getByRole('option', { name: /^sera-ab12-s2750/ }));
  expect(screen.getByRole('combobox', { name: 'LoKr' })).toHaveAccessibleDescription(/세라 데이터셋 · 인물 · 2750스텝/);
});

it('A/B 값: JSON 글 배열과 정수 축을 형에 맞게 접수하고 소수 정수는 막는다', async () => {
  await ready();
  fireEvent.click(screen.getByRole('switch', { name: /A\/B 비교/ }));
  await choose('바꿀 것', '프롬프트');
  fireEvent.change(screen.getByRole('textbox', { name: '값들 (쉼표로 구분)' }), { target: { value: '["a, b", "c"]' } });
  fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
  expect(jobBody().params.arms).toEqual(['a, b', 'c']);
  await choose('바꿀 것', '시드');
  const arms = screen.getByRole('textbox', { name: '값들 (쉼표로 구분)' });
  fireEvent.change(arms, { target: { value: '1.5, 2' } }); fireEvent.click(submit());
  await waitFor(() => expect(arms).toHaveAttribute('aria-invalid', 'true'));
  expect(posts('/jobs')).toHaveLength(1);
  fireEvent.change(arms, { target: { value: '1, 2' } }); fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(2));
  expect(jobBody().params.arms).toEqual([1, 2]);
});

it('조건 복제: 아직 폼을 열지 않아도 params가 아닌 고정 조건으로 채운다', async () => {
  fillFormFrom({ conditions: { workflow: 'txt2img', values: { prompt: 'fixed', steps: 9, seed: 42, lokr: null },
    prompt_job: 'source-prompt', references: [{ ref: 'input:ref', aspects: ['style'] }] } });
  expect(location.hash).toBe('#/media/media');
  await ready();
  expect(screen.getByRole('textbox', { name: '프롬프트' })).toHaveValue('fixed');
  expect(genForm.getSnapshot().values).toMatchObject({ steps: '9', seed: '42', lokr: '' });
  expect(genForm.getSnapshot().references).toEqual([{ ref: 'input:ref', aspects: ['style'] }]);
  expect(genForm.getSnapshot().promptJob).toBe('source-prompt');
  openAdvanced();
  await choose('LoRA', 'fast-4steps');
  expect(genForm.getSnapshot().values.steps).toBe('9');
  fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
  expect(jobBody().params).toMatchObject({ prompt_job: 'source-prompt', values: { prompt: 'fixed', steps: 9, seed: 42 } });
});

it.each([
  { axis: 'lokr_strength', arms: [0.6, 0.8, 1], text: '0.6, 0.8, 1', value: 0.6 },
  { axis: 'lokr', arms: [null, 'character.safetensors'], text: '[null,"character.safetensors"]', value: null },
  { axis: 'lora', arms: [null, 'fast-4steps.safetensors'], text: '[null,"fast-4steps.safetensors"]', value: null },
])('조건 복제: A/B $axis 작업은 미사용 값을 포함해 재접수하고 결과 하나는 그 값을 채운다', async ({ axis, arms, text, value }) => {
  await ready();
  const job = { conditions: { workflow: 'txt2img', fixed: { prompt: 'same', steps: 6 }, axis, arms } };
  act(() => fillFormFrom(job));
  expect(screen.getByRole('switch', { name: /A\/B 비교/ })).toBeChecked();
  expect(screen.getByRole('textbox', { name: '값들 (쉼표로 구분)' })).toHaveValue(text);
  fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
  expect(jobBody()).toMatchObject({ kind: 'gen.ab', params: { workflow: 'txt2img', axis, arms, values: { prompt: 'same', steps: 6 } } });
  expect(jobBody().params.values).not.toHaveProperty(axis);
  act(() => fillFormFrom(job, { arm: 0, value }));
  expect(screen.getByRole('switch', { name: /A\/B 비교/ })).not.toBeChecked();
  openAdvanced();
  if (value === null) expect(screen.getByRole('combobox', { name: LABEL[axis] ?? axis })).toHaveTextContent('(안 씀)');
  else expect(screen.getByRole('textbox', { name: LABEL[axis] ?? axis })).toHaveValue(String(value));
});

it('조건 복제: 없는 템플릿과 선택지는 알리고 기존 입력 참조도 미리보기·재접수한다', async () => {
  fillFormFrom({ conditions: { workflow: 'missing' } });
  await ready();
  expect(screen.getByText(/이 작업의 조건을 폼에서 쓸 수 없습니다/)).toBeVisible();
  expect(screen.getByRole('checkbox', { name: 'txt2img' })).toBeChecked();
  act(() => fillFormFrom({ conditions: { workflow: 'txt2img', values: { model: 'missing.ckpt' } } }));
  expect(screen.getByText(/여기 없는 값: model=missing.ckpt/)).toBeVisible();
  act(() => fillFormFrom({ conditions: { workflow: 'i2v', values: { image: 'input:saved', prompt: 'move', frames: 8 } } }));
  expect(await screen.findByRole('img', { name: '그림 미리보기' })).toHaveAttribute('src', 'blob:preview');
  fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
  expect(posts('/inputs')).toHaveLength(0);
  expect(jobBody().params.values).toEqual({ image: 'input:saved', prompt: 'move', frames: 8 });
});

it('이미지 입력: 즉시 미리보기, 실패 시 파일 보존, 재시도와 지우기에서 URL 정리', async () => {
  const user = userEvent.setup();
  await ready(); pickWorkflow('i2v');
  const file = new File(['picture'], 'pose.png', { type: 'image/png' });
  const imageInput = screen.getByLabelText('그림', { selector: 'input' });
  await user.upload(imageInput, file);
  const preview = await screen.findByRole('img', { name: '그림 미리보기' });
  expect(preview).toHaveAttribute('src', 'blob:preview');
  expect(preview).toHaveAttribute('alt', '그림 미리보기');
  expect(preview.closest('form')).toBe(document.getElementById('gen-form'));
  expect(screen.getByText('pose.png · 0 KiB · 올리기 전')).toBeVisible();
  uploadFails = true; fireEvent.click(submit());
  await waitFor(() => expect(imageInput).toHaveAttribute('aria-invalid', 'true'));
  // 전역 접근성 알림에도 같은 문장이 도착한 상태에서 입력 칸의 오류를 따로 확인한다.
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('업로드 실패'));
  expect(screen.getByRole('button', { name: /그림.*pose\.png/ })).toHaveAccessibleDescription(/업로드 실패/);
  expect(within(screen.getByRole('region', { name: '입력' })).getByText('업로드 실패')).toBeVisible();
  expect(genForm.getSnapshot().images.image.file).toBe(file);
  expect(posts('/jobs')).toHaveLength(0);
  uploadFails = false; fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
  expect((posts('/inputs')[0][1]!.body as FormData).get('file')).toBe(file);
  expect(jobBody()).toEqual({ kind: 'gen.image', params: { workflow: 'i2v', values: { image: 'input:uploaded', prompt: 'motion', frames: 16 } } });
  fireEvent.click(screen.getByRole('button', { name: '그림 지우기' }));
  expect(screen.queryByRole('img', { name: '그림 미리보기' })).not.toBeInTheDocument();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:preview');
  expect(genForm.getSnapshot().images.image).toEqual({});
});

it('큐에 넣기: 업로드 중 중복 접수를 막고 요청 시점의 값과 세션을 보낸다', async () => {
  const user = userEvent.setup();
  await ready(); pickWorkflow('i2v'); await choose('세션', 'GPU 하나');
  let release!: (response: Response) => void;
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, options) => path === '/inputs' ? new Promise(resolve => { release = resolve; }) : original(path, options));
  await user.upload(screen.getByLabelText('그림', { selector: 'input' }), new File(['x'], 'x.png', { type: 'image/png' }));
  fireEvent.click(submit());
  await waitFor(() => expect(posts('/inputs')).toHaveLength(1));
  expect(submit()).toHaveAttribute('aria-disabled', 'true');
  fireEvent.submit(document.getElementById('gen-form')!);
  fireEvent.change(screen.getByRole('textbox', { name: '프롬프트' }), { target: { value: 'edited' } });
  await choose('세션', 'GPU 둘');
  act(() => release(json({ ref: 'input:frozen' })));
  await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
  expect(jobBody().params).toMatchObject({ session_id: 's1', values: { prompt: 'motion', image: 'input:frozen' } });
  expect(screen.getByRole('textbox', { name: '프롬프트' })).toHaveValue('edited');
});

it('접수 실패: 오류와 작성값을 보존하고 다시 접수할 수 있다', async () => {
  await ready();
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, options) => path === '/jobs' ? Promise.resolve(json({ detail: '큐 실패' }, 500)) : original(path, options));
  fireEvent.change(screen.getByRole('textbox', { name: '프롬프트' }), { target: { value: 'keep' } });
  fireEvent.click(submit());
  const page = within(screen.getByRole('region', { name: '생성' }));
  expect(await page.findByRole('alert')).toHaveTextContent('큐 실패');
  expect(screen.getByRole('textbox', { name: '프롬프트' })).toHaveValue('keep');
  expect(submit()).not.toHaveAttribute('aria-disabled', 'true');
  fetcher.mockImplementation(original); fireEvent.click(submit());
  await screen.findAllByText('접수: new-job');
  expect(page.queryByRole('alert')).not.toBeInTheDocument();
});

it('LoRA 칸 추가: 누를 때마다 다음 번호 칸과 세기가 생기고, 접수 값에 그 번호로 들어가며 워크플로를 바꾸면 한 칸으로 돌아간다', async () => {
  await ready();
  const lora = within(screen.getByRole('region', { name: 'LoRA' }));
  expect(lora.queryByRole('combobox', { name: 'LoKr 2' })).not.toBeInTheDocument();
  fireEvent.click(lora.getByRole('button', { name: '+ LoKr 추가' }));
  fireEvent.click(lora.getByRole('button', { name: '+ LoKr 추가' }));
  expect(lora.getByRole('combobox', { name: 'LoKr 2' })).toBeVisible();
  expect(lora.getByRole('textbox', { name: 'LoKr 3 세기' })).toHaveValue('0.8');
  await choose('LoKr 3', 'character');
  fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
  expect(jobBody().params.values).toMatchObject({ lokr_3: 'character.safetensors', lokr_3_strength: 0.8 });
  expect(jobBody().params.values).not.toHaveProperty('lokr_2');  // 빈 칸은 보내지 않는다 — 서버는 lokr_3까지 노드를 만들고 2번은 뺀다
  pickWorkflow('i2v'); pickWorkflow('txt2img');
  expect(screen.queryByRole('combobox', { name: 'LoKr 2' })).not.toBeInTheDocument();
});

it('등장: 세계에서 넘어온 캐릭터는 LoKr 칸을 잠그고, 접수 때 characters·style·world로 보낸다', async () => {
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, options) => {
    if (path === '/visual/profile') return Promise.resolve(json({ default_style: 'krea2', styles: {
      krea2: { workflow: 'txt2img', lora_param: 'lokr' }, moss: { workflow: 'moss', lora_param: 'lora' } } }));
    if (path === '/packs') return Promise.resolve(json([
      { id: 'haneul', name: '하늘', token: 'ch_haneul', identity_styles: ['krea2'] },
      { id: 'bada', name: '바다', token: 'ch_bada', identity_styles: ['krea2'] },
      { id: 'sol', name: '솔', token: 'ch_sol', identity_styles: [] }]));
    if (path === '/pack-registry/_worlds.json') return Promise.resolve(json({ worlds: [
      { id: 'w_port', name: '항구', genre: '판타지', lore: '비가 그치지 않는다.', cast: { haneul: 'home', sol: 'cameo' } }] }));
    return original(path, options);
  });
  startScene({ world: 'w_port', characters: ['haneul'], style: 'krea2' });
  await ready();
  const scene = within(await screen.findByRole('group', { name: '등장' }));
  expect(await scene.findByRole('checkbox', { name: '하늘 · ch_haneul' })).toBeChecked();
  expect(scene.queryByRole('checkbox', { name: '바다 · ch_bada' })).not.toBeInTheDocument();
  expect(scene.getByText(/정체성 LoRA\(krea2\)가 없는 출연자: 솔/)).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'LoKr' })).toHaveAttribute('aria-disabled', 'true');
  fireEvent.change(screen.getByRole('textbox', { name: '프롬프트' }), { target: { value: 'walking on a pier' } });
  fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(1));
  const first = jobBody();
  expect(first).toMatchObject({ kind: 'gen.image', params: { workflow: 'txt2img', characters: ['haneul'], style: 'krea2', world: 'w_port' } });
  expect(first.params.values).not.toHaveProperty('lokr');
  expect(first.params.values.prompt).toBe('walking on a pier');
  // 세계 없이는 모든 캐릭터에서 고른다. 둘이면 LoKr 칸 둘을 쓴다.
  await choose('세계', '세계 없이 (모든 캐릭터)');
  fireEvent.click(await scene.findByRole('checkbox', { name: '바다 · ch_bada' }));
  expect(scene.getByText(/트리거 ch_haneul, ch_bada가 .* lokr, lokr_2 칸/)).toBeVisible();
  fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(2));
  expect(jobBody().params.characters).toEqual(['haneul', 'bada']);
  expect(jobBody().params).not.toHaveProperty('world');
  fireEvent.click(scene.getByRole('button', { name: '세계·캐릭터 빼기' }));
  expect(screen.getByRole('button', { name: '세계·캐릭터 넣기' })).toBeVisible();
  expect(screen.getByRole('combobox', { name: 'LoKr' })).toBeEnabled();
  fireEvent.click(submit());
  await waitFor(() => expect(posts('/jobs')).toHaveLength(3));
  expect(jobBody().params).not.toHaveProperty('characters');
});

it('등장: 열기 전에는 세계·캐릭터를 읽지 않는다', async () => {
  await ready();
  expect(screen.getByRole('button', { name: '세계·캐릭터 넣기' })).toBeVisible();
  expect(fetcher.mock.calls.some(([path]) => path === '/packs' || path === '/visual/profile')).toBe(false);
});
