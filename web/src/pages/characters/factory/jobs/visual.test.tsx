import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { createApi, EventHub, type Api } from '../../../../core';
import { Visual, type Refs, type Selection } from './Visual';
import type { Pack } from '../factoryState';

let api: Api;
let hub: EventHub;
const toast = vi.fn();
vi.mock('../../../../core', async original => ({ ...await original<typeof import('../../../../core')>(), useCore: () => ({ api, events: hub, toast, role: 'user' }) }));
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });

const refs: Refs = { style: 'krea2', batch: 2, mean_similarity: 0.81, refs: [
  { job: 'job_a', name: 'face-00.png', sha256: 'a', role: 'anchor', panel: 'face', caption: 'close-up, neutral', similarity: 1 },
  { job: 'job_a', name: 'full-01.png', sha256: 'b', role: 'ref', panel: 'full', caption: 'full body, walking', similarity: 0.7 },
] };
const selection: Selection = { run: 'job_t', step: 500, lokr: 'ch_x-krea2-s500.safetensors', by: 'auto',
  checkpoints: [{ step: 250, score: 0.6, sha256: 'c' }, { step: 500, score: 0.71, sha256: 'd' }] };
let pack: Pack;
let fetcher: ReturnType<typeof vi.fn<(path: string, init?: RequestInit) => Promise<Response>>>;
let blocked: string | null;
const submit = vi.fn(async () => {});

beforeEach(() => {
  hub = new EventHub(); toast.mockClear(); submit.mockClear(); blocked = null;
  pack = { id: 'aaa', name: '하늘', token: 'ch_x', version: 'v1', stages: { S2: '확정', S3: '미시작' }, stale: [], files: {} };
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} }));
  // jsdom은 TextEncoder만 Node 것을 쓴다(packs.test.tsx와 같은 대역). 브라우저처럼 현재 realm의 바이트를 낸다.
  vi.stubGlobal('TextEncoder', class extends TextEncoder { encode(text?: string) { return new Uint8Array(super.encode(text)); } });
  fetcher = vi.fn(async (path: string) => {
    if (path === '/visual/profile') return json({ default_style: 'krea2', styles: {
      krea2: { workflow: 'krea-txt2img', trainer: 'ai-toolkit', train_blocked: blocked },
      h3: { workflow: 'h3-image-t2i', trainer: 'ai-toolkit', train_blocked: '이 작풍의 워크플로에 LoKr 자리가 없습니다' } } });
    if (path === '/packs/aaa/files/refs/refs.json') return json(refs);
    if (path === '/packs/aaa/files/identity/krea2/selection.json') return json(selection);
    if (path.startsWith('/jobs/')) return new Response(new Blob(['png']));
    if (path.startsWith('/packs/aaa/files/refs/refs.json?')) return json({});
    return json({ detail: '없음' }, 404);
  });
  vi.stubGlobal('fetch', fetcher); api = createApi(() => 'token', () => {});
});
afterEach(() => { vi.unstubAllGlobals(); });

const page = () => render(<Theme theme={neutralTheme} mode="light"><Visual pack={pack} submit={submit} openEditor={() => {}} /></Theme>);

it('정본이 확정이면 고른 작풍으로 레퍼런스 뽑기를 접수한다', async () => {
  pack.stages.S2 = '진행 중';
  const view = page();
  const draw = await screen.findByRole('button', { name: '레퍼런스 뽑기' });
  await screen.findByRole('combobox', { name: '작풍' });
  expect(draw).toHaveAttribute('aria-disabled', 'true');
  pack = { ...pack, stages: { ...pack.stages, S2: '확정' } };
  view.rerender(<Theme theme={neutralTheme} mode="light"><Visual pack={pack} submit={submit} openEditor={() => {}} /></Theme>);
  await userEvent.click(screen.getByRole('button', { name: '레퍼런스 뽑기' }));
  expect(submit).toHaveBeenCalledWith('factory.screen', { pack: 'aaa', style: 'krea2' });
  expect(screen.getByText('학습할 수 없음: 레퍼런스(S3)가 확정이어야 합니다')).toBeInTheDocument();
});

it('고른 레퍼런스를 보여 주고 빼기는 확인 뒤 refs.json을 원래 기준으로 고쳐 쓴다', async () => {
  pack.stages.S3 = '확정';
  pack.files['refs/refs.json'] = { sha256: 'base-sha', mode: 'auto', edited: false };
  page();
  expect(await screen.findByText(/2번째 뽑기 · 평균 유사도 0.81 · 2장 \(얼굴 1 · 상반신 0 · 전신 1\)/)).toBeInTheDocument();
  const grid = screen.getByRole('region', { name: '고른 레퍼런스' });
  expect(within(grid).getByText('대표 얼굴')).toBeInTheDocument();
  expect(within(grid).getAllByRole('button', { name: '빼기' })).toHaveLength(1);  // 대표 얼굴은 뺄 수 없다
  await userEvent.click(within(grid).getByRole('button', { name: '빼기' }));
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '빼기' }));
  const put = fetcher.mock.calls.find(([, init]) => init?.method === 'PUT')!;
  expect(put[0]).toBe('/packs/aaa/files/refs/refs.json?mode=manual');
  const headers = new Headers(put[1]!.headers);
  expect(headers.get('X-Base-Sha256')).toBe('base-sha');
  const body = JSON.parse(new TextDecoder().decode(put[1]!.body as Uint8Array));
  expect(body.refs.map((r: { name: string }) => r.name)).toEqual(['face-00.png']);
});

it('학습 막힘 이유를 보이고, 선택이 있으면 다른 체크포인트를 pick으로 접수한다', async () => {
  pack.stages.S3 = '확정';
  pack.files['refs/refs.json'] = { sha256: 'r', mode: 'auto', edited: false };
  pack.files['identity/krea2/selection.json'] = { sha256: 's', mode: 'auto', edited: false };
  blocked = 'colab/visual.json에 학습 설정이 없습니다';
  page();
  expect(await screen.findByText('학습할 수 없음: colab/visual.json에 학습 설정이 없습니다')).toBeInTheDocument();
  expect(await screen.findByText(/쓰는 LoKr ch_x-krea2-s500.safetensors · 500스텝 · 자동 선택/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '다시 학습' })).toHaveAttribute('aria-disabled', 'true');
  const table = screen.getByRole('region', { name: '체크포인트' });
  expect(within(table).getByText('사용 중')).toBeInTheDocument();
  await userEvent.click(within(table).getByRole('button', { name: '이걸로 바꾸기' }));
  expect(submit).toHaveBeenCalledWith('factory.train_identity', { pack: 'aaa', style: 'krea2', pick: 250 });
  await act(async () => {});
});
