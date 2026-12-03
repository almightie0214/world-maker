import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { CoreProvider } from '../../../core';
import { mockMatchMedia } from '../../../test/matchMedia';
import { createEventStream } from '../../../test/eventStream';
import Generate from '../Generate';
import { fillFormFrom, genForm, type Workflow } from '../generate/genForm';

const workflows: Workflow[] = ['picture', 'motion'].map(name => ({ name, description: name, params: { prompt: { type: 'text', default: '' } } }));
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const picture = (name = 'ref.png') => new File([name], name, { type: 'image/png' });
let media: ReturnType<typeof mockMatchMedia>;
let fetcher: ReturnType<typeof vi.fn<(path: string, options?: RequestInit) => Promise<Response>>>;
let streams: ReturnType<typeof createEventStream>[];
let job: { id: string; state: string; result?: { text: string }; error?: string };
const calls = (path: string, method = 'GET') => fetcher.mock.calls.filter(([p, opts]) => p === path && (opts?.method ?? 'GET') === method);
const prompt = () => screen.getByRole('textbox', { name: '프롬프트' });
const add = () => screen.getByLabelText('레퍼런스 추가', { selector: 'input' });
const addControl = () => screen.getByRole('button', { name: '레퍼런스 추가' });
const write = () => fireEvent.click(screen.getByRole('button', { name: '프롬프트 써 줘' }));
async function flush() { for (let i = 0; i < 40; i++) await Promise.resolve(); }
function mount() { return render(<Theme theme={neutralTheme} mode="light"><CoreProvider><Generate /></CoreProvider></Theme>); }
async function ready() {
  const view = mount();
  const button = await screen.findByRole('button', { name: '프롬프트 써 줘' });
  await waitFor(() => {
    expect(button).not.toHaveAttribute('aria-disabled', 'true');
    expect(button).toBeEnabled();
  });
  return view;
}
async function send(value: object) { await act(async () => { streams.at(-1)!.send(value); await flush(); }); }
async function accepted() { await waitFor(() => expect(calls('/jobs/p1')).toHaveLength(1)); }
async function finish(text = 'written') {
  job = { id: 'p1', state: 'succeeded', result: { text } };
  await send({ type: 'job', id: 'p1' });
  await waitFor(() => expect(prompt()).toHaveValue(text));
}
beforeEach(() => {
  genForm.reset(); localStorage.clear(); localStorage.setItem('wm.token', 'test');
  history.replaceState(null, '', '/'); media = mockMatchMedia(false); streams = [];
  job = { id: 'p1', state: 'running' };
  let upload = 0;
  vi.stubGlobal('fetch', fetcher = vi.fn(async (path, opts) => {
    if (path === '/me') return json({ role: 'user' });
    if (path === '/ui-build') return json({ ok: true });
    if (path === '/events') { const stream = createEventStream(opts?.signal ?? undefined); streams.push(stream); return stream.response; }
    if (path === '/workflows') return json(workflows);
    if (path === '/form-presets' && (opts?.method ?? 'GET') === 'GET') return json([]);
    if (path === '/loras' || path === '/sessions') return json([]);
    if (path === '/models') return json({ bundles: {} });
    if (path === '/state') return json({ sessions: [], billing: {} });
    if (path.startsWith('/outputs?')) return json([]);
    if (path === '/jobs?kind=session.start&limit=1') return json([]);
    if (path === '/prompt-models') return json([{ name: 'writer' }, { name: 'other' }, { name: 'missing', note: '설정 없음' }]);
    if (path === '/inputs') return json({ ref: `input:uploaded-${++upload}` });
    if (path.startsWith('/inputs/')) return new Response(new Blob(['image']));
    if (path === '/jobs' && opts?.method === 'POST') return json({ id: 'p1' });
    if (path === '/jobs/p1') return json(job);
    if (path === '/jobs?kind=gen.image&kind=gen.ab&state=queued&state=awaiting_confirm&state=running&limit=1000'
      || path === '/jobs?kind=gen.image&kind=gen.ab&state=failed&limit=1000') return json([]);
    throw new Error(`예상하지 못한 요청: ${path}`);
  }));
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => 'blob:reference');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
});
afterEach(() => { cleanup(); media.restore(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });

it('4장 상한: 다섯 번째 그림과 한꺼번에 넘친 묶음은 붙지 않는다', async () => {
  const user = userEvent.setup(); await ready();
  expect(screen.getByText('그림 고르기 · 0/4장, 선택')).toBeVisible();
  await user.upload(add(), [picture('1.png'), picture('2.png'), picture('3.png')]);
  const cards = screen.getByRole('region', { name: '레퍼런스 그림' });
  expect(within(cards).getAllByRole('img')).toHaveLength(3);
  await user.upload(add(), [picture('4.png'), picture('5.png')]);
  expect(within(cards).getAllByRole('img')).toHaveLength(3);
  expect(addControl()).toHaveAttribute('aria-invalid', 'true');
  expect(addControl()).toHaveAccessibleDescription('레퍼런스는 최대 4장입니다');
  await user.upload(add(), picture('4.png'));
  expect(within(cards).getAllByRole('img')).toHaveLength(4);
  expect(screen.getByText('그림 고르기 · 4/4장, 선택')).toBeVisible();
  const writeButton = screen.getByRole('button', { name: '프롬프트 써 줘' });
  expect(cards.compareDocumentPosition(writeButton) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
  expect(cards).not.toContainElement(writeButton);
  await user.upload(add(), picture('5.png'));
  expect(genForm.getSnapshot().references).toHaveLength(4);
  expect(screen.getAllByRole('checkbox', { name: '내용·분위기' }).every(el => (el as HTMLInputElement).checked)).toBe(true);
  expect(screen.queryByRole('heading', { name: '레퍼런스' })).not.toBeInTheDocument(); // 무엇을 섹션 안의 칸 하나다
  expect(screen.getAllByRole('group', { name: /레퍼런스 \d · 글로 옮김/ })).toHaveLength(4);
  expect(screen.getByRole('img', { name: '레퍼런스 1' })).toHaveStyle({ width: '100%', height: '160px', objectFit: 'contain' });
});

it.each([1, 2, 3])('레퍼런스 %s 지운 뒤 다음 칸 또는 마지막 칸에, 모두 지우면 추가에 초점을 둔다', async index => {
  const user = userEvent.setup(); await ready();
  await user.upload(add(), [picture('1.png'), picture('2.png'), picture('3.png')]);
  await user.click(screen.getByRole('button', { name: `레퍼런스 ${index} 지우기` }));
  await waitFor(() => expect(screen.getByRole('button', { name: `레퍼런스 ${Math.min(index, 2)} 지우기` })).toHaveFocus());
  expect(screen.getAllByRole('group', { name: /레퍼런스 \d · 글로 옮김/ })).toHaveLength(2);
  await user.click(screen.getByRole('button', { name: '레퍼런스 1 지우기' }));
  await waitFor(() => expect(screen.getByRole('button', { name: '레퍼런스 1 지우기' })).toHaveFocus());
  await user.click(screen.getByRole('button', { name: '레퍼런스 1 지우기' }));
  await waitFor(() => expect(addControl()).toHaveFocus());
  expect(screen.queryByRole('group', { name: /· 글로 옮김/ })).not.toBeInTheDocument();
});

it('프롬프트 모델 읽기 실패는 알림으로 남긴다', async () => {
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, opts) => path === '/prompt-models'
    ? Promise.resolve(json({ detail: '모델 읽기 실패' }, 500)) : original(path, opts));
  mount();
  expect(await within(await screen.findByRole('region', { name: '프롬프트 도구' })).findByRole('alert')).toHaveTextContent('모델 읽기 실패');
  expect(screen.queryByRole('button', { name: '프롬프트 써 줘' })).not.toBeInTheDocument();
});

it('써 줘 접수: 메모·레퍼런스·체크 항목과 선택한 모델로 옛 prompt.write 본문을 보낸다', async () => {
  const user = userEvent.setup(); await ready();
  fireEvent.change(prompt(), { target: { value: '메모' } });
  const file = picture(); await user.upload(add(), file);
  fireEvent.click(screen.getByRole('checkbox', { name: '화풍' }));
  fireEvent.click(screen.getByRole('combobox', { name: '프롬프트를 쓸 모델' }));
  fireEvent.click(await screen.findByRole('option', { name: 'other' }));
  expect(localStorage.getItem('wm.promptModel')).toBe('other');
  write(); await accepted();
  expect((calls('/inputs', 'POST')[0][1]!.body as FormData).get('file')).toBe(file);
  expect(JSON.parse(calls('/jobs', 'POST')[0][1]!.body as string)).toEqual({ kind: 'prompt.write', params: {
    mode: 'write', model: 'other', text: '메모', workflow: 'picture', references: [{ ref: 'input:uploaded-1', aspects: ['content', 'style'] }],
  } });
  expect(screen.getByRole('button', { name: '쓰는 중…' })).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(screen.getByRole('button', { name: '쓰는 중…' }));
  expect(calls('/jobs', 'POST')).toHaveLength(1);
});

it('이벤트로 결과: 해당 작업 이벤트만 읽고 프롬프트를 바꾸며 주기 요청은 없다', async () => {
  const user = userEvent.setup(); await ready(); await user.upload(add(), picture());
  write(); await accepted(); vi.useFakeTimers();
  await act(async () => { await vi.advanceTimersByTimeAsync(20000); });
  expect(calls('/jobs/p1')).toHaveLength(1);
  await send({ type: 'job', id: 'unrelated' }); expect(calls('/jobs/p1')).toHaveLength(1);
  job = { id: 'p1', state: 'succeeded', result: { text: '결과 프롬프트' } };
  await send({ type: 'job', id: 'p1' });
  expect(prompt()).toHaveValue('결과 프롬프트');
  expect(within(screen.getByRole('region', { name: '레퍼런스 그림' })).getByRole('status', { name: '레퍼런스 반영 상태' })).toHaveTextContent('반영됨');
  expect(genForm.getSnapshot().promptJob).toBe('p1');
  await send({ type: 'job', id: 'p1' }); expect(calls('/jobs/p1')).toHaveLength(2);
});

it('이벤트 보충: 초기 조회 중 온 변경을 직렬로 읽고 resync도 완료를 찾는다', async () => {
  await ready(); fireEvent.change(prompt(), { target: { value: 'note' } });
  const original = fetcher.getMockImplementation()!;
  let release!: (response: Response) => void;
  fetcher.mockImplementation((path, opts) => path === '/jobs/p1' && calls('/jobs/p1').length === 1
    ? new Promise(resolve => { release = resolve; }) : original(path, opts));
  write(); await accepted();
  await send({ type: 'job', id: 'p1' }); await send({ type: 'job', id: 'p1' });
  expect(calls('/jobs/p1')).toHaveLength(1);
  await act(async () => { release(json(job)); await flush(); });
  expect(calls('/jobs/p1')).toHaveLength(2);
  job = { id: 'p1', state: 'succeeded', result: { text: 'resynced' } };
  await send({ type: 'resync' }); expect(prompt()).toHaveValue('resynced');
});

it('메모만 쓰기: 남은 레퍼런스 연결을 지우고 되돌리면 이전 연결을 복원한다', async () => {
  await ready();
  act(() => fillFormFrom({ conditions: { workflow: 'picture', values: { prompt: 'note' }, prompt_job: 'source',
    references: [{ ref: 'input:saved', aspects: ['style'] }] } }));
  fireEvent.click(screen.getByRole('button', { name: '레퍼런스 1 지우기' }));
  expect(screen.queryByRole('button', { name: '레퍼런스 반영' })).not.toBeInTheDocument();
  write(); await accepted(); await finish();
  expect(JSON.parse(calls('/jobs', 'POST')[0][1]!.body as string).params).toEqual({
    mode: 'write', model: 'writer', text: 'note', workflow: 'picture',
  });
  expect(genForm.getSnapshot().promptJob).toBeUndefined();
  expect(within(screen.getByRole('region', { name: '레퍼런스 그림' })).queryByRole('status')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '되돌리기' }));
  expect(prompt()).toHaveValue('note'); expect(genForm.getSnapshot().promptJob).toBe('source');
  expect(screen.getByText('반영 안 됨')).toBeVisible();
});

it('되돌리기: 이전 프롬프트와 레퍼런스 작업 연결 및 반영 상태를 복원한다', async () => {
  await ready();
  act(() => fillFormFrom({ conditions: { workflow: 'picture', values: { prompt: '이전 글' }, prompt_job: 'previous',
    references: [{ ref: 'input:saved', aspects: ['identity'] }] } }));
  fireEvent.click(screen.getByRole('button', { name: '레퍼런스 반영' })); await accepted();
  expect(JSON.parse(calls('/jobs', 'POST')[0][1]!.body as string).params).toEqual({
    mode: 'apply', model: 'writer', text: '이전 글', workflow: 'picture', references: [{ ref: 'input:saved', aspects: ['identity'] }],
  });
  expect(calls('/inputs', 'POST')).toHaveLength(0);
  await finish();
  fireEvent.click(screen.getByRole('button', { name: '되돌리기' }));
  expect(prompt()).toHaveValue('이전 글');
  expect(genForm.getSnapshot().promptJob).toBe('previous');
  expect(screen.getByText('반영됨')).toBeVisible();
  expect(screen.queryByRole('button', { name: '되돌리기' })).not.toBeInTheDocument();
  expect(genForm.getSnapshot().references).toEqual([{ ref: 'input:saved', aspects: ['identity'] }]);
});

it('입력 검증: 메모도 그림도 없거나 체크 항목이 없으면 접수하지 않는다', async () => {
  const user = userEvent.setup(); await ready(); write();
  expect(addControl()).toHaveAccessibleDescription('프롬프트 칸에 메모를 먼저 적으세요');
  await user.upload(add(), picture());
  fireEvent.click(screen.getByRole('checkbox', { name: '내용·분위기' })); write();
  expect(addControl()).toHaveAccessibleDescription('레퍼런스마다 따라갈 항목을 하나 이상 고르세요');
  expect(calls('/jobs', 'POST')).toHaveLength(0);
  expect(calls('/inputs', 'POST')).toHaveLength(0);
});

it.each(['upload', 'submit', 'http', 'failed', 'cancelled'])('실패 복구: %s 오류는 작성값을 보존하고 잠금을 푼다', async failure => {
  const user = userEvent.setup(); await ready(); await user.upload(add(), picture());
  fireEvent.change(prompt(), { target: { value: '보존' } });
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, opts) => {
    if (failure === 'upload' && path === '/inputs' || failure === 'submit' && path === '/jobs' || failure === 'http' && path === '/jobs/p1') return Promise.resolve(json({ detail: '실패 이유' }, 500));
    if (path === '/jobs/p1' && ['failed', 'cancelled'].includes(failure)) return Promise.resolve(json({ id: 'p1', state: failure, error: '실패 이유' }));
    return original(path, opts);
  });
  write(); await waitFor(() => expect(addControl()).toHaveAccessibleDescription('실패 이유'));
  expect(prompt()).toHaveValue('보존'); expect(genForm.getSnapshot().references).toHaveLength(1);
  expect(genForm.getSnapshot().promptRequest).toBeUndefined();
  const reads = calls('/jobs/p1').length;
  await send({ type: 'job', id: 'p1' }); expect(calls('/jobs/p1')).toHaveLength(reads);
  fetcher.mockImplementation(original); write();
  await waitFor(() => expect(genForm.getSnapshot().promptPendingId).toBe('p1'));
  await finish(); expect(addControl()).not.toHaveAttribute('aria-invalid', 'true');
});

it('응답 없는 조회 실패: 기존 이벤트 재연결 hello가 작업을 다시 읽어 완료한다', async () => {
  const user = userEvent.setup(); await ready(); await user.upload(add(), picture());
  const original = fetcher.getMockImplementation()!;
  let offline = true;
  fetcher.mockImplementation((path, opts) => path === '/jobs/p1' && offline ? Promise.reject(new TypeError('Failed to fetch')) : original(path, opts));
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  vi.useFakeTimers(); write(); await act(flush);
  expect(calls('/jobs/p1')).toHaveLength(1);
  expect(genForm.getSnapshot().promptRequest).toBeDefined();
  expect(() => streams[0].comment()).toThrow('닫혔습니다');
  await act(async () => { await vi.advanceTimersByTimeAsync(999); }); expect(calls('/events')).toHaveLength(1);
  offline = false; job = { id: 'p1', state: 'succeeded', result: { text: '다시 연결한 결과' } };
  await act(async () => { await vi.advanceTimersByTimeAsync(1); }); expect(calls('/events')).toHaveLength(2);
  await send({ type: 'hello' });
  expect(prompt()).toHaveValue('다시 연결한 결과');
  expect(calls('/jobs/p1')).toHaveLength(2);
  expect(genForm.getSnapshot().promptRequest).toBeUndefined();
});

it.each(['edit', 'workflow', 'copy'])('늦은 결과: %s 이후 결과는 새 작성값을 덮지 않는다', async change => {
  await ready(); fireEvent.change(prompt(), { target: { value: 'before' } }); write(); await accepted();
  if (change === 'edit') {
    fireEvent.change(prompt(), { target: { value: 'changed' } });
    fireEvent.change(prompt(), { target: { value: 'before' } });
  } else if (change === 'workflow') {
    fireEvent.click(screen.getByRole('checkbox', { name: 'motion' }));
  } else act(() => fillFormFrom({ conditions: { workflow: 'picture', values: { prompt: 'before' } } }));
  job = { id: 'p1', state: 'succeeded', result: { text: 'late' } };
  await send({ type: 'job', id: 'p1' });
  await waitFor(() => expect(addControl()).toHaveAccessibleDescription('프롬프트가 바뀌어 쓰기 결과를 적용하지 않았습니다'));
  expect(prompt()).not.toHaveValue('late'); expect(genForm.getSnapshot().promptRequest).toBeUndefined();
});

it('화면 재진입: 접수·파일·체크를 genForm에 보존하고 완료 작업을 보충 조회한다', async () => {
  const user = userEvent.setup(); const view = await ready(); await user.upload(add(), picture());
  fireEvent.click(screen.getByRole('checkbox', { name: '구도·포즈' })); write(); await accepted();
  view.unmount(); expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:reference');
  job = { id: 'p1', state: 'succeeded', result: { text: '돌아온 결과' } };
  await ready(); await waitFor(() => expect(prompt()).toHaveValue('돌아온 결과'));
  expect(screen.getByRole('checkbox', { name: '구도·포즈' })).toBeChecked();
  expect(screen.getByRole('img', { name: '레퍼런스 1' })).toHaveAttribute('src', 'blob:reference');
  expect(calls('/jobs', 'POST')).toHaveLength(1);
});

it('레퍼런스 변경: 쓰기 중 체크를 바꾸면 연결은 남기되 반영 안 됨이고 되돌려도 최신 체크를 지킨다', async () => {
  const user = userEvent.setup(); await ready(); await user.upload(add(), picture()); write(); await accepted();
  fireEvent.click(screen.getByRole('checkbox', { name: '화풍' })); await finish();
  expect(screen.getByText('반영 안 됨')).toBeVisible(); expect(genForm.getSnapshot().promptJob).toBe('p1');
  fireEvent.click(screen.getByRole('button', { name: '되돌리기' }));
  expect(prompt()).toHaveValue(''); expect(genForm.getSnapshot().promptJob).toBeUndefined();
  expect(screen.getByRole('checkbox', { name: '화풍' })).toBeChecked();
  fireEvent.click(screen.getByRole('button', { name: '레퍼런스 1 지우기' }));
  expect(within(screen.getByRole('region', { name: '레퍼런스 그림' })).queryByRole('status')).not.toBeInTheDocument();
});
