import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { EventHub } from '../core/events';
import { JobLog } from './JobLog';

const api = vi.fn();
let events: EventHub;
vi.mock('../core', async importOriginal => ({
  ...await importOriginal<typeof import('../core')>(),
  useCore: () => ({ api, events }),
}));
const response = (text: string, offset: number) => new Response(text, { headers: { 'X-Log-Offset': String(offset) } });
beforeEach(() => {
  events = new EventHub();
  api.mockReset().mockResolvedValue(response('처음\n', 7));
});
afterEach(() => vi.restoreAllMocks());

it('접힌 로그는 내용과 요청이 없고 펼칠 때 읽으며 접었다 열어도 커서를 유지한다', async () => {
  const user = userEvent.setup();
  const view = render(<JobLog id="one" />);
  const trigger = screen.getByRole('button', { name: '로그' });
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  expect(view.container.querySelector('pre')).toBeNull();
  expect(api).not.toHaveBeenCalled();
  act(() => events.emit({ type: 'job.log', id: 'one' }));
  expect(api).not.toHaveBeenCalled();

  await user.click(trigger);
  await waitFor(() => expect(view.container.querySelector('pre')).toHaveTextContent('처음'));
  expect(api).toHaveBeenLastCalledWith('/jobs/one/logs?offset=0', { raw: true });
  expect(screen.getByRole('button', { name: /copy|복사/i })).toBeVisible();
  api.mockResolvedValue(response('다음\n', 14));
  act(() => events.emit({ type: 'job.log', id: 'other' }));
  expect(api).toHaveBeenCalledTimes(1);
  act(() => events.emit({ type: 'job.log', id: 'one' }));
  await waitFor(() => expect(view.container.querySelector('pre')).toHaveTextContent('처음다음'));
  expect(api).toHaveBeenLastCalledWith('/jobs/one/logs?offset=7', { raw: true });
  await user.click(screen.getByRole('button', { name: /copy|복사/i }));
  expect(await navigator.clipboard.readText()).toBe('처음\n다음\n');

  await user.click(trigger);
  expect(view.container.querySelector('pre')).toBeNull();
  act(() => events.emit({ type: 'job.log', id: 'one' }));
  expect(api).toHaveBeenCalledTimes(2);
  api.mockResolvedValue(response('끝\n', 18));
  await user.click(trigger);
  await waitFor(() => expect(view.container.querySelector('pre')).toHaveTextContent('처음다음끝'));
  expect(api).toHaveBeenLastCalledWith('/jobs/one/logs?offset=14', { raw: true });
});

it('제어 로그는 열림 변경을 알리고 부모 값만 따르며 다른 작업에는 처음부터 읽는다', async () => {
  const user = userEvent.setup();
  const changed = vi.fn();
  const view = render(<JobLog id="one" open={false} onOpenChange={changed} />);
  await user.click(screen.getByRole('button', { name: '로그' }));
  expect(changed).toHaveBeenCalledWith(true);
  expect(api).not.toHaveBeenCalled();
  view.rerender(<JobLog id="one" open onOpenChange={changed} />);
  await waitFor(() => expect(view.container.querySelector('pre')).toHaveTextContent('처음'));
  api.mockResolvedValue(response('새 작업', 10));
  view.rerender(<JobLog id="two" open onOpenChange={changed} />);
  await waitFor(() => expect(view.container.querySelector('pre')).toHaveTextContent('새 작업'));
  expect(view.container.querySelector('pre')).not.toHaveTextContent('처음');
  expect(api).toHaveBeenLastCalledWith('/jobs/two/logs?offset=0', { raw: true });
  view.rerender(<JobLog id="two" open={false} onOpenChange={changed} />);
  expect(view.container.querySelector('pre')).toBeNull();
});

it('읽기 실패는 알리고 같은 커서로 다시 읽어 누적한다', async () => {
  const user = userEvent.setup();
  const view = render(<JobLog id="one" />);
  await user.click(screen.getByRole('button', { name: '로그' }));
  await waitFor(() => expect(view.container.querySelector('pre')).toHaveTextContent('처음'));
  const pre = view.container.querySelector('pre')!;
  api.mockRejectedValueOnce(new Error('읽기 실패'));
  act(() => events.emit({ type: 'job.log', id: 'one' }));
  expect(await within(view.container).findByRole('alert')).toHaveTextContent('읽기 실패');
  expect(pre).toHaveTextContent('처음');
  api.mockResolvedValue(response('복구', 13));
  act(() => events.emit({ type: 'job.log', id: 'one' }));
  await waitFor(() => expect(pre).toHaveTextContent('처음복구'));
  expect(api).toHaveBeenLastCalledWith('/jobs/one/logs?offset=7', { raw: true });
  expect(within(view.container).queryByRole('alert')).toBeNull();
});

// jsdom은 레이아웃을 재지 않는다. 실제 CodeBlock의 maxHeight viewport에
// 세로 overflow 경계를 제공하고 치수만 모사하여 scroll 소유자 선택을 검사한다.
function scrollFixture(height: () => number) {
  const stylesheet = document.createElement('style');
  stylesheet.textContent = 'pre [style*="max-height: 320px"] { overflow-y: auto; }';
  document.head.append(stylesheet);
  vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(function (this: HTMLElement) {
    if (this.style.maxHeight === '320px') return this.textContent?.replace(/[\s\u200b]/g, '') ? height() : 0;
    return 900;
  });
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockImplementation(function (this: HTMLElement) {
    return this.style.maxHeight === '320px' ? 320 : 100;
  });
  return () => stylesheet.remove();
}
function viewport(pre: Element) {
  return [...pre.querySelectorAll<HTMLElement>('[style]')].find(element => element.style.maxHeight === '320px')!;
}

it('처음 열림·로그 추가·다시 열림 때 가장 가까운 내부 viewport만 끝으로 간다', async () => {
  let height = 500;
  const clear = scrollFixture(() => height);
  const user = userEvent.setup();
  const view = render(<section aria-label="바깥" style={{ overflowY: 'auto' }}><JobLog id="one" /></section>);
  try {
    const outer = screen.getByRole('region', { name: '바깥' });
    const trigger = screen.getByRole('button', { name: '로그' });
    await user.click(trigger);
    await waitFor(() => expect(viewport(view.container.querySelector('pre')!).scrollTop).toBe(500));
    let pre = view.container.querySelector('pre')!;
    let inner = viewport(pre);
    expect(pre.scrollTop).toBe(0);
    expect(outer.scrollTop).toBe(0);
    pre.style.overflowY = 'auto'; // 넘치는 조상이 여럿이어도 가장 가까운 하나만 움직인다.
    height = 700;
    api.mockResolvedValue(response('추가', 13));
    act(() => events.emit({ type: 'job.log', id: 'one' }));
    await waitFor(() => expect(inner.scrollTop).toBe(700));
    expect(pre.scrollTop).toBe(0);
    expect(outer.scrollTop).toBe(0);
    await user.click(trigger);
    expect(view.container.querySelector('pre')).toBeNull();
    height = 800;
    api.mockResolvedValue(response('', 13));
    await user.click(trigger);
    await waitFor(() => expect(viewport(view.container.querySelector('pre')!).scrollTop).toBe(800));
    pre = view.container.querySelector('pre')!; inner = viewport(pre);
    expect(pre.scrollTop).toBe(0);
    expect(outer.scrollTop).toBe(0);
    // CodeBlock이 뒤늦게 overflow 속성을 반영하는 경우도 같은 경계 안에서 따른다.
    inner.scrollTop = 0;
    inner.style.overflowY = 'clip';
    height = 850;
    api.mockResolvedValue(response('마지막', 22));
    act(() => events.emit({ type: 'job.log', id: 'one' }));
    await waitFor(() => expect(pre).toHaveTextContent('마지막'));
    expect(inner.scrollTop).toBe(0);
    inner.style.overflowY = 'auto';
    await waitFor(() => expect(inner.scrollTop).toBe(850));
    expect(outer.scrollTop).toBe(0);
  } finally { clear(); }
});

it.each(['', '짧음'])('빈 로그나 짧은 로그(%s)는 바깥 스크롤을 움직이지 않고 본문이 없어도 안전하다', async text => {
  const clear = scrollFixture(() => 200);
  api.mockResolvedValue(response(text, 6));
  const view = render(<section aria-label="바깥" style={{ overflowY: 'auto' }}><JobLog id="one" open /></section>);
  try {
    await waitFor(() => expect(api).toHaveBeenCalledTimes(1));
    const pre = view.container.querySelector('pre')!;
    expect(viewport(pre).scrollTop).toBe(0);
    expect(pre.scrollTop).toBe(0);
    expect(screen.getByRole('region', { name: '바깥' }).scrollTop).toBe(0);
    // 공개 ref 안에서 code가 없으면 조상으로 나가지 않는다.
    pre.querySelector('code')!.remove();
    await act(async () => { await Promise.resolve(); });
    expect(screen.getByRole('region', { name: '바깥' }).scrollTop).toBe(0);
    // React가 소유하는 하위 노드는 부모와 함께 제거한다.
    view.unmount();
  } finally { clear(); }
});
