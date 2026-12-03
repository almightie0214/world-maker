import { expect, it } from 'vitest';
import { jobStepLabel, type Job } from './types';

it.each([
  ['queued', '대기'], ['awaiting_confirm', '대기'], ['running', '진행 중'],
  ['succeeded', '완료'], ['failed', '실패'], ['cancelled', '취소됨'],
])('모델 바꾸기 단계는 접수한 묶음과 %s 상태를 표시한다', (state, label) => {
  const changing: Job = { id: 'change', kind: 'session.change_models', state, created_by: 'user',
    created_at: '2026-11-16T01:00:00Z', outputs: [], params: { bundles: ['image', 'llm'] } };
  expect(jobStepLabel(changing)).toBe(`모델 바꾸기 image, llm — ${label}`);
});

it('런타임에 닿지 못해 끝난 작업은 실패가 아니라 Colab 연결 해제로 보인다', () => {
  const gen: Job = { id: 'g', kind: 'gen.image', state: 'failed', created_by: 'user', created_at: '2026-11-28T00:00:00Z',
    outputs: [], params: { workflow: 'krea-txt2img' } };
  expect(jobStepLabel({ ...gen, error_code: 'disconnected' })).toBe('krea-txt2img Colab 연결 해제');
  expect(jobStepLabel(gen)).toBe('krea-txt2img 실패');
});
