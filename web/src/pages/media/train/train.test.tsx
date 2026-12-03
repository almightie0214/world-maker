import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { createApi, EventHub, type Api } from '../../../core';
import Train from './Train';

let api: Api;
let hub: EventHub;
const toast = vi.fn();
vi.mock('../../../core', async original => ({ ...await original<typeof import('../../../core')>(), useCore: () => ({ api, events: hub, toast, role: 'user' }) }));
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
let fetcher: ReturnType<typeof vi.fn<(path: string, init?: RequestInit) => Promise<Response>>>;

const item = (n: number, caption = `pose ${n}`) => ({ ref: `input:${String(n).padStart(64, '0')}`, caption });
let dataset: Record<string, unknown>;
const body = (path: string, method: string) => JSON.parse(fetcher.mock.calls.filter(([p, o]) => p === path && o?.method === method).at(-1)![1]!.body as string);

beforeEach(() => {
  hub = new EventHub(); toast.mockClear();
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} }));
  dataset = { id: 'dataset_1', name: '세라 얼굴', purpose: 'identity', style: 'krea2', trigger: 'sera_wm', revision: 3,
    version: 'abc', captioned: 3, updated_at: '2026-11-28T00:00:00Z', items: [item(1), item(2, ''), item(3), item(4)],
    runs: [{ job: 'train-1', session_id: 's1', step: 500, lora: 'sera_wm-1-s500.safetensors', by: 'auto', steps: 750, style: 'krea2', trigger: 'sera_wm',
      checkpoints: [{ step: 250, score: null, sha256: 'a', samples: ['sample-250-0.jpg'] }, { step: 500, score: null, sha256: 'b', samples: [] },
        { step: 750, score: null, sha256: 'c', samples: [], local: false }] }] };
  fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    if (path === '/datasets') return json([{ ...dataset, items: undefined, count: 4 }]);
    if (path === '/datasets/dataset_1' && init?.method === 'PUT') {
      const next = JSON.parse(init.body as string);
      dataset = { ...dataset, items: next.items, revision: 4 };
      return json(dataset);
    }
    if (path === '/datasets/dataset_1') return json(dataset);
    if (path === '/visual/profile') return json({ default_style: 'krea2', styles: { krea2: { workflow: 'krea-txt2img', lora_param: 'lokr', steps: 3000, train_blocked: null } } });
    if (path === '/prompt-models') return json([{ name: 'gemini', judge: true }, { name: 'qwen', judge: false }]);
    if (path === '/jobs' && init?.method === 'POST') return json({ id: 'job-9' }, 202);
    if (path.startsWith('/inputs/') || path.includes('/outputs/')) return new Response(new Blob(['png']));
    return json({ detail: '없음' }, 404);
  });
  vi.stubGlobal('fetch', fetcher); api = createApi(() => 'token', () => {});
});
afterEach(() => { vi.unstubAllGlobals(); });

it('학습: 캡션 고치기는 revision과 함께 저장하고, 빈 캡션 채우기·5장 미만 학습 막기·체크포인트 바꾸기를 한다', async () => {
  render(<Theme theme={neutralTheme} mode="light"><Train /></Theme>);
  const images = within(await screen.findByRole('region', { name: '그림과 캡션' }));
  expect(await images.findAllByRole('textbox')).toHaveLength(4);
  // 4장이라 학습은 막히고, 빈 캡션 1개를 채우는 버튼이 있다.
  const training = within(screen.getByRole('region', { name: '학습' }));
  expect(training.getByRole('button', { name: '다시 학습' })).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(screen.getByRole('button', { name: '빈 캡션 1개 채우기' }));
  await waitFor(() => expect(body('/jobs', 'POST')).toEqual({ kind: 'dataset.caption', params: { dataset: 'dataset_1', model: 'gemini' } }));
  // 캡션을 직접 쓰면 저장 버튼이 생기고 revision을 함께 보낸다.
  fireEvent.change(images.getByRole('textbox', { name: '캡션 2' }), { target: { value: 'side view' } });
  fireEvent.click(images.getByRole('button', { name: '고친 내용 저장' }));
  await waitFor(() => expect(body('/datasets/dataset_1', 'PUT').base_revision).toBe(3));
  expect(body('/datasets/dataset_1', 'PUT').items[1]).toEqual({ ref: item(2).ref, caption: 'side view' });
  // 다른 체크포인트를 고르면 학습 없이 설치하는 pick을 접수한다.
  fireEvent.click(training.getByRole('button', { name: '250스텝으로 바꾸기' }));
  await waitFor(() => expect(body('/jobs', 'POST')).toEqual({ kind: 'dataset.train', params: { dataset: 'dataset_1', run: 'train-1', pick: 250 } }));
  expect(training.getByRole('button', { name: '이 LoRA로 그림 만들기' })).toBeVisible();
  // 받지 않은 체크포인트는 바꾸기 대신 골라서 학습한 세션으로 받는다.
  expect(training.queryByRole('button', { name: '750스텝으로 바꾸기' })).toBeNull();
  expect(training.getByRole('button', { name: '고른 0개 받기' })).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(training.getByRole('checkbox', { name: '750스텝 받기 고르기' }));
  fireEvent.click(training.getByRole('button', { name: '고른 1개 받기' }));
  await waitFor(() => expect(body('/jobs', 'POST')).toEqual({ kind: 'dataset.train', params: { dataset: 'dataset_1', run: 'train-1', fetch: [750], session_id: 's1' } }));
});
