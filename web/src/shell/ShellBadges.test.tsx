import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { MenuDef } from '../nav/menus';
import { mockFetch } from '../test/fetch';
import { mockMatchMedia } from '../test/matchMedia';
import { Shell } from './Shell';

vi.mock('../core/CoreHeader', () => ({ CoreHeader: () => null }));
const definitions: MenuDef[] = [
  ['media', '만들기'], ['results', '결과'], ['sessions', '세션'],
].map(([id, label]) => ({ id, label, icon: null, mobile: true,
  views: [{ id: 'main', label: '처음', load: async () => ({ default: () => <p>시험 페이지</p> }) }],
}));
const openPath = '/jobs?kind=gen.image&kind=gen.ab&state=queued&state=awaiting_confirm&state=running&limit=1000';
const failedPath = '/jobs?kind=gen.image&kind=gen.ab&state=failed&limit=1000';
let fetcher: ReturnType<typeof mockFetch>;
let media: ReturnType<typeof mockMatchMedia>;
let stream: ReadableStreamDefaultController<Uint8Array>;
let connections: number;
const jobs = (count: number) => Array.from({ length: count }, (_, i) => ({ id: `j${i}` }));
const summary = (count: number) => ({
  sessions: Array.from({ length: count }, (_, i) => ({ id: `s${i}`, name: `세션${i}`, created_at: new Date().toISOString() })),
  billing: { ok: false }, jobs: { running: 0, queued: 0, awaiting_confirm: 0 },
});
beforeEach(() => {
  window.history.replaceState(null, '', '/');
  localStorage.clear(); localStorage.setItem('wm.token', 'test-badges');
  media = mockMatchMedia(false); connections = 0;
  fetcher = mockFetch()
    .json('/me', { role: 'user' })
    .json('/ui-build', { ok: true })
    .json('/state', summary(1))
    .json('/jobs?state=awaiting_confirm&limit=1000', [])
    .json(openPath, jobs(2)).json(failedPath, jobs(1))
    .on('/events', () => new Response(new ReadableStream<Uint8Array>({
      start(controller) { stream = controller; connections++; },
      cancel() { connections--; },
    })));
});
afterEach(async () => {
  cleanup();
  await waitFor(() => expect(connections).toBe(0));
  fetcher.restore(); media.restore(); localStorage.clear();
});
const emit = async (type: string) => {
  await waitFor(() => expect(connections).toBe(1));
  await act(async () => stream.enqueue(new TextEncoder().encode(`data: ${JSON.stringify({ type })}\n\n`)));
};
const reads = (path: string) => fetcher.requests.filter(request => {
  const url = new URL(request.url);
  return `${url.pathname}${url.search}` === path;
}).length;

describe('실시간 메뉴 배지', () => {
  it.each([false, true])('진행·실패와 켜진 세션을 세며 이벤트로 갱신하고 0이면 숨긴다 (휴대폰=%s)', async mobile => {
    media.setMobile(mobile);
    render(<Shell menus={definitions} />);
    const nav = await screen.findByRole('navigation', { name: mobile ? '아래 탭' : '왼쪽 메뉴' });
    expect(await within(nav).findByRole('img', { name: '결과 3개 진행·실패' })).toHaveTextContent('3');
    expect(await within(nav).findByRole('img', { name: '세션 1개 켜짐' })).toHaveTextContent('1');
    const result = within(nav).getByRole(mobile ? 'button' : 'link', { name: /^결과/ });
    expect(result).toHaveAttribute('aria-describedby', within(nav).getByRole('img', { name: '결과 3개 진행·실패' }).id);
    const initialReads = reads(openPath);
    fetcher.json(openPath, jobs(1)).json(failedPath, jobs(3));
    await emit('job');
    expect(await within(nav).findByRole('img', { name: '결과 4개 진행·실패' })).toHaveTextContent('4');
    expect(reads(openPath)).toBe(initialReads + 1);
    fetcher.json('/state', summary(2));
    await emit('session');
    expect(await within(nav).findByRole('img', { name: '세션 2개 켜짐' })).toHaveTextContent('2');
    expect(reads(openPath)).toBe(initialReads + 1);
    fetcher.json(openPath, []).json(failedPath, []).json('/state', summary(0));
    await emit('job'); await emit('session');
    await waitFor(() => expect(within(nav).queryByRole('img')).not.toBeInTheDocument());
  });

  it.each([[1000, 1], [2, 1000], [1000, 1000]])('어느 목록이든 상한이면 1000+로 표시한다 (진행=%s 실패=%s)', async (open, failed) => {
    fetcher.json(openPath, jobs(open)).json(failedPath, jobs(failed));
    render(<Shell menus={definitions} />);
    const nav = await screen.findByRole('navigation', { name: '왼쪽 메뉴' });
    expect(await within(nav).findByRole('img', { name: '결과 1000+개 진행·실패' })).toHaveTextContent('1000+');
  });

  it.each(['hello', 'resync'])('재연결 %s도 작업과 세션을 다시 읽는다', async type => {
    render(<Shell menus={definitions} />);
    const nav = await screen.findByRole('navigation', { name: '왼쪽 메뉴' });
    await within(nav).findByRole('img', { name: '결과 3개 진행·실패' });
    await within(nav).findByRole('img', { name: '세션 1개 켜짐' });
    fetcher.json(openPath, jobs(4)).json(failedPath, []).json('/state', summary(2));
    await emit(type);
    expect(await within(nav).findByRole('img', { name: '결과 4개 진행·실패' })).toHaveTextContent('4');
    expect(await within(nav).findByRole('img', { name: '세션 2개 켜짐' })).toHaveTextContent('2');
  });
});
