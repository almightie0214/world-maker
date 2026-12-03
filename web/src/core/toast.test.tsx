import { StrictMode } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { CoreProvider, useCore } from './Core';
import { OutputsProvider, useOutputs } from '../outputs/OutputsProvider';
import type { OutputItem } from '../outputs/model';
import { genForm } from '../pages/media/generate/genForm';
import { mockMatchMedia } from '../test/matchMedia';
import { mockPopover } from '../outputs/testPopover';

const out = { name: 'toast-regression.png', verified: true };
const nextOut = { name: 'toast-next.png', verified: true };
const item: OutputItem = { out, job: { id: 'toast-regression', kind: 'gen.image', state: 'succeeded', outputs: [out, nextOut] } };
const nextItem: OutputItem = { job: item.job, out: nextOut };
const undoMessage = '휴지통으로 옮겼습니다 (1개)';
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
let media: ReturnType<typeof mockMatchMedia>;
let restorePopover: () => void;
let failure: 'http' | 'network';
let trashed: boolean;
let fetcher: ReturnType<typeof vi.fn<(path: string, options?: RequestInit) => Promise<Response>>>;
function Actions() {
  const outputs = useOutputs(), { toast } = useCore();
  return <>
    <button onClick={() => outputs.openViewer([item, nextItem])}>결과 열기</button>
    <button onClick={() => toast('공통 알림')}>알림 띄우기</button>
  </>;
}
function mount() {
  return render(<StrictMode><Theme theme={neutralTheme} mode="light"><CoreProvider><OutputsProvider><Actions /></OutputsProvider></CoreProvider></Theme></StrictMode>);
}
beforeEach(() => {
  localStorage.clear(); localStorage.setItem('wm.token', 'toast-test');
  history.replaceState(null, '', '/'); genForm.reset(); media = mockMatchMedia(false); restorePopover = mockPopover(); failure = 'http'; trashed = false;
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:toast-regression');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  vi.stubGlobal('fetch', fetcher = vi.fn(async (path, options) => {
    if (path === '/me') return json({ role: 'user' });
    if (path === '/ui-build') return json({ ok: true, built: false, error: null, log: null });
    if (path === '/events') return new Response(new ReadableStream<Uint8Array>());
    if (path === '/jobs/toast-regression') return json({ ...item.job, outputs: trashed ? [nextOut] : item.job.outputs });
    if (path === '/jobs/toast-regression/outputs/toast-regression.png'
      || path === '/jobs/toast-regression/outputs/toast-next.png') {
      const response = new Response('image');
      // Match jsdom FormData's Blob realm for the upload path.
      response.blob = async () => new Blob(['image']);
      return response;
    }
    if (path === '/outputs/trash' && options?.method === 'POST') { trashed = true; return json({ trashed: 1 }); }
    if (path === '/outputs/restore' && options?.method === 'POST') { trashed = false; return json({ restored: 1 }); }
    if (path === '/workflows') return json([{ name: 'i2v', params: { image: { type: 'image' }, prompt: { type: 'text' } } }]);
    if (path === '/loras') return json([]);
    if (path === '/models') return json({ bundles: {} });
    if (path === '/inputs' && options?.method === 'POST') {
      if (failure === 'network') throw new TypeError('Failed to fetch');
      return json({ detail: '입력 업로드 실패' }, 500);
    }
    throw new Error(`예상하지 못한 요청: ${path}`);
  }));
});
afterEach(() => { cleanup(); restorePopover(); media.restore(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it.each(['http', 'network'] as const)('영상 입력 업로드 %s 실패는 열린 크게 보기 dialog 안에 공통 오류 알림을 표시한다', async kind => {
  failure = kind;
  mount();
  fireEvent.click(await screen.findByRole('button', { name: '결과 열기' }));
  const viewer = await screen.findByRole('dialog', { name: '크게 보기' });
  expect(viewer).toHaveAttribute('open');
  fireEvent.click(within(viewer).getByRole('button', { name: '영상으로' }));
  const message = kind === 'http' ? '입력 업로드 실패' : 'Failed to fetch';
  // jsdom은 top layer/inert를 측정하지 않는다. 활성 native dialog 내부 호스팅을 검증한다.
  const notice = await within(viewer).findByText(message);
  expect(notice).toBeVisible();
  expect(notice.closest('dialog')).toBe(viewer);
  expect(screen.getByRole('dialog', { name: '크게 보기' })).toBe(viewer);
  expect(viewer).toHaveAttribute('open');
  expect(fetcher.mock.calls.filter(([path, options]) => path === '/inputs' && options?.method === 'POST')).toHaveLength(1);
  expect(genForm.getSnapshot().images).toEqual({});
  await waitFor(() => expect(within(viewer).getByRole('button', { name: '영상으로' })).not.toHaveAttribute('aria-disabled', 'true'));
});

function toastEntry(host: HTMLElement, message: string) {
  const entry = [...host.querySelectorAll<HTMLElement>('[data-toast-id]')].find(row => row.textContent?.includes(message));
  expect(entry, `알림 카드: ${message}`).toBeDefined();
  return entry!;
}
function finishToastTransition(row: HTMLElement) {
  // jsdom에는 CSS 전환이 없다. 전환 종료를 보낸다. 기한 전 카드라면 남아야 하고,
  // 기한이 지나 Astryx가 퇴장 상태로 바꾼 카드만 이 이벤트로 제거된다.
  const event = new Event('transitionend', { bubbles: true });
  Object.defineProperty(event, 'propertyName', { value: 'grid-template-rows' });
  fireEvent(row, event);
}
async function trashFirstAndKeepViewer() {
  mount();
  fireEvent.click(await screen.findByRole('button', { name: '결과 열기' }));
  const viewer = await screen.findByRole('dialog', { name: '크게 보기' });
  expect(within(viewer).getByRole('heading', { name: out.name })).toBeInTheDocument();
  fireEvent.click(within(viewer).getByRole('button', { name: '휴지통으로' }));
  const confirmation = await screen.findByRole('dialog', { name: '휴지통으로 옮길까요?' });
  vi.useFakeTimers();
  await act(async () => { fireEvent.click(within(confirmation).getByRole('button', { name: '휴지통으로' })); });
  expect(screen.queryByRole('dialog', { name: '휴지통으로 옮길까요?' })).not.toBeInTheDocument();
  expect(screen.getByRole('dialog', { name: '크게 보기' })).toBe(viewer);
  expect(viewer).toHaveAttribute('open');
  expect(within(viewer).getByRole('heading', { name: nextOut.name })).toBeInTheDocument();
  expect(within(viewer).queryByRole('heading', { name: out.name })).not.toBeInTheDocument();
  const requests = fetcher.mock.calls.filter(([path, options]) => path === '/outputs/trash' && options?.method === 'POST');
  expect(requests).toHaveLength(1);
  expect(JSON.parse(requests[0][1]!.body as string)).toEqual({ items: [{ job: item.job.id, name: out.name }] });
  toastEntry(viewer, undoMessage);
  return viewer;
}
async function addCompareAfterSevenSeconds(viewer: HTMLElement) {
  await act(async () => { await vi.advanceTimersByTimeAsync(7000); });
  fireEvent.click(within(viewer).getByRole('button', { name: '비교에 추가' }));
  const undo = toastEntry(viewer, undoMessage), common = toastEntry(viewer, '비교함 1개');
  expect(undo).not.toBe(common);
  expect(undo.getAttribute('data-toast-id')).not.toBe(common.getAttribute('data-toast-id'));
  const viewport = undo.closest('[role="region"][popover="manual"]');
  expect(viewport).not.toBeNull();
  expect(common.closest('[role="region"][popover="manual"]')).toBe(viewport);
  expect(viewport!.closest('dialog')).toBe(viewer);
  expect(viewer.querySelectorAll('[role="region"][popover="manual"]')).toHaveLength(1);
  expect(viewport!.querySelectorAll('[data-toast-id]')).toHaveLength(2);
  expect(undo).toBeVisible(); expect(common).toBeVisible();
  expect(viewer).toHaveAttribute('open');
  return { undo, common };
}

it('열린 뷰어의 되돌리기와 뒤늦은 공통 알림은 단일 viewport에 쌓이고 같은 항목을 한 번 복원한다', async () => {
  const viewer = await trashFirstAndKeepViewer();
  const { undo } = await addCompareAfterSevenSeconds(viewer);
  const restore = within(undo).getByRole('button', { name: '되돌리기' });
  await act(async () => { fireEvent.click(restore); fireEvent.click(restore); });
  const requests = fetcher.mock.calls.filter(([path, options]) => path === '/outputs/restore' && options?.method === 'POST');
  expect(requests).toHaveLength(1);
  expect(JSON.parse(requests[0][1]!.body as string)).toEqual({ items: [{ job: item.job.id, name: out.name }] });
  expect(restore).toHaveAttribute('aria-disabled', 'true');
  expect(viewer).toHaveAttribute('open');
  expect(within(viewer).getByRole('heading', { name: nextOut.name })).toBeInTheDocument();
});

it('열린 뷰어의 단일 viewport는 되돌리기 10초와 뒤늦은 공통 알림 4초의 수명을 따로 지킨다', async () => {
  const viewer = await trashFirstAndKeepViewer();
  const { undo, common } = await addCompareAfterSevenSeconds(viewer);
  await act(async () => { await vi.advanceTimersByTimeAsync(2999); });
  finishToastTransition(undo); finishToastTransition(common);
  expect(undo).toBeInTheDocument(); expect(common).toBeInTheDocument();
  await act(async () => { await vi.advanceTimersByTimeAsync(1); });
  finishToastTransition(undo);
  expect(undo).not.toBeInTheDocument(); expect(common).toBeInTheDocument();
  await act(async () => { await vi.advanceTimersByTimeAsync(999); });
  finishToastTransition(common);
  expect(common).toBeInTheDocument();
  await act(async () => { await vi.advanceTimersByTimeAsync(1); });
  finishToastTransition(common);
  expect(common).not.toBeInTheDocument();
  expect(viewer).toHaveAttribute('open');
  expect(fetcher.mock.calls.filter(([path]) => path === '/outputs/restore')).toHaveLength(0);
  expect(fetcher.mock.calls.filter(([path]) => path === '/events')).toHaveLength(1);
});

it('공통 알림은 모달 호스팅을 사용해도 기존 4초 수명을 유지한다', async () => {
  mount();
  const trigger = await screen.findByRole('button', { name: '알림 띄우기' });
  vi.useFakeTimers();
  fireEvent.click(trigger);
  const entry = toastEntry(document.body, '공통 알림');
  await act(async () => { await vi.advanceTimersByTimeAsync(3999); });
  finishToastTransition(entry);
  expect(entry).toBeInTheDocument();
  await act(async () => { await vi.advanceTimersByTimeAsync(1); });
  finishToastTransition(entry);
  expect(entry).not.toBeInTheDocument();
});
