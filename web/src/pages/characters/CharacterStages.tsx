import { Grid } from '@astryxdesign/core/Grid';
import { ProgressBar } from '@astryxdesign/core/ProgressBar';
import { Stepper, Step } from '@astryxdesign/core/Stepper';
import { Text } from '@astryxdesign/core/Text';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Badge } from '@astryxdesign/core/Badge';
import { locked, openRun, type PipelineRow } from './pipeline/model';
import type { PackSummary } from './factory/factoryState';

const stages = [['S1', '컨셉'], ['S2', '정본'], ['S3', '레퍼런스'], ['S4', '정체성'], ['S5', '데이터'], ['bake', '학습']] as const;
const runStage: Record<string, number> = { concept: 0, canon: 1, screen: 2, identity: 3, coverage: 4, items: 4, eval: 4, audit: 4,
  repair: 4, 'bake-wait': 5, bake: 5 };

/** 확정·재실행 필요는 팩의 계산 결과를, 진행 중은 지금 실행의 공개 단계를 쓴다. */
export function CharacterStages({ row, pack, variant = 'card' }: { row: PipelineRow; pack?: PackSummary; variant?: 'card' | 'detail' | 'progress' }) {
  const detail = variant !== 'card';
  const active = openRun(row.run) && row.run?.state === 'running' ? runStage[row.run.step ?? '']
    : row.open_bake ? 5 : undefined;
  const items = stages.map(([id, label], index) => {
    const state = index === active ? '진행 중' : id === 'bake'
      ? row.bake ? row.bake.verified && row.bake.pass === true ? '통과' : '미통과' : '없음'
      : pack?.stages[id] ?? (row.pack ? '확인 중' : '미시작');
    const reached = row.run?.through === 'bake' ? row.bake?.verified === true && row.bake.pass === true : row.character === 'ready';
    // 열린 실행·학습이 있으면 과거 실행의 실패가 현재 진행 상태를 덮지 않는다.
    const failed = !locked(row) && row.run?.state === 'failed' && !reached && runStage[row.run.stop?.at ?? row.run.step ?? ''] === index;
    const text = detail && failed ? '실패' : detail && state === '미시작' ? '아직' : state;
    const tone = text === '실패' || text === '미통과' ? 'error' as const
      : state === '재실행 필요' ? 'warning' as const
        : state === '확정' || state === '통과' ? 'success' as const
          : state === '진행 중' ? 'accent' as const : undefined;
    return { label, text, tone, done: state === '확정' || state === '통과' };
  });
  if (variant === 'progress') return <VStack gap={3} aria-label="실행 단계">
    {items.map(item => <HStack key={item.label} gap={3} align="center" justify="between">
      <Text>{item.label}</Text><Badge label={item.text} variant={item.tone === 'accent' ? 'info' : item.tone ?? 'neutral'} />
    </HStack>)}
  </VStack>;
  const next = items.findIndex(item => !item.done);
  if (detail) return <Stepper label="캐릭터 단계" activeStep={active ?? (next === -1 ? items.length : next)}
    density="compact" indicatorPosition="on-track" horizontalOptions={{ minimumStepWidth: 60, collapsedVariant: 'withLabel' }}>
    {items.map((item, index) => <Step key={item.label} step={index} label={item.label}
      description={`${item.label} ${item.text}`} status={item.tone} />)}
  </Stepper>;
  return <Grid columns={stages.length} gap={2} aria-label="캐릭터 단계">
    {items.map(item => <VStack key={item.label} gap={1} style={{ minWidth: 0 }}>
      <ProgressBar label={`${item.label} ${item.text}`} isLabelHidden value={item.done || item.tone === 'warning' ? 100 : 0}
        isIndeterminate={item.text === '진행 중'} variant={item.tone} />
      <Text size="sm" color="secondary">{item.label}</Text>
    </VStack>)}
  </Grid>;
}
