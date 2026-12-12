import { useCallback, useEffect } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Selector } from '@astryxdesign/core/Selector';
import { Text } from '@astryxdesign/core/Text';
import { useCore, useResource } from '../../../core';
import { Failure, Loading } from '../../../ui/status';
import { genForm, sceneSlots, sceneStyle, useGenForm, type Styles, type Workflow } from './genForm';

/** 한 장면에 겹쳐 쓸 수 있는 정체성 LoKr 수 (서버 MAX_CAST와 같다). */
export const MAX_CAST = 4;
export interface ScenePack { id: string; name: string; token: string; identity_styles?: string[] }
export interface SceneWorld { id: string; name: string; genre: string; lore: string; cast: Record<string, 'home' | 'cameo'> }
const roleLabel = { home: '소속', cameo: '까메오' } as const;

export async function readWorlds(api: ReturnType<typeof useCore>['api']): Promise<SceneWorld[]> {
  try { return (await api<{ worlds: SceneWorld[] }>('/pack-registry/_worlds.json')).worlds; }
  catch (error) { if ((error as { status?: number }).status === 404) return []; throw error; }
}

/** 그림 폼의 '등장' 칸: 세계와 그 세계의 캐릭터를 고르면 정체성 LoKr·트리거를 접수 때 서버가 채운다.
 *  열기 전에는 아무것도 읽지 않는다 — 캐릭터를 쓰지 않는 생성에는 요청이 늘지 않는다. */
export function ScenePanel({ w }: { w: Workflow }) {
  const form = useGenForm();
  if (!form.scene.open) return <HStack gap={2} align="center" wrap="wrap">
    <Button type="button" size="sm" variant="secondary" label="세계·캐릭터 넣기" onClick={() => genForm.setScene({ open: true })} />
    <Text size="sm" color="secondary">세계의 캐릭터를 고르면 각자의 정체성 LoRA와 트리거로 그립니다.</Text>
  </HStack>;
  return <SceneBody w={w} />;
}

function SceneBody({ w }: { w: Workflow }) {
  const { api, events } = useCore();
  const form = useGenForm();
  const { scene } = form;
  const loadStyles = useCallback(async () => (await api<{ styles: Styles }>('/visual/profile')).styles, [api]);
  const loadPacks = useCallback(() => api<ScenePack[]>('/packs'), [api]);
  const loadWorlds = useCallback(() => readWorlds(api), [api]);
  const styles = useResource('scene:styles', loadStyles, [], events);
  const packs = useResource('scene:packs', loadPacks, ['pack', 'job'], events);
  const worlds = useResource('scene:worlds', loadWorlds, ['registry'], events);
  useEffect(() => { if (styles.data) genForm.setStyles(styles.data); }, [styles.data]);
  const bound = sceneStyle(form, w);
  const world = worlds.data?.find(x => x.id === scene.world);
  const all = packs.data ?? [];
  const inWorld = (id: string) => !world || id in world.cast;
  const ready = (p: ScenePack) => !!bound && !!p.identity_styles?.includes(bound.style);
  const order = (p: ScenePack) => world ? (world.cast[p.id] === 'home' ? 0 : 1) : 0;
  // 고른 캐릭터는 작풍·세계가 바뀌어도 목록에 남겨 직접 뺄 수 있게 한다.
  const candidates = all.filter(p => scene.characters.includes(p.id) || (inWorld(p.id) && ready(p)))
    .sort((a, b) => order(a) - order(b));
  const untrained = world ? all.filter(p => p.id in world.cast && !ready(p)) : [];
  const names = new Map(all.map(p => [p.id, p]));
  // 다른 작풍의 워크플로로 바꾸면 캐릭터 고르기를 그 작풍 모델로 안내한다.
  const styleWorkflows = Object.values(form.styles ?? {}).map(s => s.workflow)
    .filter((name, i, list) => list.indexOf(name) === i && name !== w.name)
    .map(name => form.catalog?.workflows.find(x => x.name === name)).filter((x): x is Workflow => !!x);
  const toggle = (id: string, on: boolean) => genForm.setScene({
    characters: on ? [...scene.characters, id] : scene.characters.filter(c => c !== id) });
  const pickWorld = (id: string) => {
    const next = worlds.data?.find(x => x.id === id);
    genForm.setScene({ world: id, characters: next ? scene.characters.filter(c => c in next.cast) : scene.characters });
  };
  const error = styles.error || packs.error || worlds.error;
  const tokens = scene.characters.map(id => names.get(id)?.token ?? id);
  return <VStack role="group" aria-label="등장" gap={3} padding={3}
    style={{ border: '1px solid var(--color-border)', borderRadius: 12 }}>
    <HStack justify="between" align="center" gap={2} wrap="wrap">
      <Heading level={3}>등장</Heading>
      <Button type="button" size="sm" variant="ghost" label="세계·캐릭터 빼기"
        onClick={() => genForm.setScene({ world: '', characters: [], style: '', open: false })} />
    </HStack>
    {error && <Failure message={`등장 정보를 읽지 못했습니다: ${error.message}`} compact />}
    {(styles.loading || packs.loading || worlds.loading) && !error && <Loading label="세계·캐릭터 읽는 중…" />}
    {worlds.data && <Selector label="세계" value={scene.world} width="100%" onChange={pickWorld}
      options={[{ value: '', label: '세계 없이 (모든 캐릭터)' }, ...worlds.data.map(x => ({ value: x.id, label: x.name }))]} />}
    {world && <Text size="sm" color="secondary" maxLines={2}>{[world.genre || '장르 미지정', world.lore].filter(Boolean).join(' · ')}</Text>}
    {styles.data && !bound && <VStack gap={2}>
      <Text role="status">이 모델에는 캐릭터 정체성 LoRA를 넣을 자리가 없습니다. 세계는 기록되지만 캐릭터를 쓰려면 작풍의 모델로 바꾸세요.</Text>
      {!!styleWorkflows.length && <HStack gap={2} wrap="wrap">{styleWorkflows.map(x => <Button key={x.name} type="button" size="sm"
        variant="secondary" label={`${x.ui?.title ?? x.name}로 바꾸기`} onClick={() => genForm.selectWorkflow(x.name)} />)}</HStack>}
    </VStack>}
    {bound && packs.data && <VStack as="section" aria-label="등장 캐릭터" gap={1}>
      {!candidates.length && <Text color="secondary">{world
        ? `${world.name}의 출연자 중 ${bound.style} 정체성 LoRA가 있는 캐릭터가 없습니다.`
        : `${bound.style} 정체성 LoRA가 있는 캐릭터가 없습니다.`}</Text>}
      {candidates.map(p => {
        const on = scene.characters.includes(p.id);
        return <HStack key={p.id} gap={2} align="center" wrap="wrap">
          <CheckboxInput label={`${p.name} · ${p.token}`} value={on}
            isDisabled={!on && scene.characters.length >= MAX_CAST} onChange={value => toggle(p.id, value)} />
          {world && world.cast[p.id] && <Badge label={roleLabel[world.cast[p.id]]} />}
          {!ready(p) && <Badge label={`${bound.style} 정체성 LoRA 없음`} variant="warning" />}
        </HStack>;
      })}
      {!!untrained.length && <Text size="sm" color="secondary">
        {`정체성 LoRA(${bound.style})가 없는 출연자: ${untrained.map(p => p.name).join(', ')} — 캐릭터 › 그림 탭에서 학습하면 고를 수 있습니다.`}</Text>}
    </VStack>}
    {bound && !!scene.characters.length && <Text role="status" size="sm" color="secondary">
      {`접수할 때 트리거 ${tokens.join(', ')}가 프롬프트 앞에 붙고, ${sceneSlots(bound.slot, scene.characters.length).join(', ')} 칸에 각자의 정체성 LoKr가 들어갑니다.`
        + (scene.characters.length > 1 ? ' 여럿을 겹치면 얼굴이 섞일 수 있으니 결과를 확인하세요.' : '')}</Text>}
  </VStack>;
}
