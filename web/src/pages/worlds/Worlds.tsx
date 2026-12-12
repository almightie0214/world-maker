import { useEffect, useState, useSyncExternalStore } from 'react';
import { Avatar } from '@astryxdesign/core/Avatar';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { TextInput } from '@astryxdesign/core/TextInput';
import { TextArea } from '@astryxdesign/core/TextArea';
import { SegmentedControl, SegmentedControlItem } from '@astryxdesign/core/SegmentedControl';
import { useCore } from '../../core';
import { useMobile } from '../../shell/Shell';
import { DangerConfirm } from '../../ui/danger/DangerConfirm';
import { Empty, Failure, Loading } from '../../ui/status';
import { worldsModel, type Pack, type World } from './model';
import { startScene } from '../media/generate/genForm';
import { MAX_CAST } from '../media/generate/ScenePanel';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { PageHeader } from '../../ui/PageHeader';

const roles = [{ value: 'none', label: '안 나옴' }, { value: 'home', label: '소속' }, { value: 'cameo', label: '까메오' }];

export default function Worlds() {
  const { api, events, toast } = useCore();
  const mobile = useMobile();
  const model = worldsModel(api, events, toast);
  const state = useSyncExternalStore(model.subscribe, model.snapshot);
  const { worlds, packs, form, saving, submitting, job, loaded, nameError } = state;
  const [deleting, setDeleting] = useState<World | null>(null);
  useEffect(() => { void model.refresh(); }, [model]);
  const selected = worlds.find(world => world.id === form.id);
  const generating = submitting || !!job;
  const savedCast = selected?.cast || {};
  const changed = form.name !== (selected?.name || '') || form.genre !== (selected?.genre || '') ||
    form.lore !== (selected?.lore || '') ||
    [...new Set([...Object.keys(form.cast), ...Object.keys(savedCast)])].some(id => form.cast[id] !== savedCast[id]);
  return <>
    <PageHeader title="세계" />
    <Grid gap={5} align="start" maxWidth={1200}
      style={{ gridTemplateColumns: mobile ? 'minmax(0, 1fr)' : '280px minmax(0, 1fr)' }}>
      <VStack as="section" aria-label="세계 목록" gap={1} style={{ minWidth: 0 }}>
        {state.readError && <Failure message={state.readError} />}
        {!loaded && !state.readError && <Loading label="불러오는 중…" />}
        {loaded && !worlds.length && <Empty title="아직 세계가 없습니다. 새 세계를 만들어 보세요." />}
        {worlds.map(world => <Button key={world.id} label={world.name} aria-pressed={form.id === world.id}
          variant={form.id === world.id ? 'secondary' : 'ghost'} width="100%" isDisabled={saving} onClick={() => model.edit(world)}
          style={{ height: 'auto', justifyContent: 'start', padding: 'var(--spacing-3)', whiteSpace: 'normal', textAlign: 'start' }}>
          <VStack gap={1} style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
            <Text weight="semibold">{world.name}</Text>
            <Text type="supporting" color="secondary">{world.genre || '장르 미지정'} · 소속 {Object.values(world.cast).filter(role => role === 'home').length}명</Text>
          </VStack>
        </Button>)}
        <Button label="새 세계" variant="ghost" isDisabled={saving} onClick={() => model.edit()} style={{ justifyContent: 'start' }} />
      </VStack>
      <section aria-label="세계 편집" style={{ minWidth: 0 }}>
        <Card padding={0}>
          <form onSubmit={event => { event.preventDefault(); void model.save().catch(() => {}); }}>
            <VStack gap={4} padding={4}>
              <Grid columns={2} gap={3} style={{ gridTemplateColumns: 'minmax(0, 2fr) minmax(0, 1fr)' }}>
                <TextInput label="이름" value={form.name} isRequired autoComplete="off" isDisabled={saving} width="100%"
                  onChange={value => model.change('name', value)} aria-invalid={!!nameError}
                  status={nameError ? { type: 'error', message: nameError } : undefined} />
                <TextInput label="장르" value={form.genre} autoComplete="off" isDisabled={saving} width="100%" onChange={value => model.change('genre', value)} />
              </Grid>
              <VStack gap={2}>
                <HStack gap={2} justify="between" wrap="wrap">
                  <Heading level={3}>세계관</Heading>
                  <HStack gap={2} wrap="wrap">
                    <Button label="초안 받기" variant="ghost" size="sm" isDisabled={generating || saving || !loaded} onClick={() => { void model.generate('semi'); }} />
                    <Button label="자동으로 쓰기" variant="ghost" size="sm" isDisabled={generating || saving || !loaded} onClick={() => { void model.generate('auto'); }} />
                  </HStack>
                </HStack>
                <TextArea label="세계관" isLabelHidden value={form.lore} rows={9} isDisabled={saving}
                  placeholder="시대·장소·규칙·세력·분위기 등 이 세계의 캐릭터가 모두 따를 설정" onChange={value => model.change('lore', value)} />
                <Text role="status" color="secondary">{generating ? `LLM이 세계관을 쓰는 중…${job ? ` (${job.id})` : ''}` : ''}</Text>
              </VStack>
              <VStack as="section" aria-label="출연" gap={2}>
                <Heading level={3}>출연</Heading>
                {!packs.length && <Empty title="아직 캐릭터가 없습니다. 새 캐릭터를 만들 때 이 세계를 골라 보세요." />}
                {packs.map(pack => {
                  const elsewhere = worlds.find(world => world.id !== form.id && world.cast[pack.id] === 'home');
                  return <HStack key={pack.id} gap={3} align="center" justify="between" wrap="wrap" paddingBlock={1}>
                    <HStack gap={3} align="center" style={{ flex: '1 1 160px', minWidth: 0 }}>
                      <Avatar name={pack.name} size={32} shape="rounded" />
                      <VStack gap={0} style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
                        <Text weight="semibold">{pack.name} · {pack.token}</Text>
                        {elsewhere && <Text type="supporting" color="secondary">지금 소속: {elsewhere.name}</Text>}
                      </VStack>
                    </HStack>
                    <SegmentedControl label={`${pack.name} 출연`} size="sm" value={form.cast[pack.id] || 'none'}
                      isDisabled={saving} onChange={role => model.cast(pack.id, role)}>
                      {roles.map(role => <SegmentedControlItem key={role.value} value={role.value} label={role.label} />)}
                    </SegmentedControl>
                  </HStack>;
                })}
              </VStack>
              {selected && <SceneStart key={selected.id} world={selected} packs={packs} />}
            </VStack>
            <HStack as="footer" aria-label="세계 저장" gap={3} justify="between" align="center" padding={4}
              style={{ position: 'sticky', bottom: mobile ? 'var(--wm-bottom-tabs-height)' : 0, zIndex: 1,
                background: 'var(--color-background-surface)', borderTop: '1px solid var(--color-border)',
                borderRadius: '0 0 var(--radius-container) var(--radius-container)' }}>
              <HStack gap={3} align="center" wrap="wrap" minHeight={44}>
                <Button label="저장" type="submit" variant="primary" isDisabled={saving || !loaded} />
                <Text role="status" type="supporting" color="secondary">{saving ? '저장 중…' : changed ? '저장하지 않은 변경' : '바뀐 내용 없음'}</Text>
              </HStack>
              <HStack minHeight={44}>
                {selected && <Button label="삭제" variant="destructive" isDisabled={saving} onClick={() => setDeleting(selected)} />}
              </HStack>
            </HStack>
          </form>
        </Card>
      </section>
    </Grid>
    <DangerConfirm key={deleting?.id || 'none'} isOpen={!!deleting} title="세계 삭제"
      description={`'${deleting?.name}' 세계를 지울까요? 캐릭터는 남고 이 세계와의 소속·까메오만 사라집니다. 되돌릴 수 없습니다.`}
      actionLabel="삭제" onOpenChange={open => { if (!open) setDeleting(null); }}
      onConfirm={() => model.remove(deleting!.id)} />
  </>;
}

/** 저장된 출연진에서 캐릭터를 골라 그림 화면으로 넘긴다. 정체성 LoKr·트리거는 그림 접수 때 서버가 채운다. */
function SceneStart({ world, packs }: { world: World; packs: Pack[] }) {
  const [chosen, setChosen] = useState<string[]>([]);
  const cast = packs.filter(pack => pack.id in world.cast)
    .sort((a, b) => Number(world.cast[a.id] !== 'home') - Number(world.cast[b.id] !== 'home'));
  const trained = cast.filter(pack => pack.identity_styles?.length);
  const picked = trained.filter(pack => chosen.includes(pack.id));
  // 함께 그릴 캐릭터는 같은 작풍의 정체성 LoRA가 있어야 한다 (한 모델에 LoKr를 겹친다).
  const common = picked.reduce<string[] | null>((acc, pack) => acc ? acc.filter(s => pack.identity_styles!.includes(s))
    : [...pack.identity_styles!], null);
  const style = common?.[0];
  const blocked = picked.length > 0 && !style;
  return <VStack as="section" aria-label="장면 만들기" gap={2}>
    <Heading level={3}>장면 만들기</Heading>
    <Text color="secondary">저장된 출연진에서 캐릭터를 골라 그림 화면으로 갑니다. 각자의 정체성 LoRA와 트리거는 접수할 때 들어갑니다.</Text>
    {trained.map(pack => <HStack key={pack.id} gap={2} align="center" wrap="wrap">
      <CheckboxInput label={`${pack.name} · ${pack.token}`} value={chosen.includes(pack.id)}
        isDisabled={!chosen.includes(pack.id) && chosen.length >= MAX_CAST}
        onChange={on => setChosen(on ? [...chosen, pack.id] : chosen.filter(id => id !== pack.id))} />
      <Text type="supporting" color="secondary">{`${world.cast[pack.id] === 'home' ? '소속' : '까메오'} · 작풍 ${pack.identity_styles!.join(', ')}`}</Text>
    </HStack>)}
    {cast.length > trained.length && <Text type="supporting" color="secondary">
      {`정체성 LoRA가 없는 출연자: ${cast.filter(pack => !pack.identity_styles?.length).map(pack => pack.name).join(', ')} — 캐릭터 › 그림 탭에서 학습하면 고를 수 있습니다.`}</Text>}
    {blocked && <Text role="status">고른 캐릭터들에게 공통 작풍의 정체성 LoRA가 없어 한 장면에 함께 그릴 수 없습니다.</Text>}
    <HStack gap={2} wrap="wrap">
      <Button type="button" variant="secondary" isDisabled={blocked}
        label={picked.length ? `${picked.length}명으로 그림 만들기` : '이 세계로 그림 만들기'}
        onClick={() => startScene({ world: world.id, characters: picked.map(pack => pack.id), style })} />
    </HStack>
  </VStack>;
}
