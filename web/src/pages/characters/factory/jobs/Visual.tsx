import { useCallback, useState } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { Selector } from '@astryxdesign/core/Selector';
import { Table, TableHeader, TableBody, TableRow, TableHeaderCell, TableCell } from '@astryxdesign/core/Table';
import { Text } from '@astryxdesign/core/Text';
import { TextInput } from '@astryxdesign/core/TextInput';
import { VStack } from '@astryxdesign/core/VStack';
import { useCore, useResource } from '../../../../core';
import { usePreviewPath } from '../../../../outputs/media';
import { DangerConfirm } from '../../../../ui/danger/DangerConfirm';
import { Empty, Failure, Loading } from '../../../../ui/status';
import { sourceUrl, type Pack } from '../factoryState';
import { sha256 } from '../sha256';
import type { OpenEditor } from '../PackEditor';
import { startScene } from '../../../media/generate/genForm';

interface Profile { default_style: string; styles: Record<string, { workflow: string; trainer: string; train_blocked: string | null }> }
export interface Ref { job: string; name: string; sha256: string; role: string; panel: string; caption: string; similarity?: number }
export interface Refs { style: string; batch: number; mean_similarity: number; refs: Ref[] }
export interface Selection {
  run: string; session_id?: string; step: number; lokr: string; by: string; reason?: string;
  checkpoints: { step: number; score: number; sha256: string; local?: boolean }[];
}
type Submit = (kind: string, params: Record<string, unknown>) => Promise<void>;

const REFS = 'refs/refs.json';
export const selectionPath = (style: string) => `identity/${style}/selection.json`;
const panelLabel: Record<string, string> = { face: '얼굴', medium: '상반신', full: '전신' };
const parseSteps = (text: string) => text.split(/[\s,]+/).filter(Boolean).map(Number);
const stageTone = (state?: string) => state === '확정' ? 'success' as const : state === '재실행 필요' ? 'warning' as const : 'neutral' as const;

/** 팩 원본 JSON 하나. 기록된 SHA-256이 키라 원본이 바뀌면 다시 읽는다. */
function useSource<T>(pack: Pack, path: string) {
  const { api, events } = useCore();
  const sha = pack.files[path]?.sha256;
  const load = useCallback(async () => sha
    ? (await api(sourceUrl(pack.id, path), { raw: true })).json() as Promise<T> : null, [api, pack.id, path, sha]);
  return useResource<T | null>(`factory:source:${pack.id}:${path}:${sha ?? 'none'}`, load, [], events);
}

export function Visual({ pack, submit, openEditor }: { pack: Pack; submit: Submit; openEditor: OpenEditor }) {
  const { api, events, toast } = useCore();
  const loadProfile = useCallback(() => api<Profile>('/visual/profile'), [api]);
  const profile = useResource('factory:visual-profile', loadProfile, [], events);
  const [chosen, setChosen] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [removing, setRemoving] = useState<Ref>();
  const [download, setDownload] = useState('');
  const [fetching, setFetching] = useState<number[]>([]);
  const styles = profile.data?.styles ?? {};
  const style = chosen in styles ? chosen : profile.data?.default_style ?? '';
  const refs = useSource<Refs>(pack, REFS);
  const selPath = selectionPath(style);
  const selection = useSource<Selection>(pack, selPath);
  const run = async (kind: string, params: Record<string, unknown>) => {
    if (busy) return;
    setBusy(true); setError(undefined);
    try { await submit(kind, { pack: pack.id, style, ...params }); }
    catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  };
  const remove = async (ref: Ref) => {
    const current = refs.data;
    if (!current) return;
    const body = new TextEncoder().encode(JSON.stringify({ ...current, refs: current.refs.filter(r => r !== ref) }, null, 2));
    await api(`${sourceUrl(pack.id, REFS)}?mode=manual`, { method: 'PUT', body,
      headers: { 'X-Sha256': await sha256(body), 'X-Base-Sha256': pack.files[REFS]?.sha256 ?? '' } });
    toast(`레퍼런스에서 뺐습니다: ${ref.name}`);
    events.emit({ type: 'pack', id: pack.id });
  };
  const refsData = refs.data;
  const otherStyle = !!refsData && refsData.style !== style;
  const s2Ready = pack.stages.S2 === '확정';
  const blocked = styles[style]?.train_blocked
    ?? (pack.stages.S3 !== '확정' ? '레퍼런스(S3)가 확정이어야 합니다' : otherStyle ? `레퍼런스가 ${refsData!.style} 작풍입니다` : null);
  const selState = !pack.files[selPath] ? '미시작' : pack.stale.includes(selPath) ? '재실행 필요' : '확정';

  return <>
    <Card><VStack gap={4}>
      <Heading level={2}>작풍</Heading>
      {profile.error ? <Failure message={`작풍 프로필 읽기 실패: ${profile.error.message}`} onRetry={() => void profile.refresh()} />
        : !profile.data ? <Loading label="작풍 프로필을 읽는 중…" />
          : <Selector label="작풍" value={style} options={Object.keys(styles)} onChange={setChosen} isDisabled={busy} />}
      {styles[style] && <Text color="secondary">{`워크플로 ${styles[style].workflow} · 학습 도구 ${styles[style].trainer}`}</Text>}
      {error && <Failure message={error} />}
    </VStack></Card>

    <Card><VStack gap={4}>
      <HStack gap={2} align="center" wrap="wrap"><Heading level={2}>레퍼런스 (S3)</Heading>
        <Badge label={pack.stages.S3 ?? '미시작'} variant={stageTone(pack.stages.S3)} /></HStack>
      <Text>정본의 외형으로 얼굴·상반신·전신 그림을 뽑고, 같은 얼굴만 골라 20~40장을 남깁니다. 다시 뽑으면 처음 대표 얼굴을 기준으로 새 시드로 뽑습니다.</Text>
      {!s2Ready && <Text role="status">정본(S2)이 확정되면 뽑을 수 있습니다.</Text>}
      <HStack gap={2} wrap="wrap">
        <Button label={refsData ? '다시 뽑기' : '레퍼런스 뽑기'} variant="primary" isDisabled={!s2Ready || !style || busy}
          onClick={() => void run('factory.screen', {})} />
        {refsData && <Button label="refs.json 편집" onClick={() => openEditor(sourceUrl(pack.id, REFS), REFS)} />}
      </HStack>
      {refs.error && <Failure message={`레퍼런스 읽기 실패: ${refs.error.message}`} />}
      {refsData ? <>
        <Text role="status">{`작풍 ${refsData.style} · ${refsData.batch}번째 뽑기 · 평균 유사도 ${refsData.mean_similarity} · ${refsData.refs.length}장 (`
          + ['face', 'medium', 'full'].map(p => `${panelLabel[p]} ${refsData.refs.filter(r => r.panel === p).length}`).join(' · ') + ')'}</Text>
        {otherStyle && <Badge label={`고른 작풍(${style})과 다른 작풍의 레퍼런스입니다 — 이 작풍으로 다시 뽑으세요`} variant="warning" />}
        <section aria-label="고른 레퍼런스">
          <Grid columns={{ minWidth: 130, repeat: 'fill' }} gap={3}>
            {refsData.refs.map(ref => <RefTile key={`${ref.job}/${ref.name}`} item={ref} onRemove={() => setRemoving(ref)} />)}
          </Grid>
        </section>
      </> : !refs.error && <Empty title="아직 고른 레퍼런스가 없습니다." />}
    </VStack></Card>

    <Card><VStack gap={4}>
      <HStack gap={2} align="center" wrap="wrap"><Heading level={2}>정체성 LoRA (S4)</Heading>
        <Badge label={selState} variant={stageTone(selState)} /></HStack>
      <Text>고른 레퍼런스로 LoRA를 학습하고, 저장한 체크포인트마다 샘플을 대표 얼굴과 비교해 고릅니다. 고른 것은 LoKr 목록에 들어갑니다. 접수하면 바로 실행되고 CU가 나갑니다.</Text>
      {blocked && <Text role="status">{`학습할 수 없음: ${blocked}`}</Text>}
      <HStack gap={2} align="end" wrap="wrap">
        <TextInput label="미리 받을 스텝" labelTooltip="학습이 끝나면 자동 선택된 것과 함께 바로 받습니다. 나머지는 세션이 살아 있는 동안 아래에서 더 받을 수 있고, 세션이 끝나면 폐기됩니다."
          value={download} placeholder="예: 1500, 2000" onChange={setDownload} />
        <Button label={selection.data ? '다시 학습' : '학습 접수'} variant="primary" isDisabled={!!blocked || !style || busy}
          onClick={() => void run('factory.train_identity', parseSteps(download).length ? { download: parseSteps(download) } : {})} />
      </HStack>
      {selection.error && <Failure message={`선택 읽기 실패: ${selection.error.message}`} />}
      {selection.data ? <>
        <Text role="status">{`쓰는 LoKr ${selection.data.lokr} · ${selection.data.step}스텝 · ${selection.data.by === 'pick' ? '직접 고름' : '자동 선택'}`}</Text>
        {selState === '확정' && <HStack gap={2} align="center" wrap="wrap">
          <Button label="이 캐릭터로 그림 만들기" variant="secondary" onClick={() => startScene({ characters: [pack.id], style })} />
          <Text size="sm" color="secondary">그림 화면에서 이 LoKr와 트리거가 채워진 채로 장면을 씁니다.</Text>
        </HStack>}
        <section aria-label="체크포인트">
          <Table><TableHeader><TableRow>{['스텝', '대표 얼굴 유사도', '', ''].map((label, i) => <TableHeaderCell key={i} scope="col">{label}</TableHeaderCell>)}</TableRow></TableHeader>
            <TableBody>{selection.data.checkpoints.map(c => <TableRow key={c.step}>
              <TableCell>{c.step}</TableCell><TableCell>{c.score}</TableCell>
              <TableCell>{c.step === selection.data!.step && <Badge label="사용 중" variant="success" />}</TableCell>
              <TableCell>{c.step === selection.data!.step ? null : c.local === false
                ? <CheckboxInput label="받기" aria-label={`${c.step}스텝 받기 고르기`} value={fetching.includes(c.step)}
                  onChange={on => setFetching(on ? [...fetching, c.step] : fetching.filter(s => s !== c.step))} />
                : <Button label="이걸로 바꾸기" size="sm" isDisabled={busy}
                  onClick={() => void run('factory.train_identity', { pick: c.step })} />}</TableCell>
            </TableRow>)}</TableBody></Table>
        </section>
        {selection.data.checkpoints.some(c => c.local === false) && <HStack gap={2} align="center" wrap="wrap">
          <Button size="sm" label={`고른 ${fetching.length}개 받기`} isDisabled={busy || !fetching.length}
            onClick={() => { void run('factory.train_identity', { fetch: fetching, session_id: selection.data!.session_id }); setFetching([]); }} />
          <Text size="sm" color="secondary">받지 않은 체크포인트는 학습한 세션이 끝나면 폐기됩니다.</Text>
        </HStack>}
      </> : !selection.error && <Empty title={`${style || '이 작풍'}의 학습 기록이 없습니다.`} />}
    </VStack></Card>

    <DangerConfirm key={removing ? `${removing.job}/${removing.name}` : 'none'} isOpen={!!removing} title="레퍼런스에서 빼기"
      description={`${removing?.name ?? ''}을(를) 고른 레퍼런스에서 뺍니다. 그림 파일은 결과에 남지만 refs.json에서 다시 넣으려면 직접 편집해야 하고, 이 작풍의 학습은 재실행 필요가 됩니다.`}
      actionLabel="빼기" onOpenChange={open => { if (!open) setRemoving(undefined); }}
      onConfirm={async () => { if (removing) await remove(removing); }} />
  </>;
}

function RefTile({ item, onRemove }: { item: Ref; onRemove: () => void }) {
  const preview = usePreviewPath(`/jobs/${encodeURIComponent(item.job)}/outputs/${encodeURIComponent(item.name)}`);
  const anchor = item.role === 'anchor';
  return <Card><VStack gap={2}>
    {preview?.error ? <Failure message={preview.error} compact /> : preview?.url
      ? <img src={preview.url} alt={`레퍼런스 ${item.name}`} loading="lazy" style={{ width: '100%', height: 180, objectFit: 'cover', borderRadius: 4 }} />
      : <Loading label={`${item.name} 읽는 중`} />}
    <HStack gap={1} wrap="wrap">
      {anchor && <Badge label="대표 얼굴" variant="info" />}
      <Badge label={panelLabel[item.panel] ?? item.panel} />
      {item.similarity != null && <Badge label={`유사도 ${item.similarity}`} />}
    </HStack>
    <Text size="sm" color="secondary">{item.caption}</Text>
    {!anchor && <HStack minHeight={44} align="center"><Button label="빼기" size="sm" variant="destructive" onClick={onRemove} /></HStack>}
  </VStack></Card>;
}
