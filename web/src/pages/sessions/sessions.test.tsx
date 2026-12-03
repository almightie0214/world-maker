import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import astryxCSS from '@astryxdesign/core/astryx.css?raw';
import { CoreProvider, createApi, EventHub, useCore } from '../../core';
import { mockMatchMedia } from '../../test/matchMedia';
import { useMinuteClock } from '../../core/clock';
import Sessions from './Sessions';
import { useSessions } from './useSessions';
import SessionsPage from './index';
import { SessionRecords } from './SessionRecords';
import type { Job } from '../../jobs/types';
import type { Billing, Probe, Session, StartJob } from './types';

vi.mock('../../core', async importOriginal => ({ ...await importOriginal<typeof import('../../core')>(), useCore: vi.fn() }));
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
const logResponse = (text: string, offset: number) => new Response(text, { headers: { 'X-Log-Offset': String(offset) } });
let stylesheet: HTMLStyleElement;
let media: ReturnType<typeof mockMatchMedia>;
let hub: EventHub;
let sessions: Session[];
let archived: Session[];
let billing: Billing;
let starts: StartJob[];
let jobs: Job[];
let settings: { gpu_retry_wait: number };
let fetcher: ReturnType<typeof vi.fn<(path: string, options?: RequestInit) => Promise<Response>>>;
let toast: ReturnType<typeof vi.fn<(message: string) => void>>;
const sample = (overrides: Partial<Session> = {}): Session => ({
  id: 's1', name: '첫 세션', state: 'active', gpu: 'A100', created_at: new Date(Date.now() - 60000).toISOString(),
  has_sidecar: true, comfy_url: 'http://100.1.2.3:8188', cu_start: 100,
  probe: { sidecar: { models: ['checkpoints/image.safetensors'] }, vram_total: 2 ** 34, vram_free: 2 ** 33 }, ...overrides,
});
const count = (path: string, method = 'GET') => fetcher.mock.calls.filter(([url, options]) => url === path && (options?.method ?? 'GET') === method);
const body = (path: string, method = 'POST') => JSON.parse(count(path, method).at(-1)![1]!.body as string);
async function settle() { await act(async () => { for (let i = 0; i < 15; i++) await Promise.resolve(); }); }
function Panel() { return <Sessions data={useSessions()} />; }
function show(role = 'user', page = false) {
  vi.mocked(useCore).mockReturnValue({ api: createApi(() => 'token', vi.fn()), events: hub, role, toast, build: undefined, hidden: false, setHidden: vi.fn() });
  return render(<Theme theme={neutralTheme} mode="light">{page ? <SessionsPage /> : <Panel />}</Theme>);
}
async function openMore() {
  await screen.findByRole('article', { name: '첫 세션' });
  await settle();
  const trigger = screen.getByRole('button', { name: '세션 추가' });
  if (trigger.getAttribute('aria-expanded') !== 'true') fireEvent.click(trigger);
}
beforeEach(() => {
  // jsdom은 @layer를 해석하지 못하므로 배치 검사의 대상 선언만 원문 그대로 붙인다.
  stylesheet = document.createElement('style');
  stylesheet.textContent = [...astryxCSS.matchAll(/^\s*(\.[^{}\r\n]+\{(?:display|justify-content|grid-template-columns|min-height):[^{}]+\})/gm)].map(match => match[1]).join('\n');
  document.head.append(stylesheet);
  media = mockMatchMedia(false); hub = new EventHub(); toast = vi.fn();
  sessions = [sample()]; archived = []; starts = []; jobs = [];
  settings = { gpu_retry_wait: 300 };
  billing = { ok: true, balance: 90, rate_per_hr: 8, active_assignments: 1 };
  fetcher = vi.fn(async (path: string, options?: RequestInit) => {
    if (path === '/sessions?probe=true') return json(sessions);
    if (path === '/sessions?archived=true') return json(archived);
    if (path === '/billing') return json(billing);
    if (path === '/models') return json({ gpus: ['A100', 'L4'], bundles: { image: { files: [{ dest: 'checkpoints/image.safetensors' }] }, llm: { llm: 'writer' } } });
    if (path === '/settings') {
      if (options?.method === 'PUT') settings = { ...settings, ...JSON.parse(options.body as string) };
      return json(settings);
    }
    if (path.startsWith('/jobs?session_id=')) {
      const params = new URL(path, 'http://local').searchParams;
      const selected = jobs.filter(job => job.session_id === params.get('session_id')
        && (!params.has('kind') || params.getAll('kind').includes(job.kind))
        && !!job.archived === (params.get('archived') === 'true'));
      return json(selected.sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, Number(params.get('limit') || 200)));
    }
    if (path === '/jobs?kind=session.start&limit=1') return json(starts);
    if (path === '/jobs') return json({ id: 'new-job' });
    if (path === '/sessions/s1/stop') return json({ id: 'stop-job' });
    if (path === '/sessions/s1/direct-use' || path === '/sessions/s1/direct-use?on=false') return json({});
    if (path === '/sessions') return json({});
    if (/^\/sessions\/[^/]+\/archive$/.test(path)) return json({});
    if (path.startsWith('/jobs/start-job/logs?')) {
      const text = 'GPU를 받지 못했습니다 — 5분 뒤 다시 요청합니다';
      return logResponse(text, new TextEncoder().encode(text).length);
    }
    if (path.startsWith('/jobs/start-job/')) return json({});
    const job = jobs.find(job => path.split('/')[2] === job.id);
    if (job) {
      if (path.includes('/logs?')) return logResponse(`${job.id} 로그`, 20);
      if (path.endsWith('/cancel')) { job.state = 'cancelled'; return json(job); }
      if (path.includes('/archive?')) { job.archived = path.endsWith('=true'); return json(job); }
      return json(job);
    }
    throw new Error(`예상하지 못한 요청: ${path}`);
  });
  vi.stubGlobal('fetch', fetcher);
});
afterEach(() => { cleanup(); stylesheet.remove(); media.restore(); vi.useRealTimers(); vi.unstubAllGlobals(); });

it('세션 페이지는 머리와 지금·기록·설정 영역을 순서대로 보인다', async () => {
  show('user', true); await screen.findByRole('article', { name: '첫 세션' });
  expect(screen.getByRole('heading', { name: '세션', level: 1 })).toBeVisible();
  expect(screen.getAllByRole('heading', { level: 2 }).map(heading => heading.textContent)).toEqual(['지금', '기록', '설정']);
  for (const name of ['지금', '기록']) {
    expect(within(screen.getByRole('region', { name })).getByRole('heading', { name, level: 2 })).toBeVisible();
  }
});
it('세션 페이지는 인증 전에는 세션을 읽지 않는다', () => {
  localStorage.clear();
  render(<CoreProvider><SessionsPage /></CoreProvider>);
  expect(screen.getByRole('region', { name: '로그인' })).toBeVisible();
  expect(screen.queryByRole('region', { name: '지금' })).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: '기록' })).not.toBeInTheDocument();
  expect(fetcher).not.toHaveBeenCalled();
});

it('세션 종료는 확인 뒤: 취소는 요청하지 않고 확인은 옛 종료 요청을 한 번 보낸다', async () => {
  const user = userEvent.setup(); show();
  const card = await screen.findByRole('article', { name: '첫 세션' });
  const stop = within(card).getByRole('button', { name: '세션 종료' });
  await user.click(stop);
  const dialog = screen.getByRole('dialog', { name: '세션 종료' });
  expect(within(dialog).getByRole('button', { name: '취소' })).toHaveFocus();
  expect(count('/sessions/s1/stop', 'POST')).toHaveLength(0);
  await user.click(within(dialog).getByRole('button', { name: '취소' }));
  expect(count('/sessions/s1/stop', 'POST')).toHaveLength(0);
  expect(within(card).getByRole('button', { name: '세션 종료' })).toBe(stop);
  await user.click(stop);
  await user.dblClick(within(screen.getByRole('dialog')).getByRole('button', { name: '세션 종료' }));
  await waitFor(() => expect(count('/sessions/s1/stop', 'POST')).toHaveLength(1));
  expect(count('/sessions/s1/stop', 'POST')[0][1]!.body).toBeUndefined();
  expect(toast).toHaveBeenCalledWith('종료 작업 접수: stop-job — 런타임 해제와 요금 0/hr 확인까지 몇 분 걸립니다');
});

it('설정 저장: 분을 초로 바꿔 저장한다', async () => {
  const user = userEvent.setup(); show(); await screen.findByRole('article', { name: '첫 세션' }); await settle();
  const retry = await screen.findByRole('textbox', { name: 'GPU 할당이 안 되면' });
  await user.clear(retry); await user.type(retry, '12'); await user.tab();
  await waitFor(() => expect(body('/settings', 'PUT')).toEqual({ gpu_retry_wait: 720 }));
  expect(toast).toHaveBeenCalledWith('GPU 할당 다시 요청 간격을 저장했습니다');
});

it.each(['1', '60'])('설정 저장: 경계 분 %s도 초로 저장한다', async value => {
  show();
  const retry = await screen.findByRole('textbox', { name: 'GPU 할당이 안 되면' });
  fireEvent.change(retry, { target: { value } }); fireEvent.blur(retry); await settle();
  expect(body('/settings', 'PUT')).toEqual({ gpu_retry_wait: Number(value) * 60 });
});

it.each(['', '0', '61', '1.5', '아님'])('설정 저장: 범위 밖 분 %s는 보내지 않고 필드에 오류를 남긴다', async value => {
  show();
  const retry = await screen.findByRole('textbox', { name: 'GPU 할당이 안 되면' });
  fireEvent.change(retry, { target: { value } }); fireEvent.blur(retry); await settle();
  expect(count('/settings', 'PUT')).toHaveLength(0);
  expect(retry).toHaveAttribute('aria-invalid', 'true');
  expect(retry).toHaveAccessibleDescription(/1~60 정수 분을 입력하세요/);
});

it('설정 저장 실패는 입력을 보존하며 같은 값으로 재시도할 수 있다', async () => {
  const original = fetcher.getMockImplementation()!;
  let reject = true;
  fetcher.mockImplementation((path, options) => path === '/settings' && options?.method === 'PUT' && reject
    ? Promise.resolve(json({ detail: '저장 실패' }, 500)) : original(path, options));
  show(); await screen.findByRole('article', { name: '첫 세션' }); await settle();
  const retry = await screen.findByRole('textbox', { name: 'GPU 할당이 안 되면' });
  fireEvent.change(retry, { target: { value: '10' } }); fireEvent.blur(retry);
  await waitFor(() => expect(retry).toHaveAttribute('aria-invalid', 'true'));
  expect(retry).toHaveValue('10'); expect(retry).toHaveAccessibleDescription(/저장 실패/);
  reject = false; fireEvent.focus(retry); fireEvent.blur(retry);
  await waitFor(() => expect(toast).toHaveBeenCalledWith('GPU 할당 다시 요청 간격을 저장했습니다'));
  expect(retry).not.toHaveAttribute('aria-invalid', 'true');
  expect(body('/settings', 'PUT')).toEqual({ gpu_retry_wait: 600 });
});

it('agent 역할: ComfyUI 열기·직접 사용 끝·설정 변경·지난 세션 정리가 보이지 않는다', async () => {
  sessions = [sample({ direct_use_at: new Date().toISOString() })]; show('agent'); await screen.findByRole('article', { name: '첫 세션' }); await settle();
  expect(screen.queryByRole('button', { name: 'ComfyUI 열기' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '직접 사용 끝' })).not.toBeInTheDocument();
  expect(screen.queryByRole('textbox', { name: 'GPU 할당이 안 되면' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '지난 세션 정리' })).not.toBeInTheDocument();
  expect(count('/settings')).toHaveLength(0);
  expect(screen.getByRole('button', { name: '세션 종료' })).toBeVisible();
  expect(screen.getByRole('button', { name: '모델 바꾸기' })).toBeVisible();
});

it('이벤트 갱신: session 뒤 목록을 다시 읽고 같은 세션의 펼침·버튼·설정 초안은 유지한다', async () => {
  show(); await screen.findByRole('article', { name: '첫 세션' }); await settle();
  const card = screen.getByRole('article', { name: '첫 세션' });
  expect(within(card).getByRole('button', { name: '자세히' })).toHaveAttribute('aria-expanded', 'false');
  expect(within(card).queryByText('ComfyUI 주소')).not.toBeInTheDocument();
  fireEvent.click(within(card).getByRole('button', { name: '자세히' }));
  expect(within(card).getByText('ComfyUI 주소')).toBeVisible();
  expect(within(card).getByText(sessions[0].comfy_url)).toBeVisible();
  const stop = within(card).getByRole('button', { name: '세션 종료' });
  const retry = await screen.findByRole('textbox', { name: 'GPU 할당이 안 되면' });
  fireEvent.change(retry, { target: { value: '17' } });
  sessions = [sample({ name: '바뀐 세션' }), sample({ id: 's2', name: '둘째 세션' })];
  const before = count('/sessions?probe=true').length;
  act(() => hub.emit({ type: 'session', id: 's2' }));
  await screen.findByRole('article', { name: '둘째 세션' });
  expect(count('/sessions?probe=true')).toHaveLength(before + 1);
  const changed = screen.getByRole('article', { name: '바뀐 세션' });
  expect(changed).toBe(card); expect(within(changed).getByRole('button', { name: '자세히' })).toHaveAttribute('aria-expanded', 'true');
  expect(within(changed).getByRole('button', { name: '세션 종료' })).toBe(stop);
  expect(retry).toHaveValue('17'); expect(count('/settings', 'PUT')).toHaveLength(0);
});

it.each([[0, 2 ** 33], [undefined, 2 ** 33], [2 ** 34, undefined], [2 ** 34, 0], [2 ** 34, 2 ** 33]])('세션 상세는 VRAM 총량 %s·여유 %s의 항목 유무를 정하고 이름 없는 0을 남기지 않는다', async (total, free) => {
  sessions = [sample({ probe: { vram_total: total, vram_free: free } })];
  const user = userEvent.setup(); show();
  const card = await screen.findByRole('article', { name: '첫 세션' });
  await user.click(within(card).getByRole('button', { name: '자세히' }));
  expect(within(card).getByText('ComfyUI 주소')).toBeVisible();
  if (total && free != null) {
    expect(within(card).getByText('VRAM 여유')).toBeVisible();
    expect(within(card).getByText(`${(free / 2 ** 30).toFixed(1)} GiB / 16.0 GiB 여유`)).toBeVisible();
  } else {
    expect(within(card).queryByText('VRAM 여유')).not.toBeInTheDocument();
    expect(within(card).queryByText('0', { exact: true })).not.toBeInTheDocument();
  }
});

it('아직 읽지 못한 모델 목록을 묶음 없음으로 표시하지 않는다', async () => {
  const original = fetcher.getMockImplementation()!;
  let resolve!: (response: Response) => void;
  fetcher.mockImplementation((path, options) => path === '/models' ? new Promise(done => { resolve = done; }) : original(path, options));
  show(); const card = await screen.findByRole('article');
  expect(within(card).getByText(/모델 상태 확인 중/)).toBeVisible();
  expect(within(card).queryByText(/있는 묶음 없음/)).not.toBeInTheDocument();
  await act(async () => resolve(await original('/models')));
  expect(within(card).getByText(/있는 묶음: image/)).toBeVisible();
});

it('세션 읽기는 이름 있는 Spinner를 보이고 빈 목록은 GPU 전환과 시작 버튼을 보인다', async () => {
  const original = fetcher.getMockImplementation()!;
  let release!: (response: Response) => void;
  fetcher.mockImplementation((path, options) => path === '/sessions?probe=true'
    ? new Promise(resolve => { release = resolve; }) : original(path, options));
  show();
  expect(screen.getByRole('progressbar', { name: '세션 불러오는 중…' })).toBeVisible();
  expect(screen.queryByText(/켜진 세션 없음/)).not.toBeInTheDocument();
  await settle();
  await act(async () => release(json([])));
  expect(screen.queryByRole('progressbar', { name: '세션 불러오는 중…' })).not.toBeInTheDocument();
  expect(screen.getByRole('heading', { name: '켜진 세션 없음' })).toBeVisible();
  expect(screen.getByRole('button', { name: '세션 추가' })).toHaveAttribute('aria-expanded', 'false');
  expect(screen.getByRole('radiogroup', { name: 'GPU' })).toBeVisible();
  fireEvent.click(screen.getByRole('radio', { name: 'L4' }));
  fireEvent.click(screen.getByRole('button', { name: '세션 시작' }));
  await settle();
  expect(body('/jobs')).toEqual({ kind: 'session.start', params: { gpu: 'L4' } });
});

it('세션 조회 실패는 오류로 표시하며 활성 세션 없음으로 단정하지 않고 resync로 복구한다', async () => {
  const original = fetcher.getMockImplementation()!;
  let failed = true;
  fetcher.mockImplementation((path, options) => path === '/sessions?probe=true' && failed
    ? Promise.resolve(json({ detail: '세션 조회 실패' }, 503)) : original(path, options));
  show(); expect(await screen.findByText('세션 조회 실패')).toBeVisible();
  expect(screen.queryByText(/켜진 세션 없음/)).not.toBeInTheDocument();
  failed = false; act(() => hub.emit({ type: 'resync' }));
  expect(await screen.findByRole('article', { name: '첫 세션' })).toBeVisible();
});

it('경과·45분 경고는 로컬 시계로 바뀌며 서버를 읽지 않는다', async () => {
  const time = Date.now();
  sessions = [sample({ created_at: new Date(time - 44 * 60000 - 29000).toISOString() })];
  vi.useFakeTimers(); vi.setSystemTime(time); show(); await settle();
  expect(within(screen.getByRole('article')).getByText(/44분째/)).toBeInTheDocument();
  const before = fetcher.mock.calls.length;
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(within(screen.getByRole('article')).getByText(/45분째/)).toBeInTheDocument();
  expect(screen.queryByText('45분 경과')).not.toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(30000));
  expect(screen.getByText('45분 경과')).toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledTimes(before);
});

it('공용 분 시계는 모든 시작의 반올림·45분 경계와 시작 목록 변경을 따른다', async () => {
  const time = Date.now();
  vi.useFakeTimers(); vi.setSystemTime(time);
  const starts = [new Date(time - 44 * 60000 - 29000).toISOString(), new Date(time - 2 * 60000 - 19000).toISOString()];
  const clock = renderHook(({ starts }: { starts: readonly string[] }) => useMinuteClock(starts), { initialProps: { starts } });
  expect(clock.result.current).toBe(time);
  await act(() => vi.advanceTimersByTimeAsync(999));
  expect(clock.result.current).toBe(time);
  await act(() => vi.advanceTimersByTimeAsync(1));
  expect(clock.result.current).toBe(time + 1000);
  await act(() => vi.advanceTimersByTimeAsync(10000));
  expect(clock.result.current).toBe(time + 11000);
  await act(() => vi.advanceTimersByTimeAsync(20000));
  expect(clock.result.current).toBe(time + 31000);
  clock.rerender({ starts: [new Date(Date.now() - 29000).toISOString()] });
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(clock.result.current).toBe(time + 32000);
  clock.rerender({ starts: [] });
  const stopped = clock.result.current;
  await act(() => vi.advanceTimersByTimeAsync(60000));
  expect(clock.result.current).toBe(stopped);
  expect(fetcher).not.toHaveBeenCalled();
});

it('Monitor probe·CU 이벤트를 바로 표시하고 더 늦게 끝난 조회로 덮지 않는다', async () => {
  show(); const card = await screen.findByRole('article', { name: '첫 세션' }); await settle();
  expect(screen.getByText('CU 90.0 · 8/hr · 런타임 1')).toBeVisible();
  expect(within(card).getByText(/10.0 CU 사용 중/)).toBeVisible();
  const original = fetcher.getMockImplementation()!;
  let resolveSessions!: (response: Response) => void;
  let resolveBilling!: (response: Response) => void;
  fetcher.mockImplementation((path, options) => path === '/sessions?probe=true'
    ? new Promise(resolve => { resolveSessions = resolve; }) : path === '/billing'
      ? new Promise(resolve => { resolveBilling = resolve; }) : original(path, options));
  act(() => hub.emit({ type: 'resync' })); await settle();
  const probe: Probe = { checked_at: 'now', sidecar: { llms: ['writer'], fetching: ['checkpoints/image.safetensors'], fetch_errors: { file: '받기 실패' }, gpu_proc: { error: 'GPU 넘기기 실패' } } };
  const before = fetcher.mock.calls.length;
  act(() => { hub.emit({ type: 'session.probe', id: 's1', probe }); hub.emit({ type: 'billing', billing: { ...billing, balance: 80 } }); });
  expect(within(card).getByText(/있는 묶음: llm · 받는 중: image · file: 받기 실패/)).toBeVisible();
  expect(within(card).getByText('GPU 넘기기 실패')).toBeVisible();
  expect(screen.getByText('CU 80.0 · 8/hr · 런타임 1')).toBeVisible();
  expect(fetcher).toHaveBeenCalledTimes(before);
  await act(async () => { resolveSessions(json(sessions)); resolveBilling(json(billing)); }); await settle();
  expect(within(card).getByText('GPU 넘기기 실패')).toBeVisible();
  expect(screen.getByText('CU 80.0 · 8/hr · 런타임 1')).toBeVisible();
});

it('세션 추가와 모델 바꾸기는 옛 작업 본문을 전송하고 묶음은 선택한 전체 목록이다', async () => {
  const user = userEvent.setup(); show(); await openMore();
  await user.dblClick(screen.getByRole('button', { name: '세션 시작' }));
  expect(body('/jobs')).toEqual({ kind: 'session.start', params: { gpu: 'A100' } });
  await user.click(screen.getByRole('button', { name: '모델 바꾸기' }));
  const dialog = screen.getByRole('dialog', { name: '첫 세션 · 모델 바꾸기' });
  expect(within(dialog).getByRole('group', { name: '모델 묶음' })).toBeVisible();
  await user.click(within(dialog).getByRole('checkbox', { name: 'image' }));
  await user.click(within(dialog).getByRole('checkbox', { name: 'llm' }));
  await user.click(within(dialog).getByRole('checkbox', { name: 'image' }));
  await user.click(within(dialog).getByRole('button', { name: '모델 바꾸기' }));
  expect(body('/jobs')).toEqual({ kind: 'session.change_models', params: { session_id: 's1', bundles: ['llm'] } });
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

it('ComfyUI는 GPU 넘기기 성공 뒤에만 열고 직접 사용 끝은 같은 경로를 보낸다', async () => {
  sessions = [sample({ direct_use_at: new Date().toISOString(), idle_stop_after: 3600 })];
  const popup = { opener: window, location: { href: 'about:blank' }, close: vi.fn() };
  vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window);
  const original = fetcher.getMockImplementation()!;
  let resolve!: (response: Response) => void;
  fetcher.mockImplementation((path, options) => path === '/sessions/s1/direct-use' ? new Promise(done => { resolve = done; }) : original(path, options));
  const user = userEvent.setup(); show();
  const card = await screen.findByRole('article', { name: '첫 세션' });
  await user.click(within(card).getByRole('button', { name: 'ComfyUI 열기' }));
  expect(window.open).toHaveBeenCalledWith('about:blank', '_blank'); expect(popup.opener).toBeNull();
  expect(popup.location.href).toBe('about:blank');
  await act(async () => resolve(json({}))); await settle();
  expect(popup.location.href).toBe(sessions[0].comfy_url);
  await user.click(within(card).getByRole('button', { name: '직접 사용 끝' }));
  expect(count('/sessions/s1/direct-use?on=false', 'POST')).toHaveLength(1);
});

it.each([false, true])('직접 사용 종료 뒤에도 위험 버튼의 동작 줄과 나머지 버튼은 그 자리에 남는다 (휴대폰=%s)', async mobile => {
  media.setMobile(mobile);
  sessions = [sample({ direct_use_at: new Date().toISOString() })];
  const user = userEvent.setup(); show(); const card = await screen.findByRole('article'); await settle();
  const before = within(card).getAllByRole('button');
  const stop = within(card).getByRole('button', { name: '세션 종료' });
  // jsdom에서는 실측 위치 대신 동작 줄의 DOM과 버튼 순서 보존을 확인한다.
  const row = stop.parentElement!;
  expect(row.lastElementChild).toBe(stop);
  expect(getComputedStyle(row).display).toBe(mobile ? 'grid' : 'flex');
  if (mobile) {
    const columns = getComputedStyle(row).gridTemplateColumns.replace(/var\((--[^)]+)\)/g, (_, name) => row.style.getPropertyValue(name));
    expect(columns).toBe('repeat(2, 1fr)');
    expect(getComputedStyle(stop).gridColumn).toBe('2');
  } else expect(getComputedStyle(row).justifyContent).toBe('space-between');
  sessions = [sample({ direct_use_at: null })];
  await user.click(within(card).getByRole('button', { name: '직접 사용 끝' })); await settle();
  expect(within(card).getAllByRole('button')).toEqual(before.filter(button => button.textContent !== '직접 사용 끝'));
  expect(within(card).queryByRole('button', { name: '직접 사용 끝' })).not.toBeInTheDocument();
  expect(stop.parentElement).toBe(row);
  expect(within(card).getByRole('button', { name: '세션 종료' })).toBe(stop);
});

it.each([
  [{ has_sidecar: true, probe: {} }, '확인 중'],
  [{ has_sidecar: true, probe: { checked_at: 'now', comfy: true, sidecar: null } }, '응답 없음'],
  [{ has_sidecar: true, probe: { comfy: false, sidecar: {} } }, '런타임 정상'],
  [{ has_sidecar: false, probe: { comfy: false } }, '응답 없음'],
] as const)('런타임 생존 표시는 사이드카와 미확인 상태를 구분한다 (%s)', async (value, label) => {
  sessions = [sample(value)]; show(); const card = await screen.findByRole('article');
  expect(within(card).getByText(label)).toBeVisible();
});

it('ComfyUI 넘기기 실패는 빈 창을 닫고 목록을 다시 읽는다', async () => {
  const popup = { opener: window, location: { href: 'about:blank' }, close: vi.fn() };
  vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window);
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, options) => path === '/sessions/s1/direct-use' ? Promise.resolve(json({ detail: '넘기기 실패' }, 409)) : original(path, options));
  const user = userEvent.setup(); show(); await screen.findByRole('article'); await settle();
  const before = count('/sessions?probe=true').length;
  await user.click(screen.getByRole('button', { name: 'ComfyUI 열기' }));
  await waitFor(() => expect(count('/sessions?probe=true')).toHaveLength(before + 1));
  expect(popup.close).toHaveBeenCalledOnce(); expect(toast).toHaveBeenCalledWith('넘기기 실패');
  expect(popup.location.href).toBe('about:blank');
});

it('직접 등록은 잘못된 JSON을 보내지 않고 성공하면 입력을 비우고 접는다', async () => {
  const user = userEvent.setup(); show(); await screen.findByRole('article', { name: '첫 세션' }); await settle(); await user.click(screen.getByRole('button', { name: /^직접 등록/ }));
  const input = screen.getByRole('textbox', { name: '세션 JSON' });
  fireEvent.change(input, { target: { value: '잘못된 JSON' } }); await user.click(screen.getByRole('button', { name: '등록' }));
  expect(input).toHaveAttribute('aria-invalid', 'true'); expect(input).toHaveValue('잘못된 JSON');
  expect(count('/sessions', 'POST')).toHaveLength(0);
  const registration = { name: '수동', comfy_url: 'http://100.1.2.4:8188' };
  fireEvent.change(input, { target: { value: JSON.stringify(registration) } }); await user.click(screen.getByRole('button', { name: '등록' }));
  expect(body('/sessions')).toEqual(registration);
  expect(screen.getByRole('button', { name: /^직접 등록/ })).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByRole('textbox', { name: '세션 JSON' })).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /^직접 등록/ }));
  expect(screen.getByRole('textbox', { name: '세션 JSON' })).toHaveValue('');
});

it('세션 추가 Popover 왕복은 GPU 선택과 독립 설정·직접 등록 초안을 보존한다', async () => {
  const user = userEvent.setup(); show();
  await screen.findByRole('article', { name: '첫 세션' }); await settle();
  expect(screen.queryByRole('combobox', { name: 'GPU', hidden: true })).not.toBeInTheDocument();
  expect(count('/settings')).toHaveLength(1);
  const retry = await screen.findByRole('textbox', { name: 'GPU 할당이 안 되면' });
  fireEvent.change(retry, { target: { value: '61' } }); fireEvent.blur(retry);
  await user.click(screen.getByRole('button', { name: /^직접 등록/ }));
  fireEvent.change(screen.getByRole('textbox', { name: '세션 JSON' }), { target: { value: '원문 JSON' } });
  await user.click(screen.getByRole('button', { name: '등록' }));
  await user.click(screen.getByRole('button', { name: /^직접 등록/ }));
  expect(screen.queryByRole('textbox', { name: '세션 JSON', hidden: true })).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /^직접 등록/ }));
  expect(screen.getByRole('textbox', { name: '세션 JSON' })).toHaveValue('원문 JSON');
  expect(screen.getByRole('textbox', { name: '세션 JSON' })).toHaveAccessibleDescription(/JSON 형식이 아닙니다/);
  await openMore();
  await user.click(screen.getByRole('combobox', { name: 'GPU' }));
  await user.click(screen.getByRole('option', { name: 'L4' }));
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('combobox', { name: 'GPU', hidden: true })).not.toBeInTheDocument();
  await openMore();
  expect(screen.getByRole('combobox', { name: 'GPU' })).toHaveTextContent('L4');
  await user.keyboard('{Escape}');
  expect(retry).toHaveValue('61');
  expect(retry).toHaveAccessibleDescription(/1~60 정수 분/);
  expect(screen.getByRole('textbox', { name: '세션 JSON' })).toHaveValue('원문 JSON');
  expect(count('/settings')).toHaveLength(1); expect(count('/settings', 'PUT')).toHaveLength(0);
});

it('설정 저장 중 세션 추가 Popover 왕복에도 잠금과 저장 결과를 유지한다', async () => {
  const original = fetcher.getMockImplementation()!;
  let release!: (response: Response) => void;
  fetcher.mockImplementation((path, options) => path === '/settings' && options?.method === 'PUT'
    ? new Promise(resolve => { release = resolve; }) : original(path, options));
  const user = userEvent.setup(); show();
  const retry = await screen.findByRole('textbox', { name: 'GPU 할당이 안 되면' });
  fireEvent.change(retry, { target: { value: '12' } }); fireEvent.blur(retry); await settle();
  await openMore(); await user.keyboard('{Escape}');
  expect(retry).toHaveValue('12'); expect(retry).toHaveAttribute('aria-disabled', 'true');
  fireEvent.blur(retry); await settle();
  expect(count('/settings', 'PUT')).toHaveLength(1);
  await act(async () => release(json({ ...settings, gpu_retry_wait: 720 })));
  expect(retry).toHaveValue('12'); expect(retry).not.toHaveAttribute('aria-disabled', 'true');
  expect(count('/settings')).toHaveLength(1);
});

it('지난 세션 정리는 비활성·미보관 세션만 정리하며 개별 실패 뒤에도 계속한다', async () => {
  sessions = [sample(), sample({ id: 'past1', state: 'stopped' }), sample({ id: 'past2', state: 'stopped' })];
  archived = [sample({ id: 'archived', state: 'stopped' })];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, options) => path === '/sessions/past1/archive' ? Promise.resolve(json({ detail: '정리 실패' }, 500)) : original(path, options));
  const user = userEvent.setup(); show(); await screen.findByRole('article'); await settle();
  await user.click(screen.getByRole('button', { name: '지난 세션 정리' }));
  expect(count('/sessions/past1/archive', 'POST')).toHaveLength(1);
  expect(count('/sessions/past2/archive', 'POST')).toHaveLength(1);
  expect(count('/sessions/s1/archive', 'POST')).toHaveLength(0);
  expect(count('/sessions/archived/archive', 'POST')).toHaveLength(0);
  expect(toast).toHaveBeenCalledWith('정리 실패');
});

const startJob = (overrides: Partial<StartJob> = {}): StartJob => ({
  id: 'start-job', state: 'running', created_at: new Date(Date.now() - 10 * 60000).toISOString(), updated_at: new Date().toISOString(),
  start_stage: { step: 'deliver', since: new Date(Date.now() - 2 * 60000).toISOString(), gpu_retries: 0, resends: 0 },
  ...overrides,
});

it.each([
  [false, 2, 1], [false, 0, 0], [true, 2, 1], [true, 0, 0],
] as const)('시작 단계는 끝남·경과·남음과 횟수를 보인다 (휴대폰=%s, 재요청=%s)', async (mobile, retries, resends) => {
  media.setMobile(mobile);
  vi.useFakeTimers();
  starts = [startJob()];
  starts[0].start_stage = { ...starts[0].start_stage!, gpu_retries: retries, resends };
  show(); await settle();
  const status = screen.getByRole('region', { name: '시작 상태' });
  const list = within(status).getByRole('list', { name: '세션 시작 단계' });
  const items = within(list).getAllByRole('listitem');
  expect(items).toHaveLength(3);
  for (const [index, label] of ['GPU 할당', '준비 스크립트 전달', '등록 대기'].entries()) {
    expect(within(items[index]).getByText(label)).toBeVisible();
    expect(within(items[index]).getByText(['끝남', '2분째', '남음'][index])).toBeVisible();
    if (index === 1) expect(items[index]).toHaveAttribute('aria-current', 'step');
    else expect(items[index]).not.toHaveAttribute('aria-current');
  }
  expect(within(list).getAllByText(/분째/)).toHaveLength(1);
  expect(within(status).getByText('10분째 · 보통 5~15분')).toBeVisible();
  if (retries) expect(within(items[1]).getByText(/GPU 할당 다시 요청 2회/)).toBeVisible();
  else expect(within(status).queryByText(/GPU 할당 다시 요청/)).not.toBeInTheDocument();
  if (resends) expect(within(items[1]).getByText(/다시 보냄 1회/)).toBeVisible();
  else expect(within(status).queryByText(/다시 보냄/)).not.toBeInTheDocument();
});

it.each(['queued', 'running'])('시작 단계 기록이 없으면 같은 세 단계가 모두 남음이다 (state=%s)', async state => {
  sessions = [];
  starts = [startJob({ state, start_stage: undefined })];
  show();
  const status = await screen.findByRole('region', { name: '시작 상태' });
  const list = within(status).getByRole('list', { name: '세션 시작 단계' });
  const items = within(list).getAllByRole('listitem');
  expect(items).toHaveLength(3);
  for (const item of items) {
    expect(within(item).getByText('남음')).toBeVisible();
    expect(item).not.toHaveAttribute('aria-current');
  }
  expect(within(list).queryByText(/단계 경과/)).not.toBeInTheDocument();
  expect(within(status).getByText('아직 단계 기록 없음')).toBeVisible();
  expect(screen.queryByRole('heading', { name: '켜진 세션 없음' })).not.toBeInTheDocument();
  if (state === 'queued') expect(within(status).getByText('시작 대기 중')).toBeVisible();
});

it('시작 단계는 job 이벤트로 바뀌고 두 경과는 각 분 경계에 서버 조회 없이 갱신한다', async () => {
  vi.useFakeTimers();
  const time = Date.now(); vi.setSystemTime(time);
  starts = [startJob({
    created_at: new Date(time - 10 * 60000 - 29000).toISOString(),
    start_stage: { step: 'gpu', since: new Date(time - 60000).toISOString(), gpu_retries: 0, resends: 0 },
  })];
  show(); await settle();
  const status = screen.getByRole('region', { name: '시작 상태' });
  const list = within(status).getByRole('list', { name: '세션 시작 단계' });
  const items = within(list).getAllByRole('listitem');
  expect(items[0]).toHaveAttribute('aria-current', 'step');
  starts = [{ ...starts[0], start_stage: { step: 'deliver', since: new Date(time - 2 * 60000 - 19000).toISOString(), gpu_retries: 2, resends: 1 } }];
  const reads = count('/jobs?kind=session.start&limit=1').length;
  act(() => hub.emit({ type: 'job', id: 'start-job' })); await settle();
  expect(count('/jobs?kind=session.start&limit=1')).toHaveLength(reads + 1);
  expect(screen.getByRole('region', { name: '시작 상태' })).toBe(status);
  expect(items[0]).not.toHaveAttribute('aria-current');
  expect(items[1]).toHaveAttribute('aria-current', 'step');
  expect(within(items[1]).getByText('2분째')).toBeVisible();
  expect(within(status).getByText('10분째 · 보통 5~15분')).toBeVisible();
  const before = fetcher.mock.calls.length;
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(within(status).getByText('11분째 · 보통 5~15분')).toBeVisible();
  expect(within(items[1]).getByText('2분째')).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(10000));
  expect(within(items[1]).getByText('3분째')).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(60000));
  expect(within(status).getByText('12분째 · 보통 5~15분')).toBeVisible();
  expect(within(items[1]).getByText('4분째')).toBeVisible();
  expect(fetcher).toHaveBeenCalledTimes(before);
});

it('시작 로그는 해당 작업 이벤트만 증분·직렬 조회하고 접었다 펴도 커서를 유지한다', async () => {
  starts = [{ id: 'start-job', state: 'queued', created_at: new Date().toISOString(), updated_at: new Date().toISOString() }];
  const original = fetcher.getMockImplementation()!;
  const requests: string[] = [];
  let release!: (response: Response) => void;
  fetcher.mockImplementation((path, options) => {
    if (!path.startsWith('/jobs/start-job/logs?')) return original(path, options);
    requests.push(path);
    if (requests.length === 1) return Promise.resolve(logResponse('시작\n', 7));
    if (requests.length === 2) return new Promise(resolve => { release = resolve; });
    if (requests.length === 3) return Promise.resolve(logResponse('끝\n', 18));
    return Promise.resolve(logResponse('', 18));
  });
  const user = userEvent.setup(); const view = show();
  const status = await screen.findByRole('region', { name: '시작 상태' });
  act(() => hub.emit({ type: 'job.log', id: 'start-job' })); await settle();
  expect(requests).toHaveLength(0);
  await user.click(within(status).getByText('로그'));
  expect(await within(status).findByText('시작')).toHaveTextContent('시작');
  const log = status.querySelector('code')!;
  expect(log.textContent).toBe('시작');
  expect(within(status).getByRole('button', { name: /copy|복사/i })).toBeVisible();
  act(() => hub.emit({ type: 'job.log', id: 'another-job' })); await settle();
  expect(requests).toEqual(['/jobs/start-job/logs?offset=0']);
  act(() => hub.emit({ type: 'job.log', id: 'start-job' })); await settle();
  expect(requests).toEqual(['/jobs/start-job/logs?offset=0', '/jobs/start-job/logs?offset=7']);
  act(() => {
    hub.emit({ type: 'job.log', id: 'start-job' }); hub.emit({ type: 'job.log', id: 'start-job' });
    hub.emit({ type: 'hello' }); hub.emit({ type: 'resync' });
  }); await settle();
  expect(requests).toHaveLength(2);
  await act(async () => release(logResponse('다음\n', 14))); await settle();
  expect(requests).toEqual(['/jobs/start-job/logs?offset=0', '/jobs/start-job/logs?offset=7', '/jobs/start-job/logs?offset=14']);
  expect(log.textContent).toBe('시작다음끝');
  await user.click(within(status).getByText('로그'));
  act(() => { hub.emit({ type: 'job.log', id: 'start-job' }); hub.emit({ type: 'hello' }); hub.emit({ type: 'resync' }); });
  await settle(); expect(requests).toHaveLength(3);
  expect(status.querySelector('code')).not.toBeInTheDocument();
  await user.click(within(status).getByText('로그')); await settle();
  expect(requests.at(-1)).toBe('/jobs/start-job/logs?offset=18');
  expect(status.querySelector('code')!.textContent).toBe('시작다음끝');
  await user.click(within(status).getByRole('button', { name: /copy|복사/i }));
  expect(await navigator.clipboard.readText()).toBe('시작\n다음\n끝\n');
  view.unmount();
  act(() => hub.emit({ type: 'job.log', id: 'start-job' })); await settle();
  expect(requests).toHaveLength(4);
});

it('시작 로그 조회 실패 뒤에는 같은 offset부터 재시도하여 누락·중복 없이 누적한다', async () => {
  starts = [{ id: 'start-job', state: 'queued', created_at: new Date().toISOString(), updated_at: new Date().toISOString() }];
  const original = fetcher.getMockImplementation()!;
  let reads = 0;
  fetcher.mockImplementation((path, options) => {
    if (!path.startsWith('/jobs/start-job/logs?')) return original(path, options);
    reads++;
    return Promise.resolve(reads === 1 ? logResponse('시작\n', 7)
      : reads === 2 ? json({ detail: '로그 조회 실패' }, 503) : logResponse('다음\n', 14));
  });
  const user = userEvent.setup(); show();
  const status = await screen.findByRole('region', { name: '시작 상태' });
  await user.click(within(status).getByText('로그')); await settle();
  act(() => hub.emit({ type: 'job.log', id: 'start-job' }));
  expect(await within(status).findByText('로그 조회 실패')).toBeVisible();
  expect(status.querySelector('code')!.textContent).toBe('시작');
  act(() => hub.emit({ type: 'resync' })); await settle();
  expect(count('/jobs/start-job/logs?offset=7')).toHaveLength(2);
  expect(status.querySelector('code')!.textContent).toBe('시작다음');
  expect(within(status).queryByText('로그 조회 실패')).not.toBeInTheDocument();
});

it('로그를 접은 뒤 도착한 응답은 버리고 다시 펼치면 마지막 반영 offset부터 읽는다', async () => {
  starts = [{ id: 'start-job', state: 'queued', created_at: new Date().toISOString(), updated_at: new Date().toISOString() }];
  const original = fetcher.getMockImplementation()!;
  let release!: (response: Response) => void;
  let reads = 0;
  fetcher.mockImplementation((path, options) => {
    if (!path.startsWith('/jobs/start-job/logs?')) return original(path, options);
    reads++;
    return reads === 1 ? Promise.resolve(logResponse('시작\n', 7))
      : reads === 2 ? new Promise(resolve => { release = resolve; }) : Promise.resolve(logResponse('다음\n', 14));
  });
  const user = userEvent.setup(); show();
  const status = await screen.findByRole('region', { name: '시작 상태' });
  await user.click(within(status).getByText('로그')); await settle();
  act(() => hub.emit({ type: 'job.log', id: 'start-job' })); await settle();
  const signal = count('/jobs/start-job/logs?offset=7')[0][1]!.signal;
  await user.click(within(status).getByText('로그'));
  expect(signal!.aborted).toBe(true);
  await act(async () => release(logResponse('늦은 응답\n', 100))); await settle();
  expect(status.querySelector('code')).not.toBeInTheDocument();
  await user.click(within(status).getByText('로그')); await settle();
  expect(count('/jobs/start-job/logs?offset=7')).toHaveLength(2);
  expect(count('/jobs/start-job/logs?offset=100')).toHaveLength(0);
  expect(status.querySelector('code')!.textContent).toBe('시작다음');
});

it.each([false, true])('시작 상태는 열린 동안 위험 끝 칸을 보존하고 취소되면 사라진다 (휴대폰=%s)', async mobile => {
  media.setMobile(mobile);
  starts = [startJob({ state: 'queued' })];
  show();
  const status = await screen.findByRole('region', { name: '시작 상태' });
  const dangerSlot = within(status).getByRole('button', { name: '취소' }).parentElement!;
  const row = dangerSlot.parentElement!;
  const safeSlot = row.firstElementChild!;
  for (const state of ['running', 'awaiting_confirm'] as const) {
    starts = [{ ...starts[0], state }];
    act(() => hub.emit({ type: 'job', id: 'start-job' })); await settle();
    expect(screen.getByRole('region', { name: '시작 상태' })).toBe(status);
    expect(row.firstElementChild).toBe(safeSlot); expect(row.lastElementChild).toBe(dangerSlot);
    expect(within(dangerSlot).getByRole('button', { name: state === 'awaiting_confirm' ? '거절' : '취소' })).toBeVisible();
    if (state === 'awaiting_confirm') expect(within(safeSlot as HTMLElement).getByRole('button', { name: '확인' })).toBeVisible();
  }
  starts = [{ ...starts[0], state: 'cancelled' }];
  act(() => hub.emit({ type: 'job', id: 'start-job' })); await settle();
  expect(screen.queryByRole('region', { name: '시작 상태' })).not.toBeInTheDocument();
});

it('시작 상태는 job 이벤트로 바뀌고 로그·취소 확인 뒤 실패 알림 닫기로 보관한다', async () => {
  starts = [{ id: 'start-job', state: 'queued', created_at: new Date().toISOString(), updated_at: new Date().toISOString() }];
  const user = userEvent.setup(); show();
  await screen.findByText(/시작 대기 중/);
  await user.click(within(screen.getByRole('region', { name: '시작 상태' })).getByText('로그'));
  expect(await screen.findByText(/GPU를 받지 못했습니다/)).toBeVisible();
  await user.click(within(screen.getByRole('region', { name: '시작 상태' })).getByRole('button', { name: '취소' }));
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: '취소' }));
  expect(count('/jobs/start-job/cancel', 'POST')).toHaveLength(0);
  await user.click(within(screen.getByRole('region', { name: '시작 상태' })).getByRole('button', { name: '취소' }));
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: '작업 취소' }));
  expect(count('/jobs/start-job/cancel', 'POST')).toHaveLength(1);
  starts = [{ ...starts[0], state: 'failed', error: '시작 중단됨',
    start_stage: { step: 'register', since: new Date().toISOString(), gpu_retries: 0, resends: 0 } }];
  act(() => hub.emit({ type: 'job', id: 'start-job' }));
  const alert = await screen.findByRole('region', { name: '마지막 시작' });
  expect(within(alert).getByRole('alert')).toHaveTextContent('마지막 시작'); expect(alert).toHaveTextContent('시작 중단됨');
  expect(await within(alert).findByText(/GPU를 받지 못했습니다/)).toBeVisible();
  expect(screen.queryByRole('list', { name: '세션 시작 단계' })).not.toBeInTheDocument();
  starts = [{ ...starts[0], archived: true }];
  await user.click(within(alert).getByRole('button', { name: '닫기' }));
  expect(count('/jobs/start-job/archive?archived=true', 'POST')).toHaveLength(1);
  expect(screen.queryByRole('region', { name: '마지막 시작' })).not.toBeInTheDocument();
});

it.each(['succeeded', 'cancelled'])('끝난 시작 %s는 세션 유무와 관계없이 진행 카드나 알림을 남기지 않는다', async state => {
  sessions = [];
  starts = [startJob({ state, created_at: '2026-11-01T10:00:00Z' })];
  show(); await settle();
  expect(screen.getByRole('heading', { name: '켜진 세션 없음' })).toBeVisible();
  expect(screen.queryByRole('region', { name: '시작 상태' })).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: '마지막 시작' })).not.toBeInTheDocument();
  sessions = [sample()];
  act(() => hub.emit({ type: 'session', id: 's1' })); await settle();
  expect(screen.getByRole('article', { name: '첫 세션' })).toBeVisible();
  expect(screen.queryByRole('region', { name: '시작 상태' })).not.toBeInTheDocument();
});

it.each([
  [{ archived: false }, true], [{ archived: true }, false], [{ session_id: 's1' }, false],
] as const)('실패 시작은 세션 연결·보관 여부로 알림을 정하고 경과를 그리지 않는다 (%s)', async (value, visible) => {
  vi.useFakeTimers();
  sessions = [];
  starts = [startJob({ state: 'failed', error: 'GPU 할당 실패', created_at: '2026-11-01T10:00:00Z', ...value })];
  show(); await settle();
  expect(screen.queryByRole('region', { name: '시작 상태' })).not.toBeInTheDocument();
  expect(screen.queryByRole('list', { name: '세션 시작 단계' })).not.toBeInTheDocument();
  const alert = screen.queryByRole('region', { name: '마지막 시작' });
  expect(!!alert).toBe(visible);
  if (visible) {
    expect(within(alert!).getByRole('alert')).toHaveTextContent('GPU 할당 실패');
    expect(within(alert!).getByRole('alert').querySelector('time')).toHaveAttribute('datetime', starts[0].updated_at);
    const before = alert!.textContent;
    const reads = fetcher.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(3600000));
    expect(alert!.textContent).toBe(before); expect(fetcher).toHaveBeenCalledTimes(reads);
    // 나중에 생긴 별개 세션은 실패 기록을 숨길 근거가 아니다.
    sessions = [sample({ created_at: new Date(Date.now() + 60000).toISOString() })];
    act(() => hub.emit({ type: 'session', id: 's1' })); await settle();
    expect(screen.getByRole('region', { name: '마지막 시작' })).toBe(alert);
  }
});

it('실패 알림의 닫기가 실패하면 알림을 남기고 이유를 알린다', async () => {
  starts = [startJob({ state: 'failed', error: '세션 시작 오류' })];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, options) => path === '/jobs/start-job/archive?archived=true'
    ? Promise.resolve(json({ detail: '보관 실패' }, 503)) : original(path, options));
  const user = userEvent.setup(); show();
  const alert = await screen.findByRole('region', { name: '마지막 시작' });
  await user.click(within(alert).getByRole('button', { name: '닫기' }));
  expect(toast).toHaveBeenCalledWith('보관 실패');
  expect(screen.getByRole('region', { name: '마지막 시작' })).toBe(alert);
});

it('agent는 실패 알림의 로그만 보고 닫기를 쓰지 않는다', async () => {
  starts = [startJob({ state: 'failed', error: 'GPU 할당 실패' })];
  const user = userEvent.setup(); show('agent');
  const alert = await screen.findByRole('region', { name: '마지막 시작' });
  expect(within(alert).queryByRole('button', { name: '닫기' })).not.toBeInTheDocument();
  await user.click(within(alert).getByRole('button', { name: '로그' }));
  expect(await within(alert).findByText(/GPU를 받지 못했습니다/)).toBeVisible();
});

it.each(['A100', 'L4', undefined])('여는 중은 시작 작업의 GPU %s만 표시하고 작업과의 연결을 단정하지 않는다', async gpu => {
  starts = [startJob({ params: gpu ? { gpu } : undefined, session_id: 'opening-session' })];
  show();
  const status = await screen.findByRole('region', { name: '시작 상태' });
  expect(within(status).getByText(`${gpu || 'GPU'} 세션 여는 중`)).toBeVisible();
  expect(within(status).getByRole('progressbar', { name: '세션 여는 중' })).toBeVisible();
  expect(within(status).queryByText(/기다리는 작업|바로 시작|대기 작업/)).not.toBeInTheDocument();
  if (!gpu) expect(within(status).queryByText(/A100|L4/)).not.toBeInTheDocument();
  // 켜짐과 여는 중은 별개 사실이므로 함께 보인다.
  expect(screen.getByRole('article', { name: '첫 세션' })).toBeVisible();
});

it.each(['user', 'agent'])('켜진 세션이 있어도 머리의 세션 추가 Popover에서 접수한다 (%s)', async role => {
  const user = userEvent.setup(); show(role); await openMore();
  const popover = screen.getByRole('dialog', { name: '세션 추가' });
  await user.click(within(popover).getByRole('combobox', { name: 'GPU' }));
  await user.click(screen.getByRole('option', { name: 'L4' }));
  await user.click(within(popover).getByRole('button', { name: '세션 시작' }));
  expect(body('/jobs')).toEqual({ kind: 'session.start', params: { gpu: 'L4' } });
  expect(screen.queryByRole('dialog', { name: '세션 추가' })).not.toBeInTheDocument();
});

it.each([false, true])('세션 머리는 설명과 CU를 두고 켜진 세션 카드는 네 숫자·모델·자세히를 나눈다 (휴대폰=%s)', async mobile => {
  media.setMobile(mobile);
  sessions = [sample({ has_sidecar: false })];
  const user = userEvent.setup(); show();
  const card = await screen.findByRole('article', { name: '첫 세션' });
  const header = screen.getByRole('heading', { level: 1, name: '세션' }).closest('header')!;
  expect(header).toHaveTextContent('GPU 런타임 · 작업이 필요할 때 자동으로 열고, 쓸 일이 없으면 10분 뒤 닫습니다');
  expect(within(header).getByText('CU 90.0 · 8/hr · 런타임 1')).toBeVisible();
  for (const [label, value] of [['경과', '1분째'], ['쓴 CU', '10.0 CU 사용 중'], ['요금', '8 CU/hr'], ['VRAM 여유', '8.0 GiB / 16.0 GiB 여유']]) {
    expect(within(card).getByText(label).parentElement).toHaveTextContent(value);
  }
  expect(within(card).getByText('있는 묶음: image')).toBeVisible();
  expect(within(card).queryByText(sessions[0].comfy_url)).not.toBeInTheDocument();
  await user.click(within(card).getByRole('button', { name: '자세히' }));
  expect(within(card).getByText(sessions[0].comfy_url).tagName).toBe('CODE');
  expect(within(card).getByText('사이드카 없음(원격 검증·종료 불가)')).toBeVisible();
});

const recordJob = (overrides: Partial<Job> = {}): Job => ({
  id: 'begin', kind: 'session.start', state: 'succeeded', session_id: 's1', created_by: 'user',
  created_at: '2026-11-17T10:00:00Z', updated_at: '2026-11-17T10:02:00Z', outputs: [], ...overrides,
});
const recordUrl = (archived = false, id = 's1') => `/jobs?session_id=${encodeURIComponent(id)}&kind=session.start&kind=session.change_models&kind=session.stop&archived=${archived}&limit=1000`;
function showRecords(role = 'user') {
  vi.mocked(useCore).mockReturnValue({ api: createApi(() => 'token', vi.fn()), events: hub, role, toast, build: undefined, hidden: false, setHidden: vi.fn() });
  return render(<Theme theme={neutralTheme} mode="light"><SessionRecords data={{ sessions, archived, billing, errors: [], loaded: true, loading: false }} /></Theme>);
}
const recordSummary = (name = '첫 세션') => screen.getByRole('button', { name });
const recordRow = (name = '첫 세션') => recordSummary(name).closest('tr')!;

it('세션 기록: 지난 세션 시각·CU와 켜진 세션 경과·사용 중을 작업 조회 없이 보인다', async () => {
  const created = '2026-11-17T10:00:00Z', stopped = '2026-11-17T10:30:00Z';
  sessions = [sample({ id: 'past', name: '지난 세션', state: 'stopped', created_at: created, stopped_at: stopped, cu_end: 85 }),
    sample({ created_at: new Date(Date.now() - 2 * 60000).toISOString() })];
  showRecords(); await settle();
  const table = screen.getByRole('table', { name: '세션 기록' });
  expect(within(table).getAllByRole('columnheader').map(header => header.textContent)).toEqual(['세션', 'GPU', '시간', '쓴 CU', '끝 상태']);
  expect(within(recordRow('지난 세션')).getByText('종료')).toBeVisible();
  expect(within(recordRow()).getByText('켜짐')).toBeVisible();
  const past = recordRow('지난 세션');
  expect(past).toHaveTextContent('A100');
  expect(past).toHaveTextContent(new Date(created).toLocaleString([], { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }));
  expect(past).toHaveTextContent(`→ ${new Date(stopped).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} · 30분`);
  expect(past).toHaveTextContent('15.0 CU 사용');
  expect(recordRow()).toHaveTextContent('2분째10.0 CU 사용 중');
  expect(fetcher.mock.calls.filter(([path]) => path.startsWith('/jobs'))).toHaveLength(0);
});

it('세션 기록: 켜진 세션 경과만 공용 시계로 갱신하고 서버를 읽지 않는다', async () => {
  const time = Date.now();
  vi.useFakeTimers(); vi.setSystemTime(time);
  sessions = [sample({ created_at: new Date(time - 89000).toISOString() }),
    sample({ id: 'past', name: '지난 세션', state: 'stopped', created_at: new Date(time - 5 * 60000).toISOString(), stopped_at: new Date(time - 2 * 60000).toISOString() })];
  showRecords(); await settle();
  expect(recordRow()).toHaveTextContent('1분째');
  expect(recordRow('지난 세션')).toHaveTextContent('3분');
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(recordRow()).toHaveTextContent('2분째');
  expect(recordRow('지난 세션')).toHaveTextContent('3분');
  expect(fetcher).not.toHaveBeenCalled();
});

it('세션 기록: 두 필터 요청은 동시에 보내고 작업을 시간순 상태·오류·로그와 함께 보인다', async () => {
  jobs = [recordJob({ archived: true }),
    recordJob({ id: 'models', kind: 'session.change_models', state: 'failed', params: { bundles: ['image'] }, error: '모델 받기 실패', created_at: '2026-11-17T10:03:00Z' }),
    recordJob({ id: 'end', kind: 'session.stop', state: 'running', created_at: '2026-11-17T10:04:00Z' })];
  const original = fetcher.getMockImplementation()!;
  const releases = new Map<string, () => Promise<void>>();
  fetcher.mockImplementation((path, options) => path.startsWith('/jobs?session_id=')
    ? new Promise(resolve => { releases.set(path, async () => resolve(await original(path, options))); }) : original(path, options));
  const user = userEvent.setup(); showRecords();
  await user.click(recordSummary());
  await waitFor(() => expect([...releases.keys()]).toEqual([recordUrl(), recordUrl(true)]));
  expect(screen.queryByRole('article')).not.toBeInTheDocument();
  await act(async () => { await releases.get(recordUrl(true))!(); await releases.get(recordUrl())!(); });
  const articles = await screen.findAllByRole('article');
  expect(articles.map(article => article.getAttribute('aria-label'))).toEqual(['session.start begin', 'session.change_models models', 'session.stop end']);
  expect(articles[0].querySelector('time')).toHaveAttribute('datetime', jobs[0].created_at);
  expect(within(articles[0]).getByText(/런타임 준비 완료/)).toBeVisible();
  expect(within(articles[0]).getByRole('button', { name: '복원' })).toBeVisible();
  expect(within(articles[1]).getByText('모델 바꾸기 image — 실패')).toBeVisible();
  expect(within(articles[1]).getByRole('alert')).toHaveTextContent('모델 받기 실패');
  expect(within(articles[2]).getByText('종료 중 — 런타임 해제와 요금 확인')).toBeVisible();
  for (let i = 0; i < articles.length; i++) {
    const id = ['begin', 'models', 'end'][i];
    expect(count(`/jobs/${id}/logs?offset=0`)).toHaveLength(0);
    const log = within(articles[i]).getByRole('button', { name: '로그' });
    expect(log).toHaveAttribute('aria-expanded', 'false');
    await user.click(log);
    expect(log).toHaveAttribute('aria-expanded', 'true');
    expect(await within(articles[i]).findByText(`${id} 로그`)).toBeVisible();
  }
});

it('세션 기록: 더 최근인 생성 작업이 같은 세션에 1000개여도 시작 작업을 보인다', async () => {
  jobs = [recordJob(), ...Array.from({ length: 1000 }, (_, i) => recordJob({ id: `gen-${i}`, kind: 'gen.image', created_at: '2026-11-17T11:00:00Z' }))];
  expect(jobs.filter(job => job.created_at > jobs[0].created_at && job.session_id === 's1')).toHaveLength(1000);
  const user = userEvent.setup(); showRecords(); await user.click(recordSummary());
  expect(await screen.findByRole('article', { name: 'session.start begin' })).toBeVisible();
  expect(screen.getAllByRole('article')).toHaveLength(1);
  expect(count(recordUrl())).toHaveLength(1); expect(count(recordUrl(true))).toHaveLength(1);
});

it('세션 기록: 열린 종료 작업의 취소는 확인 창을 거친다', async () => {
  jobs = [recordJob({ id: 'end', kind: 'session.stop', state: 'running' })];
  const user = userEvent.setup(); showRecords(); await user.click(recordSummary());
  const article = await screen.findByRole('article', { name: 'session.stop end' });
  await user.click(within(article).getByRole('button', { name: '취소' }));
  expect(count('/jobs/end/cancel', 'POST')).toHaveLength(0);
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: '취소' }));
  expect(count('/jobs/end/cancel', 'POST')).toHaveLength(0);
  await user.click(within(article).getByRole('button', { name: '취소' }));
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: '작업 취소' }));
  await waitFor(() => expect(count('/jobs/end/cancel', 'POST')).toHaveLength(1));
  expect(await within(article).findByText('종료 취소됨')).toBeVisible();
});

it('세션 기록: 보관된 세션도 보기를 켜면 보관된 세션이 최신순으로 더해진다', async () => {
  sessions = [sample({ created_at: '2026-11-17T10:00:00Z' })];
  archived = [sample({ id: 'past', name: '보관 세션', state: 'stopped', archived: true, created_at: '2026-11-16T10:00:00Z', stopped_at: '2026-11-16T10:30:00Z' })];
  const user = userEvent.setup(); showRecords();
  expect(screen.queryByText(/보관 세션/)).not.toBeInTheDocument();
  await user.click(screen.getByRole('checkbox', { name: '보관된 것도' }));
  expect(recordSummary('보관 세션')).toBeVisible();
  expect(screen.getAllByRole('button', { expanded: false }).map(trigger => trigger.textContent)).toEqual(['첫 세션', '보관 세션']);
  await user.click(screen.getByRole('checkbox', { name: '보관된 것도' }));
  expect(screen.queryByText(/보관 세션/)).not.toBeInTheDocument();
  expect(fetcher).not.toHaveBeenCalled();
});

it('세션 기록: 그 세션 작업의 job 이벤트만 펼친 목록을 다시 읽고 새 세션 작업도 더한다', async () => {
  jobs = [recordJob()];
  const user = userEvent.setup(); const view = showRecords(); await user.click(recordSummary());
  const article = await screen.findByRole('article', { name: 'session.start begin' });
  jobs[0] = { ...jobs[0], state: 'failed', error: '시작 연결 실패' };
  act(() => hub.emit({ type: 'job', id: 'begin' }));
  expect(await within(article).findByText('시작 연결 실패')).toBeVisible();
  expect(count(recordUrl())).toHaveLength(2); expect(count(recordUrl(true))).toHaveLength(2);
  for (const other of [recordJob({ id: 'other', session_id: 's2' }), recordJob({ id: 'gen', kind: 'gen.image' })]) {
    jobs.push(other); act(() => hub.emit({ type: 'job', id: other.id })); await settle();
    expect(count(recordUrl())).toHaveLength(2);
  }
  jobs.push(recordJob({ id: 'new', kind: 'session.change_models', state: 'queued', params: { bundles: ['llm'] } }));
  act(() => hub.emit({ type: 'job', id: 'new' }));
  expect(await screen.findByText('모델 바꾸기 llm — 대기')).toBeVisible();
  expect(count(recordUrl())).toHaveLength(3);
  await user.click(recordSummary()); await settle();
  expect(screen.queryByRole('article', { hidden: true })).not.toBeInTheDocument();
  const before = fetcher.mock.calls.length;
  act(() => hub.emit({ type: 'job', id: 'begin' })); await settle(); expect(fetcher).toHaveBeenCalledTimes(before);
  view.unmount();
});

it('세션 기록: 작업 조회 실패를 표시하고 resync로 복구하며 접은 뒤 응답은 버린다', async () => {
  jobs = [recordJob()];
  const original = fetcher.getMockImplementation()!;
  let failed = true;
  fetcher.mockImplementation((path, options) => path === recordUrl() && failed ? Promise.resolve(json({ detail: '기록 조회 실패' }, 503)) : original(path, options));
  const user = userEvent.setup(); showRecords(); await user.click(recordSummary());
  expect(await screen.findByText('기록 조회 실패')).toBeVisible();
  failed = false; act(() => hub.emit({ type: 'resync' }));
  expect(await screen.findByRole('article', { name: 'session.start begin' })).toBeVisible();
  expect(screen.queryByText('기록 조회 실패')).not.toBeInTheDocument();
  let release!: (response: Response) => void;
  fetcher.mockImplementation((path, options) => path === recordUrl() ? new Promise(resolve => { release = resolve; }) : original(path, options));
  act(() => hub.emit({ type: 'job', id: 'begin' })); await settle();
  await user.click(recordSummary());
  await act(async () => release(json([recordJob({ state: 'failed', error: '늦은 실패' })])));
  expect(screen.queryByText('늦은 실패')).not.toBeInTheDocument();
});

it('세션 메뉴는 패널과 기록이 조회를 공유하며 작업 조회를 기다리지 않고 기록을 보인다', async () => {
  const original = fetcher.getMockImplementation()!;
  let release!: (response: Response) => void;
  fetcher.mockImplementation((path, options) => path === '/jobs?kind=session.start&limit=1' ? new Promise(resolve => { release = resolve; }) : original(path, options));
  show('user', true);
  expect(await screen.findByRole('heading', { name: '지금' })).toBeVisible();
  expect(screen.getByRole('heading', { name: '기록' })).toBeVisible();
  await waitFor(() => expect(recordSummary()).toBeVisible());
  expect(count('/sessions?probe=true')).toHaveLength(1); expect(count('/sessions?archived=true')).toHaveLength(1);
  expect(count('/jobs?kind=session.start&limit=1')).toHaveLength(1);
  expect(fetcher.mock.calls.filter(([path]) => path.startsWith('/jobs?session_id='))).toHaveLength(0);
  await act(async () => release(json([])));
});
