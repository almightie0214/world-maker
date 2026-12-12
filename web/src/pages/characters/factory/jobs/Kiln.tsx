import { useCallback, useRef, useState, useSyncExternalStore } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { Selector } from '@astryxdesign/core/Selector';
import { CodeBlock } from '@astryxdesign/core/CodeBlock';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { Markdown } from '@astryxdesign/core/Markdown';
import { Table, TableHeader, TableBody, TableRow, TableHeaderCell, TableCell } from '@astryxdesign/core/Table';
import { Text } from '@astryxdesign/core/Text';
import { Timestamp } from '@astryxdesign/core/Timestamp';
import { VStack } from '@astryxdesign/core/VStack';
import { Empty, Failure, Loading } from '../../../../ui/status';
import { useCore, useResource } from '../../../../core';
import type { Pack } from '../factoryState';
import { CharacterChat, exportedQuants } from './CharacterChat';
import { downloadFile } from './download';

export interface Run {
  run: string; job: string; at: string; model: string; gpu: string; pack_version: string; dataset_version: string;
  verified?: boolean; pass?: boolean | null;
  method?: string;
  forgetting?: { base: number; adapter: number; delta: number; retention: number | null; pass: boolean; count: number };
  judge?: { model: string; adapter_win_rate_pct: number; adapter_non_loss_pct: number; adapter_wins: number; base_wins: number; ties: number };
  exports?: string[];
}
export interface JobPack extends Pack {
  runs?: Run[];
  last_run?: Run | null;
  last_audit?: { job: string; pack_version: string; ok: boolean } | null;
}
interface Profile { models: string[]; gpus: string[]; default_model: string; default_gpu: string; methods?: string[]; quant_formats?: string[]; transports?: string[] }
type Submit = (kind: string, params: Record<string, unknown>) => Promise<void>;
const METHODS = ['sft', 'dpo', 'orpo'];
const QUANT_FORMATS = ['q4_k_m', 'q5_k_m', 'q8_0', 'f16'];
const TRANSPORTS = ['sidecar', 'drive', 's3', 'hf'];
const transportLabel = (value: string) => {
  switch (value) {
    case 'sidecar': return 'Sidecar (직접 전송)';
    case 'drive': return 'Google Drive';
    case 's3': return 'S3 / R2 (Presigned)';
    case 'hf': return 'Hugging Face Hub';
    default: return value;
  }
};
interface Audit {
  pack_version: string; ok: boolean;
  cells: Record<string, Record<string, { got: number; want: number }>>;
  errors: string[]; warnings: string[];
}
const verdict = (run: Run) => run.verified !== true || run.pass == null ? '판정 없음' : run.pass ? '합격' : '불합격';
const tone = (run: Run): 'warning' | 'success' | 'error' => run.verified !== true || run.pass == null ? 'warning' : run.pass ? 'success' : 'error';

function LastRunBadge({ pack }: { pack: Pack & { last_run?: Run | null } }) {
  return pack.last_run ? <Badge label={`마지막 이름 테스트 · ${verdict(pack.last_run)}`} variant={tone(pack.last_run)} /> : null;
}

// 모델·GPU와 전송 잠금은 메뉴를 왕복해도 같은 접수를 소유한다.
const forms = new Map<string, { model: string; gpu: string; method: string; transport: string; resume: string; forgetting: boolean; busy: boolean; error?: string }>();
const packForm = (id: string) => {
  if (!forms.has(id)) forms.set(id, { model: '', gpu: '', method: 'sft', transport: 'sidecar', resume: '', forgetting: true, busy: false });
  return forms.get(id)!;
};
let revision = 0;
const listeners = new Set<() => void>();
const notify = () => { revision++; listeners.forEach(listener => listener()); };

export function Kiln({ id, pack: loaded, submit }: { id: string; pack: JobPack | null; submit: Submit }) {
  const { api, events } = useCore();
  const loadProfile = useCallback(() => api<Profile>('/kiln/profile'), [api]);
  const profile = useResource('factory:kiln-profile', loadProfile, [], events);
  useSyncExternalStore(listener => { listeners.add(listener); return () => { listeners.delete(listener); }; }, () => revision);
  const pack = loaded?.id === id ? loaded : null;
  const form = packForm(id);
  const { model, gpu, busy, error } = form;
  const setModel = (value: string) => { form.model = value; form.resume = ''; form.error = undefined; notify(); };
  const setGpu = (value: string) => { form.gpu = value; form.error = undefined; notify(); };
  const selectedModel = profile.data?.models.includes(model) ? model : profile.data?.default_model ?? '';
  const selectedGpu = profile.data?.gpus.includes(gpu) ? gpu : profile.data?.default_gpu ?? '';
  const methods = profile.data?.methods ?? METHODS;
  const method = methods.includes(form.method) ? form.method : methods[0] ?? '';
  const transports = profile.data?.transports ?? TRANSPORTS;
  const transport = transports.includes(form.transport) ? form.transport : transports[0] ?? '';
  const canResume = method === 'dpo' || method === 'orpo';
  const resumeRuns = pack?.runs?.filter(run => run.verified === true && run.pack_version === pack.version && run.model === selectedModel) ?? [];
  const resume = canResume && resumeRuns.some(run => run.run === form.resume) ? form.resume : '';
  const enabled = !!pack && pack.stages.S5 === '확정' && !!selectedModel && !!selectedGpu && !!method && !!transport && !profile.error;
  const bake = async () => {
    if (!enabled || form.busy || !pack) return;
    form.busy = true; form.error = undefined; notify();
    try { await submit('kiln.bake', { pack: pack.id, model: selectedModel, gpu: selectedGpu,
      ...(method !== 'sft' ? { method } : {}), ...(resume ? { resume } : {}), ...(!form.forgetting ? { forgetting: false } : {}),
      ...(transport && transport !== 'sidecar' ? { transport } : {}) }); }
    catch (reason) { form.error = reason instanceof Error ? reason.message : String(reason); }
    finally { form.busy = false; notify(); }
  };
  return <>
    <Card><VStack gap={4}><Heading level={2}>학습 {pack && <LastRunBadge pack={pack} />}</Heading>
      <form onSubmit={event => event.preventDefault()}><FormLayout>
      <HStack gap={2} wrap="wrap">
        <Selector label="모델" value={selectedModel} options={profile.data?.models ?? []} onChange={setModel} isDisabled={!profile.data || busy} aria-invalid={!!error} status={error ? { type: 'error', message: error } : undefined} />
        <Selector label="GPU" value={selectedGpu} options={profile.data?.gpus ?? []} onChange={setGpu} isDisabled={!profile.data || busy} aria-invalid={!!error} status={error ? { type: 'error', message: error } : undefined} />
        <Selector label="학습 방법" value={method} options={methods.map(value => ({ value, label: value.toUpperCase() }))}
          onChange={value => { form.method = value; form.resume = ''; form.error = undefined; notify(); }} isDisabled={!profile.data || busy} />
        <Selector label="아티팩트 전송" value={transport} options={transports.map(value => ({ value, label: transportLabel(value) }))}
          onChange={value => { form.transport = value; form.error = undefined; notify(); }} isDisabled={!profile.data || busy} />
      </HStack>
      {canResume && <Selector label="이어받을 런 (선택)" value={resume}
        options={[{ value: '', label: '없음 (dataset/dpo.jsonl만 사용)' }, ...resumeRuns.map(run => ({ value: run.run, label: run.run }))]}
        onChange={value => { form.resume = value; form.error = undefined; notify(); }} isDisabled={!pack || busy} />}
      <CheckboxInput label="파국적 망각 평가" value={form.forgetting} isDisabled={busy}
        onChange={value => { form.forgetting = value; form.error = undefined; notify(); }} />
      <Text>접수하면 확인 없이 바로 실행되고 CU가 나갑니다.</Text>
      {profile.error ? <Failure message={`학습 프로필 읽기 실패: ${profile.error.message} — 탭을 다시 열면 재시도합니다.`} />
        : profile.data ? <Text role="status">지금 팩 버전·레지스트리에서 감사 ok(S5 확정)인 팩을 학습합니다.</Text> : <Loading label="학습 프로필을 읽는 중…" />}
      {error && <Failure message={error} />}
      <HStack gap={2}><Button label="학습 접수" type="button" variant="primary" isDisabled={!enabled || busy} onClick={() => { void bake(); }} /></HStack>
      </FormLayout></form>
    </VStack></Card>
    <PackResults key={id} pack={pack} submit={submit} quantFormats={profile.data?.quant_formats ?? QUANT_FORMATS} transports={transports} profileReady={!!profile.data && !profile.error} />
  </>;
}

function PackResults({ pack, submit, quantFormats, transports, profileReady }: { pack: JobPack | null; submit: Submit; quantFormats: string[]; transports: string[]; profileReady: boolean }) {
  const { api, events } = useCore();
  const [selected, setSelected] = useState<Run>();
  const [chatRun, setChatRun] = useState<string>();
  const chatting = pack?.runs?.find(run => run.run === chatRun && exportedQuants(run.exports).length);
  const job = selected?.job, runId = selected?.run, packId = pack?.id;
  const [chosenJudge, setJudge] = useState('');
  const [chosenQuant, setQuant] = useState('');
  const [chosenTransport, setTransport] = useState('');
  const loadModels = useCallback(() => api<{ name: string; note?: string | null; judge: boolean }[]>('/prompt-models'), [api]);
  const models = useResource('factory:kiln-judges', loadModels, [], events);
  const available = models.data?.filter(model => model.note == null).map(model => model.name) ?? [];
  const judge = available.includes(chosenJudge) ? chosenJudge : available[0] ?? '';
  const quant = quantFormats.includes(chosenQuant) ? chosenQuant : quantFormats[0] ?? '';
  const exportTransport = transports.includes(chosenTransport) ? chosenTransport : transports[0] ?? '';
  const loadReport = useCallback(async () => {
    if (!job || !runId || !packId) return null;
    let response: Response;
    try { response = await api(`/packs/${encodeURIComponent(packId)}/runs/${encodeURIComponent(runId)}/report`, { raw: true }); }
    catch (reason) {
      if ((reason as { status?: number }).status !== 404) throw reason;
      response = await api(`/jobs/${encodeURIComponent(job)}/outputs/report.md`, { raw: true });
    }
    return { run: runId, text: await response.text() };
  }, [api, job, runId, packId]);
  const report = useResource(`factory:report:${packId}:${runId}`, loadReport, [], events);
  return <>
    <AuditPanel key={pack?.last_audit?.job ?? 'none'} pack={pack} />
    <Card><VStack gap={4}><Heading level={2}>학습 런</Heading>
      {pack?.runs?.length ? <section aria-label="학습 런 목록">
        <VStack gap={3}>
        <HStack gap={2} wrap="wrap">
          <Selector label="심판 모델" value={judge} options={available} onChange={setJudge} isDisabled={!available.length || !!models.error} />
          <Selector label="GGUF 양자화" value={quant} options={quantFormats} onChange={setQuant} isDisabled={!profileReady || !quantFormats.length} />
          <Selector label="내보내기 전송" value={exportTransport} options={transports.map(value => ({ value, label: transportLabel(value) }))}
            onChange={setTransport} isDisabled={!profileReady || !transports.length} />
        </HStack>
        {models.error ? <Failure message={`심판 모델 읽기 실패: ${models.error.message}`} onRetry={() => void models.refresh()} />
          : !models.data ? <Loading label="심판 모델을 읽는 중…" /> : !available.length && <Text role="status">사용 가능한 심판 모델이 없습니다.</Text>}
        <Table><TableHeader><TableRow>{['시각', '모델', 'GPU', '데이터셋 버전', '무결성', '판정', '리포트'].map(label => <TableHeaderCell key={label} scope="col">{label}</TableHeaderCell>)}</TableRow></TableHeader>
          <TableBody>{pack.runs.map(run => <TableRow key={run.run}>
            <TableCell><Timestamp value={run.at} format="date_time" /></TableCell><TableCell><VStack gap={2}><Text>{run.model}</Text>{run.method && <Badge label={run.method.toUpperCase()} />}</VStack></TableCell><TableCell>{run.gpu}</TableCell><TableCell>{run.dataset_version}</TableCell>
            <TableCell><Badge label={run.verified === true ? '통과' : '실패'} variant={run.verified === true ? 'success' : 'error'} /></TableCell>
            <TableCell><VStack gap={2}><Badge label={verdict(run)} variant={tone(run)} />
              {run.forgetting && <Badge label={`망각 평가 ${run.forgetting.pass ? '통과' : '실패'} · 유지율 ${run.forgetting.retention == null ? '—' : `${(run.forgetting.retention * 100).toFixed(1)}%`}`} variant={run.forgetting.pass ? 'success' : 'warning'} />}
              {run.judge && <Badge label={`심판 ${run.judge.model} · 승률 ${run.judge.adapter_win_rate_pct}%`} />}
            </VStack></TableCell>
            <TableCell><VStack gap={2}><Text>{run.run}</Text>
              <Button label="리포트 보기" size="sm" onClick={() => { if (runId === run.run) void report.refresh(); else setSelected(run); }} />
              {run.verified === true && <RunActions pack={pack.id} run={run.run} submit={submit} judge={models.error ? '' : judge} quant={profileReady ? quant : ''} transport={profileReady ? exportTransport : ''} />}
              {run.exports?.map(name => <Badge key={name} label={name} />)}
              {run.verified === true && <RunDownloads pack={pack.id} run={run} onChat={() => setChatRun(run.run)} />}
            </VStack></TableCell>
          </TableRow>)}</TableBody></Table>
        </VStack>
      </section> : <Empty title="아직 학습 런이 없습니다." />}
      {job && <section aria-label="학습 리포트"><VStack gap={3}><Heading level={3}>{job} · report.md</Heading>
        {report.error ? <Failure message={report.error.message} /> : report.data && report.data.run === runId ? <Markdown density="compact">{report.data.text}</Markdown> : <Loading label={`${job} 리포트 읽는 중…`} />}
      </VStack></section>}
    </VStack></Card>
    {pack && chatting && <CharacterChat key={`${pack.id}:${chatting.run}`} pack={pack.id} run={chatting.run} exports={chatting.exports ?? []}
      onClose={() => setChatRun(undefined)} />}
    {!!pack?.runs?.length && <Benchmark pack={pack.id} />}
  </>;
}

function RunActions({ pack, run, submit, judge, quant, transport }: { pack: string; run: string; submit: Submit; judge: string; quant: string; transport: string }) {
  const pending = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [status, setStatus] = useState<string>();
  const start = async (kind: 'kiln.judge' | 'kiln.export') => {
    if (pending.current || (kind === 'kiln.judge' ? !judge : !quant || !transport)) return;
    pending.current = true; setBusy(true); setError(undefined); setStatus(undefined);
    try {
      await submit(kind, { pack, run, ...(kind === 'kiln.judge' ? { model: judge } : { quant,
        ...(transport && transport !== 'sidecar' ? { transport } : {}) }) });
      setStatus(kind === 'kiln.judge' ? '심판 평가 접수됨' : 'GGUF 내보내기 접수됨');
    } catch (reason) { setError(reason instanceof Error ? reason.message : String(reason)); }
    finally { pending.current = false; setBusy(false); }
  };
  return <VStack gap={2}>
    <Button label="심판 평가" size="sm" isDisabled={busy || !judge} onClick={() => void start('kiln.judge')} />
    <Button label="GGUF 내보내기" size="sm" isDisabled={busy || !quant || !transport} onClick={() => void start('kiln.export')} />
    {status && <Text role="status">{status}</Text>}
    {error && <Failure message={error} compact />}
  </VStack>;
}

function RunDownloads({ pack, run, onChat }: { pack: string; run: Run; onChat: () => void }) {
  const { api } = useCore();
  const [busy, setBusy] = useState<string>();
  const [error, setError] = useState<string>();
  const base = `/packs/${encodeURIComponent(pack)}/runs/${encodeURIComponent(run.run)}`;
  const save = async (path: string, filename: string) => {
    if (busy) return;
    setBusy(filename); setError(undefined);
    try { await downloadFile(api, path, filename); }
    catch (reason) { setError(`받기 실패: ${reason instanceof Error ? reason.message : String(reason)}`); }
    finally { setBusy(undefined); }
  };
  const quants = exportedQuants(run.exports);
  return <section aria-label={`${run.run} 받기`}><VStack gap={2}>
    <Button label="어댑터 받기" size="sm" isDisabled={!!busy} onClick={() => void save(`${base}/adapter`, `${pack}-${run.run}-adapter.tar`)} />
    {quants.map(quant => <HStack key={quant} gap={1} wrap="wrap">
      <Button label={`GGUF 받기 (${quant})`} size="sm" isDisabled={!!busy}
        // Modelfile의 FROM ./model-<quant>.gguf와 같은 이름으로 저장해야 ollama create -f가 바로 된다.
        onClick={() => void save(`${base}/exports/model-${quant}.gguf`, `model-${quant}.gguf`)} />
      <Button label={`Modelfile 받기 (${quant})`} size="sm" isDisabled={!!busy}
        onClick={() => void save(`${base}/exports/Modelfile.${quant}`, `Modelfile.${quant}`)} />
    </HStack>)}
    {!!quants.length && <Button label="대화 테스트" size="sm" variant="primary" onClick={onChat} />}
    {busy && <Text role="status">{`${busy} 받는 중…`}</Text>}
    {error && <Failure message={error} compact />}
  </VStack></section>;
}

function Benchmark({ pack }: { pack: string }) {
  const { api, events } = useCore();
  const [opened, setOpened] = useState(false);
  const load = useCallback(() => opened ? api<{ markdown: string }>(`/packs/${encodeURIComponent(pack)}/benchmark`) : Promise.resolve(null), [api, pack, opened]);
  const benchmark = useResource(`factory:benchmark:${pack}:${opened}`, load, [], events);
  return <Card><VStack gap={4}><Heading level={2}>벤치마크 비교</Heading>
    <HStack gap={2}><Button label="벤치마크 보기" isDisabled={opened && benchmark.loading}
      onClick={() => { if (opened) void benchmark.refresh(); else setOpened(true); }} /></HStack>
    {opened && <section aria-label="벤치마크 결과">
      {benchmark.error ? <Failure message={benchmark.error.message} /> : benchmark.loading ? <Loading label="벤치마크 읽는 중…" />
        : benchmark.data && <Markdown density="compact">{benchmark.data.markdown}</Markdown>}
    </section>}
  </VStack></Card>;
}

function AuditPanel({ pack }: { pack: JobPack | null }) {
  const { api, events } = useCore();
  const job = pack?.last_audit?.job;
  const load = useCallback(() => job ? api<Audit>(`/jobs/${encodeURIComponent(job)}/outputs/audit.json`) : Promise.resolve(null), [api, job]);
  const audit = useResource(`factory:audit:${pack?.id}:${job}`, load, [], events);
  const report = audit.data;
  const formats = [...new Set(Object.values(report?.cells ?? {}).flatMap(per => Object.keys(per)))];
  return <Card><VStack gap={4}><Heading level={2}>감사 · 셀 표 (현재 수/배정 수)</Heading>
    {pack?.last_audit ? <Text>{`마지막 감사 ${job} · 버전 ${pack.last_audit.pack_version} · ${pack.last_audit.ok ? 'ok' : '오류 있음'} (현재 단계 판정은 위 S5 참조)`}</Text> : <Empty title="감사 기록 없음" />}
    {audit.error && <Failure message={audit.error.message} />}
    {report && <>
      <Text>감사 {job} · 버전 {report.pack_version} · {report.ok ? 'ok' : '오류 있음'}</Text>
      <section aria-label="감사 셀 표">
        <Table><TableHeader><TableRow>{['요소', ...formats].map(label => <TableHeaderCell key={label} scope="col">{label}</TableHeaderCell>)}</TableRow></TableHeader>
          <TableBody>{Object.entries(report.cells).map(([code, per]) => <TableRow key={code}><TableHeaderCell scope="row">{code}</TableHeaderCell>
            {formats.map(format => <TableCell key={format}>{per[format] ? `${per[format].got}/${per[format].want}` : '—'}</TableCell>)}
          </TableRow>)}</TableBody></Table>
      </section>
      <Heading level={3}>오류 {report.errors.length}</Heading><CodeBlock code={report.errors.join('\n') || '없음'} isWrapped maxHeight={400} hasCopyButton />
      <Heading level={3}>경고 {report.warnings.length}</Heading><CodeBlock code={report.warnings.join('\n') || '없음'} isWrapped maxHeight={400} hasCopyButton />
    </>}
  </VStack></Card>;
}
