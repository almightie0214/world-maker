import { useCallback, useEffect, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { Link } from '@astryxdesign/core/Link';
import { StatusDot } from '@astryxdesign/core/StatusDot';
import { Text } from '@astryxdesign/core/Text';
import { TextInput } from '@astryxdesign/core/TextInput';
import { VStack } from '@astryxdesign/core/VStack';
import { useCore } from './Core';
import { useResource } from './resources';
import { useMinuteClock } from './clock';
import { useSessionStatus } from './sessionStatus';
import { StartStatus } from '../pages/sessions/StartStatus';
import { OPEN, message, type Models, type StartJob } from '../pages/sessions/types';
import { Failure } from '../ui/status';

export interface RaceSettings { gpu_race: string[]; race_grace: number; idle_stop_after: number }

/** 위 줄 세션 칩에서 여는 판: 켜진 세션 끄기, GPU 동시 요청 순위·대기·자동 종료, 지금 켜기. */
export function SessionPanel({ status }: { status: ReturnType<typeof useSessionStatus> }) {
  const { api, events, role, toast } = useCore();
  const loadModels = useCallback(() => api<Models>('/models'), [api]);
  const models = useResource('core:models', loadModels, [], events);
  const loadSettings = useCallback(() => api<RaceSettings>('/settings'), [api]);
  const settings = useResource('core:settings', loadSettings, [], events);
  const [race, setRace] = useState<string[]>();
  const [grace, setGrace] = useState('');
  const [idle, setIdle] = useState('');
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState('');
  const [stopping, setStopping] = useState('');
  useEffect(() => {
    if (!settings.data) return;
    setRace(settings.data.gpu_race);
    setGrace(String(settings.data.race_grace));
    setIdle(String(Math.round(settings.data.idle_stop_after / 60)));
  }, [settings.data]);
  const user = role === 'user';
  const now = useMinuteClock(status.sessions.map(s => s.created_at));
  const billing = status.billing;
  const opening = status.start && OPEN.includes(status.start.state) ? status.start : undefined;
  const gpus = models.data?.gpus ?? [];
  const order = race ? [...race, ...gpus.filter(g => !race.includes(g))] : [];

  const act = async (key: string, work: () => Promise<void>) => {
    if (busy) return;
    setBusy(key); setError(undefined);
    try { await work(); } catch (cause) { setError(message(cause)); } finally { setBusy(''); }
  };
  const save = (body: Partial<RaceSettings>) => act('settings', async () => {
    const saved = await api<RaceSettings>('/settings', { method: 'PUT', body });
    setRace(saved.gpu_race); setGrace(String(saved.race_grace)); setIdle(String(Math.round(saved.idle_stop_after / 60)));
  });
  const move = (gpu: string, by: number) => {
    const next = race!.filter(g => g !== gpu);
    next.splice(Math.max(0, race!.indexOf(gpu) + by), 0, gpu);
    void save({ gpu_race: next });
  };
  const number = (text: string, lo: number, hi: number) => {
    const n = Number(text);
    return text.trim() && Number.isInteger(n) && n >= lo && n <= hi ? n : undefined;
  };
  const saveGrace = () => {
    const n = number(grace, 0, 600);
    if (n === undefined) setError('기다릴 시간은 0~600 정수 초입니다');
    else if (n !== settings.data?.race_grace) void save({ race_grace: n });
  };
  const saveIdle = () => {
    const n = number(idle, 1, 1440);
    if (n === undefined) setError('자동 종료는 1~1440 정수 분입니다');
    else if (n * 60 !== settings.data?.idle_stop_after) void save({ idle_stop_after: n * 60 });
  };
  const start = () => act('start', async () => {
    const job = await api<{ id: string }>('/jobs', { method: 'POST', body: { kind: 'session.start', params: { gpu: race![0] } } });
    toast(`세션 요청 접수: ${job.id} — ${race!.join('·')}에 동시에 요청합니다`);
    void status.refresh();
  });
  const stop = (id: string) => act(`stop:${id}`, async () => {
    const job = await api<{ id: string }>(`/sessions/${id}/stop`, { method: 'POST' });
    toast(`종료 작업 접수: ${job.id} — 런타임 해제와 요금 0/hr 확인까지 몇 분 걸립니다`);
    setStopping(''); void status.refresh();
  });

  return <VStack gap={4} style={{ minWidth: 0 }}>
    <VStack gap={2} role="region" aria-label="켜진 세션">
      {status.sessions.map(s => {
        const minutes = Math.round(Math.max(0, now - Date.parse(s.created_at)) / 60000);
        const end = s.cu_end ?? (billing?.ok ? billing.balance : null);
        const used = s.cu_start != null && end != null ? `${Math.max(0, s.cu_start - end).toFixed(1)} CU` : 'CU 확인 불가';
        return <HStack key={s.id} gap={2} align="center" justify="between" wrap="wrap">
          <HStack gap={2} align="center"><StatusDot variant="success" label="켜짐" />
            <Text>{s.gpu || 'GPU ?'} · {minutes}분 · {used}</Text></HStack>
          {user && (stopping === s.id
            ? <HStack gap={1}><Button size="sm" variant="destructive" label="정말 끄기" isLoading={busy === `stop:${s.id}`} onClick={() => void stop(s.id)} />
              <Button size="sm" variant="ghost" label="취소" onClick={() => setStopping('')} /></HStack>
            : <Button size="sm" label="끄기" onClick={() => setStopping(s.id)} />)}
        </HStack>;
      })}
      {!status.sessions.length && !opening && <Text color="secondary">켜진 GPU 세션이 없습니다. 만들기를 누르면 작업에 맞는 GPU를 자동으로 엽니다.</Text>}
      <StartStatus job={status.start as StartJob | undefined} refresh={status.refresh} />
    </VStack>
    <VStack gap={2} role="region" aria-label="GPU 순위">
      <Heading level={3}>GPU 순위</Heading>
      <Text color="secondary" size="sm">체크한 GPU를 한꺼번에 요청하고, 잡힌 것 중 순위가 가장 높은 하나만 남기고 나머지는 닫습니다.</Text>
      {(models.error || settings.error) && <Failure message={(models.error || settings.error)!.message} />}
      {order.map(gpu => {
        const rank = race!.indexOf(gpu);
        return <HStack key={gpu} gap={2} align="center" justify="between">
          <CheckboxInput label={rank >= 0 ? `${rank + 1}. ${gpu}` : gpu} value={rank >= 0} isDisabled={!user || !!busy}
            onChange={checked => void save({ gpu_race: checked ? [...race!, gpu] : race!.filter(g => g !== gpu) })} />
          {rank >= 0 && <HStack gap={1}>
            <Button size="sm" variant="ghost" label={`${gpu} 순위 올리기`} isIconOnly icon={<Arrow up />} isDisabled={!user || !!busy || rank === 0} onClick={() => move(gpu, -1)} />
            <Button size="sm" variant="ghost" label={`${gpu} 순위 내리기`} isIconOnly icon={<Arrow />} isDisabled={!user || !!busy || rank === race!.length - 1} onClick={() => move(gpu, 1)} />
          </HStack>}
        </HStack>;
      })}
      <TextInput label="아래 순위가 먼저 잡히면 위 순위를 기다릴 시간 (초)" value={grace} inputMode="numeric" isDisabled={!user}
        description={`예: ${race?.[1] ?? 'G4'}가 먼저 잡히면 ${grace || '15'}초 안에 ${race?.[0] ?? 'H100'}도 잡히는지 보고, 잡히면 ${race?.[0] ?? 'H100'}을 씁니다. 1순위는 잡히는 즉시 씁니다.`}
        onChange={setGrace} onBlur={saveGrace} onEnter={saveGrace} />
      <TextInput label="아무 작업 없이 이만큼 지나면 끄기 (분)" value={idle} inputMode="numeric" isDisabled={!user}
        onChange={setIdle} onBlur={saveIdle} onEnter={saveIdle} />
    </VStack>
    {error && <Failure message={error} />}
    <HStack gap={2} align="center" justify="between" wrap="wrap">
      <Link href="#/sessions/sessions">세션 기록·모델 관리</Link>
      {user && <Button variant="primary" label={race?.length ? `지금 켜기 · ${race.length}곳 요청` : 'GPU를 하나 이상 고르세요'}
        isDisabled={!race?.length || !!opening} isLoading={busy === 'start'} onClick={() => void start()} />}
    </HStack>
  </VStack>;
}

function Arrow({ up = false }: { up?: boolean }) {
  return <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
    <path d={up ? 'M12 19V5M5 12l7-7 7 7' : 'M12 5v14M5 12l7 7 7-7'} /></svg>;
}
