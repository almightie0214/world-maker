import { useCallback, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { SegmentedControl, SegmentedControlItem } from '@astryxdesign/core/SegmentedControl';
import { useCore, useResource } from '../../core';
import { canEditOutputs, OutputTile, OutputSelectionScope, OutputSelectionBar, useOutputs,
  outputKey, outputItem, VIDEO, type Output, type OutputJob } from '../../outputs';
import { DangerConfirm } from '../../ui/danger';
import { loadGallery } from './gallery';
import { Text } from '@astryxdesign/core/Text';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Empty, Failure, Loading } from '../../ui/status';
import { PageHeader } from '../../ui/PageHeader';

type TrashEntry = { job: OutputJob; output: Output };
export default function Trash() {
  const { api, events, role, toast } = useCore();
  const outputs = useOutputs();
  const load = useCallback(() => api<TrashEntry[]>('/trash'), [api]);
  const { data, error, loading, refresh } = useResource('trash', load, ['job'], events);
  const [emptyCount, setEmptyCount] = useState<number>();
  const [kind, setKind] = useState('all');
  const allItems = (data ?? []).map(({ job, output: out }) => ({ job, out }));
  const items = allItems.filter(item => kind === 'all' || (kind === 'video') === VIDEO.test(item.out.name));
  const empty = async () => {
    try {
      const result = await api<{ deleted: number }>('/trash/empty', { method: 'POST' });
      toast(`영구 삭제했습니다 (${result.deleted}개)`);
    } finally {
      // 일부만 지워진 실패도 서버 상태(purging 포함)를 다시 읽는다.
      // 작업물 보기는 지금 숨겨져 있어도 읽고, 재진입 때 다시 최신 목록을 받는다.
      await Promise.all([refresh(), loadGallery(api).catch(cause => toast(`읽기 실패: ${cause.message}`))]);
    }
  };
  return <VStack as="section" gap={4} aria-label="휴지통">
    <PageHeader title="휴지통" actions={<HStack gap={4} align="center" wrap="wrap">
      <SegmentedControl label="종류" value={kind} onChange={setKind}>
        <SegmentedControlItem value="all" label="전체" />
        <SegmentedControlItem value="image" label="그림" />
        <SegmentedControlItem value="video" label="영상" />
      </SegmentedControl>
      <Text>{items.length}개</Text>
      <Button label="결과로" onClick={() => { window.location.hash = '#/results/outputs'; }} />
      <HStack minHeight={44}>
        {canEditOutputs(role) && <Button label="휴지통 비우기" variant="destructive"
          isDisabled={outputs.busy || emptyCount !== undefined || !allItems.length}
          onClick={() => setEmptyCount(allItems.length)} />}
      </HStack>
    </HStack>} />
    {loading && <Loading label="읽는 중…" />}
    {error ? <Failure message={`읽기 실패: ${error.message} — 탭을 다시 열면 재시도합니다.`} onRetry={() => { void refresh(); }} />
      : !loading && !items.length && <Empty title="휴지통이 비어 있습니다" headingLevel={2} />}
    <OutputSelectionScope key={kind} scope="trash" items={items} restore>
      <VStack className="wm-output-masonry" aria-label="휴지통 목록">
        {items.map(item => <OutputTile key={outputKey(outputItem(item))} item={item} items={items} scope="trash" restore blocked={emptyCount !== undefined} />)}
      </VStack>
      <OutputSelectionBar scope="trash" />
    </OutputSelectionScope>
    <DangerConfirm isOpen={emptyCount !== undefined} title="휴지통을 비울까요?"
      description={`휴지통의 ${emptyCount ?? 0}개를 영구 삭제합니다. 되돌릴 수 없습니다.`}
      actionLabel="휴지통 비우기" onOpenChange={open => { if (!open) setEmptyCount(undefined); }} onConfirm={empty} />
  </VStack>;
}
