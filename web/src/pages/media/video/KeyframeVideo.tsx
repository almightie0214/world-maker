import { useCallback, useEffect, useState } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { Selector } from '@astryxdesign/core/Selector';
import { Text } from '@astryxdesign/core/Text';
import { TextArea } from '@astryxdesign/core/TextArea';
import { TextInput } from '@astryxdesign/core/TextInput';
import { Timestamp } from '@astryxdesign/core/Timestamp';
import { VStack } from '@astryxdesign/core/VStack';
import { useCore, useResource } from '../../../core';
import { Video, usePreviewPath } from '../../../outputs/media';
import { Empty, Failure, Loading } from '../../../ui/status';

export interface Segment { prompt: string; seconds: number }
// missing: 내용 판정에서 안 보인 유지할 것([]이면 다 보임, null이면 판정 없음). 판정을 안 했으면 없다.
interface Candidate { name: string; similarity: number | null; missing?: string[] | null }
interface Keyframe { index: number; prompt: string; pick: string | null; ok: boolean | null; candidates: Candidate[] }
export interface StillsJob {
  id: string; kind: string; state: string; created_at: string; error?: string | null;
  params: { keyframes?: string[]; character?: string; segments?: Segment[]; storyboard?: string };
  result: { keyframes: Keyframe[]; review: 'pass' | 'needs_review' | 'unchecked'; render: string | null; segments?: Segment[] | null;
    face_review?: 'on' | 'off'; content_review?: 'on' | 'off' } | null;
}
export interface Storyboard {
  id: string; state: string; created_at: string; error?: string | null; params: { idea: string; character?: string };
  result: { constants: string[]; keyframes: string[]; segments: Segment[]; character: string | null; attempts: number; model: string } | null;
}
interface RenderJob { id: string; state: string; created_at: string; error?: string | null; params: { stills: string }; result: { video: string } | null }
interface PackRow { id: string; name: string; token: string; stages: Record<string, string> }
interface PromptModel { name: string; note: string | null; judge?: boolean }

const reviewLabel = { pass: ['자동 검수 통과', 'success'], needs_review: ['검수 필요', 'warning'], unchecked: ['미확인 (자동 검수 없음)', 'neutral'] } as const;
const lines = (text: string) => text.split('\n').map(line => line.trim()).filter(Boolean);
const SECONDS = ['4', '4.5', '5'];  // h3-fl2va 최소 4초와 3~5초 단위가 겹치는 곳

type Review = { key: string; problems: string[]; error?: undefined } | { key: string; problems?: undefined; error: string };

/** 프롬프트 검수는 서버(POST /video/review, 규칙은 video.review_prompts 한 곳)에 묻는다. 쓰다 잠깐 멈추면 다시 묻고,
 *  지금 칸과 같은 내용의 답만 쓴다. 키프레임이 둘 이상일 때부터 묻는다. */
export function usePromptReview(body: { constants: string[]; keyframes: string[]; segments?: Segment[] }) {
  const { api } = useCore();
  const key = JSON.stringify(body);
  const [review, setReview] = useState<Review>();
  useEffect(() => {
    if (body.keyframes.length < 2) return;
    let live = true;
    const timer = setTimeout(() => {
      api<{ problems: string[] }>('/video/review', { method: 'POST', body: JSON.parse(key) })
        .then(r => { if (live) setReview({ key, problems: r.problems }); })
        .catch((reason: Error) => { if (live) setReview({ key, error: reason.message }); });
    }, 250);
    return () => { live = false; clearTimeout(timer); };
  }, [api, key, body.keyframes.length]);
  const current = review?.key === key ? review : undefined;
  return { checked: !!current?.problems, problems: current?.problems ?? [], error: current?.error };
}

export default function KeyframeVideo() {
  const { api, events, toast } = useCore();
  const loadPacks = useCallback(() => api<PackRow[]>('/packs'), [api]);
  const packs = useResource('video:packs', loadPacks, ['pack', 'job'], events);
  const loadStills = useCallback(() => api<StillsJob[]>('/jobs?kind=video.stills&limit=20'), [api]);
  const stills = useResource('video:stills', loadStills, ['job'], events);
  const ready = (packs.data ?? []).filter(p => p.stages.S4 === '확정');
  const loadModels = useCallback(() => api<PromptModel[]>('/prompt-models'), [api]);
  const models = useResource('video:prompt-models', loadModels, [], events);
  const judges = (models.data ?? []).filter(m => m.judge && !m.note);
  const [judgePick, setJudge] = useState<string>();
  // 기본은 쓸 수 있는 첫 판정 모델 — 내용 검수는 따로 켜지 않아도 돈다. 'off'는 일부러 끈 것.
  const judge = judgePick === 'off' ? undefined : judges.find(m => m.name === judgePick)?.name ?? judges[0]?.name;
  const [character, setCharacter] = useState('');
  const [frames, setFrames] = useState('');
  const [keep, setKeep] = useState('');
  const [candidates, setCandidates] = useState('2');
  const [auto, setAuto] = useState(true);
  const [segments, setSegments] = useState<Segment[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [open, setOpen] = useState<string>();
  const keyframes = lines(frames);
  const constants = lines(keep);
  const gaps = Math.max(keyframes.length - 1, 0);
  const segs = Array.from({ length: gaps }, (_, i) => segments[i] ?? { prompt: '', seconds: 5 });
  const setSeg = (i: number, patch: Partial<Segment>) => setSegments(Array.from({ length: gaps }, (_, j) => j === i ? { ...segs[j], ...patch } : segs[j]));
  const review = usePromptReview({ constants, keyframes, ...(auto ? { segments: segs } : {}) });
  const problems = review.problems;
  const canSubmit = !busy && !!character && review.checked && !problems.length;
  // 장면 목록(사람이 쓴 것이든 LLM이 쓴 것이든)을 고쳐 쓸 수 있게 폼에 채운다.
  const fill = (sb: NonNullable<Storyboard['result']>) => {
    setFrames(sb.keyframes.join('\n')); setKeep(sb.constants.join('\n')); setSegments(sb.segments); setAuto(true);
    if (sb.character) setCharacter(sb.character);
  };
  const post = async (params: Record<string, unknown>) => {
    setBusy(true); setError(undefined);
    try {
      const job = await api<{ id: string }>('/jobs', { method: 'POST', body: { kind: 'video.stills', params: { ...params, ...(judge ? { judge } : {}) } } });
      toast(`접수: ${job.id}`); events.emit({ type: 'job', id: job.id }); setOpen(job.id);
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  };
  const submit = async () => {
    if (!canSubmit) return;
    await post({ character, keyframes, constants, candidates: Number(candidates), ...(auto ? { segments: segs } : {}) });
  };
  return <VStack gap={4}>
    <Text color="secondary">장면 목록을 쓰고(사람·LLM), 3~5초 간격의 스틸샷을 만들어 검수한 뒤, 스틸 사이를 영상으로 잇습니다.</Text>
    <StoryboardCard ready={ready} onFill={fill} onStills={id => void post({ storyboard: id, candidates: Number(candidates) })} busy={busy} />
    <Card><VStack gap={4}><Heading level={2}>새 영상</Heading>
      <form onSubmit={event => { event.preventDefault(); void submit(); }}><FormLayout>
        {packs.error ? <Failure message={`캐릭터 읽기 실패: ${packs.error.message}`} />
          : <Selector label="캐릭터" value={character} onChange={setCharacter} isDisabled={!packs.data}
            options={[{ value: '', label: ready.length ? '캐릭터를 고르세요' : '정체성 LoRA(S4)가 있는 캐릭터가 없습니다' },
              ...ready.map(p => ({ value: p.id, label: `${p.name} · ${p.token}` }))]} />}
        <TextArea label="장면 내내 유지할 것 (한 줄에 하나: 옷·장소·빛)" rows={3} value={keep} onChange={setKeep}
          placeholder={'navy wool coat\nrainy harbor pier at dusk'} />
        <TextArea label="키프레임 (한 줄에 한 장면, 차례대로)" rows={5} value={frames} onChange={setFrames}
          placeholder={'navy wool coat, rainy harbor pier at dusk, standing by the railing\n…'} />
        {review.error && <Failure message={`프롬프트 검수를 묻지 못했습니다: ${review.error}`} compact />}
        {problems.length > 0 && <section aria-label="프롬프트 검수"><VStack gap={1}>
          {problems.map(problem => <Text key={problem} color="secondary">{`프롬프트 검수: ${problem}`}</Text>)}
        </VStack></section>}
        <Selector label="내용 검수 모델 (유지할 것이 그림에 실제로 보이는지)" value={judge ?? 'off'} onChange={setJudge}
          isDisabled={!models.data} options={[...judges.map(m => ({ value: m.name, label: m.name })),
            { value: 'off', label: judges.length ? '내용 검수 안 함' : '그림을 보는 모델이 없습니다 — 내용 검수 안 함' }]} />
        <Selector label="키프레임마다 후보" value={candidates} onChange={setCandidates} options={['1', '2', '3', '4'].map(value => ({ value, label: `${value}장` }))} />
        <CheckboxInput label="자동 검수를 다 통과하면 바로 영상화" value={auto} onChange={setAuto} />
        {auto && segs.map((seg, i) => <HStack key={i} gap={2} align="end" wrap="wrap">
          <TextInput label={`구간 ${i + 1} 움직임 (${i + 1}→${i + 2})`} value={seg.prompt} onChange={prompt => setSeg(i, { prompt })} />
          <Selector label="초" value={String(seg.seconds)} onChange={value => setSeg(i, { seconds: Number(value) })} options={SECONDS.map(value => ({ value, label: `${value}초` }))} />
        </HStack>)}
        {error && <Failure message={error} />}
        <HStack gap={2}><Button type="submit" label="스틸샷 만들기" variant="primary" isDisabled={!canSubmit} isLoading={busy} /></HStack>
        <Text color="secondary">접수하면 확인 없이 세션을 열어 진행하고 CU가 나갑니다.</Text>
      </FormLayout></form>
    </VStack></Card>
    <Card><VStack gap={4}><Heading level={2}>검수·영상화</Heading>
      {stills.error && <Failure message={stills.error.message} onRetry={() => void stills.refresh()} />}
      {!stills.data && !stills.error && <Loading label="스틸샷 작업을 읽는 중…" />}
      {stills.data && !stills.data.length && <Empty title="아직 스틸샷 작업이 없습니다." />}
      {stills.data?.map(job => <StillsCard key={job.id} job={job} open={open === job.id} onToggle={() => setOpen(open === job.id ? undefined : job.id)} />)}
    </VStack></Card>
  </VStack>;
}

export function StillsCard({ job, open, onToggle }: { job: StillsJob; open: boolean; onToggle: () => void }) {
  const { api, events, toast } = useCore();
  const result = job.result;
  const [picks, setPicks] = useState<Record<string, string>>({});
  const frameCount = result?.keyframes.length ?? job.params.keyframes?.length ?? 0;
  const [segments, setSegments] = useState<Segment[]>(() => result?.segments ?? job.params.segments
    ?? Array.from({ length: Math.max(frameCount - 1, 0) }, () => ({ prompt: '', seconds: 5 })));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const loadRenders = useCallback(async () => (await api<RenderJob[]>('/jobs?kind=video.render&limit=100'))
    .filter(r => r.params.stills === job.id), [api, job.id]);
  const renders = useResource(`video:renders:${job.id}`, loadRenders, ['job'], events);
  const chosen = (k: Keyframe) => picks[String(k.index)] ?? k.pick;
  const ready = !!result && result.keyframes.every(k => chosen(k)) && segments.every(s => s.prompt.trim());
  const render = async () => {
    if (!ready || busy) return;
    setBusy(true); setError(undefined);
    try {
      const made = await api<{ id: string }>('/jobs', { method: 'POST', body: { kind: 'video.render', params: { stills: job.id, segments, picks } } });
      toast(`영상화 접수: ${made.id}`); events.emit({ type: 'job', id: made.id });
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  };
  const [label, tone] = result ? reviewLabel[result.review] : [job.state === 'failed' ? '실패' : '진행 중', job.state === 'failed' ? 'error' : 'info'] as const;
  return <Card role="article" aria-label={`스틸샷 ${job.id}`}><VStack gap={3}>
    <HStack gap={2} align="center" wrap="wrap">
      <Text weight="bold">{job.params.character ?? (job.params.storyboard ? '장면 목록' : '캐릭터 없음')} · 키프레임 {frameCount}개</Text>
      <Badge label={label} variant={tone} /><Timestamp value={job.created_at} format="date_time" />
      <Button label={open ? '접기' : '검수 열기'} size="sm" onClick={onToggle} isDisabled={!result} />
    </HStack>
    {job.error && <Failure message={job.error} />}
    {open && result && <VStack gap={4}>
      {result.keyframes.map(k => <section key={k.index} aria-label={`키프레임 ${k.index + 1}`}><VStack gap={2}>
        <HStack gap={2} align="center" wrap="wrap"><Text weight="bold">{`${k.index + 1}. ${k.prompt}`}</Text>
          {k.ok === false && !picks[String(k.index)] && <Badge label="자동 검수 실패 — 후보를 고르세요" variant="warning" />}</HStack>
        <Grid columns={{ minWidth: 130, repeat: 'fill' }} gap={2}>
          {k.candidates.map(c => <CandidateCard key={c.name} job={job.id} candidate={c}
            selected={chosen(k) === c.name} onPick={() => setPicks({ ...picks, [String(k.index)]: c.name })} />)}
        </Grid>
        {k.index < result.keyframes.length - 1 && <HStack gap={2} align="end" wrap="wrap">
          <TextInput label={`구간 ${k.index + 1} 움직임 (${k.index + 1}→${k.index + 2})`} value={segments[k.index].prompt}
            onChange={prompt => setSegments(segments.map((s, j) => j === k.index ? { ...s, prompt } : s))} />
          <Selector label="초" value={String(segments[k.index].seconds)} options={SECONDS.map(value => ({ value, label: `${value}초` }))}
            onChange={value => setSegments(segments.map((s, j) => j === k.index ? { ...s, seconds: Number(value) } : s))} />
        </HStack>}
      </VStack></section>)}
      {error && <Failure message={error} />}
      <HStack gap={2}><Button label="이 스틸로 영상화" variant="primary" isDisabled={!ready || busy} isLoading={busy} onClick={() => void render()} /></HStack>
      {renders.data?.map(r => <RenderRow key={r.id} job={r} />)}
    </VStack>}
  </VStack></Card>;
}

function CandidateCard({ job, candidate: { name, similarity, missing }, selected, onPick }: { job: string; candidate: Candidate; selected: boolean; onPick: () => void }) {
  const preview = usePreviewPath(`/jobs/${encodeURIComponent(job)}/outputs/${encodeURIComponent(name)}`);
  return <Card><VStack gap={2}>
    {preview?.error ? <Failure message={preview.error} compact /> : preview?.url
      ? <img src={preview.url} alt={`후보 ${name}`} loading="lazy" style={{ width: '100%', height: 170, objectFit: 'cover', borderRadius: 4 }} />
      : <Loading label={`${name} 읽는 중`} />}
    <HStack gap={1} wrap="wrap">{similarity != null && <Badge label={`유사도 ${similarity}`} />}
      {missing === null && <Badge label="내용 판정 없음" />}
      {missing && (missing.length ? <Badge label={`안 보임: ${missing.join(', ')}`} variant="warning" /> : <Badge label="유지할 것 보임" variant="success" />)}
      {selected && <Badge label="고름" variant="success" />}</HStack>
    {!selected && <Button label="이걸로" size="sm" onClick={onPick} />}
  </VStack></Card>;
}

function RenderRow({ job }: { job: RenderJob }) {
  return <VStack gap={2}>
    <HStack gap={2} align="center"><Text>{`영상화 ${job.id}`}</Text>
      <Badge label={job.state === 'succeeded' ? '완료' : job.state === 'failed' ? '실패' : '진행 중'}
        variant={job.state === 'succeeded' ? 'success' : job.state === 'failed' ? 'error' : 'info'} /></HStack>
    {job.error && <Failure message={job.error} />}
    {job.state === 'succeeded' && job.result && <FinalVideo job={job.id} name={job.result.video} />}
  </VStack>;
}

function FinalVideo({ job, name }: { job: string; name: string }) {
  const preview = usePreviewPath(`/jobs/${encodeURIComponent(job)}/outputs/${encodeURIComponent(name)}`);
  return preview?.error ? <Failure message={preview.error} /> : preview?.url ? <Video src={preview.url} playing /> : <Loading label="영상 읽는 중" />;
}

function StoryboardCard({ ready, onFill, onStills, busy }: {
  ready: PackRow[]; onFill: (sb: NonNullable<Storyboard['result']>) => void; onStills: (id: string) => void; busy: boolean;
}) {
  const { api, events, toast } = useCore();
  const loadModels = useCallback(() => api<{ name: string; note: string | null }[]>('/prompt-models'), [api]);
  const models = useResource('video:prompt-models', loadModels, [], events);
  const loadBoards = useCallback(() => api<Storyboard[]>('/jobs?kind=video.storyboard&limit=10'), [api]);
  const boards = useResource('video:storyboards', loadBoards, ['job'], events);
  const usable = (models.data ?? []).filter(m => !m.note);
  const [model, setModel] = useState('');
  const [character, setCharacter] = useState('');
  const [idea, setIdea] = useState('');
  const [count, setCount] = useState('4');
  const [writing, setWriting] = useState(false);
  const [error, setError] = useState<string>();
  const chosen = usable.some(m => m.name === model) ? model : usable[0]?.name ?? '';
  const write = async () => {
    if (!chosen || !idea.trim() || writing) return;
    setWriting(true); setError(undefined);
    try {
      const params: Record<string, unknown> = { model: chosen, idea, keyframes: Number(count) };
      if (character) params.character = character;
      const job = await api<{ id: string }>('/jobs', { method: 'POST', body: { kind: 'video.storyboard', params } });
      toast(`장면 목록 쓰기 접수: ${job.id}`); events.emit({ type: 'job', id: job.id });
    } catch (reason) { setError((reason as Error).message); }
    finally { setWriting(false); }
  };
  return <Card><VStack gap={4}><Heading level={2}>장면 목록 쓰기 (LLM)</Heading>
    <Text color="secondary">아이디어를 주면 LLM이 유지할 것·키프레임·구간을 씁니다. 프롬프트 검수를 통과한 목록만 나오고, 걸리면 이유를 붙여 한 번 다시 씁니다. 직접 쓰려면 아래 새 영상 칸에 바로 쓰세요.</Text>
    <form onSubmit={event => { event.preventDefault(); void write(); }}><FormLayout>
      {models.error ? <Failure message={`모델 읽기 실패: ${models.error.message}`} />
        : <Selector label="모델" value={chosen} onChange={setModel} isDisabled={!models.data}
          options={usable.length ? usable.map(m => ({ value: m.name, label: m.name })) : [{ value: '', label: '쓸 수 있는 모델이 없습니다' }]} />}
      <Selector label="캐릭터 (정본 외형을 참고)" value={character} onChange={setCharacter}
        options={[{ value: '', label: '없음' }, ...ready.map(p => ({ value: p.id, label: `${p.name} · ${p.token}` }))]} />
      <TextArea label="아이디어" rows={3} value={idea} onChange={setIdea} placeholder="비 오는 항구에서 배웅하다 돌아서는 장면" />
      <Selector label="키프레임 수" value={count} onChange={setCount} options={['2', '3', '4', '5', '6', '8'].map(value => ({ value, label: `${value}장` }))} />
      {error && <Failure message={error} />}
      <HStack gap={2}><Button type="submit" label="장면 목록 쓰기" isDisabled={!chosen || !idea.trim() || writing} isLoading={writing} /></HStack>
    </FormLayout></form>
    {boards.data?.map(board => <Card key={board.id} role="article" aria-label={`장면 목록 ${board.id}`}><VStack gap={2}>
      <HStack gap={2} align="center" wrap="wrap"><Text weight="bold">{board.params.idea}</Text>
        <Badge label={board.state === 'succeeded' ? `검수 통과 · ${board.result?.attempts}번째` : board.state === 'failed' ? '실패' : '쓰는 중'}
          variant={board.state === 'succeeded' ? 'success' : board.state === 'failed' ? 'error' : 'info'} />
        <Timestamp value={board.created_at} format="date_time" /></HStack>
      {board.error && <Failure message={board.error} />}
      {board.result && <>
        <Text color="secondary">{`유지할 것: ${board.result.constants.join(' · ') || '없음'}`}</Text>
        {board.result.keyframes.map((frame, i) => <Text key={i} size="sm">{`${i + 1}. ${frame}${board.result!.segments[i] ? `  →  ${board.result!.segments[i].prompt} (${board.result!.segments[i].seconds}초)` : ''}`}</Text>)}
        <HStack gap={2} wrap="wrap">
          <Button label="새 영상 칸에 채워 고치기" size="sm" onClick={() => onFill(board.result!)} />
          <Button label="이대로 스틸샷" size="sm" variant="primary" isDisabled={busy} onClick={() => onStills(board.id)} />
        </HStack>
      </>}
    </VStack></Card>)}
  </VStack></Card>;
}
