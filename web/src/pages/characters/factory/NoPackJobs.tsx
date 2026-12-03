import { useState } from 'react';
import { Collapsible } from '@astryxdesign/core/Collapsible';
import { VStack } from '@astryxdesign/core/VStack';
import { useCore } from '../../../core';
import { Failure } from '../../../ui/status';
import { JobCard } from './FactoryJobs';
import { JobOutputs } from './jobs/Outputs';
import { useHistory, type FactoryJob } from './jobs/history';

export function NoPackJobs({ onCreated }: { onCreated: (id: string) => void }) {
  const { api, events, toast } = useCore();
  const history = useHistory(() => {});
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState<{ job: FactoryJob; read: number }>();
  const jobs = history.jobs.filter(job => !job.archived && job.kind.startsWith('factory.') && !job.params.pack)
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
  return <Collapsible trigger={`팩 없는 생성 작업 ${jobs.length}`} isOpen={open} onOpenChange={setOpen}>
    {open && <VStack gap={4}>
      {history.error && <Failure message={`읽기 실패: ${history.error} — 탭을 다시 열면 재시도합니다.`} />}
      {jobs.map(job => <JobCard key={job.id} job={job} show={() => setShown(previous => ({ job, read: (previous?.read ?? 0) + 1 }))}
        submit={async (kind, params) => {
          const submitted = await api<FactoryJob>('/jobs', { method: 'POST', body: { kind, params } });
          history.remember(submitted); toast(`접수: ${submitted.id}`); events.emit({ type: 'job', id: submitted.id });
        }} />)}
      {shown && jobs.some(job => job.id === shown.job.id) && <JobOutputs key={`${shown.job.id}:${shown.read}`} job={shown.job}
        openEditor={() => {}} onCreated={onCreated} />}
    </VStack>}
  </Collapsible>;
}
