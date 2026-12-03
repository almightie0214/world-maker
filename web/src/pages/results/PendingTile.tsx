import { useState } from 'react';
import { Spinner } from '@astryxdesign/core/Spinner';
import { Text } from '@astryxdesign/core/Text';
import { Timestamp } from '@astryxdesign/core/Timestamp';
import { VStack } from '@astryxdesign/core/Stack';
import { JobActions } from '../../jobs/JobActions';
import { JobLog } from '../../jobs/JobLog';
import { jobLabel, jobStepLabel, text } from '../../jobs/types';
import type { PendingItem } from './pending';

export default function PendingTile({ item }: { item: PendingItem }) {
  const [open, setOpen] = useState(false);
  const { job, arm, value } = item;
  return <figure className="wm-output-tile" aria-label={`${job.kind} ${job.id}`}>
    <div className="wm-output-square">
      <button type="button" className="wm-output-open" aria-label={`${jobLabel(job)} 로그 보기`}
        aria-expanded={open} onClick={() => setOpen(previous => !previous)}>
        <VStack gap={2} align="center" justify="center" height="100%" padding={2} isScrollable>
          <Spinner label="그리는 중" />
          <Text>{jobStepLabel(job)}</Text>
        </VStack>
      </button>
    </div>
    <figcaption>
      <VStack gap={1} paddingBlock={2}>
        <Text weight="bold">{jobLabel(job)}</Text>
        <Text>{text(job.conditions?.values?.prompt ?? job.conditions?.fixed?.prompt ?? job.params?.prompt ?? (job.params?.fixed as Record<string, unknown> | undefined)?.prompt).slice(0, 160)}</Text>
        {arm != null && <Text>{text(job.params?.axis)}={text(value)}</Text>}
        <Timestamp value={job.created_at} format="date_time" {...{ dateTime: job.created_at }} />
        <JobActions job={job} placement="start" />
      </VStack>
    </figcaption>
    <JobLog id={job.id} open={open} onOpenChange={setOpen} />
  </figure>;
}
