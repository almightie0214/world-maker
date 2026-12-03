import { useEffect, useId, useRef, useState } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { CodeBlock } from '@astryxdesign/core/CodeBlock';
import { HStack } from '@astryxdesign/core/HStack';
import { Banner } from '@astryxdesign/core/Banner';
import { Spinner } from '@astryxdesign/core/Spinner';
import { Grid } from '@astryxdesign/core/Grid';
import { Text } from '@astryxdesign/core/Text';
import { Timestamp } from '@astryxdesign/core/Timestamp';
import { VStack } from '@astryxdesign/core/VStack';
import { readResource, useCore } from '../../core';
import { useMinuteClock } from '../../core/clock';
import { DangerConfirm } from '../../ui/danger/DangerConfirm';
import { useMobile } from '../../shell/useMobile';
import { Failure } from '../../ui/status';
import { OPEN, message, startGpus, type StartJob } from './types';

const steps = [
  ['gpu', 'GPU 할당'], ['deliver', '준비 스크립트 전달'], ['register', '등록 대기'],
] as const;

export function StartStatus({ job, refresh }: { job?: StartJob; refresh: () => Promise<void> }) {
  if (!job || (!OPEN.includes(job.state) && (job.state !== 'failed' || job.archived || job.session_id))) return null;
  return <Status key={job.id} job={job} refresh={refresh} />;
}
function Status({ job, refresh }: { job: StartJob; refresh: () => Promise<void> }) {
  const { api, role, toast } = useCore();
  const mobile = useMobile();
  const [cancel, setCancel] = useState(false);
  const [busy, setBusy] = useState(false);
  const [logs, setLogs] = useState(false);
  const open = OPEN.includes(job.state);
  const stage = job.start_stage;
  const current = steps.findIndex(([step]) => step === stage?.step);
  const now = useMinuteClock(open ? [job.created_at, ...(stage ? [stage.since] : [])] : []);
  const elapsed = (since: string) => Math.max(0, Math.round((now - Date.parse(since)) / 60000));
  const run = async (action: string) => {
    await api(`/jobs/${job.id}/${action}`, { method: 'POST' });
    await refresh();
  };
  const safeRun = async (action: string) => {
    if (busy) return;
    setBusy(true);
    try { await run(action); } catch (cause) { toast(message(cause)); }
    finally { setBusy(false); }
  };
  if (!open) return <VStack gap={2} role="region" aria-label="마지막 시작">
    <Banner status="error" role="alert" title={<>마지막 시작 <Timestamp value={job.updated_at} format="date_time" /> — {job.error || '시작 실패'}</>}
      endContent={<HStack gap={2}>
        <Button label="로그" aria-expanded={logs} onClick={() => setLogs(!logs)} />
        {role === 'user' && <Button label="닫기" isDisabled={busy} onClick={() => { void safeRun('archive?archived=true'); }} />}
      </HStack>} />
    <StartLog id={job.id} isOpen={logs} />
  </VStack>;
  return <Card role="region" aria-label="시작 상태" style={{ minWidth: 0 }}>
    <VStack gap={3}>
      <HStack gap={3} justify="between" align="start" minHeight={44} wrap="wrap">
        <HStack gap={2} align="center" wrap="wrap">
          <Spinner aria-label="세션 여는 중" size="sm" />
          <Text weight="bold">{startGpus(job)} 세션 여는 중</Text>
          <Text>{elapsed(job.created_at)}분째 · 보통 5~15분</Text>
          {job.state === 'queued' && <Badge label="시작 대기 중" />}
          <Button label="로그" aria-expanded={logs} onClick={() => setLogs(!logs)} />
          {job.state === 'awaiting_confirm' && role === 'user' && <Button label="확인" isDisabled={busy} onClick={() => { void safeRun('confirm'); }} />}
        </HStack>
        <HStack minHeight={44}>
          <Button label={job.state === 'awaiting_confirm' ? '거절' : '취소'} variant="destructive" isDisabled={busy} onClick={() => setCancel(true)} />
        </HStack>
      </HStack>
      <Grid role="list" aria-label="세션 시작 단계" columns={mobile ? 2 : 3} gap={2}>
        {steps.map(([step, label], index) => {
          const active = index === current;
          return <VStack key={step} role="listitem" aria-current={active ? 'step' : undefined} gap={2} padding={3}
            style={{ minWidth: 0, background: 'var(--color-background-muted)', borderRadius: 8 }}>
            <Text weight="bold">{label}</Text>
            <HStack><Badge variant={active ? 'info' : index < current ? 'success' : 'neutral'}
              label={active && stage ? `${elapsed(stage.since)}분째` : index < current ? '끝남' : '남음'} /></HStack>
            {active && stage && <Text color="secondary" size="sm">{[
              stage.gpu_retries > 0 ? `GPU 할당 다시 요청 ${stage.gpu_retries}회` : '',
              stage.resends > 0 ? `다시 보냄 ${stage.resends}회` : '',
            ].filter(Boolean).join(' · ')}</Text>}
          </VStack>;
        })}
      </Grid>
      {!stage && <Text>아직 단계 기록 없음</Text>}
      <StartLog id={job.id} isOpen={logs} />
      <DangerConfirm isOpen={cancel && open} title={job.state === 'awaiting_confirm' ? '작업 거절' : '작업 취소'}
        description="세션 시작 작업을 멈춥니다. 되돌릴 수 없습니다." actionLabel={job.state === 'awaiting_confirm' ? '거절' : '작업 취소'}
        onOpenChange={setCancel} onConfirm={() => run('cancel')} />
    </VStack>
  </Card>;
}
function StartLog({ id, isOpen }: { id: string; isOpen: boolean }) {
  const { api, events } = useCore();
  const instance = useId();
  const offset = useRef(0);
  const [text, setText] = useState('');
  const [error, setError] = useState<string>();
  useEffect(() => {
    if (!isOpen) return;
    let active = true;
    const controller = new AbortController();
    const read = () => readResource(`${instance}:session-start-log:${id}`, async () => {
      if (!active) return;
      try {
        const response = await api(`/jobs/${id}/logs?offset=${offset.current}`, { raw: true, signal: controller.signal });
        const chunk = await response.text();
        if (!active) return;
        // offset은 글자 수가 아니라 서버가 반환한 UTF-8 바이트 위치다.
        offset.current = Number(response.headers.get('X-Log-Offset'));
        setText(previous => previous + chunk);
        setError(undefined);
      } catch (cause) { if (active) setError(message(cause)); }
    });
    const off = [events.on('job.log', event => { if (event.id === id) return read(); }),
      events.on('hello', read), events.on('resync', read)];
    void read();
    return () => { active = false; controller.abort(); off.forEach(unsubscribe => unsubscribe()); };
  }, [api, events, id, instance, isOpen]);
  // 닫혀도 이 컴포넌트는 남겨 증분 커서와 누적 본문을 보존한다.
  if (!isOpen) return null;
  return <VStack gap={2}>
    {error && <Failure message={error} />}
    <CodeBlock code={text} isWrapped maxHeight={240} hasCopyButton />
  </VStack>;
}
