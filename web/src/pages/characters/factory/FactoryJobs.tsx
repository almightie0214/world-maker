import { useCallback, useRef, useState, useSyncExternalStore } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { useCore } from '../../../core';
import { JobLog } from '../../../jobs/JobLog';
import { OPEN, jobStepLabel, type Job } from '../../../jobs/types';
import { DangerConfirm } from '../../../ui/danger/DangerConfirm';
import type { OpenEditor } from './PackEditor';
import { Generate } from './jobs/Generate';
import { Kiln, type JobPack } from './jobs/Kiln';
import { Visual } from './jobs/Visual';
import { JobOutputs } from './jobs/Outputs';
import { useHistory, type FactoryJob } from './jobs/history';
import { Heading } from '@astryxdesign/core/Heading';
import { Text } from '@astryxdesign/core/Text';
import { HStack } from '@astryxdesign/core/HStack';
import { VStack } from '@astryxdesign/core/VStack';
import { Timestamp } from '@astryxdesign/core/Timestamp';
import { Empty, Failure } from '../../../ui/status';

const str = (value: unknown) => value == null ? '' : typeof value === 'string' ? value : JSON.stringify(value);
export function JobCard({ job, show, submit }: { job: FactoryJob; show: () => void; submit: (kind: string, params: Record<string, unknown>) => Promise<void> }) {
  const { api, events, role } = useCore();
  const [cancel, setCancel] = useState(false);
  const archiving = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const retry = async () => {
    if (busy) return;
    setBusy(true); setError(undefined);
    try { await submit('kiln.bake', job.params); } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  };
  const archive = async () => {
    if (busy || archiving.current) return;
    archiving.current = true; setBusy(true); setError(undefined);
    try {
      await api(`/jobs/${encodeURIComponent(job.id)}/archive?archived=true`, { method: 'POST' });
      events.emit({ type: 'job', id: job.id });
    } catch (reason) { setError((reason as Error).message); }
    finally { archiving.current = false; setBusy(false); }
  };
  const canCancel = (role === 'user' || job.kind === 'kiln.bake') && ['queued', 'running', 'awaiting_confirm'].includes(job.state);
  return <Card data-job={job.id}><VStack gap={4}>
    <HStack gap={2} wrap="wrap" align="center"><Text weight="bold">{job.kind}</Text><Badge label={jobStepLabel(job as Job)} />
      <Text>{(job.kind.startsWith('kiln.') ? [job.params.pack, job.conditions?.model, job.conditions?.gpu] : [job.params.pack, job.params.target ?? job.params.style, job.params.mode ?? job.params.pick]).filter(Boolean).map(str).join(' · ')}</Text></HStack>
    <Text>{job.id} · <Timestamp value={job.created_at} format="date_time" /></Text>
    {job.error && <Failure message={job.error} />}{error && <Failure message={error} />}
    <HStack gap={4} justify="between" wrap="wrap"><HStack gap={2} wrap="wrap"><Button label="결과·초안 보기" size="sm" onClick={show} />
      {job.kind === 'kiln.bake' && job.state === 'failed' && <Button label="같은 조건으로 다시 학습" size="sm" isDisabled={busy} onClick={() => void retry()} />}
      {!OPEN.includes(job.state) && role === 'user' && <Button label="보관" size="sm" isDisabled={busy} onClick={() => void archive()} />}
      </HStack><HStack minHeight={44} align="center">{canCancel && <Button label="취소·거절" size="sm" variant="destructive" onClick={() => setCancel(true)} />}</HStack>
    </HStack>
    <JobLog id={job.id} />
    <DangerConfirm key={job.id} isOpen={cancel && canCancel} title="작업 취소·거절" description={`${job.id} 작업을 취소·거절합니다. 되돌릴 수 없습니다.`}
      actionLabel="취소·거절" onOpenChange={setCancel} onConfirm={async () => {
        await api(`/jobs/${encodeURIComponent(job.id)}/cancel`, { method: 'POST' }); events.emit({ type: 'job', id: job.id });
      }} />
  </VStack></Card>;
}

// 감사도 생성·학습과 같이 접수가 끝날 때까지 팩별로 잠금과 오류를 소유한다.
const audits = new Map<string, { busy: boolean; error?: string }>();
const auditState = (id: string) => {
  if (!audits.has(id)) audits.set(id, { busy: false });
  return audits.get(id)!;
};
let auditRevision = 0;
const auditListeners = new Set<() => void>();
const notifyAudits = () => { auditRevision++; auditListeners.forEach(listener => listener()); };

export default function FactoryJobs({ id, section, openEditor, pack, refreshPack, refreshPacks }: {
  id: string; section: 'sources' | 'visual' | 'history' | 'training';
  openEditor: OpenEditor; pack: JobPack | null; refreshPack: () => Promise<void>; refreshPacks: () => Promise<void>;
}) {
  const { api, events, toast } = useCore();
  const selected = useRef(id); selected.current = id;
  const packChanged = useCallback((changed: string) => {
    void refreshPacks(); if (selected.current === changed) void refreshPack();
  }, [refreshPack, refreshPacks]);
  const history = useHistory(packChanged);
  const [shown, setShown] = useState<{ pack: string | null; job: FactoryJob; read: number }>();
  useSyncExternalStore(listener => { auditListeners.add(listener); return () => { auditListeners.delete(listener); }; }, () => auditRevision);
  const auditForm = auditState(id);
  const submit = async (kind: string, params: Record<string, unknown>) => {
    const job = await api<FactoryJob>('/jobs', { method: 'POST', body: { kind, params } });
    history.remember(job); toast(`접수: ${job.id}`); events.emit({ type: 'job', id: job.id });
  };
  const audit = async () => {
    if (auditForm.busy) return;
    auditForm.busy = true; auditForm.error = undefined; notifyAudits();
    try { if (!id) throw new Error('먼저 팩을 선택하세요'); await submit('factory.audit', { pack: id }); }
    catch (reason) { auditForm.error = (reason as Error).message; }
    finally { auditForm.busy = false; notifyAudits(); }
  };
  const jobs = history.jobs.filter(job => !job.archived && !!id && job.params.pack === id)
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
  return <>
    {section === 'sources' && <><Generate id={id} submit={submit} />
    <Card><VStack gap={4}><Heading level={2}>감사 실행</Heading>
      {auditForm.error && <Failure message={auditForm.error} />}
      <HStack gap={2} wrap="wrap"><Button label="감사 실행" isDisabled={auditForm.busy} onClick={() => void audit()} /></HStack>
    </VStack></Card></>}
    {section === 'training' && <Kiln id={id} pack={pack} submit={submit} />}
    {section === 'visual' && pack?.id === id && <Visual pack={pack} submit={submit} openEditor={openEditor} />}
    {section === 'history' && <Card><VStack gap={4}><Heading level={2}>생성·감사·학습 기록</Heading>
      <Text>최근 미보관 작업 최대 1000개 중 선택한 팩의 작업.</Text>
      {history.error && <Failure message={`읽기 실패: ${history.error} — 캐릭터 상세를 다시 열면 재시도합니다.`} />}
      {!jobs.length && <Empty title="표시할 공장 작업 없음" />}
      {jobs.map(job => <JobCard key={job.id} job={job} submit={submit} show={() => setShown(previous => ({ pack: id, job, read: (previous?.read ?? 0) + 1 }))} />)}
      {shown && shown.pack === id && <JobOutputs key={`${id}:${shown.job.id}:${shown.read}`} job={shown.job} openEditor={openEditor} onCreated={() => { void refreshPacks(); }} />}
    </VStack></Card>}
  </>;
}
