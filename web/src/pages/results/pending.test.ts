import { expect, it } from 'vitest';
import type { Job } from '../../jobs/types';
import { pendingTiles, resultGroups } from './pending';

const job = (id: string, params?: Job['params']): Job => ({
  id, kind: 'gen.ab', state: 'running', created_at: '2026-11-16T12:00:00', created_by: 'user', outputs: [], params,
});

it('pendingTiles: 이미지와 배열 아닌 arms는 한 칸이며 빈 arms에는 칸이 없다', () => {
  const image = { ...job('image', { arms: ['a', 'b'] }), kind: 'gen.image' };
  expect(pendingTiles([image]).map(tile => tile.key)).toEqual(['image:-']);
  for (const arms of [undefined, null, 'a', 4, {}]) {
    expect(pendingTiles([job('ab', { arms })])).toEqual([{ key: 'ab:-', job: job('ab', { arms }) }]);
  }
  expect(pendingTiles([job('empty', { arms: [] })])).toEqual([]);
});

it('pendingTiles: 결과의 arm 순번으로 남은 값만 고르고 원본은 바꾸지 않는다', () => {
  const ab = { ...job('ab', { axis: 'seed', arms: [0, false, '', 'last'] }), outputs: [
    { name: 'first.png', arm: 0 }, { name: 'same-arm.png', arm: 0 },
    { name: 'last.mp4', arm: 3 }, { name: 'no-arm.png' },
  ] };
  const before = JSON.stringify(ab);
  expect(pendingTiles([ab]).map(({ key, arm, value }) => ({ key, arm, value }))).toEqual([
    { key: 'ab:1', arm: 1, value: false }, { key: 'ab:2', arm: 2, value: '' },
  ]);
  expect(JSON.stringify(ab)).toBe(before);
  expect(pendingTiles([{ ...ab, outputs: [0, 1, 2, 3].map(arm => ({ name: `${arm}.png`, arm })) }])).toEqual([]);
});

it('resultGroups: 칸은 작업 최신순이며 결과가 없는 날짜와 더 보기 경계 밖 날짜도 만든다', () => {
  const old = { ...job('old'), created_at: '2026-11-14T12:00:00' };
  const first = { ...job('first'), created_at: '2026-11-16T10:00:00' };
  const latest = { ...job('latest'), created_at: '2026-11-16T14:00:00' };
  const pending = pendingTiles([first, old, latest]);
  const output = { job: job('output'), out: { name: 'output.png' } };
  const groups = resultGroups([output], pending);
  expect(groups.map(group => group.day)).toEqual(['2026-11-16', '2026-11-14']);
  expect(groups[0].pending.map(tile => tile.job.id)).toEqual(['latest', 'first']);
  expect(groups[0].items).toEqual([output]);
  expect(groups[1].items).toEqual([]);
  expect(resultGroups([], pending).map(group => group.day)).toEqual(['2026-11-16', '2026-11-14']);
});
