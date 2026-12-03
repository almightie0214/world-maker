import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { createApi, EventHub, type Api } from '../../../core';
import KeyframeVideo, { StillsCard, type StillsJob, type Storyboard } from './KeyframeVideo';

let api: Api;
let hub: EventHub;
const toast = vi.fn();
vi.mock('../../../core', async original => ({ ...await original<typeof import('../../../core')>(), useCore: () => ({ api, events: hub, toast, role: 'user' }) }));
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
let fetcher: ReturnType<typeof vi.fn<(path: string, init?: RequestInit) => Promise<Response>>>;

const job: StillsJob = {
  id: 'stills-1', kind: 'video.stills', state: 'succeeded', created_at: '2026-11-26T00:00:00Z',
  params: { keyframes: ['창가', '돌아봄'], character: 'haneul', segments: [{ prompt: '돌아선다', seconds: 4 }] },
  result: { review: 'needs_review', render: null, keyframes: [
    { index: 0, prompt: '창가', pick: 'k00-c0.png', ok: true, candidates: [{ name: 'k00-c0.png', similarity: 0.8 }, { name: 'k00-c1.png', similarity: 0.6 }] },
    { index: 1, prompt: '돌아봄', pick: null, ok: false, candidates: [{ name: 'k01-c0.png', similarity: 0.2, missing: ['navy coat'] }, { name: 'k01-c1.png', similarity: 0.3, missing: [] }] },
  ] },
};

const board: Storyboard = {
  id: 'sb-1', state: 'succeeded', created_at: '2026-11-26T00:00:00Z', params: { idea: '항구 배웅', character: 'haneul' },
  result: { constants: ['navy coat'], keyframes: ['navy coat, standing', 'navy coat, turning'],
    segments: [{ prompt: 'turns around', seconds: 4 }], character: 'haneul', attempts: 1, model: 'gemini' },
};

beforeEach(() => {
  hub = new EventHub(); toast.mockClear();
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} }));
  fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    if (path === '/jobs?kind=video.render&limit=100') return json([]);
    if (path === '/packs') return json([{ id: 'haneul', name: '하늘', token: 'ch_haneul', stages: { S4: '확정' } }]);
    if (path === '/jobs?kind=video.stills&limit=20') return json([]);
    if (path === '/prompt-models') return json([{ name: 'gemini', note: null, judge: true }, { name: 'qwen', note: null, judge: false }, { name: 'off', note: '키 없음', judge: true }]);
    if (path === '/jobs?kind=video.storyboard&limit=10') return json([board]);
    if (path === '/video/review') {  // 서버 규칙의 흉내 — 화면은 규칙을 갖지 않고 답을 그대로 보여 주기만 한다
      const b = JSON.parse(init!.body as string) as { constants: string[]; keyframes: string[]; segments?: { prompt: string }[] };
      return json({ problems: [
        ...b.keyframes.flatMap((k, i) => b.constants.every(c => k.includes(c)) ? [] : [`키프레임 ${i + 1}에 유지할 것이 빠짐: ${b.constants.join(', ')}`]),
        ...(b.segments ?? []).flatMap((s, i) => s.prompt.trim() ? [] : [`구간 ${i + 1}: 움직임(prompt)이 필요합니다.`])] });
    }
    if (path === '/jobs' && init?.method === 'POST') return json({ id: 'render-1' }, 202);
    if (path.startsWith('/jobs/stills-1/outputs/')) return new Response(new Blob(['png']));
    return json({ detail: '없음' }, 404);
  });
  vi.stubGlobal('fetch', fetcher); api = createApi(() => 'token', () => {});
});
afterEach(() => { vi.unstubAllGlobals(); });

it('검수 필요 키프레임은 고르기 전까지 영상화를 막고, 고른 후보와 구간을 접수한다', async () => {
  render(<Theme theme={neutralTheme} mode="light"><StillsCard job={job} open onToggle={() => {}} /></Theme>);
  expect(screen.getByText('검수 필요')).toBeInTheDocument();
  const go = screen.getByRole('button', { name: '이 스틸로 영상화' });
  expect(go).toHaveAttribute('aria-disabled', 'true');
  const second = screen.getByRole('region', { name: '키프레임 2' });
  expect(within(second).getByText('자동 검수 실패 — 후보를 고르세요')).toBeInTheDocument();
  expect(within(second).getByText('안 보임: navy coat')).toBeInTheDocument();  // 내용 판정 결과가 후보마다 보인다
  expect(within(second).getByText('유지할 것 보임')).toBeInTheDocument();
  await userEvent.click(within(second).getAllByRole('button', { name: '이걸로' })[1]);
  expect(within(second).queryByText('자동 검수 실패 — 후보를 고르세요')).not.toBeInTheDocument();
  expect(screen.getByRole('textbox', { name: '구간 1 움직임 (1→2)' })).toHaveValue('돌아선다');
  await userEvent.click(screen.getByRole('button', { name: '이 스틸로 영상화' }));
  const post = fetcher.mock.calls.find(([path, init]) => path === '/jobs' && init?.method === 'POST')!;
  expect(JSON.parse(post[1]!.body as string)).toEqual({ kind: 'video.render', params: {
    stills: 'stills-1', segments: [{ prompt: '돌아선다', seconds: 4 }], picks: { 1: 'k01-c1.png' } } });
  expect(toast).toHaveBeenCalledWith('영상화 접수: render-1');
});

it('장면 목록을 폼에 채워 고치면 서버 검수를 다시 묻고, 통과하면 유지할 것과 함께 접수한다', async () => {
  render(<Theme theme={neutralTheme} mode="light"><KeyframeVideo /></Theme>);
  const card = await screen.findByRole('article', { name: '장면 목록 sb-1' });
  expect(within(card).getByText('유지할 것: navy coat')).toBeInTheDocument();
  await userEvent.click(within(card).getByRole('button', { name: '새 영상 칸에 채워 고치기' }));
  const frames = screen.getByRole('textbox', { name: '키프레임 (한 줄에 한 장면, 차례대로)' });
  expect(frames).toHaveValue('navy coat, standing\nnavy coat, turning');
  await userEvent.type(frames, '{enter}sitting down');
  expect(await screen.findByText('프롬프트 검수: 키프레임 3에 유지할 것이 빠짐: navy coat')).toBeInTheDocument();
  expect(screen.getByText('프롬프트 검수: 구간 2: 움직임(prompt)이 필요합니다.')).toBeInTheDocument();
  const go = screen.getByRole('button', { name: '스틸샷 만들기' });
  expect(go).toHaveAttribute('aria-disabled', 'true');
  await userEvent.type(frames, ' in navy coat');
  await waitFor(() => expect(screen.queryByText(/키프레임 3에 유지할 것이 빠짐/)).not.toBeInTheDocument());
  expect(go).toHaveAttribute('aria-disabled', 'true');  // 구간 2가 아직 비었다
  await userEvent.type(screen.getByRole('textbox', { name: '구간 2 움직임 (2→3)' }), 'sits');
  await waitFor(() => expect(go).not.toHaveAttribute('aria-disabled', 'true'));
  expect(screen.queryByText(/프롬프트 검수:/)).not.toBeInTheDocument();
  await userEvent.click(go);
  const post = fetcher.mock.calls.find(([path, init]) => path === '/jobs' && init?.method === 'POST')!;
  expect(JSON.parse(post[1]!.body as string)).toEqual({ kind: 'video.stills', params: {
    character: 'haneul', keyframes: ['navy coat, standing', 'navy coat, turning', 'sitting down in navy coat'],
    constants: ['navy coat'], candidates: 2, judge: 'gemini',
    segments: [{ prompt: 'turns around', seconds: 4 }, { prompt: 'sits', seconds: 5 }] } });
});

it('장면 목록은 이대로 스틸샷으로 바로 접수할 수 있고, 내용 검수를 끄면 판정 모델을 보내지 않는다', async () => {
  render(<Theme theme={neutralTheme} mode="light"><KeyframeVideo /></Theme>);
  const card = await screen.findByRole('article', { name: '장면 목록 sb-1' });
  const judge = screen.getByRole('combobox', { name: '내용 검수 모델 (유지할 것이 그림에 실제로 보이는지)' });
  await waitFor(() => expect(judge).toHaveTextContent('gemini'));  // 쓸 수 있는 첫 판정 모델이 기본
  await userEvent.click(within(card).getByRole('button', { name: '이대로 스틸샷' }));
  const posts = () => fetcher.mock.calls.filter(([path, init]) => path === '/jobs' && init?.method === 'POST')
    .map(([, init]) => JSON.parse(init!.body as string));
  expect(posts()[0]).toEqual({ kind: 'video.stills', params: { storyboard: 'sb-1', candidates: 2, judge: 'gemini' } });
  await userEvent.click(judge);
  await userEvent.click(await screen.findByRole('option', { name: '내용 검수 안 함' }));
  await userEvent.click(within(card).getByRole('button', { name: '이대로 스틸샷' }));
  expect(posts()[1]).toEqual({ kind: 'video.stills', params: { storyboard: 'sb-1', candidates: 2 } });
});
