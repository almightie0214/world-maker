import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { Selector } from '@astryxdesign/core/Selector';
import { TextArea } from '@astryxdesign/core/TextArea';
import { Card } from '@astryxdesign/core/Card';
import { Code } from '@astryxdesign/core/Code';
import { Collapsible } from '@astryxdesign/core/Collapsible';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { MetadataList, MetadataListItem } from '@astryxdesign/core/MetadataList';
import { Text } from '@astryxdesign/core/Text';
import { Tooltip } from '@astryxdesign/core/Tooltip';
import { VStack } from '@astryxdesign/core/VStack';
import { useMobile } from '../../shell/Shell';
import { Failure, Loading } from '../../ui/status';
import { Popover } from '@astryxdesign/core/Popover';
import { StatusDot } from '@astryxdesign/core/StatusDot';
import { SegmentedControl, SegmentedControlItem } from '@astryxdesign/core/SegmentedControl';
import { SessionRecords } from './SessionRecords';
import { useCore } from '../../core';
import { DangerConfirm } from '../../ui/danger/DangerConfirm';
import { ChangeModels } from './ChangeModels';
import { Settings } from './Settings';
import { StartStatus } from './StartStatus';
import { OPEN, bundleStatus, message, type Session } from './types';
import { useMinuteClock } from '../../core/clock';
import type { useSessions } from './useSessions';
import { PageHeader } from '../../ui/PageHeader';

const bytes = (value?: number) => value == null ? '?' : `${(value / 2 ** 30).toFixed(1)} GiB`;
export default function Sessions({ data }: { data: ReturnType<typeof useSessions> }) {
  const { api, role, toast } = useCore();
  const mobile = useMobile();
  const active = data.sessions.filter(session => session.state === 'active');
  const now = useMinuteClock(active.map(session => session.created_at));
  const [stop, setStop] = useState<Session>();
  const [modelsFor, setModelsFor] = useState<Session>();
  const [gpu, setGpu] = useState('A100');
  const [more, setMore] = useState(false);
  const [register, setRegister] = useState(false);
  const [json, setJson] = useState('');
  const [registerError, setRegisterError] = useState<string>();
  const [pending, setPending] = useState(new Set<string>());
  const inFlight = useRef(new Set<string>());
  const alive = useRef(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const busy = (key: string) => pending.has(key);
  const perform = async (key: string, work: () => Promise<void>) => {
    if (inFlight.current.has(key)) return;
    inFlight.current.add(key); setPending(new Set(inFlight.current));
    try { await work(); } catch (cause) { if (alive.current) toast(message(cause)); }
    finally {
      inFlight.current.delete(key);
      if (alive.current) setPending(new Set(inFlight.current));
    }
  };
  const start = () => perform('start', async () => {
    const job = await api<{ id: string }>('/jobs', { method: 'POST', body: { kind: 'session.start', params: { gpu } } });
    if (!alive.current) return;
    setMore(false);
    toast(`세션 시작 접수: ${job.id} — 준비에 5~15분 걸립니다`); void data.refreshStart();
  });
  const openComfy = (session: Session) => {
    if (inFlight.current.has(session.id)) return;
    const tab = window.open('about:blank', '_blank');
    if (tab) tab.opener = null;
    void perform(session.id, async () => {
      try {
        await api(`/sessions/${session.id}/direct-use`, { method: 'POST' });
        if (!alive.current) { tab?.close(); return; }
        if (tab) tab.location.href = session.comfy_url;
        else toast('ComfyUI가 준비됐습니다 — 팝업을 허용하고 다시 누르세요');
      } catch (cause) { tab?.close(); throw cause; }
      finally { if (alive.current) void data.refreshSessions(); }
    });
  };
  const billing = data.billing;
  const opening = !!data.start && OPEN.includes(data.start.state);
  const startForm = (inline = false) => <form onSubmit={event => { event.preventDefault(); void start(); }}>
    <FormLayout>
      {inline ? <SegmentedControl label="GPU" value={gpu} onChange={setGpu} isDisabled={busy('start')}>
        {(data.models?.gpus ?? []).map(value => <SegmentedControlItem key={value} value={value} label={value} />)}
      </SegmentedControl> : <Selector label="GPU" options={data.models?.gpus ?? []} value={gpu} onChange={setGpu} isDisabled={busy('start')} />}
      <Button label="세션 시작" variant="primary" type="submit" isLoading={busy('start')} isDisabled={!data.models?.gpus.includes(gpu)} />
    </FormLayout>
  </form>;
  return <VStack gap={6} style={{ minWidth: 0 }}>
    <PageHeader title="세션" description={<>
      GPU 런타임 · 작업이 필요할 때 자동으로 열고, 쓸 일이 없으면 10분 뒤 닫습니다
      <Text as="span" style={{ display: 'block' }}>
        <Tooltip content={billing?.ok ? `colab usage · ${new Date(billing.checked_at ?? '').toLocaleTimeString()}` : billing?.error}>
          <Text as="span" tabIndex={0}>{billing?.ok ? `CU ${billing.balance.toFixed(1)} · ${billing.rate_per_hr}/hr · 런타임 ${billing.active_assignments}` : 'CU 확인 불가'}</Text>
        </Tooltip>
      </Text>
    </>} actions={<Popover label="세션 추가" isOpen={more} onOpenChange={setMore} content={more ? startForm() : null}>
      <Button label="세션 추가" />
    </Popover>} />
    <VStack as="section" gap={4} aria-labelledby="sessions-title" style={{ minWidth: 0 }}>
    <Heading level={2} id="sessions-title">지금</Heading>
    {data.errors.map((error, index) => <Failure key={index} message={error!.message} />)}
    {data.loading && !data.sessions.length && <Loading label="세션 불러오는 중…" />}
    <StartStatus job={data.start} refresh={data.refreshStart} />
    {data.loaded && !data.loading && !active.length && !opening && <Card>
      <VStack gap={3}>
        <Heading level={3}>켜진 세션 없음</Heading>
        <Text color="secondary">그림·학습을 넣으면 맞는 GPU 세션을 자동으로 엽니다. 미리 열어 두려면:</Text>
        {startForm(true)}
      </VStack>
    </Card>}
    <VStack gap={4}>
      {active.map(session => {
        const probe = session.probe ?? {};
        const reachable = session.has_sidecar ? (probe.sidecar ? true : probe.checked_at ? false : null) : probe.comfy;
        const age = Math.max(0, (now - Date.parse(session.created_at)) / 60000);
        const end = session.cu_end ?? (billing?.ok ? billing.balance : null);
        const cu = session.cu_start != null && end != null ? `${Math.max(0, session.cu_start - end).toFixed(1)} CU 사용 중` : '';
        const error = session.direct_use_error || probe.sidecar?.gpu_proc?.error;
        return <Card role="article" key={session.id} aria-label={session.name}>
          <VStack gap={4}>
            <HStack gap={2} align="center" wrap="wrap">
              <StatusDot variant={reachable == null ? 'neutral' : reachable ? 'success' : 'error'} label="세션 상태" />
              <Text weight="bold">{session.gpu || 'GPU ?'}</Text><Text>{session.name}</Text>
              <Badge variant={reachable == null ? 'neutral' : reachable ? 'success' : 'error'} label={reachable == null ? '확인 중' : reachable ? '런타임 정상' : '응답 없음'} />
              {age >= 45 && <Tooltip content="운영 규칙: 45분부터 상태 보고"><Badge tabIndex={0} variant="warning" label={`${Math.round(age)}분 경과`} /></Tooltip>}
              {session.direct_use_at && <Badge variant="warning" label={`직접 사용 중 · 유휴 ${Math.round((session.idle_stop_after ?? 0) / 60)}분 뒤 종료`} />}
            </HStack>
            <Grid columns={mobile ? 2 : 4} gap={3}>
              <SessionStat label="경과" value={`${Math.round(age)}분째`} />
              <SessionStat label="쓴 CU" value={cu || '확인 불가'} />
              <SessionStat label="요금" value={billing?.ok ? `${billing.rate_per_hr} CU/hr` : '확인 불가'} />
              {!!probe.vram_total && probe.vram_free != null && <SessionStat label="VRAM 여유" value={`${bytes(probe.vram_free)} / ${bytes(probe.vram_total)} 여유`} />}
            </Grid>
            <Text color="secondary">{data.models ? bundleStatus(session, data.models.bundles) : '모델 상태 확인 중'}</Text>
            <SessionDetails session={session} />
            {error && <Failure message={error} />}
            <SessionActions mobile={mobile} stop={<Button style={mobile ? { gridColumn: 2 } : undefined} label="세션 종료" variant="destructive" isDisabled={busy(session.id)} onClick={() => setStop(session)} />}>
              {session.has_sidecar && <Button label="모델 바꾸기" isDisabled={!data.models || busy(session.id)} onClick={() => setModelsFor(session)} />}
              {role === 'user' && <Button label="ComfyUI 열기" isDisabled={busy(session.id)} onClick={() => openComfy(session)} />}
              {role === 'user' && session.direct_use_at && <Button label="직접 사용 끝" isDisabled={busy(session.id)} onClick={() => {
                void perform(session.id, async () => {
                  try { await api(`/sessions/${session.id}/direct-use?on=false`, { method: 'POST' }); }
                  finally { if (alive.current) void data.refreshSessions(); }
                });
              }} />}
            </SessionActions>
          </VStack>
        </Card>;
      })}
    </VStack>
    </VStack>
    <SessionRecords data={{ ...data, errors: [] }} actions={role === 'user' && <Button label="지난 세션 정리" isLoading={busy('archive')}
      isDisabled={!data.sessions.some(session => session.state !== 'active')} onClick={() => {
        void perform('archive', async () => {
          for (const session of data.sessions.filter(value => value.state !== 'active')) {
            try { await api(`/sessions/${session.id}/archive`, { method: 'POST' }); }
            catch (cause) { if (alive.current) toast(message(cause)); }
          }
          if (alive.current) void data.refreshSessions();
        });
      }} />} />
    <Card>
      <VStack gap={4}>
        <Heading level={2}>설정</Heading>
        {role === 'user' && <Settings visible />}
        <Collapsible trigger="직접 등록 — Colab 노트북의 세션 JSON 붙여 넣기" isOpen={register} onOpenChange={setRegister}>
          {register && <form onSubmit={event => {
            event.preventDefault();
            void perform('register', async () => {
              setRegisterError(undefined);
              try {
                let body: unknown;
                try { body = JSON.parse(json); } catch { throw new Error('JSON 형식이 아닙니다'); }
                await api('/sessions', { method: 'POST', body });
                if (!alive.current) return;
                setJson(''); setRegister(false); toast('세션 등록됨'); void data.refreshSessions();
              } catch (cause) { if (alive.current) setRegisterError(message(cause)); }
            });
          }}>
            <FormLayout>
              <TextArea label="세션 JSON" description="Colab 노트북의 [세션 준비] 셀이 출력한 JSON 을 붙여 넣으세요." rows={7}
                value={json} onChange={value => { setJson(value); setRegisterError(undefined); }} isDisabled={busy('register')}
                aria-invalid={!!registerError} status={registerError ? { type: 'error', message: registerError } : undefined} statusVariant="detached" />
              <Button label="등록" type="submit" isLoading={busy('register')} />
            </FormLayout>
          </form>}
        </Collapsible>
      </VStack>
    </Card>
    {modelsFor && data.models && <ChangeModels key={modelsFor.id} session={modelsFor} models={data.models} close={() => setModelsFor(undefined)} refresh={data.refreshStart} />}
    {stop && <DangerConfirm key={stop.id} isOpen title="세션 종료" actionLabel="세션 종료"
      description={`${stop.name} 세션을 종료합니다. 런타임 해제와 요금 0/hr 확인까지 몇 분 걸립니다. 되돌릴 수 없습니다.`}
      onOpenChange={open => { if (!open) setStop(undefined); }} onConfirm={async () => {
        const job = await api<{ id: string }>(`/sessions/${stop.id}/stop`, { method: 'POST' });
        if (alive.current) {
          toast(`종료 작업 접수: ${job.id} — 런타임 해제와 요금 0/hr 확인까지 몇 분 걸립니다`);
          void data.refreshStart();
        }
      }} />}
  </VStack>;
}

function SessionStat({ label, value }: { label: string; value: string }) {
  return <VStack gap={1} padding={3} style={{ minWidth: 0, background: 'var(--color-background-muted)', borderRadius: 8 }}>
    <Text size="sm" color="secondary">{label}</Text>
    <Text weight="bold">{value}</Text>
  </VStack>;
}

function SessionDetails({ session }: { session: Session }) {
  const [open, setOpen] = useState(false);
  return <Collapsible trigger="자세히" isOpen={open} onOpenChange={setOpen}>
    {open && <MetadataList>
      {!session.has_sidecar && <MetadataListItem label="사이드카">사이드카 없음(원격 검증·종료 불가)</MetadataListItem>}
      <MetadataListItem label="ComfyUI 주소"><Code>{session.comfy_url}</Code></MetadataListItem>
    </MetadataList>}
  </Collapsible>;
}

function SessionActions({ mobile, children, stop }: { mobile: boolean; children: ReactNode; stop: ReactNode }) {
  const safe = <HStack gap={2} align="center" wrap="wrap" style={{ minWidth: 0 }}>{children}</HStack>;
  return mobile ? <Grid columns={2} gap={2} align="start" minHeight={44}>{safe}{stop}</Grid>
    : <HStack gap={2} justify="between" align="start" minHeight={44}>{safe}{stop}</HStack>;
}
