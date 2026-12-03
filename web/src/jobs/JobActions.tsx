import { useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { useCore } from '../core';
import { DangerConfirm } from '../ui/danger';
import { OPEN, type Job } from './types';
import { HStack } from '@astryxdesign/core/HStack';
import { useJobActionLock } from './actionLock';

export function JobActions({ job, placement = 'end' }: { job: Job; placement?: 'start' | 'end' }) {
  const { api, events, role, toast } = useCore();
  const [confirming, setConfirming] = useState(false);
  const { busy, run } = useJobActionLock(api, job.id);
  const open = OPEN.includes(job.state), label = job.state === 'awaiting_confirm' ? '거절' : '취소';
  const act = (action: string) => run(async () => {
    await api(`/jobs/${encodeURIComponent(job.id)}/${action}`, { method: 'POST' });
    events.emit({ type: 'job', id: job.id });
  });
  const normal = (action: string) => { void act(action).catch(error => toast((error as Error).message)); };
  const retry = () => { void run(async () => {
    const accepted = await api<{ id: string }>('/jobs', { method: 'POST', body: { kind: job.kind, params: job.params } });
    events.emit({ type: 'job', id: accepted.id });
    if (role === 'user' && !job.archived) {
      try {
        await api(`/jobs/${encodeURIComponent(job.id)}/archive?archived=true`, { method: 'POST' });
        events.emit({ type: 'job', id: job.id });
      } catch (error) {
        toast(`새 작업은 접수됐지만 실패 작업 보관에 실패했습니다: ${(error as Error).message}`);
      }
    }
  }).catch(error => toast((error as Error).message)); };
  return <HStack gap={2} align="center" wrap="wrap" justify={placement}
    style={{ marginInlineStart: placement === 'end' ? 'auto' : 0 }}>
    {job.state === 'awaiting_confirm' && role === 'user' && <Button size="sm" label="확인" isDisabled={busy} onClick={() => normal('confirm')} />}
    {job.state === 'failed' && (job.kind === 'gen.image' || job.kind === 'gen.ab') &&
      <Button size="sm" label="다시 넣기" isDisabled={busy} onClick={retry} />}
    {!open && role === 'user' && <Button size="sm" label={job.archived ? '복원' : '보관'} isDisabled={busy}
      onClick={() => normal(`archive?archived=${!job.archived}`)} />}
    {open && <Button size="sm" label={label} variant="destructive" isDisabled={busy} onClick={() => setConfirming(true)} />}
    <DangerConfirm key={job.id} isOpen={confirming} title={`${label}할까요?`} description={`이 작업을 ${label}합니다. 되돌릴 수 없습니다.`}
      actionLabel={label === '취소' ? '작업 취소' : '거절'} onOpenChange={setConfirming} onConfirm={() => act('cancel')} />
  </HStack>;
}
