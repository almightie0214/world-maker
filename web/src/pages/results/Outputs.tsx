import { useCallback, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { SegmentedControl, SegmentedControlItem } from '@astryxdesign/core/SegmentedControl';
import { useCore, useResource } from '../../core';
import { OutputTile, OutputSelectionScope, OutputSelectionBar, outputKey, outputItem, VIDEO, disconnected } from '../../outputs';
import { useGenWork } from '../../jobs/useGenWork';
import { JobActions } from '../../jobs/JobActions';
import { JobLog } from '../../jobs/JobLog';
import { jobStepLabel, text } from '../../jobs/types';
import { fillFormFrom } from '../media/generate/genForm';
import { loadGallery } from './gallery';
import { pendingTiles, resultGroups } from './pending';
import PendingTile from './PendingTile';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { Text } from '@astryxdesign/core/Text';
import { Timestamp } from '@astryxdesign/core/Timestamp';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Empty, Failure, Loading } from '../../ui/status';
import { PageHeader } from '../../ui/PageHeader';

const PAGE = 48;
export default function Outputs() {
  const { api, events } = useCore();
  const load = useCallback(() => loadGallery(api), [api]);
  const { data, error, loading, refresh } = useResource('gallery', load, ['job'], events);
  const loadTrash = useCallback(() => api<unknown[]>('/trash'), [api]);
  const trash = useResource('trash-count', loadTrash, ['job'], events);
  const [kind, setKind] = useState('all');
  const [shown, setShown] = useState(PAGE);
  const items = (data ?? []).filter(item => kind === 'all' || (kind === 'video') === VIDEO.test(item.out.name));
  const work = useGenWork();
  const groups = resultGroups(items.slice(0, shown), []);
  const pending = kind === 'all' ? pendingTiles(work.open) : [];
  return <VStack as="section" gap={4} aria-label="결과">
    <PageHeader title="결과" actions={<HStack gap={4} align="center" wrap="wrap">
      <SegmentedControl label="종류" value={kind} onChange={value => { setKind(value); setShown(PAGE); }}>
        <SegmentedControlItem value="all" label="전체" />
        <SegmentedControlItem value="image" label="그림" />
        <SegmentedControlItem value="video" label="영상" />
      </SegmentedControl>
      <Text>{items.length}개</Text>
      <Button label={`휴지통 ${trash.data?.length ?? 0}`} onClick={() => { window.location.hash = '#/results/trash'; }} />
    </HStack>} />
    {trash.error && <Failure message={`휴지통 개수 읽기 실패: ${trash.error.message}`} onRetry={() => { void trash.refresh(); }} />}
    {work.error && <Failure message={`작업 읽기 실패: ${work.error.message}`} onRetry={() => { void work.refresh(); }} />}
    {!!work.failed.length && <VStack as="section" gap={2} aria-label="실패한 작업">
      <Heading level={2}>{endedLabel(work.failed)}{work.capped.failed ? ' 이상' : ''}</Heading>
      {work.failed.map(job => <Card key={job.id} role="article" aria-label={`${job.kind} ${job.id}`}>
        <VStack gap={2}>
          <HStack gap={2} align="center" wrap="wrap">
            <Text>{jobStepLabel(job)}</Text>
            <Text>{text(job.conditions?.values?.prompt ?? job.conditions?.fixed?.prompt ?? job.params?.prompt ?? (job.params?.fixed as Record<string, unknown> | undefined)?.prompt).slice(0, 160)}</Text>
            {job.error && <Failure compact message={job.error} />}
            <Timestamp value={job.created_at} format="date_time" {...{ dateTime: job.created_at }} />
            <JobActions job={job} />
            {job.conditions && <Button size="sm" variant="ghost" label="조건 복제" onClick={() => fillFormFrom(job)} />}
            <JobLog id={job.id} />
          </HStack>
        </VStack>
      </Card>)}
    </VStack>}
    {!!pending.length && <VStack as="section" gap={3} aria-label="진행 중">
      <Heading level={2}>진행 중 {work.open.length}개{work.capped.open ? ' 이상' : ''}</Heading>
      <Grid columns={{ minWidth: 200, repeat: 'fill' }} gap={4}>
        {pending.map(item => <PendingTile key={item.key} item={item} />)}
      </Grid>
    </VStack>}
    {loading && <Loading label="읽는 중…" />}
    {!loading && !error && !items.length && <Empty title="아직 없습니다" headingLevel={2} />}
    {error && <Failure message={`읽기 실패: ${error.message}`} onRetry={() => { void refresh(); }} />}
    <OutputSelectionScope key={kind} scope="gallery" items={items}>
      <VStack gap={4} aria-label="작업물 목록">
        {groups.map(({ day, items: group }) => <VStack as="section" key={day} aria-label={day} gap={4}>
          <Heading level={3}>{day}</Heading>
          <VStack className="wm-output-masonry">
            {group.map(item => <OutputTile key={outputKey(outputItem(item))} item={item} items={items} scope="gallery" />)}
          </VStack>
        </VStack>)}
      </VStack>
      {items.length > shown && <Button label="더 보기" onClick={() => setShown(previous => previous + PAGE)} />}
      <OutputSelectionBar scope="gallery" />
    </OutputSelectionScope>
  </VStack>;
}

// 연결 해제는 작업 실패가 아니다 — 같은 목록(다시 넣기)에 두되 따로 센다.
function endedLabel(jobs: Parameters<typeof disconnected>[0][]) {
  const lost = jobs.filter(disconnected).length, failed = jobs.length - lost;
  return [failed ? `실패 ${failed}개` : '', lost ? `Colab 연결 해제 ${lost}개` : ''].filter(Boolean).join(' · ');
}
