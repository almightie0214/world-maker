import { useCallback, useEffect, useRef, useState } from 'react';
import { Avatar } from '@astryxdesign/core/Avatar';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { Dialog, DialogHeader } from '@astryxdesign/core/Dialog';
import { Selector } from '@astryxdesign/core/Selector';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { Text } from '@astryxdesign/core/Text';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Markdown } from '@astryxdesign/core/Markdown';
import { CodeBlock } from '@astryxdesign/core/CodeBlock';
import { Empty, Failure, Loading } from '../../ui/status';
import { useCore, useResource } from '../../core';
import { useRouteParam } from '../../nav/route';
import { DangerConfirm } from '../../ui/danger/DangerConfirm';
import { PageHeader } from '../../ui/PageHeader';
import { useMobile } from '../../shell/useMobile';
import {
  continueParams, locked, message, openRun, rowCast, rowKey, rowName, rowStatus, steps,
  type Params, type PipelineRow, type PipelineRun, type Profile, type World,
} from './pipeline/model';
import { usePipelineDraft } from './pipeline/state';
import type { PackSummary } from './factory/factoryState';
import { CharacterWorkspace } from './factory/CharacterWorkspace';
import { RegistryDrawer } from './factory/RegistryDrawer';
import { ConceptStart } from './factory/ConceptStart';
import { NoPackJobs } from './factory/NoPackJobs';
import { CharacterStages } from './CharacterStages';

interface Output { target: string; job: string; kind: 'report' | 'log'; text?: string; error?: string }
const address = (id?: string) => `#/characters/list${id ? `/${encodeURIComponent(id)}` : ''}`;
const identity = (row: PipelineRow) => row.pack ?? rowKey(row);
const stageNames: Record<string, string> = {
  concept: '컨셉 생성', canon: '설정 문서 생성', coverage: '학습 계획표 생성',
  items: '질문·답 생성', eval: '시험 문항 생성', audit: '전체 검사',
  repair: '검사에 걸린 질문·답 수정', 'bake-wait': '학습 차례 대기', bake: '학습',
};
function runSummary(run: PipelineRun) {
  if (run.state === 'queued') return '차례 대기';
  if (run.state === 'running') return steps[run.step ?? ''] || '진행 중';
  const state = ({ succeeded: '실행 완료', failed: '실행 실패', cancelled: '실행 취소' } as Record<string, string>)[run.state]
    ?? `실행 상태: ${run.state}`;
  return `${state} · ${run.step ? `마지막 단계: ${stageNames[run.step] ?? run.step}` : '단계 기록 없음'}`;
}
const stopped = (row: PipelineRow) => !locked(row) && row.run?.state === 'failed' && !(row.run.through === 'bake'
  ? row.bake?.verified === true && row.bake.pass === true : row.character === 'ready');
const stopText = (row: PipelineRow) => `${['bake', 'bake-wait'].includes(row.run?.stop?.at ?? '') ? '학습' : '생성'}에서 멈춤 — ${row.run?.stop?.reason || '사유 기록 없음'}`;

export default function Characters() {
  const { api, events, toast } = useCore();
  const param = useRouteParam();
  const mobile = useMobile();
  const loadRows = useCallback(() => api<PipelineRow[]>('/pipeline'), [api]);
  const loadPacks = useCallback(() => api<PackSummary[]>('/packs'), [api]);
  const loadWorlds = useCallback(async () => {
    try { return await api<{ worlds: World[] }>('/pack-registry/_worlds.json'); }
    catch (error) {
      if ((error as { status?: number }).status === 404) return { worlds: [] as World[] };
      throw error;
    }
  }, [api]);
  const loadProfile = useCallback(() => api<Profile>('/kiln/profile'), [api]);
  const loadStyles = useCallback(() => api<{ styles: Record<string, { train_blocked: string | null }> }>('/visual/profile'), [api]);
  const rows = useResource('pipeline:rows', loadRows, ['job', 'pack'], events);
  // 단계는 원본뿐 아니라 감사·학습 작업 결과에서도 계산된다.
  const packs = useResource('factory:packs', loadPacks, ['job', 'pack', 'registry'], events);
  const worlds = useResource('pipeline:worlds', loadWorlds, [], events);
  const profile = useResource('pipeline:profile', loadProfile, [], events);
  const visualProfile = useResource('pipeline:styles', loadStyles, [], events);
  // 그림 단계는 학습까지 되는 작풍만 고를 수 있다(레퍼런스만 뽑는 작풍은 그림 탭에서 따로).
  const styles = Object.entries(visualProfile.data?.styles ?? {}).filter(([, s]) => !s.train_blocked).map(([name]) => name);
  useEffect(() => events.on('registry', event => {
    if (event.name === '_worlds.json') void worlds.refresh();
  // eslint-disable-next-line react-hooks/exhaustive-deps -- worlds.refresh is the stable member used here.
  }), [events, worlds.refresh]);
  const { form, pending, draft } = usePipelineDraft(api);
  useEffect(() => {
    if (!worlds.loading && !worlds.error && worlds.data) draft.choices({ worlds: worlds.data.worlds });
  }, [worlds.data, worlds.loading, worlds.error, draft]);
  useEffect(() => {
    if (!rows.loading && !rows.error && rows.data) draft.choices({ rows: rows.data });
  }, [rows.data, rows.loading, rows.error, draft]);
  useEffect(() => {
    if (!profile.loading && !profile.error && profile.data) draft.choices({ profile: profile.data });
  }, [profile.data, profile.loading, profile.error, draft]);
  useEffect(() => {
    if (!visualProfile.loading && !visualProfile.error && visualProfile.data) draft.choices({ styles });
  // eslint-disable-next-line react-hooks/exhaustive-deps -- styles is derived from visualProfile.data, which is listed.
  }, [visualProfile.data, visualProfile.loading, visualProfile.error, draft]);
  const [newOpen, setNewOpen] = useState(false);
  const [registryOpen, setRegistryOpen] = useState(false);
  const [progressRequest, setProgressRequest] = useState(0);
  const [cancelRow, setCancelRow] = useState<PipelineRow>();
  const cancelJob = cancelRow?.run?.job;
  const [output, setOutput] = useState<Output>();
  const generation = useRef(0);
  const allRows = rows.data ?? [];
  const allWorlds = worlds.data?.worlds ?? [];
  const p = profile.error ? undefined : profile.data;
  const selectedPack = allRows.find(row => row.pack === form.pack);
  const selected = allRows.find(row => identity(row) === param)
    ?? allRows.find(row => row.run && `job:${row.run.job}` === param);
  // 팩 없는 실행은 팩 배정 뒤에도 같은 run.job이다. 주소는 새 팩의 정식 주소로 이어 준다.
  const selectedId = selected?.pack;
  useEffect(() => {
    if (selectedId && param !== selectedId) location.replace(address(selectedId));
  }, [selectedId, param]);
  const bakeOptions = p && p.models.includes(form.model) && p.gpus.includes(form.gpu)
    ? { model: form.model, gpu: form.gpu } : undefined;
  const startDisabled = pending.has('start') || !rows.data
    || (form.origin === 'pack' && (!selectedPack || locked(selectedPack) || pending.has(rowKey(selectedPack))))
    || (form.through === 'bake' && !bakeOptions);
  async function submit(kind: string, params: Params) {
    const job = await api<{ id: string }>('/jobs', { method: 'POST', body: { kind, params } });
    toast(`접수: ${job.id}`);
    await rows.refresh();
  }
  function rowSubmit(row: PipelineRow, kind: string, params: Params) {
    if (locked(row)) return;
    void draft.operation(rowKey(row), () => submit(kind, params)).catch(error => toast(message(error)));
  }
  function start() {
    if (startDisabled) return;
    const params: Params = { through: form.through };
    if (form.origin === 'pack') params.pack = form.pack;
    else if (form.world) params.world = form.world;
    else params.slots = {};
    if (form.through === 'bake') Object.assign(params, bakeOptions);
    if (form.style) params.style = form.style;
    const keys = form.origin === 'pack' && form.pack ? ['start', `pack:${form.pack}`] : 'start';
    void draft.operation(keys, async () => {
      await submit('pipeline.run', params);
      setNewOpen(false);
    }).catch(error => toast(message(error)));
  }
  async function showOutput(row: PipelineRow, job: string, kind: 'report' | 'log') {
    location.hash = address(identity(row));
    setProgressRequest(value => value + 1);
    const at = ++generation.current;
    const target = rowKey(row);
    setOutput({ target, job, kind });
    const path = kind === 'report' ? `/jobs/${encodeURIComponent(job)}/outputs/report.md` : `/jobs/${encodeURIComponent(job)}/logs?offset=0`;
    try {
      const text = await (await api(path, { raw: true })).text();
      if (at === generation.current) setOutput({ target, job, kind, text: text || '로그가 없습니다.' });
    } catch (error) {
      if (at === generation.current) setOutput({ target, job, kind, error: message(error) });
    }
  }
  const created = (id: string) => { setNewOpen(false); location.hash = address(id); void rows.refresh(); void packs.refresh(); };
  const action = (row: PipelineRow) => <NextAction row={row}
    pending={pending.has(rowKey(row))} bakeOptions={bakeOptions} onSubmit={rowSubmit}
    onCancel={setCancelRow} onReport={() => void showOutput(row, row.bake!.job, 'report')} />;
  const packFor = (row: PipelineRow) => packs.data?.find(pack => pack.id === row.pack);
  return <VStack as="section" gap={6} aria-label="캐릭터">
    {!param ? <>
      <PageHeader title="캐릭터" description={`${allRows.length}명`} actions={<HStack gap={2} wrap="wrap">
        <Button label="공통 레지스트리" variant="secondary" onClick={() => setRegistryOpen(true)} />
        <Button label="새 캐릭터" onClick={() => setNewOpen(true)} />
      </HStack>} />
      {rows.data?.length === 0 && <Empty title="아직 캐릭터가 없습니다." description="새로 시작해 보세요." />}
      <Grid columns={mobile ? 1 : { minWidth: 270, repeat: 'fill' }} gap={4} align="start">
        {allRows.map(row => {
          const name = rowName(row, allWorlds);
          const status = rowStatus(row);
          return <Card key={rowKey(row)} role="region" aria-label={name} tabIndex={0} style={{ minWidth: 0, cursor: 'pointer' }}
            onClick={event => { if (!(event.target as HTMLElement).closest('button,a')) location.hash = address(identity(row)); }}
            onKeyDown={event => { if (event.target === event.currentTarget && ['Enter', ' '].includes(event.key)) { event.preventDefault(); location.hash = address(identity(row)); } }}>
            <VStack gap={3}>
              <HStack gap={3} align="center"><Avatar name={name.slice(0, 1)} alt={name} size={48} shape="rounded" tooltip={false} />
                <VStack gap={1} style={{ minWidth: 0 }}><Heading level={2}>{name}</Heading>
                  <Text color="secondary" wordBreak="break-word">{[row.token, row.version, ...rowCast(row, allWorlds)].filter(Boolean).join(' · ')}</Text>
                  <Badge label={status.text} variant={status.tone} />
                </VStack>
              </HStack>
              <CharacterStages row={row} pack={packFor(row)} />
              <HStack justify="between" align="center"><HStack />{action(row)}</HStack>
            </VStack>
          </Card>;
        })}
      </Grid>
      <NoPackJobs onCreated={created} />
    </> : <>
      <Button label="← 캐릭터" variant="ghost" href={address()} />
      {selected ? <VStack gap={4} key={identity(selected)}>
        <HStack gap={3} align="center" wrap="wrap">
          <Avatar name={rowName(selected, allWorlds).slice(0, 1)} alt={rowName(selected, allWorlds)} size={48} shape="rounded" tooltip={false} />
          <PageHeader title={rowName(selected, allWorlds)} description={[selected.token, selected.version, ...rowCast(selected, allWorlds)].filter(Boolean).join(' · ')} />
          <Badge label={rowStatus(selected).text} variant={rowStatus(selected).tone} />
          <HStack gap={2} wrap="wrap" style={{ marginInlineStart: 'auto' }}>
            {canSendToBake(selected) && <Button label="학습까지 보내기" isDisabled={pending.has(rowKey(selected)) || !bakeOptions}
              onClick={() => bakeOptions && rowSubmit(selected, 'pipeline.run', { pack: selected.pack, through: 'bake', ...bakeOptions })} />}
          </HStack>
        </HStack>
        <Card><VStack gap={4}>
          <CharacterStages row={selected} pack={packFor(selected)} variant="detail" />
          <Card variant="muted" role="region" aria-label="다음 할 일"><HStack gap={4} justify="between" align="center" wrap="wrap">
            <VStack gap={1}><Heading level={2}>다음 할 일</Heading>
              <Text>{stopped(selected) ? stopText(selected) : selected.stale.length ? `재실행 필요: ${selected.stale.join(', ')}` : rowStatus(selected).text}</Text>
            </VStack>{action(selected)}
          </HStack></Card>
        </VStack></Card>
        <CharacterWorkspace id={selected.pack ?? undefined} refreshPacks={packs.refresh} progressRequest={progressRequest} progress={<Card><VStack gap={4}>
          <Heading level={2}>진행</Heading>
          {selected.run ? <>
            <Text>{selected.run.job} · {selected.run.through === 'bake' ? '학습까지' : '캐릭터까지'}</Text>
            <Text>{runSummary(selected.run)}</Text>
            <CharacterStages row={selected} pack={packFor(selected)} variant="progress" />
            {stopped(selected) && <Text>{stopText(selected)}</Text>}
            <HStack gap={2} wrap="wrap">
              <Button label="로그" variant="secondary" onClick={() => void showOutput(selected, selected.run!.job, 'log')} />
              {stopped(selected) && <Button label="이유 보기" variant="secondary" onClick={() => void showOutput(selected, selected.run!.stop?.job || selected.run!.job, 'log')} />}
            </HStack>
          </> : <Text>실행 기록 없음</Text>}
          {selected.bake && <Button label="리포트" variant="secondary" onClick={() => void showOutput(selected, selected.bake!.job, 'report')} />}
          {output && (output.target === rowKey(selected) || (selected.run && output.target === `job:${selected.run.job}`)) && <VStack role="region" aria-label="리포트 · 멈춘 이유" gap={3}>
            <Heading level={3}>{output.job} · {output.kind === 'report' ? '리포트' : '로그'}</Heading>
            {output.error ? <Failure message={output.error} /> : output.text === undefined ? <Loading label={`${output.job} 읽는 중…`} />
              : output.kind === 'report' ? <Markdown density="compact">{output.text}</Markdown> : <CodeBlock code={output.text} isWrapped maxHeight="60dvh" hasCopyButton />}
            <Button label="닫기" variant="secondary" onClick={() => { generation.current++; setOutput(undefined); }} />
          </VStack>}
        </VStack></Card>} />
      </VStack> : rows.data && <Empty title="캐릭터를 찾을 수 없습니다." />}
    </>}
    {rows.error && <Failure message={`진행 상황 읽기 실패: ${rows.error.message}`} />}
    {!rows.data && !rows.error && <Loading label="읽는 중…" />}
    {packs.error && <Failure message={`단계 읽기 실패: ${packs.error.message}`} />}
    <RegistryDrawer open={registryOpen} onOpenChange={setRegistryOpen} />
    <Dialog aria-label="새 캐릭터" purpose="form" isOpen={newOpen} onOpenChange={setNewOpen} width={600} maxHeight="90dvh">
      <VStack gap={4} minHeight={0} isScrollable style={{ maxHeight: '80dvh' }}>
        <DialogHeader title="새 캐릭터" onOpenChange={setNewOpen} />
        <Selector label="출발" value={form.origin} onChange={value => draft.update('origin', value)}
          options={[{ value: 'slots', label: '새 캐릭터' }, { value: 'pack', label: '있는 캐릭터' }, { value: 'concept', label: '컨셉부터' }]} />
        {newOpen && (form.origin === 'concept' ? <ConceptStart onCreated={created} /> : <form onSubmit={event => { event.preventDefault(); start(); }}>
          <FormLayout>
            {form.origin === 'slots' ? <>
              <Selector label="세계" value={form.world} onChange={value => draft.update('world', value)}
                options={[{ value: '', label: '세계 미지정 — 자유롭게' }, ...(form.world && !allWorlds.some(world => world.id === form.world) ? [{ value: form.world, label: form.world }] : []), ...allWorlds.map(world => ({ value: world.id, label: world.genre ? `${world.name} · ${world.genre}` : world.name }))]} />
              <Text>세계는 세계 탭에서 만들고 고칩니다.</Text>
            </> : <Selector label="팩" value={form.pack} onChange={value => draft.update('pack', value)}
              options={[{ value: '', label: '팩을 고르세요' }, ...(form.pack && !selectedPack ? [{ value: form.pack, label: form.pack }] : []), ...allRows.filter(row => row.pack).map(row => ({ value: row.pack!, label: `${row.name} · ${row.token}` }))]} />}
            <Selector label="어디까지" value={form.through} onChange={value => draft.update('through', value)}
              options={[{ value: 'character', label: '캐릭터까지' }, { value: 'bake', label: '학습까지' }]} />
            <Selector label="그림 단계" value={form.style} onChange={value => draft.update('style', value)}
              options={[{ value: '', label: '포함 안 함' }, ...styles.map(value => ({ value, label: `${value} — 레퍼런스·정체성 LoRA까지` }))]} />
            {form.style && <Text>레퍼런스 생성과 정체성 LoRA 학습이 확인 없이 진행되고 CU가 나갑니다</Text>}
            {form.through === 'bake' && <>
              <Selector label="모델" value={form.model} isDisabled={!p} onChange={value => draft.update('model', value)} options={(p?.models ?? []).map(value => ({ value, label: value }))} />
              <Selector label="GPU" value={form.gpu} isDisabled={!p} onChange={value => draft.update('gpu', value)} options={(p?.gpus ?? []).map(value => ({ value, label: value }))} />
              <Text>학습은 확인 없이 바로 진행되고 CU가 나갑니다</Text>
            </>}
            {worlds.error && <Failure message={`세계 읽기 실패: ${worlds.error.message}`} />}
            {profile.error && <Failure message={`학습 프로필 읽기 실패: ${profile.error.message}`} />}
            <HStack gap={2}><Button label="시작" type="submit" isDisabled={startDisabled} isLoading={pending.has('start')} /></HStack>
          </FormLayout>
        </form>)}
      </VStack>
    </Dialog>
    <DangerConfirm key={cancelJob} isOpen={!!cancelJob} title="실행을 취소할까요?" description="진행 중인 파이프라인 실행을 취소합니다. 되돌릴 수 없습니다."
      actionLabel="실행 취소" onOpenChange={open => { if (!open) setCancelRow(undefined); }}
      onConfirm={() => draft.operation(rowKey(cancelRow!), async () => { await api(`/jobs/${encodeURIComponent(cancelJob!)}/cancel`, { method: 'POST' }); await rows.refresh(); })} />
  </VStack>;
}
function canSendToBake(row: PipelineRow) { return !locked(row) && !row.bake && !!row.pack; }
function NextAction({ row, pending, bakeOptions, onSubmit, onCancel, onReport }: {
  row: PipelineRow; pending: boolean; bakeOptions?: { model: string; gpu: string };
  onSubmit: (row: PipelineRow, kind: string, params: Params) => void; onCancel: (row: PipelineRow) => void; onReport: () => void;
}) {
  const bake = row.bake;
  const open = openRun(row.run);
  let label = ''; let work = () => {}; let disabled = pending;
  if (!open && !row.open_bake) {
    if (bake) {
      if (!bake.verified || bake.pass === null) {
        label = '다시 학습'; work = () => onSubmit(row, 'kiln.bake', { pack: row.pack, model: bake.model, gpu: bake.gpu });
      } else if (!bake.pass) {
        label = '이어서 더 학습'; work = () => onSubmit(row, 'kiln.bake', { pack: row.pack, model: bake.model, gpu: bake.gpu, resume: bake.run });
      } else { label = '리포트'; work = onReport; disabled = false; }
    } else if (row.character !== 'ready' || stopped(row)) {
      label = '이어 가기'; work = () => onSubmit(row, 'pipeline.run', continueParams(row));
    } else if (canSendToBake(row)) {
      label = '학습까지 보내기'; disabled ||= !bakeOptions;
      work = () => bakeOptions && onSubmit(row, 'pipeline.run', { pack: row.pack, through: 'bake', ...bakeOptions });
    }
  }
  // 위험 끝 칸은 열린 실행이 끝나도 같은 자리에 남는다.
  return <HStack gap={2} justify="between" align="center" wrap="wrap">
    <HStack>{label && <Button label={label} isDisabled={disabled} onClick={work} />}</HStack>
    <HStack minHeight={44}>{open && <Button label="취소" variant="destructive" isDisabled={pending} onClick={() => onCancel(row)} />}</HStack>
  </HStack>;
}
