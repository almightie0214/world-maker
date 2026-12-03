import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { HStack } from '@astryxdesign/core/HStack';
import { Text } from '@astryxdesign/core/Text';
import astryxCSS from '@astryxdesign/core/astryx.css?raw';
import PendingTile from '../pages/results/PendingTile';
import { JobActions } from './JobActions';
import type { Job } from './types';

const core = vi.hoisted(() => ({ api: vi.fn(), events: { emit: vi.fn() }, role: 'user', toast: vi.fn() }));
vi.mock('../core', async importOriginal => ({
  ...await importOriginal<typeof import('../core')>(),
  useCore: () => core,
}));
let stylesheet: HTMLStyleElement;
beforeEach(() => {
  core.api.mockReset(); core.events.emit.mockReset(); core.toast.mockReset(); core.role = 'user';
  stylesheet = document.createElement('style');
  document.head.append(stylesheet);
  stylesheet.textContent = astryxCSS;
  // 실제 Astryx 선택자·선언을 쓰되 jsdom 계산값을 위해 @layer만 펼친다.
  // 화면 좌표나 남는 공간의 실제 폭을 재는 시험은 아니다.
  stylesheet.textContent = [...stylesheet.sheet!.cssRules].flatMap(rule =>
    rule.cssText.startsWith('@layer') && 'cssRules' in rule
      ? [...(rule as CSSGroupingRule).cssRules].map(inner => inner.cssText)
      : [rule.cssText]).join('\n');
});
afterEach(() => stylesheet.remove());
const job = (kind: string, state: string): Job => ({
  id: 'positioned', kind, state, created_at: '2026-11-17T00:00:00Z', created_by: 'user', outputs: [],
});

it.each([
  ['session.start', 'running', '취소'],
  ['session.change_models', 'awaiting_confirm', '거절'],
  ['session.stop', 'running', '취소'],
  ['gen.image', 'failed', '보관'],
])('가로 작업 행의 %s 동작 묶음은 상태 글자 뒤가 아니라 부모의 끝 칸을 차지한다', (kind, state, label) => {
  // SessionRecords·Failed와 같은 시각 → 상태 → JobActions 순서의 가로 행이다.
  render(<HStack as="header" aria-label="작업 행" gap={2} align="center" wrap="wrap">
    <time dateTime="2026-11-17T00:00:00Z">접수 시각</time>
    <Text>작업 상태</Text>
    <JobActions job={job(kind, state)} />
  </HStack>);
  const row = screen.getByRole('banner', { name: '작업 행' });
  const actions = within(row).getByRole('button', { name: label }).parentElement!;
  expect(row.lastElementChild).toBe(actions);
  expect(getComputedStyle(row).display).toBe('flex');
  expect(getComputedStyle(row).flexDirection).toBe('row');
  // justify-content만으로는 부모의 남는 공간을 차지하지 않는다.
  expect(getComputedStyle(actions).marginInlineStart).toBe('auto');
  expect(getComputedStyle(actions).display).toBe('flex');
  expect(getComputedStyle(actions).justifyContent).toBe('flex-end');
});

it('실제 진행 중 칸의 동작은 자동 여백 없이 시작 쪽에 정렬하고 같은 기반으로 취소한다', async () => {
  core.api.mockResolvedValue({});
  render(<PendingTile item={{ key: 'positioned:-', job: job('gen.image', 'running') }} />);
  const tile = screen.getByRole('figure', { name: 'gen.image positioned' });
  const actions = within(tile).getByRole('button', { name: '취소' }).parentElement!;
  expect(tile.querySelector('figcaption')).toContainElement(actions);
  expect(Number.parseFloat(getComputedStyle(actions).marginInlineStart)).toBe(0);
  expect(getComputedStyle(actions).display).toBe('flex');
  expect(getComputedStyle(actions).justifyContent).toBe('flex-start');
  fireEvent.click(within(tile).getByRole('button', { name: '취소' }));
  const confirmation = screen.getByRole('dialog', { name: '취소할까요?' });
  fireEvent.click(within(confirmation).getByRole('button', { name: '작업 취소' }));
  await waitFor(() => expect(core.api).toHaveBeenCalledExactlyOnceWith('/jobs/positioned/cancel', { method: 'POST' }));
  expect(core.events.emit).toHaveBeenCalledWith({ type: 'job', id: 'positioned' });
});

it.each(['gen.image', 'gen.ab'])('user의 %s 다시 넣기는 같은 조건을 접수한 뒤 실패 작업만 보관한다', async kind => {
  let accept!: (value: { id: string }) => void;
  core.api.mockImplementationOnce(() => new Promise(resolve => { accept = resolve; })).mockResolvedValueOnce({});
  const failed: Job = { ...job(kind, 'failed'), id: 'failed/id', params: {
    workflow: 'portrait', prompt: 'same prompt', seed: 42, arms: [{ seed: 42 }, { seed: 43 }], session_id: 'gpu-session',
  } };
  render(<JobActions job={failed} />);
  const retry = screen.getByRole('button', { name: '다시 넣기' });
  fireEvent.click(retry);
  fireEvent.click(retry);
  expect(core.api).toHaveBeenCalledTimes(1);
  expect(core.api).toHaveBeenNthCalledWith(1, '/jobs', { method: 'POST', body: { kind, params: failed.params } });
  expect(screen.getByRole('button', { name: '보관' })).toHaveAttribute('aria-disabled', 'true');
  expect(core.events.emit).not.toHaveBeenCalled();
  await act(async () => accept({ id: 'new-job' }));
  expect(core.api).toHaveBeenNthCalledWith(2, '/jobs/failed%2Fid/archive?archived=true', { method: 'POST' });
  expect(core.events.emit.mock.calls).toEqual([[{ type: 'job', id: 'new-job' }], [{ type: 'job', id: 'failed/id' }]]);
  expect(core.toast).not.toHaveBeenCalled();
  expect(retry).not.toHaveAttribute('aria-disabled', 'true');
});

it.each(['재마운트', '두 표시 위치'])('다시 넣기는 %s에서도 작업별 잠금을 보관 완료까지 공유한다', async scenario => {
  let accept!: (value: { id: string }) => void;
  let archive!: (value: object) => void;
  core.api.mockImplementation((path: string) => path === '/jobs'
    ? new Promise(resolve => { accept = resolve; })
    : new Promise(resolve => { archive = resolve; }));
  const failed = { ...job('gen.image', 'failed'), params: { workflow: 'portrait' } };
  const content = (source: boolean, other: boolean) => <>
    <section aria-label="결과 줄">{source && <JobActions job={failed} />}</section>
    <section aria-label="서랍 줄">{other && <JobActions job={failed} />}</section>
  </>;
  const view = render(content(true, scenario === '두 표시 위치'));
  fireEvent.click(within(screen.getByRole('region', { name: '결과 줄' })).getByRole('button', { name: '다시 넣기' }));
  expect(core.api).toHaveBeenCalledTimes(1);
  if (scenario === '재마운트') view.rerender(content(false, true));
  const other = within(screen.getByRole('region', { name: '서랍 줄' })).getByRole('button', { name: '다시 넣기' });
  expect(other).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(other);
  expect(core.api).toHaveBeenCalledTimes(1);
  await act(async () => accept({ id: 'only-new-job' }));
  expect(core.api).toHaveBeenCalledTimes(2);
  expect(core.api).toHaveBeenLastCalledWith('/jobs/positioned/archive?archived=true', { method: 'POST' });
  // 접수가 끝나도 후속 보관 중에는 다시 연 소비자가 같은 잠금을 읽는다.
  view.rerender(content(true, false));
  const returned = within(screen.getByRole('region', { name: '결과 줄' })).getByRole('button', { name: '다시 넣기' });
  expect(returned).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(returned);
  expect(core.api).toHaveBeenCalledTimes(2);
  await act(async () => archive({}));
  expect(returned).not.toHaveAttribute('aria-disabled', 'true');
  expect(core.events.emit.mock.calls).toEqual([[{ type: 'job', id: 'only-new-job' }], [{ type: 'job', id: 'positioned' }]]);
});

it('다른 실패 작업의 다시 넣기는 독립적으로 진행한다', async () => {
  const accepts: ((value: { id: string }) => void)[] = [];
  core.api.mockImplementation((path: string) => path === '/jobs'
    ? new Promise(resolve => { accepts.push(resolve); }) : Promise.resolve({}));
  render(<>
    <section aria-label="첫 작업"><JobActions job={{ ...job('gen.image', 'failed'), id: 'first' }} /></section>
    <section aria-label="둘째 작업"><JobActions job={{ ...job('gen.image', 'failed'), id: 'second' }} /></section>
  </>);
  const first = within(screen.getByRole('region', { name: '첫 작업' })).getByRole('button', { name: '다시 넣기' });
  const second = within(screen.getByRole('region', { name: '둘째 작업' })).getByRole('button', { name: '다시 넣기' });
  fireEvent.click(first);
  expect(first).toHaveAttribute('aria-disabled', 'true');
  expect(second).not.toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(second);
  expect(core.api).toHaveBeenCalledTimes(2);
  await act(async () => accepts.forEach((accept, index) => accept({ id: `accepted-${index}` })));
  expect(first).not.toHaveAttribute('aria-disabled', 'true');
  expect(second).not.toHaveAttribute('aria-disabled', 'true');
});

it('agent의 다시 넣기는 새 작업만 접수하고 실패 작업을 보관하지 않는다', async () => {
  core.role = 'agent';
  core.api.mockResolvedValue({ id: 'new-agent-job' });
  const failed = { ...job('gen.image', 'failed'), params: { workflow: 'movie', prompt: 'animate' } };
  render(<JobActions job={failed} />);
  expect(screen.queryByRole('button', { name: '보관' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '다시 넣기' }));
  await waitFor(() => expect(core.events.emit).toHaveBeenCalledWith({ type: 'job', id: 'new-agent-job' }));
  expect(core.api).toHaveBeenCalledExactlyOnceWith('/jobs', { method: 'POST', body: { kind: failed.kind, params: failed.params } });
});

it('다시 넣기 접수가 실패하면 실패 작업을 보관하지 않고 알린 뒤 다시 시도할 수 있다', async () => {
  core.api.mockRejectedValueOnce(new Error('잘못된 생성 조건')).mockResolvedValueOnce({ id: 'retried' }).mockResolvedValueOnce({});
  render(<JobActions job={{ ...job('gen.image', 'failed'), params: { workflow: 'missing' } }} />);
  fireEvent.click(screen.getByRole('button', { name: '다시 넣기' }));
  await waitFor(() => expect(core.toast).toHaveBeenCalledWith('잘못된 생성 조건'));
  expect(core.api).toHaveBeenCalledTimes(1);
  expect(core.events.emit).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '다시 넣기' }));
  await waitFor(() => expect(core.events.emit).toHaveBeenCalledWith({ type: 'job', id: 'positioned' }));
  expect(core.api).toHaveBeenCalledTimes(3);
});

it('보관 실패여도 접수한 새 작업을 취소하지 않고 보관 실패만 알린다', async () => {
  core.api.mockResolvedValueOnce({ id: 'keep-new' }).mockRejectedValueOnce(new Error('보관 권한 오류'));
  render(<JobActions job={{ ...job('gen.ab', 'failed'), params: { workflow: 'portrait', arms: [1, 2] } }} />);
  fireEvent.click(screen.getByRole('button', { name: '다시 넣기' }));
  await waitFor(() => expect(core.toast).toHaveBeenCalledWith('새 작업은 접수됐지만 실패 작업 보관에 실패했습니다: 보관 권한 오류'));
  expect(core.api).toHaveBeenCalledTimes(2);
  expect(core.api).toHaveBeenNthCalledWith(2, '/jobs/positioned/archive?archived=true', { method: 'POST' });
  expect(core.events.emit).toHaveBeenCalledExactlyOnceWith({ type: 'job', id: 'keep-new' });
  expect(screen.getByRole('button', { name: '다시 넣기' })).not.toHaveAttribute('aria-disabled', 'true');
});

it.each([
  ['gen.image', 'queued'], ['gen.image', 'awaiting_confirm'], ['gen.ab', 'running'],
  ['gen.image', 'succeeded'], ['gen.ab', 'cancelled'], ['session.start', 'failed'], ['factory.generate', 'failed'],
])('%s %s에는 생성 실패 다시 넣기를 노출하지 않는다', (kind, state) => {
  render(<JobActions job={job(kind, state)} />);
  expect(screen.queryByRole('button', { name: '다시 넣기' })).not.toBeInTheDocument();
  expect(core.api).not.toHaveBeenCalled();
});
