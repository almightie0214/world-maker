import { StrictMode, type ReactNode } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { CoreProvider } from '../../core';
import { OutputsProvider, type Output } from '../../outputs';
import type { Job } from '../../jobs/types';
import { genForm } from '../media/generate/genForm';
import { mockPopover } from '../../outputs/testPopover';
import { mockMatchMedia } from '../../test/matchMedia';
import { ShellLayout } from '../../shell/Shell';
import Outputs from './Outputs';
import Trash from './Trash';

const OPEN_WORK = '/jobs?kind=gen.image&kind=gen.ab&state=queued&state=awaiting_confirm&state=running&limit=1000';
const FAILED_WORK = '/jobs?kind=gen.image&kind=gen.ab&state=failed&limit=1000';
let jobs: Job[], trash: { job: Job; output: Output }[];
let fetcher: ReturnType<typeof vi.fn<(path: string, options?: RequestInit) => Promise<Response>>>;
let streams: ReadableStreamDefaultController<Uint8Array>[];
let media: ReturnType<typeof mockMatchMedia>, restorePopover: () => void;
let failEmpty: boolean, failRead: boolean, role: string;
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
const calls = (path: string) => fetcher.mock.calls.filter(([p]) => p === path);
const posts = (path: string) => fetcher.mock.calls.filter(([p, init]) => p === path && init?.method === 'POST');
function job(id: string, names: string[], created_at = '2026-11-16T12:00:00') : Job {
  return { id, kind: 'gen.image', state: 'succeeded', created_by: 'user', created_at, updated_at: created_at,
    conditions: { workflow: 'txt2img', values: { prompt: 'cat' } }, outputs: names.map(name => ({ name, verified: true })) };
}
function wrapper({ children }: { children: ReactNode }) {
  return <StrictMode><Theme theme={neutralTheme} mode="light"><CoreProvider><OutputsProvider>{children}</OutputsProvider></CoreProvider></Theme></StrictMode>;
}
function navigate(hash: string) {
  act(() => { window.location.hash = hash; window.dispatchEvent(new HashChangeEvent('hashchange')); });
}
function emit(value: object) {
  act(() => streams.at(-1)!.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(value)}\n\n`)));
}
async function openEmpty() {
  fireEvent.click(await screen.findByRole('button', { name: '휴지통 비우기' }));
  return screen.findByRole('dialog', { name: '휴지통을 비울까요?' });
}
beforeEach(() => {
  genForm.reset(); localStorage.clear(); localStorage.setItem('wm.token', 'test'); history.replaceState(null, '', '/#/results/outputs');
  media = mockMatchMedia(false); restorePopover = mockPopover(); streams = [];
  role = 'user'; failEmpty = false; failRead = false;
  jobs = [job('new', ['new.png', 'clip.mp4']), { ...job('old', ['old.webp'], '2026-11-15T10:00:00'), archived: true }];
  const deleted = job('deleted', []);
  trash = ['gone.png', 'stuck.mp4'].map((name, i) => ({ job: deleted, output: { name, trashed_at: '2026-11-16T13:00:00', purging: !!i } }));
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => 'blob:results');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  vi.stubGlobal('fetch', fetcher = vi.fn(async (path, init) => {
    if (path === '/me') return json({ role });
    if (path === '/ui-build') return json({ ok: true });
    if (path === '/events') return new Response(new ReadableStream<Uint8Array>({ start(c) { streams.push(c); } }));
    if (path.startsWith('/jobs?')) {
      const query = new URL(path, 'http://test').searchParams;
      const kinds = query.getAll('kind'), states = query.getAll('state');
      const filtered = jobs.filter(j => !!j.archived === (query.get('archived') === 'true')
        && (!kinds.length || kinds.includes(j.kind)) && (!states.length || states.includes(j.state))
        && (!query.has('session_id') || j.session_id === query.get('session_id')));
      return json(filtered.sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id.localeCompare(a.id)).slice(0, Number(query.get('limit') ?? 100)));
    }
    if (/^\/jobs\/[^/]+\/(confirm|cancel|archive\?archived=true)$/.test(path) && init?.method === 'POST') {
      const target = jobs.find(j => j.id === path.split('/')[2])!;
      if (path.includes('/archive?')) target.archived = true;
      else target.state = path.endsWith('/confirm') ? 'queued' : 'cancelled';
      return json(target);
    }
    if (path === '/trash') return failRead ? json({ detail: '읽지 못함' }, 500) : json(trash);
    if (/^\/jobs\/[^/]+\/(outputs|trash)\//.test(path)) return new Response(new Blob(['preview']));
    if (path === '/outputs/restore') {
      const refs = JSON.parse(init!.body as string).items as { job: string; name: string }[];
      const restored = trash.filter(entry => refs.some(ref => ref.job === entry.job.id && ref.name === entry.output.name));
      for (const entry of restored) {
        let target = jobs.find(j => j.id === entry.job.id);
        if (!target) { target = { ...entry.job, outputs: [] }; jobs.push(target); }
        target.outputs.push({ ...entry.output, trashed_at: undefined });
      }
      trash = trash.filter(entry => !restored.includes(entry));
      return json({ restored: restored.length });
    }
    if (path === '/trash/empty') {
      if (failEmpty) { trash = trash.slice(1); return json({ detail: '비우기 실패' }, 500); }
      const deleted = trash.length; trash = []; return json({ deleted });
    }
    if (/^\/jobs\/[^/]+$/.test(path)) return json(jobs.find(j => j.id === path.split('/')[2]) ?? job(path.split('/')[2], []));
    throw new Error(`예상하지 못한 요청: ${path}`);
  }));
});
afterEach(() => { cleanup(); genForm.reset(); restorePopover(); media.restore(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('머리의 휴지통 개수와 결과로 버튼으로 두 보기를 오가고 최신 개수를 읽는다', async () => {
  render(<ShellLayout />, { wrapper });
  await screen.findByRole('button', { name: 'new.png 크게 보기' });
  expect(screen.getByRole('heading', { name: '결과', level: 1 })).toBeVisible();
  expect(screen.queryByRole('heading', { name: '작업물' })).not.toBeInTheDocument();
  expect(calls('/trash')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '휴지통 2' }));
  await screen.findByRole('checkbox', { name: 'gone.png 고르기' });
  expect(screen.getByRole('heading', { name: '휴지통', level: 1 })).toBeVisible();
  expect(window.location.hash).toBe('#/results/trash'); expect(calls('/trash')).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: '결과로' }));
  await screen.findByRole('button', { name: 'old.webp 크게 보기' });
  expect(window.location.hash).toBe('#/results/outputs'); expect(calls('/trash')).toHaveLength(3);
});

it('종류 바꾸면 비움: 그림·영상 필터마다 고른 것을 비우고 목록 밖 막대를 쓴다', async () => {
  render(<Outputs />, { wrapper });
  fireEvent.click(await screen.findByRole('checkbox', { name: 'new.png 고르기' }));
  const list = screen.getByLabelText('작업물 목록');
  expect(list).not.toContainElement(screen.getByRole('region', { name: '고른 항목' }));
  expect(within(list).queryByRole('button', { name: /삭제|휴지통으로/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('radio', { name: '그림' }));
  expect(screen.queryByRole('region', { name: '고른 항목' })).not.toBeInTheDocument();
  expect(screen.queryByRole('checkbox', { name: 'clip.mp4 고르기' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('checkbox', { name: 'old.webp 고르기' }));
  fireEvent.click(screen.getByRole('radio', { name: '영상' }));
  expect(screen.queryByRole('region', { name: '고른 항목' })).not.toBeInTheDocument();
  expect(screen.getAllByRole('checkbox')).toHaveLength(1);
  fireEvent.click(screen.getByRole('radio', { name: '전체' }));
  expect(screen.getAllByRole('checkbox')).toHaveLength(3);
  expect(screen.getAllByRole('checkbox').every(el => !(el as HTMLInputElement).checked)).toBe(true);
});

it('날짜 묶음과 더 보기: 보관함 포함 최신순이며 48개씩 미리보기를 늘린다', async () => {
  jobs = [job('old', ['old.png'], '2026-11-15T10:00:00'), {
    ...job('new', Array.from({ length: 49 }, (_, i) => `${i}.png`)), archived: true,
  }];
  render(<Outputs />, { wrapper });
  const page = within(await screen.findByRole('region', { name: '결과' }));
  const list = within(page.getByLabelText('작업물 목록'));
  expect(await list.findByLabelText('0.png 크게 보기')).toBeVisible();
  expect(list.getAllByRole('checkbox')).toHaveLength(48);
  expect(screen.getAllByRole('heading', { level: 3 }).map(h => h.textContent)).toEqual(['2026-11-16']);
  expect(calls('/jobs?archived=false&limit=1000')).toHaveLength(1);
  expect(calls('/jobs?archived=true&limit=1000')).toHaveLength(1);
  expect(calls('/jobs/old/outputs/old.png')).toHaveLength(0);
  const more = page.getByText('더 보기').closest('button')!;
  expect(more).toHaveAccessibleName('더 보기');
  expect(more).toBeVisible();
  fireEvent.click(more);
  expect(screen.getAllByRole('heading', { level: 3 }).map(h => h.textContent)).toEqual(['2026-11-16', '2026-11-15']);
  expect(list.getAllByRole('checkbox')).toHaveLength(50);
  expect(more).not.toBeInTheDocument();
  expect(page.queryByText('더 보기')).not.toBeInTheDocument();
  await waitFor(() => expect(calls('/jobs/old/outputs/old.png')).toHaveLength(1));
});

it.each([false, true])('비우기는 확인 뒤: 취소는 요청이 없고 성공·실패(%s) 모두 두 목록을 다시 읽는다', async fail => {
  failEmpty = fail;
  render(<Trash />, { wrapper });
  await screen.findByRole('checkbox', { name: 'gone.png 고르기' });
  let dialog = await openEmpty();
  expect(within(dialog).getByText('휴지통의 2개를 영구 삭제합니다. 되돌릴 수 없습니다.')).toBeInTheDocument();
  expect(within(dialog).getByRole('button', { name: '취소' })).toHaveFocus();
  fireEvent.click(within(dialog).getByRole('button', { name: '취소' }));
  expect(posts('/trash/empty')).toHaveLength(0); expect(calls('/trash')).toHaveLength(1);
  dialog = await openEmpty();
  fireEvent.click(within(dialog).getByRole('button', { name: '휴지통 비우기' }));
  await waitFor(() => expect(calls('/trash')).toHaveLength(2));
  expect(posts('/trash/empty')).toHaveLength(1);
  expect(calls('/jobs?archived=false&limit=1000')).toHaveLength(1);
  expect(calls('/jobs?archived=true&limit=1000')).toHaveLength(1);
  await waitFor(() => expect(screen.queryByRole('checkbox', { name: 'gone.png 고르기' })).not.toBeInTheDocument());
  if (fail) {
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('비우기 실패');
    expect(screen.getByText('비우기 중단됨')).toBeInTheDocument();
  } else {
    await screen.findByRole('heading', { level: 2, name: '휴지통이 비어 있습니다' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  }
});

it('purging: 비우기 중단됨 항목에는 체크·복원·미리보기 요청이 없다', async () => {
  trash = trash.map(entry => ({ ...entry, job: job('purging-test', []) }));
  render(<Trash />, { wrapper });
  const stuck = (await screen.findByRole('button', { name: 'stuck.mp4 고르기' })).closest('figure')!;
  expect(within(stuck).getByText('비우기 중단됨')).toBeInTheDocument();
  expect(within(stuck).queryByRole('checkbox')).not.toBeInTheDocument();
  expect(within(stuck).getByRole('button', { name: 'stuck.mp4 고르기' })).toBeDisabled();
  expect(within(stuck).queryByRole('button', { name: '복원' })).not.toBeInTheDocument();
  expect(stuck.querySelector('img, video')).toBeNull();
  expect(calls('/jobs/purging-test/trash/stuck.mp4')).toHaveLength(0);
  await waitFor(() => expect(calls('/jobs/purging-test/trash/gone.png')).toHaveLength(1));
});

it('휴지통 복원: 고른 항목만 POST /outputs/restore로 보내고 목록을 갱신한다', async () => {
  render(<Trash />, { wrapper });
  fireEvent.click(await screen.findByRole('checkbox', { name: 'gone.png 고르기' }));
  const bar = screen.getByRole('region', { name: '고른 항목' });
  fireEvent.click(within(bar).getByRole('button', { name: '복원' }));
  await waitFor(() => expect(posts('/outputs/restore')).toHaveLength(1));
  expect(JSON.parse(posts('/outputs/restore')[0][1]!.body as string)).toEqual({ items: [{ job: 'deleted', name: 'gone.png' }] });
  await waitFor(() => expect(screen.queryByRole('checkbox')).not.toBeInTheDocument());
  expect(screen.queryByRole('region', { name: '고른 항목' })).not.toBeInTheDocument();
  expect(calls('/trash')).toHaveLength(2);
});

it('휴지통 영상은 첫 장면만 보이고 개별 복원 실패도 알린 뒤 다시 읽는다', async () => {
  trash = [{ job: job('video', []), output: { name: 'ab/clip.webm', trashed_at: '2026-11-16T13:00:00' } }];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, init) => path === '/outputs/restore' ? Promise.resolve(json({ detail: '복원 실패' }, 500)) : original(path, init));
  render(<Trash />, { wrapper });
  const tile = (await screen.findByRole('button', { name: 'ab/clip.webm 고르기' })).closest('figure')!;
  const video = tile.querySelector('video')!;
  expect(video.muted).toBe(true); expect(video).toHaveAttribute('preload', 'metadata');
  expect(video).not.toHaveAttribute('controls'); expect(video).not.toHaveAttribute('autoplay');
  fireEvent.click(within(tile).getByRole('button', { name: '복원' }));
  await screen.findByText('복원 실패');
  await waitFor(() => expect(calls('/trash')).toHaveLength(2));
  expect(screen.getByRole('checkbox', { name: 'ab/clip.webm 고르기' })).toBeInTheDocument();
  expect(calls('/jobs/video/trash/ab/clip.webm')).toHaveLength(1);
});

it('이벤트와 재진입: 결과의 휴지통 개수도 갱신하고 다시 들어가면 최신 목록을 읽는다', async () => {
  render(<ShellLayout />, { wrapper });
  await screen.findByRole('button', { name: 'new.png 크게 보기' });
  emit({ type: 'job', id: 'deleted' });
  await waitFor(() => expect(calls('/jobs?archived=false&limit=1000')).toHaveLength(2));
  expect(calls('/trash')).toHaveLength(2);
  navigate('#/results/trash'); await screen.findByRole('checkbox', { name: 'gone.png 고르기' });
  navigate('#/results/outputs'); await screen.findByRole('button', { name: 'new.png 크게 보기' });
  trash = [];
  emit({ type: 'resync' });
  await waitFor(() => expect(calls('/jobs?archived=false&limit=1000')).toHaveLength(4));
  expect(calls('/trash')).toHaveLength(5);
  navigate('#/results/trash'); await screen.findByRole('heading', { level: 2, name: '휴지통이 비어 있습니다' });
  expect(calls('/trash')).toHaveLength(6);
});

it('늦은 휴지통 응답은 보기 전환 뒤의 새 목록을 덮지 않는다', async () => {
  const original = fetcher.getMockImplementation()!;
  let resolve!: (value: Response) => void;
  const delayed = new Promise<Response>(yes => { resolve = yes; });
  let reads = 0;
  const previous = [...trash];
  fetcher.mockImplementation((path, init) => {
    if (path === '/trash' && ++reads === 2) return delayed;
    return original(path, init);
  });
  render(<ShellLayout />, { wrapper });
  await screen.findByRole('button', { name: 'new.png 크게 보기' });
  navigate('#/results/trash');
  await waitFor(() => expect(calls('/trash')).toHaveLength(2));
  navigate('#/results/outputs');
  await screen.findByRole('button', { name: 'new.png 크게 보기' });
  trash = [];
  navigate('#/results/trash');
  await screen.findByRole('heading', { level: 2, name: '휴지통이 비어 있습니다' });
  await act(async () => resolve(json(previous)));
  expect(screen.getByRole('heading', { level: 2, name: '휴지통이 비어 있습니다' })).toBeVisible();
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  expect(calls('/trash')).toHaveLength(4);
});

it('읽기 실패 재시도와 역할: runtime은 복원·체크·비우기가 없고 다시 읽기는 실패를 지운다', async () => {
  role = 'runtime'; failRead = true;
  const mounted = render(<Trash />, { wrapper });
  const page = within(await screen.findByRole('region', { name: '휴지통' }));
  expect(await page.findByRole('alert')).toHaveTextContent('읽지 못함');
  failRead = false;
  fireEvent.click(screen.getByRole('button', { name: '다시 시도' }));
  expect(await screen.findByRole('button', { name: 'gone.png 고르기' })).toBeDisabled();
  expect(page.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /복원|비우기/ })).not.toBeInTheDocument();
  mounted.unmount();
});

it('그리는 중 칸: gen.image 하나는 칸 하나, arm 4개 중 2개 결과가 있는 gen.ab는 결과 칸 2개와 남은 값이 적힌 그리는 중 칸 2개', async () => {
  jobs = [{ ...job('image', []), state: 'queued', params: { workflow: 'image-flow' } }, {
    ...job('ab', [], '2026-11-16T13:00:00'), kind: 'gen.ab', state: 'running',
    params: { workflow: 'ab-flow', axis: 'seed', arms: [11, 22, 33, 44] },
    outputs: [{ name: 'one.png', arm: 0, axis: 'seed', value: 11 }, { name: 'three.png', arm: 2, axis: 'seed', value: 33 }],
  }];
  render(<Outputs />, { wrapper });
  await screen.findByRole('button', { name: 'one.png 크게 보기' });
  await screen.findByRole('button', { name: 'image-flow 로그 보기' });
  const pending = screen.getAllByRole('figure').filter(tile => within(tile).queryByRole('progressbar', { name: '그리는 중' }));
  expect(pending).toHaveLength(3);
  expect(within(pending[0]).getByText('seed=22')).toBeInTheDocument();
  expect(within(pending[1]).getByText('seed=44')).toBeInTheDocument();
  expect(within(pending[2]).getByText('image-flow')).toBeInTheDocument();
  for (const tile of pending) {
    expect(within(tile).queryByText('seed=11')).not.toBeInTheDocument();
    expect(within(tile).queryByText('seed=33')).not.toBeInTheDocument();
    expect(within(tile).getByRole('progressbar', { name: '그리는 중' })).toBeInTheDocument();
  }
  const day = screen.getByRole('region', { name: '2026-11-16' });
  const tiles = within(day).getAllByRole('figure');
  expect(within(pending[0]).getByText('cat')).toBeInTheDocument();
  expect(within(screen.getByRole('region', { name: '진행 중' })).getAllByRole('figure')).toEqual(pending);
  expect(tiles).toHaveLength(2);
  expect(within(tiles[0]).getByRole('button', { name: 'one.png 크게 보기' })).toBeInTheDocument();
  expect(within(tiles[1]).getByRole('button', { name: 'three.png 크게 보기' })).toBeInTheDocument();
  jobs[1] = { ...jobs[1], outputs: [...jobs[1].outputs, { name: 'two.png', arm: 1, axis: 'seed', value: 22 }] };
  emit({ type: 'job', id: 'ab' });
  await screen.findByRole('button', { name: 'two.png 크게 보기' });
  await waitFor(() => expect(screen.getAllByRole('figure', { name: 'gen.ab ab' })).toHaveLength(1));
  expect(within(screen.getByRole('figure', { name: 'gen.ab ab' })).getByText('seed=44')).toBeInTheDocument();
});

it('그리는 중 칸: 그림·영상 필터에서는 없고 개수 N개는 결과 파일 수만 센다', async () => {
  jobs.push({ ...job('pending', []), state: 'running' });
  render(<Outputs />, { wrapper });
  await screen.findByRole('button', { name: 'new.png 크게 보기' });
  await screen.findByRole('figure', { name: 'gen.image pending' });
  expect(screen.getByText('3개')).toBeInTheDocument();
  for (const [name, count] of [['그림', '2개'], ['영상', '1개']]) {
    fireEvent.click(screen.getByRole('radio', { name }));
    expect(screen.queryByRole('progressbar', { name: '그리는 중' })).not.toBeInTheDocument();
    expect(screen.getByText(count)).toBeInTheDocument();
  }
  fireEvent.click(screen.getByRole('radio', { name: '전체' }));
  expect(screen.getByRole('progressbar', { name: '그리는 중' })).toBeInTheDocument();
  expect(screen.getByText('3개')).toBeInTheDocument();
});

it('그리는 중 칸: 고르기 체크가 없고 고르기 막대·크게 보기 목록에 들어가지 않는다', async () => {
  jobs = [job('done', ['a.png', 'b.png']), { ...job('pending', []), state: 'running' }];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, init) => path === '/outputs/trash' ? Promise.resolve(json({ trashed: 2 })) : original(path, init));
  render(<Outputs />, { wrapper });
  const tile = await screen.findByRole('figure', { name: 'gen.image pending' });
  expect(within(tile).queryByRole('checkbox')).not.toBeInTheDocument();
  expect(within(tile).queryByRole('button', { name: /크게 보기|휴지통으로/ })).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: '고른 항목' })).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole('button', { name: 'a.png 크게 보기' }));
  const viewer = await screen.findByRole('dialog', { name: '크게 보기' });
  expect(within(viewer).getByText('1 / 2')).toBeInTheDocument();
  fireEvent.click(within(viewer).getByRole('button', { name: '다음' }));
  expect(within(viewer).getByText('2 / 2')).toBeInTheDocument();
  expect(within(viewer).getByRole('heading', { name: 'b.png' })).toBeInTheDocument();
  fireEvent.click(within(viewer).getByRole('button', { name: '다음' }));
  expect(within(viewer).getByText('1 / 2')).toBeInTheDocument();
  fireEvent.click(within(viewer).getByRole('button', { name: '닫기' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'a.png 고르기' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'b.png 고르기' }));
  const bar = screen.getByRole('region', { name: '고른 항목' });
  expect(bar).toHaveTextContent('2개 고름');
  fireEvent.click(within(bar).getByRole('button', { name: '휴지통으로' }));
  const dialog = await screen.findByRole('dialog', { name: '휴지통으로 옮길까요?' });
  fireEvent.click(within(dialog).getByRole('button', { name: '휴지통으로' }));
  await waitFor(() => expect(posts('/outputs/trash')).toHaveLength(1));
  expect(JSON.parse(posts('/outputs/trash')[0][1]!.body as string)).toEqual({ items: [
    { job: 'done', name: 'a.png' }, { job: 'done', name: 'b.png' },
  ] });
});

it('진행 중 묶음은 결과 날짜·48개 한도와 독립적이다', async () => {
  jobs = [job('done', Array.from({ length: 49 }, (_, i) => `${i}.png`)),
    { ...job('old', [], '2026-11-14T12:00:00'), state: 'running' },
    { ...job('newer', [], '2026-11-17T12:00:00'), state: 'running' }];
  render(<Outputs />, { wrapper });
  await screen.findByRole('button', { name: '0.png 크게 보기' });
  await screen.findByRole('figure', { name: 'gen.image old' });
  expect(screen.getAllByRole('heading', { level: 3 }).map(h => h.textContent)).toEqual(['2026-11-16']);
  expect(screen.getAllByRole('checkbox')).toHaveLength(48);
  expect(screen.getAllByRole('progressbar', { name: '그리는 중' })).toHaveLength(2);
  expect(screen.getByText('49개')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '더 보기' }));
  expect(screen.getAllByRole('checkbox')).toHaveLength(49);
  expect(screen.getAllByRole('progressbar', { name: '그리는 중' })).toHaveLength(2);
});

it('진행 중 묶음과 실패 줄: 보관 안 된 그림·영상 작업만 있고 다른 종류는 없다', async () => {
  jobs = ['gen.image', 'gen.ab', 'session.start', 'factory.generate', 'prompt.write', 'pipeline.run'].flatMap(kind =>
    ['queued', 'awaiting_confirm', 'running', 'failed', 'succeeded', 'cancelled'].map((state, i) => ({
      ...job(`${kind}-${state}`, [], `2026-11-16T12:0${i}:00`), kind, state,
      gate: { reason: '비용 확인 필요' }, ...(state === 'failed' ? { error: '생성 실패 내용' } : {}),
    })));
  jobs.push({ ...job('archived-failed', []), state: 'failed', archived: true },
    { ...job('archived-open', []), state: 'running', archived: true });
  render(<Outputs />, { wrapper });
  await screen.findByRole('figure', { name: 'gen.image gen.image-running' });
  expect(screen.queryByRole('region', { name: '진행 중·실패한 작업' })).not.toBeInTheDocument();
  expect(within(screen.getByRole('region', { name: '실패한 작업' })).getAllByRole('article').map(row => row.getAttribute('aria-label'))).toEqual(['gen.image gen.image-failed', 'gen.ab gen.ab-failed']);
  expect(screen.getAllByText('생성 실패 내용')).toHaveLength(2);
  expect(screen.getAllByRole('figure').map(row => row.getAttribute('aria-label'))).toEqual([
    'gen.image gen.image-running', 'gen.ab gen.ab-running',
    'gen.image gen.image-awaiting_confirm', 'gen.ab gen.ab-awaiting_confirm',
    'gen.image gen.image-queued', 'gen.ab gen.ab-queued',
  ]);
  expect(screen.getAllByText(/비용 확인 필요/)).toHaveLength(2);
  expect(calls(OPEN_WORK)).toHaveLength(1); expect(calls(FAILED_WORK)).toHaveLength(1);
});

it('실패 1000개 이상과 진행 중 묶음은 독립적으로 보인다', async () => {
  role = 'runtime';
  jobs = [{ ...job('old-running', [], '2026-11-01T00:00:00'), state: 'running' },
    ...Array.from({ length: 1001 }, (_, i) => ({ ...job(`failed-${i}`, []), state: 'failed' }))];
  render(<Outputs />, { wrapper });
  expect(await screen.findByRole('figure', { name: 'gen.image old-running' })).toBeInTheDocument();
  expect(screen.getAllByRole('figure')).toHaveLength(1);
  expect(screen.getByRole('heading', { name: '실패 1000개 이상' })).toBeVisible();
  expect(screen.getAllByRole('article')).toHaveLength(1000);
  expect(calls(OPEN_WORK)).toHaveLength(1); expect(calls(FAILED_WORK)).toHaveLength(1);
}, 20000);

it('그리는 중 칸: 두 작업 요청은 동시에 나가며 작업 응답 없이도 결과 칸이 보인다', async () => {
  const original = fetcher.getMockImplementation()!;
  let release!: (response: Response) => void;
  const pending = new Promise<Response>(resolve => { release = resolve; });
  fetcher.mockImplementation((path, init) => path === OPEN_WORK ? pending : original(path, init));
  render(<Outputs />, { wrapper });
  try {
    await waitFor(() => expect(calls(FAILED_WORK)).toHaveLength(1));
    expect(calls(OPEN_WORK)).toHaveLength(1);
    // 작업 응답이 멈춰 있어도 결과 칸은 먼저 보인다.
    expect(await screen.findByRole('button', { name: 'new.png 크게 보기' })).toBeInTheDocument();
  } finally { await act(async () => release(json([]))); }
});

it('그리는 중 칸: 결과 칸 응답을 기다리지 않고 진행 중 칸이 보인다', async () => {
  jobs = [{ ...job('running', []), state: 'running' }];
  const original = fetcher.getMockImplementation()!;
  let release!: (response: Response) => void;
  const pending = new Promise<Response>(resolve => { release = resolve; });
  fetcher.mockImplementation((path, init) => path === '/jobs?archived=false&limit=1000' ? pending : original(path, init));
  render(<Outputs />, { wrapper });
  try { expect(await screen.findByRole('figure', { name: 'gen.image running' })).toBeInTheDocument(); }
  finally { await act(async () => release(json([]))); }
});

it.each(['user', 'agent', 'runtime'])('그리는 중 칸: 확인 대기의 확인은 user만 보이고 confirm 요청을 한 번 보낸다 (%s)', async currentRole => {
  role = currentRole;
  jobs = [{ ...job('confirm-me', []), state: 'awaiting_confirm', gate: { reason: '확인 필요' } }];
  render(<Outputs />, { wrapper });
  const row = within(await screen.findByRole('figure', { name: 'gen.image confirm-me' }));
  if (role === 'user') {
    const button = row.getByRole('button', { name: '확인' });
    fireEvent.click(button); fireEvent.click(button);
    await waitFor(() => expect(posts('/jobs/confirm-me/confirm')).toHaveLength(1));
    await waitFor(() => expect(row.queryByRole('button', { name: '확인' })).not.toBeInTheDocument());
  } else {
    expect(row.queryByRole('button', { name: '확인' })).not.toBeInTheDocument();
    expect(posts('/jobs/confirm-me/confirm')).toHaveLength(0);
  }
});

it.each(['awaiting_confirm', 'queued', 'running'])('그리는 중 칸: 거절·취소는 확인 창을 거쳐 cancel을 한 번 보낸다 (%s)', async state => {
  jobs = [{ ...job('cancel-me', []), state }];
  render(<Outputs />, { wrapper });
  const row = within(await screen.findByRole('figure', { name: 'gen.image cancel-me' }));
  const label = state === 'awaiting_confirm' ? '거절' : '취소';
  fireEvent.click(row.getByRole('button', { name: label }));
  let dialog = await screen.findByRole('dialog', { name: `${label}할까요?` });
  expect(posts('/jobs/cancel-me/cancel')).toHaveLength(0);
  fireEvent.click(within(dialog).getByRole('button', { name: '취소' }));
  expect(posts('/jobs/cancel-me/cancel')).toHaveLength(0);
  fireEvent.click(row.getByRole('button', { name: label }));
  dialog = await screen.findByRole('dialog', { name: `${label}할까요?` });
  fireEvent.click(within(dialog).getByRole('button', { name: label === '취소' ? '작업 취소' : '거절' }));
  await waitFor(() => expect(posts('/jobs/cancel-me/cancel')).toHaveLength(1));
  await waitFor(() => expect(screen.queryByRole('figure', { name: 'gen.image cancel-me' })).not.toBeInTheDocument());
});

it('그리는 중 칸: 네모를 누르면 /jobs/:id/logs를 offset으로 읽는 로그가 열리고 다시 누르면 닫힌다', async () => {
  jobs = [{ ...job('logged', []), state: 'running' }];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, init) => {
    if (path.startsWith('/jobs/logged/logs?')) return Promise.resolve(new Response(path.endsWith('offset=0') ? 'first\n' : 'next\n',
      { headers: { 'X-Log-Offset': path.endsWith('offset=0') ? '6' : '11' } }));
    return original(path, init);
  });
  render(<Outputs />, { wrapper });
  const row = await screen.findByRole('figure', { name: 'gen.image logged' });
  const log = within(row).getByRole('button', { name: '로그' });
  expect(log).toHaveAttribute('aria-expanded', 'false');
  expect(calls('/jobs/logged/logs?offset=0')).toHaveLength(0);
  const square = within(row).getByRole('button', { name: 'gen.image 로그 보기' });
  expect(square).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(square);
  expect(await within(row).findByText('first')).toBeInTheDocument();
  expect(square).toHaveAttribute('aria-expanded', 'true');
  expect(log).toHaveAttribute('aria-expanded', 'true');
  emit({ type: 'job.log', id: 'logged' });
  await waitFor(() => expect(calls('/jobs/logged/logs?offset=6')).toHaveLength(1));
  expect(row.querySelector('code')).toHaveTextContent('firstnext');
  expect(calls('/jobs/logged/logs?offset=0')).toHaveLength(1);
  fireEvent.click(square);
  await waitFor(() => expect(log).toHaveAttribute('aria-expanded', 'false'));
  expect(row.querySelector('pre')).toBeNull();
  expect(square).toHaveAttribute('aria-expanded', 'false');
  emit({ type: 'job.log', id: 'logged' });
  expect(calls('/jobs/logged/logs?offset=11')).toHaveLength(0);
  // 로그 자체를 열고 닫아도 네모의 상태와 맞는다.
  fireEvent.click(log);
  await waitFor(() => expect(square).toHaveAttribute('aria-expanded', 'true'));
  fireEvent.click(log);
  await waitFor(() => expect(square).toHaveAttribute('aria-expanded', 'false'));
});

it('그리는 중 칸: 작업이 없으면 영역이 없다', async () => {
  jobs = [];
  render(<Outputs />, { wrapper });
  await screen.findByText('아직 없습니다');
  await waitFor(() => expect(calls(FAILED_WORK)).toHaveLength(1));
  expect(screen.queryByRole('region', { name: '진행 중·실패한 작업' })).not.toBeInTheDocument();
});

it('그리는 중 칸: running 작업이 job 이벤트로 succeeded가 되면 칸이 사라지고 결과 칸이 보인다', async () => {
  jobs = [{ ...job('finish-me', []), state: 'running' }];
  render(<Outputs />, { wrapper });
  await screen.findByRole('figure', { name: 'gen.image finish-me' });
  jobs = [job('finish-me', ['finished.png'])];
  emit({ type: 'job', id: 'finish-me' });
  expect(await screen.findByRole('button', { name: 'finished.png 크게 보기' })).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole('figure', { name: 'gen.image finish-me' })).not.toBeInTheDocument());
  expect(screen.queryByRole('region', { name: '진행 중·실패한 작업' })).not.toBeInTheDocument();
});

it('그리는 중 칸: 작업 읽기 실패를 표시하고 다시 시도로 회복한다', async () => {
  jobs = [{ ...job('retry', []), state: 'running' }];
  const original = fetcher.getMockImplementation()!;
  let fail = true;
  fetcher.mockImplementation((path, init) => path === OPEN_WORK && fail ? Promise.resolve(json({ detail: '작업 읽기 오류' }, 500)) : original(path, init));
  render(<Outputs />, { wrapper });
  expect(await screen.findByText(/작업 읽기 실패:/)).toHaveTextContent('작업 읽기 실패: 작업 읽기 오류');
  fail = false; fireEvent.click(screen.getByRole('button', { name: '다시 시도' }));
  await screen.findByRole('figure', { name: 'gen.image retry' });
  expect(screen.queryByText(/작업 읽기 실패:/)).not.toBeInTheDocument();
  expect(calls(OPEN_WORK)).toHaveLength(2);
});

it.each([
  { Page: Outputs, path: '/jobs?archived=false&limit=1000', empty: '아직 없습니다' },
  { Page: Trash, path: '/trash', empty: '휴지통이 비어 있습니다' },
])('목록 상태: $path 읽는 동안 Spinner를 보이고 빈 응답은 빈 상태로 바꾼다', async ({ Page, path, empty }) => {
  jobs = []; trash = [];
  const original = fetcher.getMockImplementation()!;
  let release!: (response: Response) => void;
  const pending = new Promise<Response>(resolve => { release = resolve; });
  fetcher.mockImplementation((request, init) => request === path ? pending : original(request, init));
  render(<Page />, { wrapper });
  try {
    expect(await screen.findByRole('progressbar', { name: '읽는 중…' })).toBeVisible();
    expect(screen.queryByText(empty)).not.toBeInTheDocument();
  } finally { await act(async () => release(json([]))); }
  expect(await screen.findByRole('heading', { name: empty, level: 2 })).toBeVisible();
  expect(screen.getByRole('heading', { name: Page === Outputs ? '결과' : '휴지통', level: 1 })).toBeVisible();
  const region = screen.getByRole('region', { name: Page === Outputs ? '결과' : '휴지통' });
  expect(within(region).queryByRole('alert')).not.toBeInTheDocument();
  expect(calls(path)).toHaveLength(1);
  if (Page === Outputs) expect(calls('/jobs?archived=true&limit=1000')).toHaveLength(1);
  expect(screen.queryByRole('heading', { level: 3 })).not.toBeInTheDocument();
  expect(screen.queryByRole('progressbar', { name: '읽는 중…' })).not.toBeInTheDocument();
});

it('진행 중 작업만 있으면 2수준 진행 중 제목과 결과 빈 상태만 보인다', async () => {
  jobs = [{ ...job('running', []), state: 'running' }];
  render(<Outputs />, { wrapper });
  expect(await screen.findByRole('heading', { name: '아직 없습니다', level: 2 })).toBeVisible();
  expect(await screen.findByRole('figure', { name: 'gen.image running' })).toBeVisible();
  expect(screen.queryByRole('heading', { level: 3 })).not.toBeInTheDocument();
});

it.each([
  { Page: Outputs, name: '작업물', tile: 'new.png 고르기' },
  { Page: Trash, name: '휴지통', tile: 'gone.png 고르기' },
])('$name 목록은 화면 폭이 바뀌어도 칸과 선택을 보존한다', async ({ Page, tile }) => {
  render(<Page />, { wrapper });
  const pick = await screen.findByRole('checkbox', { name: tile });
  const figure = pick.closest('figure');
  fireEvent.click(pick);
  for (const mobile of [true, false]) {
    act(() => media.setMobile(mobile));
    expect(screen.getByRole('checkbox', { name: tile })).toBe(pick);
    expect(pick.closest('figure')).toBe(figure);
    expect(pick).toBeChecked();
    expect(screen.getByRole('region', { name: '고른 항목' })).toHaveTextContent('1개 고름');
  }
});

it('휴지통 미리보기 실패는 해당 칸 안에 알림으로 남고 원본 시각을 유지한다', async () => {
  const created = '2026-11-16T13:00:00';
  trash = [{ job: job('preview-error', []), output: { name: 'broken.png', trashed_at: created } }];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, init) => path === '/jobs/preview-error/trash/broken.png'
    ? Promise.resolve(json({ detail: '파일 읽기 오류' }, 500)) : original(path, init));
  render(<Trash />, { wrapper });
  const tile = (await screen.findByRole('button', { name: 'broken.png 고르기' })).closest('figure')!;
  const failure = await within(tile).findByRole('alert');
  expect(failure).toHaveTextContent('미리보기 실패: 파일 읽기 오류');
  expect(failure).toBeVisible();
  expect(tile.querySelector('time')).toHaveAttribute('datetime', created);
  expect(within(tile).getByRole('button', { name: '복원' })).toBeEnabled();
});

it.each(['user', 'agent', 'runtime'])('실패 줄: 보관은 user만 쓰고 결과 파일은 남는다 (%s)', async currentRole => {
  role = currentRole;
  jobs = [{ ...job('archive-me', ['kept.png']), state: 'failed', params: { workflow: 'txt2img' }, error: '생성 오류' }];
  render(<Outputs />, { wrapper });
  const row = await screen.findByRole('article', { name: 'gen.image archive-me' });
  expect(within(row).getByText('txt2img 실패')).toBeVisible();
  expect(within(row).getByText('cat')).toBeVisible();
  expect(row.querySelector('time')).toHaveAttribute('datetime', jobs[0].created_at);
  expect(within(row).getByRole('alert')).toHaveTextContent('생성 오류');
  if (role !== 'user') {
    expect(within(row).queryByRole('button', { name: '보관' })).not.toBeInTheDocument();
    expect(posts('/jobs/archive-me/archive?archived=true')).toHaveLength(0);
    return;
  }
  fireEvent.click(within(row).getByRole('button', { name: '보관' }));
  await waitFor(() => expect(posts('/jobs/archive-me/archive?archived=true')).toHaveLength(1));
  await waitFor(() => expect(screen.queryByRole('region', { name: '실패한 작업' })).not.toBeInTheDocument());
  expect(jobs[0].outputs).toEqual([{ name: 'kept.png', verified: true }]);
  expect(screen.getByRole('button', { name: 'kept.png 크게 보기' })).toBeInTheDocument();
});

it('실패 줄: 조건 복제는 일반·A/B 작성값을 채우고 조건 없는 줄에는 없다', async () => {
  jobs = [
    { ...job('copy', []), state: 'failed' },
    { ...job('copy-ab', []), state: 'failed', kind: 'gen.ab', conditions: { workflow: 'txt2img', fixed: { prompt: '비교 조건' }, axis: 'seed', arms: [3, 7] } },
    { ...job('no-conditions', []), state: 'failed', conditions: null },
  ];
  genForm.setCatalog({ workflows: [{ name: 'txt2img', description: '', params: { prompt: { type: 'text' }, seed: { type: 'int' } } }], loras: [], bundles: {} });
  render(<Outputs />, { wrapper });
  const row = await screen.findByRole('article', { name: 'gen.image copy' });
  expect(within(screen.getByRole('article', { name: 'gen.image no-conditions' })).queryByRole('button', { name: '조건 복제' })).not.toBeInTheDocument();
  fireEvent.click(within(row).getByRole('button', { name: '조건 복제' }));
  expect(genForm.getSnapshot()).toMatchObject({ workflow: 'txt2img', values: { prompt: 'cat' }, ab: false });
  expect(location.hash).toBe('#/media/media');
  fireEvent.click(within(screen.getByRole('article', { name: 'gen.ab copy-ab' })).getByRole('button', { name: '조건 복제' }));
  expect(genForm.getSnapshot()).toMatchObject({ workflow: 'txt2img', values: { prompt: '비교 조건' }, ab: true, axis: 'seed', arms: '3, 7' });
});

it('실패 줄: 같은 kind·params로 다시 넣은 뒤 user는 기존 실패를 보관한다', async () => {
  jobs = [{ ...job('retry-failed', []), state: 'failed', params: { workflow: 'txt2img', prompt: '다시 만들기', seed: 42 } }];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, init) => {
    if (path === '/jobs' && init?.method === 'POST') {
      jobs.push({ ...job('accepted', []), state: 'queued' });
      return Promise.resolve(json({ id: 'accepted' }));
    }
    return original(path, init);
  });
  render(<Outputs />, { wrapper });
  const row = await screen.findByRole('article', { name: 'gen.image retry-failed' });
  fireEvent.click(within(row).getByRole('button', { name: '다시 넣기' }));
  await waitFor(() => expect(posts('/jobs/retry-failed/archive?archived=true')).toHaveLength(1));
  expect(JSON.parse(posts('/jobs')[0][1]!.body as string)).toEqual({ kind: 'gen.image', params: { workflow: 'txt2img', prompt: '다시 만들기', seed: 42 } });
  expect(await screen.findByRole('figure', { name: 'gen.image accepted' })).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument());
});

it('실패 줄: 로그를 펼치면 대상별 offset으로 이어 읽고 읽기 실패는 재시도한다', async () => {
  jobs = [{ ...job('logged', []), state: 'failed', error: '생성 오류' }];
  const original = fetcher.getMockImplementation()!;
  let fail = true;
  fetcher.mockImplementation((path, init) => {
    if (path === FAILED_WORK && fail) return Promise.resolve(json({ detail: '작업 읽기 오류' }, 500));
    if (path.startsWith('/jobs/logged/logs?')) return Promise.resolve(new Response(path.endsWith('offset=0') ? 'first\n' : 'next\n',
      { headers: { 'X-Log-Offset': path.endsWith('offset=0') ? '6' : '11' } }));
    return original(path, init);
  });
  render(<Outputs />, { wrapper });
  expect(await screen.findByText(/작업 읽기 실패:/)).toHaveTextContent('작업 읽기 오류');
  fail = false; fireEvent.click(screen.getByRole('button', { name: '다시 시도' }));
  const row = await screen.findByRole('article', { name: 'gen.image logged' });
  expect(screen.queryByText(/작업 읽기 실패:/)).not.toBeInTheDocument();
  const log = within(row).getByRole('button', { name: '로그' });
  expect(log).toHaveAttribute('aria-expanded', 'false');
  expect(calls('/jobs/logged/logs?offset=0')).toHaveLength(0);
  fireEvent.click(log);
  expect(await within(row).findByText('first')).toBeVisible();
  emit({ type: 'job.log', id: 'logged' });
  await waitFor(() => expect(calls('/jobs/logged/logs?offset=6')).toHaveLength(1));
  expect(row.querySelector('code')).toHaveTextContent('firstnext');
  expect(calls('/jobs/logged/logs?offset=0')).toHaveLength(1);
});

it('휴지통 종류 전환은 선택을 비우며 비우기는 전체 휴지통 개수를 대상으로 한다', async () => {
  render(<Trash />, { wrapper });
  fireEvent.click(await screen.findByRole('checkbox', { name: 'gone.png 고르기' }));
  fireEvent.click(screen.getByRole('radio', { name: '영상' }));
  expect(screen.queryByRole('region', { name: '고른 항목' })).not.toBeInTheDocument();
  expect(screen.queryByRole('checkbox', { name: 'gone.png 고르기' })).not.toBeInTheDocument();
  expect(screen.getByText('1개')).toBeVisible();
  const dialog = await openEmpty();
  expect(within(dialog).getByText('휴지통의 2개를 영구 삭제합니다. 되돌릴 수 없습니다.')).toBeInTheDocument();
});
