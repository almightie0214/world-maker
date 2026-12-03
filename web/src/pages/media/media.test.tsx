import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Shell } from '../../shell/Shell';
import { mockMatchMedia } from '../../test/matchMedia';

let media: ReturnType<typeof mockMatchMedia>;
const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } });
beforeEach(() => {
  media = mockMatchMedia(false);
  localStorage.clear(); localStorage.setItem('wm.token', 'test');
  history.replaceState(null, '', '/#/media/media');
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    if (path === '/me') return json({ role: 'user' });
    if (path === '/ui-build') return json({ ok: true });
    if (path === '/state') return json({ sessions: [], jobs: {} });
    if (path === '/events') return new Response(new ReadableStream({ start() {} }));
    if (path === '/workflows') return json([{ name: 'picture', description: '그림 만들기', params: { prompt: { type: 'text', default: '' } } }]);
    if (path === '/models') return json({ bundles: {} });
    if (path === '/form-presets' && (options?.method ?? 'GET') === 'GET') return json([]);
    if (path === '/loras' || path === '/sessions' || path === '/prompt-models' || path.startsWith('/jobs?')) return json([]);
    throw new Error(`예상하지 못한 요청: ${path}`);
  }));
});
afterEach(() => { cleanup(); media.restore(); vi.unstubAllGlobals(); });

it('지연 로드 진입: 인증 뒤 실제 메뉴로 생성 화면을 열고 다시 진입할 수 있다', async () => {
  // Generate를 먼저 import하지 않아 Shell의 실제 지연 로드 경로를 검사한다.
  const view = render(<Shell />);
  await screen.findByText('역할: user');
  // 인증 직후 화면을 떠나도 진행 중이던 페이지 로드가 다음 진입을 깨지 않아야 한다.
  view.unmount();
  render(<Shell />);
  expect((await screen.findByRole('textbox', { name: '프롬프트' })).closest('form')).toHaveAttribute('id', 'gen-form');
  // 왼쪽 메뉴가 만들기 › 그림을 보이므로 화면 제목을 다시 그리지 않는다.
  expect(screen.queryByRole('heading', { level: 1 })).not.toBeInTheDocument();
  const region = screen.getByRole('region', { name: '생성' });
  expect(within(region).getByRole('heading', { name: '최근 작업', level: 2 })).toBeVisible();
  expect(screen.queryByRole('region', { name: '세션' })).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: '켜진 세션' })).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: '세션 기록' })).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: '작업' })).not.toBeInTheDocument();
  expect(within(region).queryByRole('alert')).not.toBeInTheDocument();
  expect(vi.mocked(fetch).mock.calls.some(([path]) => path === '/jobs?limit=200')).toBe(false);
  act(() => media.setMobile(true));
  await waitFor(() => expect(screen.getByRole('navigation', { name: '아래 탭' })).toBeVisible());
  expect(screen.getByRole('textbox', { name: '프롬프트' })).toBeVisible();
  expect(screen.getByRole('navigation', { name: '만들기 하위 메뉴' })).toBeVisible();
});
