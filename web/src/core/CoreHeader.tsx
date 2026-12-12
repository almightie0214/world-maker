import { lazy, Suspense, useCallback, useId, useRef, useState } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { useTheme } from '@astryxdesign/core/theme';
import { Banner } from '@astryxdesign/core/Banner';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { Drawer, DrawerHeader } from '@astryxdesign/core/Drawer';
import { TabList, Tab } from '@astryxdesign/core/TabList';
import { StatusDot } from '@astryxdesign/core/StatusDot';
import { HStack } from '@astryxdesign/core/HStack';
import { VStack } from '@astryxdesign/core/VStack';
import { Text } from '@astryxdesign/core/Text';
import { Link } from '@astryxdesign/core/Link';
import { Popover } from '@astryxdesign/core/Popover';
import { Timestamp } from '@astryxdesign/core/Timestamp';
import { Failure } from '../ui/status';
import { useCore } from './Core';
import { useResource } from './resources';
import { useMinuteClock } from './clock';
import { useThemePreference } from './theme';
import { useSessionStatus } from './sessionStatus';
import { useMobile } from '../shell/useMobile';
import { DangerConfirm } from '../ui/danger/DangerConfirm';
import { useGenWork } from '../jobs/useGenWork';
import { JobActions } from '../jobs/JobActions';
import { JobLog } from '../jobs/JobLog';
import { OPEN, jobStepLabel, type Job } from '../jobs/types';
import { startGpus } from '../pages/sessions/types';
import { disconnected } from '../outputs';

// The session panel only renders inside the opened popover; load it on first open.
const SessionPanel = lazy(() => import('./SessionPanel').then(module => ({ default: module.SessionPanel })));

interface GateJob {
  id: string; kind: string; created_by: string; created_at: string;
  gate?: { reason?: string }; params?: Record<string, unknown>;
}
const text = (value: unknown): string => value == null ? '' : typeof value === 'string' ? value : JSON.stringify(value);
function jobSummary(job: { kind: string; params?: Record<string, unknown> }) {
  const p = job.params ?? {};
  const values = p.values && typeof p.values === 'object' ? p.values as Record<string, unknown> : {};
  const bits: string[] = [];
  if (p.workflow) bits.push(text(p.workflow));
  const prompt = text(values.prompt);
  if (prompt) bits.push(`“${prompt.slice(0, 80)}${prompt.length > 80 ? '…' : ''}”`);
  if (values.lokr) bits.push(`LoKr ${text(values.lokr)}${values.lokr_strength != null ? ` @${text(values.lokr_strength)}` : ''}`);
  if (job.kind === 'gen.ab') bits.push(`축 ${text(p.axis)}: ${Array.isArray(p.arms) ? p.arms.map(text).join(' / ') : text(p.arms)}`);
  if (job.kind === 'session.stop') bits.push(`세션 ${text(p.session_id)}`);
  if (job.kind.startsWith('factory.')) bits.push(...[p.pack, p.target, p.mode].filter(Boolean).map(text));
  return bits.join(' · ');
}
const STAGES = { gpu: 'GPU 할당', deliver: '준비 스크립트 전달', register: '등록 대기' };
const count = (n: number) => n >= 1000 ? '1000개 이상' : `${n}개`;
function HeaderIcon({ path }: { path: string }) {
  return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><path d={path} /></svg>;
}

export function CoreHeader() {
  const { api, events, role, build, hidden, setHidden, toast } = useCore();
  const themePreference = useThemePreference();
  const { mode } = useTheme();
  const mobile = useMobile();
  const status = useSessionStatus();
  const work = useGenWork();
  const lost = work.failed.filter(disconnected), failed = work.failed.filter(job => !disconnected(job));
  const loadGates = useCallback(() => api<GateJob[]>('/jobs?state=awaiting_confirm&limit=1000'), [api]);
  const gates = useResource('core:gates', loadGates, ['job'], events);
  const [tab, setTab] = useState('work');
  const [drawerOpen, setDrawerOpen] = useState(false);
  const panelPrefix = useId();
  const show = (next: string) => { setTab(next); setDrawerOpen(true); };
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const [rejectTarget, setRejectTarget] = useState<GateJob | null>(null);
  const inFlight = useRef(new Set<string>());
  const act = async (job: GateJob, action: 'confirm' | 'cancel') => {
    if (inFlight.current.has(job.id)) return;
    inFlight.current.add(job.id); setBusy(new Set(inFlight.current));
    try { await api(`/jobs/${encodeURIComponent(job.id)}/${action}`, { method: 'POST' }); }
    catch (error) {
      if (action === 'cancel') throw error;
      toast((error as Error).message);
    }
    finally {
      inFlight.current.delete(job.id); setBusy(new Set(inFlight.current));
      void status.refresh(); void gates.refresh(); void work.refresh();
    }
  };
  const billing = status.billing;
  const now = useMinuteClock(status.sessions.map(session => session.created_at));
  const opening = status.start && OPEN.includes(status.start.state) ? status.start : undefined;
  const stage = opening?.start_stage?.step;
  const openingLabel = `${startGpus(opening)} 여는 중 · ${stage ? `${STAGES[stage]} ${Object.keys(STAGES).indexOf(stage) + 1}/${Object.keys(STAGES).length}` : '단계 확인 중'}`;
  const [sessionOpen, setSessionOpen] = useState(false);
  const first = status.sessions[0];
  const age = first ? Math.max(0, now - Date.parse(first.created_at)) : 0;
  const warning = status.sessions.some(s => now - Date.parse(s.created_at) >= 45 * 60000);
  const firstUsed = () => {
    const end = first!.cu_end ?? (billing?.ok ? billing.balance : null);
    return first!.cu_start != null && end != null ? `${Math.max(0, first!.cu_start - end).toFixed(1)} CU` : 'CU 확인 불가';
  };
  const sessionLabel = first ? `${first.gpu || 'GPU ?'} · ${Math.round(age / 60000)}분 · ${firstUsed()}${status.sessions.length > 1 ? ` 외 ${status.sessions.length - 1}` : ''}`
    : opening ? openingLabel : status.error ? 'GPU 세션 확인 불가' : status.loading ? 'GPU 세션 확인 중' : 'GPU 꺼짐';
  return <VStack gap={2} className="wm-core-header">
    <HStack gap={2} align="center" className="wm-top-line">
      <Text weight="bold" className="wm-brand" aria-label="world-maker">{mobile ? 'W' : 'world-maker'}</Text>
      <HStack gap={2} align="center" className="wm-status-chips" aria-label="상태 칩">
        <Popover label="GPU 세션" width={mobile ? 'calc(100vw - 32px)' : 400} isOpen={sessionOpen} onOpenChange={setSessionOpen}
          content={sessionOpen && <Suspense fallback={null}><SessionPanel status={status} /></Suspense>}>
          <Button label={sessionLabel} size="sm" className={`wm-status-chip${warning ? ' wm-chip-warning' : ''}`}
            tooltip={warning ? '운영 규칙: 45분부터 상태 보고' : undefined}>
            <HStack gap={2} align="center">
              <StatusDot variant={first ? (warning ? 'warning' : 'success') : opening ? 'accent' : 'neutral'}
                label={first ? (warning ? '45분 경과 — 상태 보고' : '켜짐') : opening ? '여는 중' : '꺼짐'} isPulsing={!first && !!opening} />
              <Text>{mobile ? (first?.gpu || (opening ? startGpus(opening) : 'GPU')) : sessionLabel}</Text></HStack>
          </Button>
        </Popover>
        {work.open.length > 0 && <Button label={`작업 ${count(work.open.length)} 진행 중`} size="sm" className="wm-status-chip" onClick={() => show('work')} />}
        {failed.length > 0 && <Button label={`실패 ${failed.length >= 1000 ? '1000개 이상' : failed.length}`} size="sm" className="wm-status-chip wm-chip-error" onClick={() => show('work')} />}
        {lost.length > 0 && <Button label={`Colab 연결 해제 ${lost.length >= 1000 ? '1000개 이상' : lost.length}`} size="sm" className="wm-status-chip wm-chip-warning" onClick={() => show('work')} />}
        {!!gates.data?.length && <Button label={`확인 대기 ${gates.data.length >= 1000 ? '1000개 이상' : gates.data.length}`} size="sm" className="wm-status-chip wm-chip-warning" onClick={() => show('gates')} />}
      </HStack>
      <HStack gap={1} align="center" className="wm-top-actions">
        {!mobile && <Text className="wm-cu">{billing?.ok ? `CU ${billing.balance.toFixed(1)} · ${billing.rate_per_hr}/hr` : 'CU 확인 불가'}</Text>}
        <Button label="가리기" variant="ghost" isIconOnly aria-pressed={hidden} onClick={() => setHidden(!hidden)}
          icon={<HeaderIcon path="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Zm7 0a3 3 0 1 0 6 0a3 3 0 1 0-6 0" />} />
        {themePreference && <Button label={mode === 'light' ? '어둡게' : '밝게'} variant="ghost" isIconOnly
          icon={<HeaderIcon path={mode === 'light' ? 'M20 15A9 9 0 0 1 9 4a9 9 0 1 0 11 11Z' : 'M12 3v2m0 14v2M3 12h2m14 0h2M8 12a4 4 0 1 0 8 0a4 4 0 1 0-8 0'} />}
          onClick={() => themePreference.setMode(mode === 'light' ? 'dark' : 'light')} />}
        <Text className="wm-role">역할: {role}</Text>
      </HStack>
    </HStack>
    {build?.ok === false && <Banner status="error" role="alert" title={`새 화면 빌드 실패 — 마지막으로 성공한 화면입니다. 기록: ${build.log ?? ''}`} />}
    {(status.error || gates.error || work.error) && <Failure message={(status.error || gates.error || work.error)!.message} />}
    <Drawer label="작업과 확인 대기" isOpen={drawerOpen} onOpenChange={setDrawerOpen} side="end" width={mobile ? '100vw' : 480} experimental={{ isFullWidthOnMobile: true }}>
      <VStack gap={4} className="wm-work-drawer">
        <DrawerHeader title="작업" onOpenChange={setDrawerOpen} />
        <TabList role="tablist" aria-label="작업 서랍" value={tab} onChange={setTab}>
          <Tab value="work" label="작업" panelId={`${panelPrefix}-work`} />
          <Tab value="gates" label="확인 대기" panelId={`${panelPrefix}-gates`} />
        </TabList>
        {drawerOpen && (tab === 'work' ? <VStack role="tabpanel" id={`${panelPrefix}-work`} aria-label="작업" gap={3}>
          {work.error && <Failure message={work.error.message} onRetry={() => { void work.refresh(); }} />}
          {[...work.open, ...work.failed].map(job => <DrawerJob key={job.id} job={job} />)}
          {!work.open.length && !work.failed.length && <Text>진행 중이거나 실패한 작업이 없습니다.</Text>}
          <Link href="#/results/outputs" onClick={() => setDrawerOpen(false)}>결과에서 보기</Link>
        </VStack> : <VStack role="tabpanel" id={`${panelPrefix}-gates`} aria-label="확인 대기" gap={3}>
          {gates.error && <Failure message={gates.error.message} onRetry={() => { void gates.refresh(); }} />}
          {!gates.data?.length && <Text>확인 대기 작업이 없습니다.</Text>}
          {gates.data?.map(job => <Card key={job.id} role="article" aria-label={`${job.kind} ${job.id}`}>
            <VStack gap={3}>
              <Text weight="bold">{job.kind}</Text><Text>{job.gate?.reason}</Text>
              <Text className="wm-gate-detail" wordBreak="break-word">{job.created_by} · {jobSummary(job)} · <Timestamp value={job.created_at} format="system_time" /></Text>
              <HStack gap={3} align="center" justify="between"><HStack>{role === 'user' && <Button label="확인" size="sm" isDisabled={busy.has(job.id)} onClick={() => void act(job, 'confirm')} />}</HStack>
                <HStack minHeight={44}>{role === 'user' ? <Button label="거절" size="sm" variant="destructive" isDisabled={busy.has(job.id)} onClick={() => setRejectTarget(job)} /> : <Text>사용자만 확인할 수 있습니다</Text>}</HStack>
              </HStack>
            </VStack>
          </Card>)}
        </VStack>)}
      </VStack>
    </Drawer>
    {rejectTarget && <DangerConfirm key={rejectTarget.id} isOpen title="작업 거절"
      description={`${rejectTarget.kind} (${rejectTarget.id}) 작업을 거절합니다. 되돌릴 수 없습니다.`}
      actionLabel="거절" onOpenChange={open => { if (!open) setRejectTarget(null); }} onConfirm={() => act(rejectTarget, 'cancel')} />}
  </VStack>;
}
function DrawerJob({ job }: { job: Job }) {
  return <Card role="article" aria-label={`${job.kind} ${job.id}`}><VStack gap={2}>
    <Badge label={jobStepLabel(job)} variant={disconnected(job) ? 'warning' : job.state === 'failed' ? 'error' : 'info'} />
    <Text className="wm-gate-detail" wordBreak="break-word">{jobSummary(job)}</Text>
    {job.error && <Failure message={job.error} />}
    <JobActions job={job} /><JobLog id={job.id} />
  </VStack></Card>;
}
