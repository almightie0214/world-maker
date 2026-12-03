import { useCallback } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { ClickableCard } from '@astryxdesign/core/ClickableCard';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Link } from '@astryxdesign/core/Link';
import { Spinner } from '@astryxdesign/core/Spinner';
import { Text } from '@astryxdesign/core/Text';
import { Timestamp } from '@astryxdesign/core/Timestamp';
import { useCore, useResource } from '../../../core';
import { JobActions } from '../../../jobs/JobActions';
import { useGenWork } from '../../../jobs/useGenWork';
import { jobStepLabel, text, type Job } from '../../../jobs/types';
import { useOutputs, outputItem, outputKey } from '../../../outputs';
import { usePreview, Video } from '../../../outputs/media';
import { VIDEO } from '../../../outputs/model';
import { loadGallery, type GalleryItem } from '../../results/gallery';
import { useMobile } from '../../../shell/useMobile';
import { Failure, Loading } from '../../../ui/status';
import { fillFormFrom } from './genForm';

export function RecentWork() {
  const { api, events } = useCore();
  const mobile = useMobile();
  const work = useGenWork();
  const load = useCallback(() => loadGallery(api), [api]);
  const gallery = useResource('gallery', load, ['job'], events);
  const jobs = [...work.open, ...work.failed].sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, 12);
  const results = (gallery.data ?? []).slice(0, 8).slice(0, 12 - jobs.length);
  return <Card role="complementary" aria-labelledby="recent-title" padding={3} style={{ minWidth: 0,
    display: 'flex', flexDirection: 'column', position: mobile ? 'static' : 'sticky', top: 16, maxHeight: mobile ? undefined : 'calc(100dvh - 140px)' }}>
    <VStack gap={3} style={{ minHeight: 0 }}>
      <HStack justify="between" gap={2} align="center">
        <Heading id="recent-title" level={2}>최근 작업</Heading><Link href="#/results/outputs">결과 전체 →</Link>
      </HStack>
      <VStack role="list" aria-label="최근 작업 목록" gap={2} isScrollable={!mobile} minHeight={0} tabIndex={0} style={{ minWidth: 0 }}>
        {work.error && <Failure message={`작업 현황 읽기 실패: ${work.error.message}`} onRetry={() => { void work.refresh(); }} />}
        {gallery.error && <Failure message={`최근 결과 읽기 실패: ${gallery.error.message}`} onRetry={() => { void gallery.refresh(); }} />}
        {work.loading && !jobs.length && <Loading label="최근 작업 읽는 중…" />}
        {gallery.loading && !results.length && <Loading label="최근 결과 읽는 중…" />}
        {jobs.map(job => <RecentJob key={job.id} job={job} />)}
        {results.map((item, index) => <RecentResult key={outputKey(outputItem(item))} item={item} items={results} index={index} />)}
        {!work.loading && !gallery.loading && !work.error && !gallery.error && !jobs.length && !results.length && <Text>아직 없습니다</Text>}
      </VStack>
    </VStack>
  </Card>;
}
function RecentJob({ job }: { job: Job }) {
  const values = job.params?.values as Record<string, unknown> | undefined;
  const prompt = job.conditions?.values?.prompt ?? job.conditions?.fixed?.prompt ?? values?.prompt;
  const failed = job.state === 'failed';
  return <VStack role="listitem" aria-label={`작업 ${job.id}`} gap={2} padding={2} style={{ minWidth: 0, flexShrink: 0 }}>
    <Text maxLines={1}>{text(prompt) || '프롬프트 기록 없음'}</Text>
    <HStack gap={2} align="center">{failed ? <Badge label="실패" variant="error" /> : <Spinner size="sm" aria-label="진행 중" />}
      <Text type="supporting" style={{ overflowWrap: 'anywhere' }}>{jobStepLabel(job)}</Text></HStack>
    {failed && <>
      {job.error && <Text style={{ color: 'var(--color-text-error)', overflowWrap: 'anywhere' }}>{job.error}</Text>}
      <HStack gap={2} wrap="wrap"><JobActions job={job} placement="start" />
        {job.conditions && <Button size="sm" label="조건 복제" onClick={() => fillFormFrom(job)} />}</HStack>
    </>}
  </VStack>;
}
function RecentResult({ item, items, index }: { item: GalleryItem; items: GalleryItem[]; index: number }) {
  const outputs = useOutputs();
  const preview = usePreview(item);
  const { job, out } = item;
  const prompt = job.conditions?.values?.prompt ?? job.conditions?.fixed?.prompt;
  return <VStack role="listitem" aria-label={`결과 ${out.name}`} style={{ flexShrink: 0, minWidth: 0 }}>
    <ClickableCard label={`크게 보기: ${out.name}`} padding={2} onClick={() => outputs.openViewer(items, index)}>
      <HStack gap={3} align="center" style={{ minWidth: 0 }}>
        <VStack width={52} height={52} style={{ flexShrink: 0, overflow: 'hidden', borderRadius: 'var(--radius-element)' }}>
          {VIDEO.test(out.name) ? <Video src={preview?.url} /> : <img src={preview?.url} alt={out.name} style={{ width: '100%', height: '100%', objectFit: 'cover' }} />}
        </VStack>
        <VStack gap={1} style={{ minWidth: 0 }}><Text maxLines={1}>{text(prompt) || '프롬프트 기록 없음'}</Text>
          <Text type="supporting">{job.conditions?.workflow || job.kind} · <Timestamp value={job.created_at} /></Text>
        </VStack>
      </HStack>
      {preview?.error && <Failure compact message={`미리보기 실패: ${preview.error}`} />}
    </ClickableCard>
  </VStack>;
}
