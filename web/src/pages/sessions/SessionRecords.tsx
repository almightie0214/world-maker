import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { Table, TableBody, TableCell, TableHeader, TableHeaderCell, TableRow } from '@astryxdesign/core/Table';
import { Card } from '@astryxdesign/core/Card';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { Text } from '@astryxdesign/core/Text';
import { Timestamp } from '@astryxdesign/core/Timestamp';
import { VStack } from '@astryxdesign/core/VStack';
import { readResource, useCore, useResource } from '../../core';
import { JobActions } from '../../jobs/JobActions';
import { JobLog } from '../../jobs/JobLog';
import { jobStepLabel, type Job } from '../../jobs/types';
import { Empty, Failure, Loading } from '../../ui/status';
import { message, type Session } from './types';
import { useMinuteClock } from '../../core/clock';
import type { useSessions } from './useSessions';

const hm = (time: string) => new Date(time).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
const hhmm = (time: string) => new Date(time).toLocaleString([], { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
const minutes = (a: string, b: string | number) => Math.max(0, Math.round((new Date(b).getTime() - Date.parse(a)) / 60000));
const kinds = ['session.start', 'session.change_models', 'session.stop'];

function SessionJobs({ session }: { session: Session }) {
  const { api, events } = useCore();
  const instance = useId();
  const [eventError, setEventError] = useState<string>();
  const load = useCallback(async () => {
    const base = `/jobs?session_id=${encodeURIComponent(session.id)}&kind=session.start&kind=session.change_models&kind=session.stop`;
    const jobs = await Promise.all([false, true].map(archived => api<Job[]>(`${base}&archived=${archived}&limit=1000`)));
    return jobs.flat().sort((a, b) => a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id));
  }, [api, session.id]);
  const resource = useResource(`session-record:${session.id}`, load, [], events);
  const known = useRef<Job[]>([]);
  known.current = resource.data ?? [];
  useEffect(() => { setEventError(undefined); }, [resource.data]);
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    const off = events.on('job', event => {
      if (event.type !== 'job' || !event.id) return;
      if (known.current.some(job => job.id === event.id)) return resource.refresh();
      // job 이벤트에는 id만 있으므로 새 작업은 상세에서 소속과 종류를 확인한다.
      return readResource(`${instance}:session-record-event:${event.id}`, async () => {
        if (!active) return;
        try {
          const job = await api<Job>(`/jobs/${encodeURIComponent(event.id!)}`, { signal: controller.signal });
          if (active && job.session_id === session.id && kinds.includes(job.kind)) await resource.refresh();
        } catch (cause) { if (active) setEventError(message(cause)); }
      });
    });
    return () => { active = false; controller.abort(); off(); };
  // eslint-disable-next-line react-hooks/exhaustive-deps -- only resource.refresh is used; resource itself changes every render.
  }, [api, events, instance, session.id, resource.refresh]);
  const error = resource.error?.message || eventError;
  return <VStack gap={3}>
    {resource.loading && !resource.data && <Loading label="세션 작업 불러오는 중…" />}
    {error && <Failure message={error} onRetry={() => { setEventError(undefined); void resource.refresh(); }} />}
    {resource.data?.map(job => <Card key={job.id} role="article" aria-label={`${job.kind} ${job.id}`}>
      <VStack gap={3}>
        <HStack gap={3} wrap="wrap">
          <Timestamp value={job.created_at} format="date_time" {...{ dateTime: job.created_at }} />
          <Text>{jobStepLabel(job, session)}</Text>
          <JobActions job={job} />
        </HStack>
        {job.gate?.reason && job.state === 'awaiting_confirm' && <Text>게이트: {job.gate.reason}</Text>}
        {job.error && <Failure message={job.error} />}
        <JobLog id={job.id} />
      </VStack>
    </Card>)}
    {resource.data?.length === 0 && <Empty title="세션 작업 없음" />}
  </VStack>;
}

export function SessionRecords({ data, actions }: { data: Pick<ReturnType<typeof useSessions>, 'sessions' | 'archived' | 'billing' | 'loading' | 'loaded' | 'errors'>; actions?: ReactNode }) {
  const [archived, setArchived] = useState(false);
  const sessions = [...data.sessions, ...(archived ? data.archived : [])].sort((a, b) => b.created_at.localeCompare(a.created_at));
  const now = useMinuteClock(sessions.filter(session => session.state === 'active').map(session => session.created_at));
  return <section aria-labelledby="session-records-title" style={{ minWidth: 0 }}>
    <VStack gap={4}>
      <HStack gap={3} justify="between" align="center" wrap="wrap">
        <Heading level={2} id="session-records-title">기록</Heading>
        <HStack gap={3} align="center" wrap="wrap">{actions}<CheckboxInput label="보관된 것도" value={archived} onChange={setArchived} /></HStack>
      </HStack>
      {data.errors.map((error, i) => <Failure key={i} message={error!.message} />)}
      {data.loading && !data.loaded && <Loading label="세션 기록 불러오는 중…" />}
      {data.loaded && !sessions.length && <Empty title="세션 기록 없음" />}
      {!!sessions.length && <Card>
        <Table aria-label="세션 기록">
          <TableHeader><TableRow>
            {['세션', 'GPU', '시간', '쓴 CU', '끝 상태'].map(label => <TableHeaderCell key={label}>{label}</TableHeaderCell>)}
          </TableRow></TableHeader>
          <TableBody>{sessions.map(session => <SessionRecord key={session.id} session={session} now={now} billing={data.billing} />)}</TableBody>
        </Table>
      </Card>}
    </VStack>
  </section>;
}

function SessionRecord({ session, now, billing }: { session: Session; now: number; billing: ReturnType<typeof useSessions>['billing'] }) {
  const [open, setOpen] = useState(false);
  const end = session.cu_end ?? (session.state === 'active' && billing?.ok ? billing.balance : null);
  const time = session.stopped_at ? `${hhmm(session.created_at)} → ${hm(session.stopped_at)} · ${minutes(session.created_at, session.stopped_at)}분`
    : `${hhmm(session.created_at)} · ${minutes(session.created_at, now)}분째`;
  const cu = session.cu_start != null && end != null ? `${Math.max(0, session.cu_start - end).toFixed(1)} CU${session.state === 'active' ? ' 사용 중' : ' 사용'}` : '';
  return <>
    <TableRow>
      <TableCell><Button label={session.name} aria-expanded={open} aria-controls={`session-jobs-${session.id}`} variant="ghost" onClick={() => setOpen(!open)} /></TableCell>
      <TableCell>{session.gpu || 'GPU ?'}</TableCell>
      <TableCell>{time}</TableCell>
      <TableCell>{cu || '확인 불가'}</TableCell>
      <TableCell><Badge variant={session.state === 'active' ? 'info' : session.state === 'stopped' ? 'neutral' : 'warning'}
        label={`${session.state === 'active' ? '켜짐' : session.state === 'stopped' ? '종료' : session.state}${session.archived ? ' · 보관됨' : ''}`} /></TableCell>
    </TableRow>
    {open && <TableRow><TableCell colSpan={5}><VStack id={`session-jobs-${session.id}`} gap={3} padding={3}>
      <SessionJobs session={session} />
    </VStack></TableCell></TableRow>}
  </>;
}
