import { StrictMode, useCallback } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Shell as AppShell } from '../shell/Shell';
import { mockMatchMedia } from '../test/matchMedia';
import { useCore } from './Core';
import { useResource } from './resources';
import { readResource } from './resources';
import type { MenuDef } from '../nav/menus';
import { jobStepLabel, type Job } from '../jobs/types';

let settings: { gpu_race: string[]; race_grace: number; idle_stop_after: number };
let media: ReturnType<typeof mockMatchMedia>;
let controllers: ReadableStreamDefaultController<Uint8Array>[];
let cancellations: ReturnType<typeof vi.fn<() => void>>;
let fetcher: ReturnType<typeof vi.fn<(path: string, options?: RequestInit) => Promise<Response>>>;
let buildOK: boolean;
let role: string;
let gates: object[];
let denyState: boolean;
let billing: { ok: boolean; balance: number; rate_per_hr: number };
let activeSessions: { id: string; name: string; gpu: string; created_at: string; cu_start?: number }[];
let starts: Job[];
let openWork: Job[];
let failedWork: Job[];
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
function send(event: object) {
  controllers.at(-1)!.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\r\n\r\n`));
}
async function settle() { await act(async () => { for (let i = 0; i < 15; i++) await Promise.resolve(); }); }
beforeEach(() => {
  localStorage.clear(); localStorage.setItem('wm.token', 'test-token');
  window.history.replaceState(null, '', '/');
  media = mockMatchMedia(false);
  controllers = []; cancellations = vi.fn(); buildOK = true; role = 'user'; gates = []; denyState = false;
  billing = { ok: true, balance: 90, rate_per_hr: 8 };
  activeSessions = [{ id: 'one', name: '첫 세션', gpu: 'A100', cu_start: 100, created_at: new Date().toISOString() }];
  starts = []; openWork = []; failedWork = [];
  settings = { gpu_race: ['H100', 'G4', 'A100'], race_grace: 15, idle_stop_after: 600 };
  fetcher = vi.fn(async (path: string, _options?: RequestInit) => {
    if (path === '/me') return json({ role });
    if (path === '/ui-build') return json({ ok: buildOK, built: false, error: buildOK ? null : '빌드 실패', log: 'I:/world/web/build.log' });
    if (path === '/state') return denyState ? json({ detail: '만료' }, 401) : json({ sessions: activeSessions, billing, jobs: { running: 2, queued: 3, awaiting_confirm: gates.length } });
    if (path === '/jobs?kind=session.start&limit=1') return json(starts);
    if (path === '/jobs?state=awaiting_confirm&limit=1000') return json(gates);
    if (path.includes('&state=queued')) return json(openWork);
    if (path.includes('&state=failed')) return json(failedWork);
    if (path.includes('/logs?')) return new Response('작업 로그', { headers: { 'X-Log-Offset': '13' } });
    if (path === '/events') return new Response(new ReadableStream<Uint8Array>({ start(controller) { controllers.push(controller); }, cancel: () => { cancellations(); } }), { headers: { 'Content-Type': 'text/event-stream' } });
    if (path.endsWith('/confirm') || path.endsWith('/cancel')) { gates = []; return json({}); }
    if (path === '/sample') return json({ value: 1 });
    if (path === '/models') return json({ gpus: ['A100', 'G4', 'H100', 'L4', 'T4'], bundles: {} });
    if (path === '/settings' && _options?.method === 'PUT') { settings = { ...settings, ...JSON.parse(_options.body as string) }; return json(settings); }
    if (path === '/settings') return json(settings);
    throw new Error(`예상하지 못한 요청: ${path}`);
  });
  vi.stubGlobal('fetch', fetcher);
});
afterEach(() => { cleanup(); media.restore(); vi.useRealTimers(); vi.unstubAllGlobals(); });

it('로그인 폼은 토큰을 저장하고 역할·요약을 읽는다', async () => {
  localStorage.clear();
  const user = userEvent.setup();
  render(<Shell menus={sampleMenus} />);
  expect(screen.getByRole('region', { name: '로그인' })).toBeVisible();
  expect(fetcher).not.toHaveBeenCalled();
  await user.type(screen.getByRole('textbox', { name: '토큰' }), '  wm_user_new  ');
  await user.click(screen.getByRole('button', { name: '저장' }));
  expect(await screen.findByText('역할: user')).toBeVisible();
  expect(await screen.findByRole('button', { name: /A100 · 0분 · 10.0 CU/ })).toBeVisible();
  expect(screen.queryByRole('button', { name: '확인 대기 0' })).not.toBeInTheDocument();
  expect(localStorage.getItem('wm.token')).toBe('wm_user_new');
  const [, options] = fetcher.mock.calls.find(([path]) => path === '/me')!;
  expect(new Headers(options!.headers).get('Authorization')).toBe('Bearer wm_user_new');
  expect(controllers).toHaveLength(1);
});

it('역할을 기다릴 때 이름 있는 Spinner가 보이고 읽은 뒤 사라진다', async () => {
  let resolve!: (response: Response) => void;
  fetcher.mockImplementationOnce(() => new Promise<Response>(done => { resolve = done; }));
  render(<Shell menus={sampleMenus} />);
  expect(screen.getByRole('progressbar', { name: '불러오는 중…' })).toBeVisible();
  expect(screen.queryByRole('navigation')).toBeNull();
  await act(async () => resolve(json({ role: 'user' })));
  await screen.findByText('역할: user');
  expect(screen.queryByRole('progressbar', { name: '불러오는 중…' })).toBeNull();
});

it('세션 읽기 실패는 오류 띠와 다시 로그인 동작을 남긴다', async () => {
  fetcher.mockRejectedValueOnce(new Error('서버에 연결하지 못했습니다'));
  const user = userEvent.setup();
  const view = render(<Shell menus={sampleMenus} />);
  const banner = await within(view.container).findByRole('alert');
  expect(banner).toBeVisible();
  expect(banner).toHaveTextContent('서버에 연결하지 못했습니다');
  await user.click(screen.getByRole('button', { name: '다시 로그인' }));
  const login = screen.getByRole('region', { name: '로그인' });
  expect(login).toBeVisible();
  const token = within(login).getByRole('textbox', { name: '토큰' });
  expect(token).toHaveValue('test-token');
  expect(token).toHaveAttribute('aria-invalid', 'true');
  expect(token).toHaveAccessibleDescription('서버에 연결하지 못했습니다');
  expect(within(login).getByText('서버에 연결하지 못했습니다')).toBeVisible();
});

it('주소의 토큰은 구독보다 먼저 저장하고 첫 화면 경로로 바꾼다', async () => {
  media.setMobile(true);
  window.history.replaceState(null, '', '/#token=wm_user_%61bc');
  render(<Shell />);
  await screen.findByText('역할: user');
  expect(localStorage.getItem('wm.token')).toBe('wm_user_abc');
  expect(window.location.hash).toBe('#/results/first');
  expect(window.location.href).not.toContain('token=');
});

it('401이면 로그인 폼이 보이고 구독과 재연결이 멈춘다', async () => {
  render(<Shell />);
  await screen.findByText('역할: user');
  await waitFor(() => expect(controllers).toHaveLength(1));
  denyState = true;
  act(() => send({ type: 'job', id: 'changed' }));
  expect(await screen.findByRole('region', { name: '로그인' })).toBeVisible();
  expect(screen.getByRole('textbox', { name: '토큰' })).toHaveAttribute('aria-invalid', 'true');
  expect(within(screen.getByRole('region', { name: '로그인' })).getByText('토큰이 올바르지 않습니다')).toBeVisible();
  expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  await waitFor(() => expect(cancellations).toHaveBeenCalledTimes(1));
  vi.useFakeTimers();
  const count = fetcher.mock.calls.length;
  await act(() => vi.advanceTimersByTimeAsync(120000));
  expect(fetcher).toHaveBeenCalledTimes(count);
});

function ResourcePage() {
  const { api, events } = useCore();
  const load = useCallback(() => api<{ value: number }>('/sample'), [api]);
  const resource = useResource('sample', load, ['job'], events);
  return <p>자료 {resource.data?.value}</p>;
}
const sampleMenus: MenuDef[] = ['media', 'results', 'sample'].map(id => ({ id, label: `${id} 시험 메뉴`, icon: null, mobile: true,
  views: [{ id: 'first', label: '첫 보기', load: async () => ({ default: ResourcePage }) },
    { id: 'second', label: '둘째 보기', load: async () => ({ default: ResourcePage }) }] }));
function Shell(props: { menus?: MenuDef[] }) { return <AppShell menus={sampleMenus} {...props} />; }
it('이벤트로 다시 읽기: job은 등록된 처리기를 부르고 hello는 모든 구독자를 다시 읽는다', async () => {
  render(<Shell menus={sampleMenus} />);
  await screen.findByText('자료 1');
  await settle();
  const count = (path: string) => fetcher.mock.calls.filter(call => call[0] === path).length;
  const initialSample = count('/sample'); const initialState = count('/state');
  act(() => send({ type: 'job', id: 'j' }));
  await waitFor(() => expect(count('/sample')).toBe(initialSample + 1));
  await settle();
  // job은 머리 영역만, session과 재연결은 머리 영역·메뉴 배지 두 소비자를 갱신한다.
  expect(count('/state')).toBe(initialState + 1);
  act(() => send({ type: 'hello', seq: 1 }));
  await waitFor(() => expect(count('/sample')).toBe(initialSample + 2));
  await settle();
  expect(count('/state')).toBe(initialState + 3);
  act(() => send({ type: 'resync' }));
  await waitFor(() => expect(count('/sample')).toBe(initialSample + 3));
  await settle();
  expect(count('/state')).toBe(initialState + 5);
  act(() => send({ type: 'session', id: 's' }));
  await waitFor(() => expect(count('/state')).toBe(initialState + 7));
  await settle();
  expect(count('/state')).toBe(initialState + 7);
  expect(count('/sample')).toBe(initialSample + 3);
});

it('읽기 직렬화: 읽는 도중 변경 두 번은 끝난 뒤 한 번만 더 읽는다', async () => {
  let release!: () => void;
  const blocked = new Promise<void>(resolve => { release = resolve; });
  const read = vi.fn().mockImplementationOnce(() => blocked).mockResolvedValue(undefined);
  const first = readResource('serial-core-test', read);
  await Promise.resolve();
  readResource('serial-core-test', read); readResource('serial-core-test', read);
  expect(read).toHaveBeenCalledTimes(1);
  release(); await first;
  expect(read).toHaveBeenCalledTimes(2);
});

it('재연결 대기: 끊기면 1초, 2초, 4초부터 최대 30초로 다시 잇는다', async () => {
  render(<Shell />);
  await waitFor(() => expect(controllers).toHaveLength(1));
  vi.useFakeTimers();
  for (const delay of [1000, 2000, 4000, 8000, 16000, 30000, 30000]) {
    const before = controllers.length;
    act(() => controllers.at(-1)!.close());
    await settle();
    await act(() => vi.advanceTimersByTimeAsync(delay - 1));
    expect(controllers).toHaveLength(before);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(controllers).toHaveLength(before + 1);
  }
});

it.each([false, true])('빌드 실패 띠: ok=%s이면 상태에 맞게 보인다', async ok => {
  buildOK = ok;
  render(<Shell />);
  await screen.findByText('역할: user');
  await settle();
  const banner = screen.queryByText('새 화면 빌드 실패 — 마지막으로 성공한 화면입니다. 기록: I:/world/web/build.log');
  if (ok) expect(banner).not.toBeInTheDocument();
  else expect(banner).toBeVisible();
  expect(fetcher.mock.calls.filter(call => call[0] === '/ui-build')).toHaveLength(1);
});

it('가리기 유지: 켜면 저장되고 다시 열어도 켜져 있다', async () => {
  const user = userEvent.setup();
  const view = render(<Shell />);
  const toggle = await screen.findByRole('button', { name: '가리기' });
  await user.click(toggle);
  expect(localStorage.getItem('wm.hide')).toBe('1');
  expect(document.body).toHaveClass('hide-media');
  view.unmount();
  expect(document.body).not.toHaveClass('hide-media');
  render(<Shell />);
  expect(await screen.findByRole('button', { name: '가리기' })).toHaveAttribute('aria-pressed', 'true');
  expect(document.body).toHaveClass('hide-media');
});

it.each([false, true])('테마는 기기 설정에서 시작하고 토글·재마운트에서 선택을 기억한다 (어두운 기기=%s)', async dark => {
  const original = window.matchMedia;
  vi.spyOn(window, 'matchMedia').mockImplementation(query => {
    const result = original(query);
    if (query === '(prefers-color-scheme: dark)') Object.defineProperty(result, 'matches', { value: dark });
    return result;
  });
  const user = userEvent.setup();
  const view = render(<Shell menus={sampleMenus} />);
  const toggle = await screen.findByRole('button', { name: dark ? '밝게' : '어둡게' });
  // system은 html과 두 Theme 래퍼 모두 명시 모드를 갖지 않는다.
  expect(document.documentElement).not.toHaveAttribute('data-theme');
  const themes = document.querySelectorAll('div[data-astryx-theme="world-maker"]');
  expect(themes).toHaveLength(2);
  themes.forEach(theme => expect(theme).not.toHaveAttribute('data-theme'));
  await user.click(toggle);
  const selected = dark ? 'light' : 'dark';
  expect(localStorage.getItem('wm.theme')).toBe(selected);
  expect(document.documentElement).toHaveAttribute('data-theme', selected);
  themes.forEach(theme => expect(theme).toHaveAttribute('data-theme', selected));
  view.unmount();
  render(<Shell menus={sampleMenus} />);
  await screen.findByRole('button', { name: dark ? '어둡게' : '밝게' });
  expect(document.documentElement).toHaveAttribute('data-theme', selected);
});

it('알 수 없는 테마 저장값은 system이며 저장이 막혀도 현재 선택과 반대 토글을 유지한다', async () => {
  localStorage.setItem('wm.theme', 'unknown');
  const user = userEvent.setup();
  render(<Shell menus={sampleMenus} />);
  const toggle = await screen.findByRole('button', { name: '어둡게' });
  expect(document.documentElement).not.toHaveAttribute('data-theme');
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('저장 차단'); });
  await user.click(toggle);
  expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
  await user.click(screen.getByRole('button', { name: '밝게' }));
  expect(document.documentElement).toHaveAttribute('data-theme', 'light');
  expect(localStorage.getItem('wm.theme')).toBe('unknown');
});

it('머리 비용은 billing 이벤트를 즉시 쓰고 늦은 state보다 우선하며 재연결 때 다시 읽는다', async () => {
  render(<Shell menus={sampleMenus} />);
  expect(await screen.findByText('CU 90.0 · 8/hr')).toBeVisible();
  await settle();
  const original = fetcher.getMockImplementation()!;
  let finish!: (value: Response) => void;
  let reading = false;
  fetcher.mockImplementation((path, options) => {
    if (path === '/state') {
      reading = true;
      return new Promise(resolve => { finish = resolve; });
    }
    return original(path, options);
  });
  act(() => send({ type: 'job', id: 'changed' }));
  await waitFor(() => expect(reading).toBe(true));
  act(() => send({ type: 'billing', billing: { ok: true, balance: 80, rate_per_hr: 9 } }));
  expect(await screen.findByText('CU 80.0 · 9/hr')).toBeVisible();
  await act(async () => finish(json({ sessions: activeSessions, billing, jobs: { running: 2, queued: 3, awaiting_confirm: 0 } })));
  await settle();
  expect(screen.getByText('CU 80.0 · 9/hr')).toBeVisible();
  expect(screen.queryByText('CU 90.0 · 8/hr')).not.toBeInTheDocument();
  act(() => send({ type: 'billing', billing: { ok: false } }));
  expect(await screen.findByText('CU 확인 불가')).toBeVisible();
  fetcher.mockImplementation(original);
  billing = { ok: true, balance: 70, rate_per_hr: 6 };
  act(() => send({ type: 'hello' }));
  expect(await screen.findByText('CU 70.0 · 6/hr')).toBeVisible();
  billing = { ok: false, balance: 0, rate_per_hr: 0 };
  act(() => send({ type: 'resync' }));
  expect(await screen.findByText('CU 확인 불가')).toBeVisible();
});

it.each(['hello', 'resync'])('재연결 %s는 지연·실패한 state 동안 마지막 billing과 세션 사용 CU를 보존하고 성공하면 갱신한다', async type => {
  render(<Shell menus={sampleMenus} />);
  expect(await screen.findByText('CU 90.0 · 8/hr')).toBeVisible();
  await settle();
  act(() => send({ type: 'billing', billing: { ok: true, balance: 80, rate_per_hr: 9 } }));
  expect(await screen.findByText('CU 80.0 · 9/hr')).toBeVisible();
  const expectLastBilling = () => {
    expect(screen.getByText('CU 80.0 · 9/hr')).toBeVisible();
    expect(screen.getByRole('button', { name: 'A100 · 0분 · 20.0 CU' })).toBeVisible();
    expect(screen.queryByText('CU 확인 불가')).not.toBeInTheDocument();
  };
  expectLastBilling();
  const original = fetcher.getMockImplementation()!;
  const pendingState: ((response: Response) => void)[] = [];
  fetcher.mockImplementation((path, options) => path === '/state'
    ? new Promise<Response>(resolve => { pendingState.push(resolve); }) : original(path, options));
  act(() => send({ type }));
  // 머리 영역과 Shell 메뉴 배지가 각각 /state를 읽는다. 두 소비자 모두 지연한다.
  await waitFor(() => expect(pendingState).toHaveLength(2));
  expectLastBilling();
  await act(async () => {
    pendingState.forEach(resolve => resolve(json({ detail: '재연결 상태 조회 실패' }, 503)));
  });
  expect((await screen.findAllByText('재연결 상태 조회 실패')).length).toBeGreaterThan(0);
  await settle();
  expectLastBilling();
  fetcher.mockImplementation(original);
  billing = { ok: true, balance: 70, rate_per_hr: 6 };
  act(() => send({ type }));
  expect(await screen.findByText('CU 70.0 · 6/hr')).toBeVisible();
  expect(screen.getByRole('button', { name: 'A100 · 0분 · 30.0 CU' })).toBeVisible();
  expect(screen.queryByText('재연결 상태 조회 실패')).not.toBeInTheDocument();
});

it('머리 경과는 첫 세션과 나머지 수를 보이고 정확히 45분에서 조회 없이 경고가 붙는다', async () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-11-17T00:44:00Z'));
  activeSessions = [
    { id: 'one', name: '첫 세션', gpu: 'A100', cu_start: 100, created_at: '2026-11-17T00:00:00Z' },
    { id: 'two', name: '둘째 세션', gpu: 'L4', cu_start: 100, created_at: '2026-11-17T00:40:00Z' },
  ];
  render(<Shell />); await settle();
  expect(screen.getByRole('button', { name: 'A100 · 44분 · 10.0 CU 외 1' })).toBeVisible();
  const warning = () => screen.queryByRole('img', { name: '45분 경과 — 상태 보고' });
  expect(warning()).not.toBeInTheDocument();
  const count = fetcher.mock.calls.length;
  await act(() => vi.advanceTimersByTimeAsync(30000));
  expect(screen.getByRole('button', { name: 'A100 · 45분 · 10.0 CU 외 1' })).toBeVisible();
  expect(warning()).not.toBeInTheDocument();
  act(() => send({ type: 'heartbeat' })); await settle();
  await act(() => vi.advanceTimersByTimeAsync(29999));
  expect(warning()).not.toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(1));
  expect(warning()).toHaveAttribute('data-variant', 'warning');
  expect(fetcher).toHaveBeenCalledTimes(count);
});

it.each([0, 2])('확인 대기 칩은 양수일 때만 보인다 (개수=%s)', async count => {
  gates = Array.from({ length: count }, (_, index) => ({ ...pending, id: `gate-${index}` }));
  render(<Shell />); await settle();
  if (count) expect(screen.getByRole('button', { name: `확인 대기 ${count}` })).toBeVisible();
  else expect(screen.queryByRole('button', { name: /^확인 대기/ })).not.toBeInTheDocument();
});

const pending = { id: 'awaiting-one', kind: 'session.stop', created_by: 'agent', created_at: '2026-11-16T00:00:00Z',
  gate: { reason: '사용자 확인 필요' }, params: { session_id: 'session-1' } };
it('확인 대기 서랍은 어느 메뉴에서나 같은 DOM으로 남고 user는 확인한다', async () => {
  gates = [pending];
  const user = userEvent.setup();
  render(<Shell />);
  expect(screen.queryByRole('tabpanel', { name: '확인 대기' })).not.toBeInTheDocument();
  await user.click(await screen.findByRole('button', { name: '확인 대기 1' }));
  const banner = screen.getByRole('tabpanel', { name: '확인 대기' });
  expect(within(banner).getByText('사용자 확인 필요')).toBeVisible();
  const confirm = within(banner).getByRole('button', { name: '확인' });
  confirm.focus();
  act(() => send({ type: 'job', id: pending.id }));
  await settle();
  expect(within(banner).getByRole('button', { name: '확인' })).toBe(confirm);
  expect(confirm).toHaveFocus();
  for (const hash of sampleMenus.flatMap(menu => menu.views.map(view => `#/${menu.id}/${view.id}`))) {
    act(() => { window.history.replaceState(null, '', hash); window.dispatchEvent(new HashChangeEvent('hashchange')); });
    expect(screen.getByRole('tabpanel', { name: '확인 대기' })).toBe(banner);
  }
  await user.click(confirm);
  await waitFor(() => expect(fetcher.mock.calls.some(([path]) => path === '/jobs/awaiting-one/confirm')).toBe(true));
  await waitFor(() => expect(within(banner).queryByRole('button', { name: '확인' })).not.toBeInTheDocument());
  expect(within(banner).getByText('확인 대기 작업이 없습니다.')).toBeVisible();
});

it('agent는 확인 대기를 볼 수 있지만 확인·거절은 할 수 없다', async () => {
  role = 'agent'; gates = [pending];
  const user = userEvent.setup(); render(<Shell />);
  await user.click(await screen.findByRole('button', { name: '확인 대기 1' }));
  const banner = screen.getByRole('tabpanel', { name: '확인 대기' });
  expect(within(banner).getByText('사용자만 확인할 수 있습니다')).toBeVisible();
  expect(within(banner).queryByRole('button', { name: '확인' })).not.toBeInTheDocument();
  expect(within(banner).queryByRole('button', { name: '거절' })).not.toBeInTheDocument();
});

it.each([
  [false, 'user'], [true, 'user'], [false, 'agent'], [true, 'agent'],
] as const)('대기 100개는 본문 띠 없이 서랍에서 모두 조작한다 (휴대폰=%s, 역할=%s)', async (mobile, actor) => {
  media.setMobile(mobile); role = actor;
  gates = Array.from({ length: 100 }, (_, index) => ({ ...pending, id: `pending-${index}`, gate: { reason: `대기 사유 ${index}` } }));
  const user = userEvent.setup(); render(<Shell />);
  await screen.findByText('자료 1');
  expect(screen.queryByText('대기 사유 0')).not.toBeInTheDocument();
  expect(screen.getByText(`역할: ${actor}`)).toBeVisible();
  if (mobile) expect(screen.queryByText('CU 90.0 · 8/hr')).not.toBeInTheDocument();
  else expect(screen.getByText('CU 90.0 · 8/hr')).toBeVisible();
  await user.click(await screen.findByRole('button', { name: '확인 대기 100' }));
  const drawer = screen.getByRole('dialog', { name: '작업과 확인 대기' });
  expect(within(drawer).getByRole('tab', { name: '확인 대기' })).toHaveAttribute('aria-selected', 'true');
  const list = within(drawer).getByRole('tabpanel', { name: '확인 대기' });
  expect(within(list).getByText('대기 사유 0')).toBeVisible();
  expect(within(list).getByText('대기 사유 99')).toBeVisible();
  if (actor === 'user') {
    const confirms = within(list).getAllByRole('button', { name: '확인' });
    const rejects = within(list).getAllByRole('button', { name: '거절' });
    expect(confirms).toHaveLength(100); expect(rejects).toHaveLength(100);
    rejects[99].focus(); expect(rejects[99]).toHaveFocus();
  } else expect(within(list).getAllByText('사용자만 확인할 수 있습니다')).toHaveLength(100);
  await user.click(within(drawer).getByRole('button', { name: /닫기|close/i }));
  expect(screen.getByText('자료 1')).toBeVisible();
  expect(screen.getByRole('navigation', { name: mobile ? '아래 탭' : '왼쪽 메뉴' })).toBeVisible();
});

const genJob = (state: string, id = state): Job => ({ id, kind: 'gen.image', state, outputs: [], created_at: '2026-11-17T00:00:00Z', created_by: 'user', params: { workflow: 'picture', values: { prompt: '시험 프롬프트' } } });
it.each(['none', 'opening', 'active', 'queued', 'finished'])('세션 칩의 공개 상태: %s', async state => {
  activeSessions = state === 'active' ? activeSessions : [];
  if (state === 'opening') starts = [{ ...genJob('running'), kind: 'session.start', params: { gpu: 'L4' }, start_stage: { step: 'deliver', since: '2026-11-17T00:00:00Z', gpu_retries: 0, resends: 0 } }];
  if (state === 'queued' || state === 'finished') starts = [{ ...genJob(state === 'queued' ? 'queued' : 'succeeded'), kind: 'session.start', params: { gpu: 'L4' } }];
  render(<Shell />); await settle();
  const label = state === 'opening' ? 'L4 여는 중 · 준비 스크립트 전달 2/3' : state === 'queued' ? 'L4 여는 중 · 단계 확인 중' : state === 'active' ? 'A100 · 0분 · 10.0 CU' : 'GPU 꺼짐';
  fireEvent.click(screen.getByRole('button', { name: label }));
  const panel = await screen.findByRole('dialog', { name: 'GPU 세션' });
  expect((await within(panel).findByRole('link', { name: '세션 기록·모델 관리' }))).toHaveAttribute('href', '#/sessions/sessions');
  expect(screen.queryByRole('button', { name: /^작업 .*진행 중$/ })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /^실패/ })).not.toBeInTheDocument();
});
it.each(['work', 'failed'])('작업·실패 칩은 작업 탭을 열고 공통 상태·프롬프트·로그를 보인다 (%s)', async target => {
  openWork = [genJob('queued')]; failedWork = [genJob('failed')];
  starts = [{ ...genJob('running'), kind: 'session.start', params: { gpu: 'A100' } }];
  const user = userEvent.setup(); render(<Shell />);
  await user.click(await screen.findByRole('button', { name: target === 'work' ? '작업 1개 진행 중' : '실패 1' }));
  expect(screen.getByRole('tab', { name: '작업', selected: true })).toBeVisible();
  const panel = screen.getByRole('tabpanel', { name: '작업' });
  for (const job of [...openWork, ...failedWork]) expect(within(panel).getByText(jobStepLabel(job))).toBeVisible();
  expect(within(panel).getAllByText('picture · “시험 프롬프트”')).toHaveLength(2);
  expect(fetcher.mock.calls.some(([path]) => path.includes('/logs?'))).toBe(false);
  await user.click(within(screen.getByRole('article', { name: 'gen.image queued' })).getByRole('button', { name: '로그' }));
  expect(await within(panel).findByText('작업 로그')).toBeVisible();
  expect(within(panel).getByRole('link', { name: '결과에서 보기' })).toHaveAttribute('href', '#/results/outputs');
});
it.each(['작업', '확인 대기'])('열린 %s 서랍 안에서 조회 실패를 알리고 재시도한다', async tab => {
  openWork = [genJob('queued')]; gates = [pending];
  const user = userEvent.setup(); render(<Shell />);
  await user.click(await screen.findByRole('button', { name: tab === '작업' ? '작업 1개 진행 중' : '확인 대기 1' }));
  const panel = screen.getByRole('tabpanel', { name: tab });
  const original = fetcher.getMockImplementation()!;
  let fail = true;
  fetcher.mockImplementation((path, options) => fail && (tab === '작업' ? path.includes('&state=queued') : path === '/jobs?state=awaiting_confirm&limit=1000')
    ? Promise.resolve(json({ detail: '목록 조회 실패' }, 503)) : original(path, options));
  act(() => send({ type: 'job', id: 'changed' }));
  expect(await within(panel).findByRole('alert')).toHaveTextContent('목록 조회 실패');
  fail = false;
  await user.click(within(panel).getByRole('button', { name: '다시 시도' }));
  await waitFor(() => expect(within(panel).queryByRole('alert')).not.toBeInTheDocument());
  expect(within(panel).getByRole('article', { name: tab === '작업' ? 'gen.image queued' : 'session.stop awaiting-one' })).toBeVisible();
});
it('1000개 상한인 작업·실패·확인 대기는 이상을 표시한다', async () => {
  openWork = Array.from({ length: 1000 }, (_, i) => genJob('queued', `open-${i}`));
  failedWork = Array.from({ length: 1000 }, (_, i) => genJob('failed', `failed-${i}`));
  gates = Array.from({ length: 1000 }, (_, i) => ({ ...pending, id: `gate-${i}` }));
  render(<Shell />); await settle();
  expect(screen.getByRole('button', { name: '작업 1000개 이상 진행 중' })).toBeVisible();
  expect(screen.getByRole('button', { name: '실패 1000개 이상' })).toBeVisible();
  expect(screen.getByRole('button', { name: '확인 대기 1000개 이상' })).toBeVisible();
  expect(screen.queryByRole('article')).not.toBeInTheDocument();
});
it('확인 대기 거절은 확인 창을 거친다', async () => {
  gates = [pending]; const user = userEvent.setup(); render(<Shell />);
  await user.click(await screen.findByRole('button', { name: '확인 대기 1' }));
  await user.click(screen.getByRole('button', { name: '거절' }));
  expect(fetcher.mock.calls.some(([path]) => path.endsWith('/cancel'))).toBe(false);
  const dialog = screen.getByRole('dialog', { name: '작업 거절' });
  await user.click(within(dialog).getByRole('button', { name: '거절' }));
  await waitFor(() => expect(fetcher.mock.calls.filter(([path]) => path.endsWith('/cancel'))).toHaveLength(1));
});

it('StrictMode에서도 이전 구독을 정리하고 살아 있는 스트림 하나만 남긴다', async () => {
  const view = render(<StrictMode><Shell /></StrictMode>);
  await screen.findByText('역할: user');
  await settle();
  expect(controllers.length - cancellations.mock.calls.length).toBe(1);
  view.unmount();
  await settle();
  expect(controllers.length - cancellations.mock.calls.length).toBe(0);
});

it('세션 판: GPU 순위를 올리고 빼며, 체크한 순서대로 1순위 GPU로 켜기를 접수한다', async () => {
  activeSessions = [];
  render(<Shell />); await settle();
  fireEvent.click(screen.getByRole('button', { name: 'GPU 꺼짐' }));
  const panel = within(await screen.findByRole('dialog', { name: 'GPU 세션' }));
  expect(await panel.findByRole('checkbox', { name: '1. H100' })).toBeChecked();
  expect(panel.getByRole('checkbox', { name: 'L4' })).not.toBeChecked();
  fireEvent.click(panel.getByRole('button', { name: 'G4 순위 올리기' }));
  expect(await panel.findByRole('checkbox', { name: '1. G4' })).toBeChecked();
  fireEvent.click(panel.getByRole('checkbox', { name: '3. A100' }));
  await waitFor(() => expect(settings.gpu_race).toEqual(['G4', 'H100']));
  fireEvent.click(panel.getByRole('button', { name: '지금 켜기 · 2곳 요청' }));
  await waitFor(() => expect(fetcher.mock.calls.some(([path, options]) => path === '/jobs' && options?.method === 'POST'
    && JSON.parse(options.body as string).params.gpu === 'G4')).toBe(true));
});
