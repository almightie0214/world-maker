import { useCallback, useEffect, useState } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { FileInput } from '@astryxdesign/core/FileInput';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { Popover } from '@astryxdesign/core/Popover';
import { Selector } from '@astryxdesign/core/Selector';
import { Text } from '@astryxdesign/core/Text';
import { TextArea } from '@astryxdesign/core/TextArea';
import { TextInput } from '@astryxdesign/core/TextInput';
import { VStack } from '@astryxdesign/core/VStack';
import { useCore, useResource } from '../../../core';
import { usePreviewPath } from '../../../outputs/media';
import { loadGallery } from '../../results/gallery';
import { fillFormFrom } from '../generate/genForm';
import { Empty, Failure, Loading } from '../../../ui/status';

const PURPOSES: Record<string, { label: string; hint: string }> = {
  identity: { label: '인물 LoRA', hint: '같은 얼굴을 계속 유지합니다. 기준 그림을 하나 고르면 체크포인트를 얼굴 유사도로 고릅니다.' },
  style: { label: '작풍 LoRA', hint: '그림체를 하나로 통일합니다. 캡션에는 그림체가 아니라 내용을 적습니다.' },
  concept: { label: '의상·사물 LoRA', hint: '특정 의상·소품·포즈를 덧입힙니다.' },
};
interface Item { ref: string; caption: string; anchor?: boolean; weight?: number; source?: string }
const WEIGHTS = ['1', '0.9', '0.8', '0.7', '0.6', '0.5', '0.4', '0.3', '0.2', '0.1'];
interface Checkpoint { step: number; score: number | null; sha256: string; samples: string[]; local?: boolean }
interface Run { job: string; session_id?: string; step: number; lora: string; by: string; reason?: string; steps: number; style: string; trigger: string; checkpoints: Checkpoint[] }
interface Dataset {
  id: string; name: string; purpose: string; style: string; trigger: string; items: Item[]; runs: Run[];
  revision: number; version: string; captioned: number; updated_at: string;
}
type Summary = Omit<Dataset, 'items'> & { count: number };
interface Profile { default_style: string; styles: Record<string, { workflow: string; lora_param: string | null; steps: number; train_blocked: string | null }> }
const message = (e: unknown) => e instanceof Error ? e.message : String(e);

/** 만들기 › 학습: 데이터셋(그림+캡션)을 모으고 다듬어 LoRA를 학습한다. 학습한 LoRA로 그림을 더 만들어 다시 넣을 수 있다. */
export default function Train() {
  const { api, events } = useCore();
  const loadList = useCallback(() => api<Summary[]>('/datasets'), [api]);
  const list = useResource('datasets', loadList, ['dataset'], events);
  const loadProfile = useCallback(() => api<Profile>('/visual/profile'), [api]);
  const profile = useResource('train:profile', loadProfile, [], events);
  const [chosen, setChosen] = useState('');
  const id = list.data?.some(d => d.id === chosen) ? chosen : list.data?.[0]?.id ?? '';
  return <VStack gap={4} style={{ minWidth: 0 }}>
    <Text color="secondary">그림을 모아 캡션을 달고 LoRA를 학습합니다. 그림이 모자라면 먼저 작게 학습한 LoRA로 그림을 더 만들어 골라 넣고 다시 학습하세요.</Text>
    {(list.error || profile.error) && <Failure message={(list.error || profile.error)!.message} />}
    <HStack gap={2} align="end" wrap="wrap">
      {!!list.data?.length && <VStack style={{ flex: '1 1 240px', minWidth: 0 }}>
        <Selector label="데이터셋" value={id} width="100%" onChange={setChosen}
          options={list.data.map(d => ({ value: d.id, label: `${d.name} · ${PURPOSES[d.purpose]?.label ?? d.purpose} · ${d.count}장` }))} />
      </VStack>}
      {profile.data && <NewDataset profile={profile.data} onCreated={setChosen} />}
    </HStack>
    {list.loading && !list.data && <Loading label="데이터셋 읽는 중…" />}
    {list.data && !list.data.length && <Empty title="첫 데이터셋을 만드세요" />}
    {id && profile.data && <DatasetView key={id} id={id} profile={profile.data} />}
  </VStack>;
}

function NewDataset({ profile, onCreated }: { profile: Profile; onCreated: (id: string) => void }) {
  const { api, events } = useCore();
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ name: '', purpose: 'identity', style: profile.default_style, trigger: '' });
  const [error, setError] = useState<string>();
  const create = async () => {
    try {
      const d = await api<Dataset>('/datasets', { method: 'POST', body: form });
      events.emit({ type: 'dataset', id: d.id }); onCreated(d.id); setOpen(false);
    } catch (e) { setError(message(e)); }
  };
  return <Popover label="새 데이터셋" width={360} isOpen={open} onOpenChange={setOpen} content={open && <VStack gap={3}>
    <TextInput label="이름" value={form.name} placeholder="세라 얼굴" onChange={name => setForm({ ...form, name })} />
    <Selector label="무엇을 학습할까" value={form.purpose} description={PURPOSES[form.purpose].hint}
      options={Object.entries(PURPOSES).map(([value, p]) => ({ value, label: p.label }))} onChange={purpose => setForm({ ...form, purpose })} />
    <Selector label="어느 모델용" value={form.style} options={Object.entries(profile.styles).map(([value, s]) => ({
      value, label: `${value} (${s.workflow})${s.train_blocked ? ' · 학습 불가' : ''}`, disabled: !!s.train_blocked }))}
      onChange={style => setForm({ ...form, style })} />
    <TextInput label="트리거 단어" value={form.trigger} placeholder="sera_wm" description="프롬프트에 이 단어를 넣으면 LoRA가 반응합니다. 공백 없이."
      onChange={trigger => setForm({ ...form, trigger })} />
    {error && <Failure message={error} />}
    <Button variant="primary" label="만들기" onClick={() => void create()} />
  </VStack>}><Button label="새 데이터셋" /></Popover>;
}

function DatasetView({ id, profile }: { id: string; profile: Profile }) {
  const { api, events, toast } = useCore();
  const load = useCallback(() => api<Dataset>(`/datasets/${id}`), [api, id]);
  const data = useResource(`dataset:${id}`, load, ['dataset'], events);
  const loadModels = useCallback(() => api<{ name: string; judge: boolean; note?: string }[]>('/prompt-models'), [api]);
  const models = useResource('train:models', loadModels, [], events);
  const [items, setItems] = useState<Item[]>([]);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState<string>();
  const [captioner, setCaptioner] = useState('');
  const [steps, setSteps] = useState('');
  const [download, setDownload] = useState('');
  const [picking, setPicking] = useState(false);
  const d = data.data;
  useEffect(() => { if (d && !dirty) setItems(d.items); }, [d, dirty]);
  const vision = (models.data ?? []).filter(m => m.judge && !m.note);
  const model = vision.some(m => m.name === captioner) ? captioner : vision[0]?.name ?? '';
  const style = d ? profile.styles[d.style] : undefined;
  const act = async (key: string, work: () => Promise<void>) => {
    if (busy) return;
    setBusy(key); setError(undefined);
    try { await work(); } catch (e) { setError(message(e)); } finally { setBusy(''); }
  };
  const save = (next: Item[]) => act('save', () => save0(next));
  const edit = (next: Item[]) => { setItems(next); setDirty(true); };
  const submit = (kind: string, params: Record<string, unknown>, done: string) => act(kind, async () => {
    const job = await api<{ id: string }>('/jobs', { method: 'POST', body: { kind, params: { dataset: id, ...params } } });
    toast(`${done}: ${job.id}`); events.emit({ type: 'job', id: job.id });
  });
  const upload = (files: File[]) => act('upload', async () => {
    const added: Item[] = [];
    for (const file of files) {
      const fd = new FormData(); fd.append('file', file);
      added.push({ ref: (await api<{ ref: string }>('/inputs', { method: 'POST', body: fd })).ref, caption: '', source: 'upload' });
    }
    await save0([...items, ...added.filter(a => !items.some(i => i.ref === a.ref))]);
  });
  // act 안에서 다시 act를 부르지 않도록 저장 본체를 따로 둔다.
  const save0 = async (next: Item[]) => {
    const saved = await api<Dataset>(`/datasets/${id}`, { method: 'PUT', body: { base_revision: d!.revision, items: next } });
    setDirty(false); setItems(saved.items); events.emit({ type: 'dataset', id });
  };
  if (data.error) return <Failure message={data.error.message} onRetry={() => void data.refresh()} />;
  if (!d) return <Loading label="데이터셋 읽는 중…" />;
  const empty = items.filter(i => !i.caption.trim()).length;
  const last = d.runs.at(-1);
  return <VStack gap={4}>
    <Card><VStack gap={2}>
      <HStack gap={2} align="center" wrap="wrap"><Heading level={2}>{d.name}</Heading>
        <Badge label={PURPOSES[d.purpose]?.label ?? d.purpose} /><Badge label={`${d.style} 모델용`} /><Badge label={`트리거 ${d.trigger}`} /></HStack>
      <Text color="secondary">{PURPOSES[d.purpose]?.hint} · 그림 {items.length}장 · 캡션 {items.length - empty}장 · 버전 {d.version}</Text>
      {error && <Failure message={error} />}
    </VStack></Card>

    <Card><VStack gap={3} role="region" aria-label="그림과 캡션">
      <HStack justify="between" align="center" gap={2} wrap="wrap">
        <Heading level={2}>그림과 캡션</Heading>
        <HStack gap={2} wrap="wrap">
          <Button label="최근 결과에서 고르기" onClick={() => setPicking(!picking)} aria-expanded={picking} />
          {dirty && <Button variant="primary" label="고친 내용 저장" isLoading={busy === 'save'} onClick={() => void save(items)} />}
        </HStack>
      </HStack>
      <FileInput label="그림 올리기" placeholder="그림 여러 장 고르기 · 20~40장 권장" accept="image/png,image/jpeg,image/gif,image/webp" isMultiple value={[]}
        isDisabled={!!busy || dirty} width="100%" onChange={files => void upload(Array.isArray(files) ? files : files ? [files] : [])} />
      {dirty && <Text size="sm" color="secondary">저장하지 않은 캡션이 있어 그림 추가를 잠시 막았습니다.</Text>}
      {picking && <ResultPicker existing={items} onAdd={refs => void act('pick', () => save0([...items, ...refs]))} />}
      {!items.length && <Empty title="그림을 올리거나 결과에서 고르세요" />}
      <Grid columns={{ minWidth: 220, repeat: 'fill' }} gap={3}>
        {items.map((item, index) => <Card key={item.ref} padding={2}><VStack gap={2}>
          <Thumb path={`/inputs/${item.ref.slice(6)}`} alt={`학습 그림 ${index + 1}`} />
          <TextArea label={`캡션 ${index + 1}`} isLabelHidden rows={3} value={item.caption} placeholder="비어 있음 — 자동 캡션으로 채우거나 직접 쓰세요"
            onChange={caption => edit(items.map((it, i) => i === index ? { ...it, caption } : it))} />
          <HStack justify="between" align="center" gap={2}>
            {d.purpose === 'identity' ? <CheckboxInput label="기준 얼굴" value={!!item.anchor}
              onChange={on => edit(items.map((it, i) => ({ ...it, anchor: i === index ? on : on ? false : it.anchor })))} /> : <span />}
            <Selector label="강도" labelTooltip="이 그림을 얼마나 따라 배울지. 낮추면 덜 닮게 배웁니다." value={String(item.weight ?? 1)} options={WEIGHTS}
              onChange={v => edit(items.map((it, i) => i === index ? { ...it, weight: v === '1' ? undefined : Number(v) } : it))} />
            <Button size="sm" variant="ghost" label="빼기" aria-label={`학습 그림 ${index + 1} 빼기`}
              onClick={() => edit(items.filter((_, i) => i !== index))} />
          </HStack>
        </VStack></Card>)}
      </Grid>
    </VStack></Card>

    <Card><VStack gap={3} role="region" aria-label="자동 캡션">
      <Heading level={2}>자동 캡션</Heading>
      <Text color="secondary">그림을 보는 모델이 빈 캡션을 채웁니다. 학습할 대상(얼굴·그림체·의상)은 적지 않고 그 밖의 것만 적습니다. 그 사이 직접 고친 캡션은 덮지 않습니다.</Text>
      <HStack gap={2} align="end" wrap="wrap">
        <Selector label="캡션 모델" value={model} options={vision.map(m => m.name)} onChange={setCaptioner} isDisabled={!vision.length} />
        <Button label={`빈 캡션 ${empty}개 채우기`} isDisabled={!empty || !model || dirty || !!busy} isLoading={busy === 'dataset.caption'}
          onClick={() => void submit('dataset.caption', { model }, '캡션 작업 접수')} />
      </HStack>
    </VStack></Card>

    <Card><VStack gap={3} role="region" aria-label="학습">
      <Heading level={2}>학습</Heading>
      <Text color="secondary">{`${d.style} 모델용 LoRA를 학습합니다. ${style?.train_blocked ?? ''} 접수하면 GPU 세션에서 바로 실행되고 CU가 나갑니다. 그림 5장 이상, 캡션이 모두 있어야 합니다.`}</Text>
      <HStack gap={2} align="end" wrap="wrap">
        <TextInput label="스텝" labelTooltip="많을수록 잘 외우지만 과하면 다양성을 잃습니다. 그림 수 × 75~100이 흔한 시작점입니다." value={steps}
          placeholder={String(style?.steps ?? 3000)} inputMode="numeric" onChange={setSteps} />
        <TextInput label="미리 받을 스텝" labelTooltip="학습이 끝나면 자동 선택된 것과 함께 바로 받습니다. 나머지는 세션이 살아 있는 동안 아래에서 더 받을 수 있고, 세션이 끝나면 폐기됩니다."
          value={download} placeholder="예: 1500, 2000" onChange={setDownload} />
        <Button variant="primary" label={d.runs.length ? '다시 학습' : '학습 시작'} isLoading={busy === 'dataset.train'}
          isDisabled={!!style?.train_blocked || items.length < 5 || !!empty || dirty || !!busy}
          onClick={() => void submit('dataset.train', { ...(steps.trim() ? { steps: Number(steps) } : {}),
            ...(parseSteps(download).length ? { download: parseSteps(download) } : {}) }, '학습 접수')} />
      </HStack>
      {[...d.runs].reverse().map(run => <RunView key={run.job} run={run} lora={style?.lora_param ?? null} workflow={style?.workflow ?? ''}
        busy={!!busy} onPick={step => void submit('dataset.train', { run: run.job, pick: step }, '체크포인트 바꾸기 접수')}
        onFetch={fetch => void submit('dataset.train', { run: run.job, fetch, session_id: run.session_id }, '체크포인트 받기 접수')} />)}
      {last && style?.lora_param && <Text size="sm" color="secondary">그림이 모자라면: 위 LoRA로 그림을 더 만들고 → 마음에 드는 것을 "최근 결과에서 고르기"로 넣고 → 다시 학습하세요.</Text>}
    </VStack></Card>
  </VStack>;
}

const parseSteps = (text: string) => text.split(/[\s,]+/).filter(Boolean).map(Number);

function RunView({ run, lora, workflow, busy, onPick, onFetch }: {
  run: Run; lora: string | null; workflow: string; busy: boolean; onPick: (step: number) => void; onFetch: (steps: number[]) => void;
}) {
  const [fetching, setFetching] = useState<number[]>([]);
  const remote = run.checkpoints.filter(c => c.local === false).length;
  return <VStack gap={2} padding={3} style={{ border: '1px solid var(--color-border)', borderRadius: 8 }}>
    <HStack gap={2} align="center" justify="between" wrap="wrap">
      <Text weight="bold">{`${run.lora} · ${run.step}스텝 · ${run.by === 'pick' ? '직접 고름' : '자동 선택'}`}</Text>
      {lora && <Button size="sm" label="이 LoRA로 그림 만들기" onClick={() => fillFormFrom({ conditions: {
        workflow, values: { [lora]: run.lora, prompt: `${run.trigger}, ` } } })} />}
    </HStack>
    {run.reason && <Text size="sm" color="secondary">{run.reason}</Text>}
    <Grid columns={{ minWidth: 160, repeat: 'fill' }} gap={2}>
      {run.checkpoints.map(c => <VStack key={c.step} gap={1}>
        {c.samples[0] ? <Thumb path={`/jobs/${encodeURIComponent(run.job)}/outputs/${encodeURIComponent(c.samples[0])}`} alt={`${c.step}스텝 샘플`} />
          : <Text size="sm" color="secondary">샘플 없음</Text>}
        <HStack gap={1} align="center" justify="between">
          <Text size="sm">{c.step}스텝{c.score != null ? ` · 유사도 ${c.score}` : ''}</Text>
          {c.step === run.step ? <Badge label="사용 중" variant="success" />
            : c.local === false ? <CheckboxInput label="받기" aria-label={`${c.step}스텝 받기 고르기`} value={fetching.includes(c.step)}
              onChange={on => setFetching(on ? [...fetching, c.step] : fetching.filter(s => s !== c.step))} />
            : <Button size="sm" variant="ghost" label="이걸로" aria-label={`${c.step}스텝으로 바꾸기`} isDisabled={busy} onClick={() => onPick(c.step)} />}
        </HStack>
      </VStack>)}
    </Grid>
    {remote > 0 && <HStack gap={2} align="center" wrap="wrap">
      <Button size="sm" label={`고른 ${fetching.length}개 받기`} isDisabled={busy || !fetching.length}
        onClick={() => { onFetch(fetching); setFetching([]); }} />
      <Text size="sm" color="secondary">{`받지 않은 체크포인트 ${remote}개는 학습한 세션이 끝나면 폐기됩니다.`}</Text>
    </HStack>}
  </VStack>;
}

function ResultPicker({ existing, onAdd }: { existing: Item[]; onAdd: (items: Item[]) => void }) {
  const { api, events } = useCore();
  const load = useCallback(() => loadGallery(api), [api]);
  const gallery = useResource('gallery', load, ['job'], events);
  const [picked, setPicked] = useState<string[]>([]);
  const [error, setError] = useState<string>();
  const images = (gallery.data ?? []).filter(g => /\.(png|jpe?g|webp|gif)$/i.test(g.out.name)).slice(0, 48);
  const key = (g: typeof images[number]) => `${g.job.id}/${g.out.name}`;
  const add = async () => {
    try {
      const refs: Item[] = [];
      for (const g of images.filter(g => picked.includes(key(g)))) {
        const { ref } = await api<{ ref: string }>('/inputs/from-output', { method: 'POST', body: { job: g.job.id, name: g.out.name } });
        if (!existing.some(i => i.ref === ref) && !refs.some(i => i.ref === ref)) refs.push({ ref, caption: '', source: `${g.job.id}/${g.out.name}` });
      }
      setPicked([]); onAdd(refs);
    } catch (e) { setError(message(e)); }
  };
  return <VStack gap={2} role="region" aria-label="최근 결과에서 고르기">
    {gallery.error && <Failure message={gallery.error.message} />}
    {gallery.loading && !gallery.data && <Loading label="결과 읽는 중…" />}
    <Grid columns={{ minWidth: 110, repeat: 'fill' }} gap={2}>
      {images.map(g => <VStack key={key(g)} gap={1}>
        <Thumb path={`/jobs/${encodeURIComponent(g.job.id)}/outputs/${encodeURIComponent(g.out.name)}`} alt={g.out.name} height={110} />
        <CheckboxInput label="고르기" value={picked.includes(key(g))} aria-label={`${g.out.name} 고르기`}
          onChange={on => setPicked(on ? [...picked, key(g)] : picked.filter(k => k !== key(g)))} />
      </VStack>)}
    </Grid>
    {error && <Failure message={error} />}
    <HStack><Button variant="primary" label={`고른 ${picked.length}장 넣기`} isDisabled={!picked.length} onClick={() => void add()} /></HStack>
  </VStack>;
}

function Thumb({ path, alt, height = 180 }: { path: string; alt: string; height?: number }) {
  const preview = usePreviewPath(path);
  if (preview?.error) return <Failure message={preview.error} compact />;
  return preview?.url ? <img src={preview.url} alt={alt} loading="lazy" style={{ width: '100%', height, objectFit: 'cover', borderRadius: 4 }} />
    : <Loading label={`${alt} 읽는 중`} />;
}
