import { useCallback, useEffect, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { Collapsible } from '@astryxdesign/core/Collapsible';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { Kbd } from '@astryxdesign/core/Kbd';
import { SelectableCard } from '@astryxdesign/core/SelectableCard';
import { Switch } from '@astryxdesign/core/Switch';
import { Text } from '@astryxdesign/core/Text';
import { VStack } from '@astryxdesign/core/VStack';
import { Selector } from '@astryxdesign/core/Selector';
import { TextArea } from '@astryxdesign/core/TextArea';
import { TextInput } from '@astryxdesign/core/TextInput';
import { useCore, useResource } from '../../core';
import { useSessionStatus } from '../../core/sessionStatus';
import { OPEN } from '../../jobs/types';
import { startGpus } from '../sessions/types';
import { baseName, genForm, groupParams, menuOf, optionsFor, parseArms, pathOfMenu, sceneSlots, sceneStyle, useGenForm, WEIGHT_FILE,
  type Catalog, type Workflow } from './generate/genForm';
import { HELP, imageLabel, LABELS, PROMPT_SCHEMAS } from './generate/fieldMeta';
import { ImageInput } from './generate/ImageInput';
import { queueGeneration } from './generate/queueGeneration';
import { PresetControls, useFormPresets } from './generate/Presets';
import { RecentWork } from './generate/RecentWork';
import { ScenePanel } from './generate/ScenePanel';
import PromptTools from './references/PromptTools';
import { useMobile } from '../../shell/useMobile';
import { Failure, Loading } from '../../ui/status';

const SIZE = ['width', 'height', 'batch_size', 'megapixels', 'duration', 'length', 'fps'];
const FREQUENT = ['seed', 'steps', 'cfg', 'sampler', 'scheduler'];
const ASPECTS: [string, number][] = [['2:3', 2 / 3], ['1:1', 1], ['3:2', 3 / 2], ['9:16', 9 / 16], ['16:9', 16 / 9]];
const section = { background: 'var(--color-background-muted)', borderRadius: 12 };

export default function Generate({ menu = 'image' }: { menu?: string }) {
  const { api, events, toast } = useCore();
  const form = useGenForm();
  const presets = useFormPresets();
  const mobile = useMobile();
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const status = useSessionStatus();
  const loadCatalog = useCallback(async (): Promise<Catalog> => {
    const [workflows, loras, models] = await Promise.all([
      api<Catalog['workflows']>('/workflows'), api<Catalog['loras']>('/loras'),
      api<{ bundles: Catalog['bundles'] }>('/models'),
    ]);
    return { workflows, loras, bundles: models.bundles };
  }, [api]);
  const catalog = useResource('generate:catalog', loadCatalog, ['dataset'], events); // 학습이 끝나면 새 LoRA가 목록에 뜨게
  useEffect(() => { if (catalog.data) genForm.setCatalog(catalog.data); }, [catalog.data]);
  // 그림을 받아야 하는 워크플로(편집 등)는 뒤로 — 처음 고르는 카드는 글만으로 만드는 모델이다.
  const needsImage = (w: Workflow) => Number(Object.values(w.params).some(p => p.type === 'image'));
  const choices = (form.catalog?.workflows.filter(w => menuOf(w) === menu) ?? []).sort((a, b) => needsImage(a) - needsImage(b));
  useEffect(() => {
    const c = form.catalog;
    // 조건 복제가 다른 화면으로 옮기는 중이면 이 화면이 워크플로를 바꾸지 않는다.
    if (!c || (window.location.hash && window.location.hash !== pathOfMenu(menu))) return;
    const current = c.workflows.find(w => w.name === genForm.getSnapshot().workflow);
    if (current && menuOf(current) === menu) return;
    let saved = ''; try { saved = localStorage.getItem(`wm.workflow.${menu}`) ?? ''; } catch { /* 저장소 사용 불가 */ }
    const own = c.workflows.filter(w => menuOf(w) === menu).sort((a, b) => needsImage(a) - needsImage(b));
    const next = own.find(w => w.name === saved) ?? own[0];
    if (next) genForm.selectWorkflow(next.name);
  }, [form.catalog, menu]);
  const active = status.sessions.filter(s => s.state === 'active');
  useEffect(() => {
    if (!status.sessionsLoading && !status.sessionsError && form.sessionId && !active.some(s => s.id === form.sessionId)) genForm.set({ sessionId: '' });
  // eslint-disable-next-line react-hooks/exhaustive-deps -- active is derived from status.sessions, which is listed.
  }, [status.sessions, status.sessionsLoading, status.sessionsError, form.sessionId]);
  const w = choices.find(w => w.name === form.workflow);
  const groups = w ? groupParams(w) : undefined;
  const video = menu === 'video';
  const settings = groups?.setting.filter(n => !SIZE.includes(n) && n !== 'negative') ?? [];
  const frequent = FREQUENT.filter(n => settings.includes(n));
  const advanced = settings.filter(n => !FREQUENT.includes(n));
  const size = SIZE.filter(n => w?.params[n]);
  const schema = w && 'prompt' in w.params ? PROMPT_SCHEMAS[w.ui?.prompt ?? (video ? 'motion' : 'still')] : undefined;
  const session = active.find(s => s.id === form.sessionId);
  const starting = status.start && OPEN.includes(status.start.state) ? status.start : undefined;
  const summary = [active.length ? `켜진 세션: ${active.map(s => s.gpu || 'GPU').join(', ')}` : '켜진 세션 없음',
    starting ? `${startGpus(starting)} 여는 중` : ''].filter(Boolean).join(' · ');
  const hint = session ? `${session.name}(${session.gpu || 'GPU'})에서 만듭니다${session.direct_use_at ? ' · 직접 사용이 끝나면 만듭니다' : ''}`
    : `${status.sessionsError ? '세션 상태 확인 불가' : status.sessionsLoading && !status.sessions.length ? '세션 상태 확인 중' : summary} · 작업에 맞는 GPU 세션이 없으면 자동으로 엽니다 (5~15분)`;
  const fileLabels = new Map(Object.values(form.catalog?.bundles ?? {}).flatMap(b => b.files ?? [])
    .map(f => [baseName(f.dest), f.label ?? baseName(f.dest).replace(WEIGHT_FILE, '')]));
  const loraAbout = new Map(form.catalog?.loras.map(l => [l.name, l.about ?? '출처 모름 — 이 모델에 맞는지 확인할 수 없는 파일']));
  const slotBase = (name: string) => w!.params[name].repeat_of ?? name;
  const slotLabel = (name: string) => {
    const base = slotBase(name), n = name.slice(base.length + 1);
    return `${LABELS[base] ?? base}${n ? ` ${n}` : ''}`;
  };
  const labelOf = (name: string) => {
    if (name.endsWith('_strength') && groups?.slot.includes(name.slice(0, -9))) return `${slotLabel(name.slice(0, -9))} 세기`;
    if (groups?.slot.includes(name)) return slotLabel(name);
    return LABELS[name] ?? name;
  };
  const helpOf = (name: string) => name.endsWith('_strength') ? HELP.strength : groups?.slot.includes(name) ? HELP.lora : HELP[name];
  const recommend = (name: string) => {
    const d = w!.params[name].default;
    if (name === 'batch_size') return w!.params[name].max ? `최대 ${w!.params[name].max}` : undefined;
    if (d == null || d === '' || name === 'seed' || !settings.includes(name)) return undefined;
    const { min, max } = w!.params[name];
    return `권장 ${d}${min != null && max != null ? ` · ${min}~${max}` : ''}${String(d) !== (form.values[name] ?? '') ? ' · 바뀜' : ''}`;
  };
  // 장면의 캐릭터가 맡은 LoKr 칸은 접수 때 서버가 채운다 — 폼에서는 잠가 보여 준다.
  const bound = form.scene.characters.length ? sceneStyle(form, w) : undefined;
  const occupied = bound ? sceneSlots(bound.slot, form.scene.characters.length) : [];
  const field = (name: string) => {
    const p = w!.params[name], value = form.values[name] ?? '', error = form.errors[name];
    if (occupied.includes(name)) return <TextInput key={name} label={labelOf(name)} width="100%" isDisabled
      value={`캐릭터 ${form.scene.characters[occupied.indexOf(name)]}의 정체성 LoKr`} description="등장에서 고른 캐릭터 — 접수 때 채웁니다" />;
    const disabled = form.ab && form.axis === name;
    const common = { label: labelOf(name), labelTooltip: helpOf(name), isDisabled: disabled, width: '100%', 'aria-invalid': !!error,
      description: w!.params[name].type === 'lora' ? loraAbout.get(value) : recommend(name), status: error ? { type: 'error' as const, message: error } : undefined };
    if (p.type === 'image') return <ImageInput key={name} name={name} label={imageLabel(name, video)} image={form.images[name]} error={error} disabled={disabled} />;
    const options = optionsFor(w!, name, form.catalog!);
    if (options) return <Selector key={name} {...common} value={value} onChange={v => genForm.setValue(name, v)}
      options={options.map(v => ({ value: v, label: v === '' ? '(안 씀)' : fileLabels.get(v) ?? v.replace(WEIGHT_FILE, ''),
        description: p.type === 'lora' ? loraAbout.get(v) : undefined }))} />;
    if (p.type === 'text') return <TextArea key={name} {...common} value={value} rows={name === 'prompt' ? 5 : 2}
      placeholder={name === 'prompt' ? '위 칸을 채우거나 여기에 바로 쓰세요. 레퍼런스만 붙이고 프롬프트 써 줘를 눌러도 됩니다.' : undefined}
      onChange={v => genForm.setValue(name, v)} />;
    return <TextInput key={name} {...common} value={value} inputMode={p.type === 'int' ? 'numeric' : 'decimal'}
      onChange={v => genForm.setValue(name, v)} />;
  };
  const resetSettings = () => {
    const values = { ...form.values };
    for (const name of [...settings, ...size]) values[name] = String(w!.params[name].default ?? values[name] ?? '');
    genForm.set({ values, stepsTouched: false, errors: {} });
  };
  const aspect = (ratio: number) => {
    const pw = w!.params.width, ph = w!.params.height;
    const area = Number(pw.default) * Number(ph.default);
    const snap = (v: number, p: typeof pw) => String(Math.min(p.max ?? Infinity, Math.max(p.min ?? 64, Math.round(v / 64) * 64)));
    genForm.set({ values: { ...form.values, width: snap(Math.sqrt(area * ratio), pw), height: snap(Math.sqrt(area / ratio), ph) }, errors: {} });
  };
  // LoRA 칸: repeat 칸은 '추가'를 누를 때마다 새 칸이 생긴다(개수 제한 없음). 비운 칸은 접수 때 그래프에서 빠진다.
  const slots = groups?.slot ?? [];
  const growable = slots.filter(n => w!.params[n].repeat);
  const linked = !form.values.prompt?.trim() || form.values.prompt === form.promptCompiled;
  let arms = 0;
  if (form.ab && w?.params[form.axis]) {
    try { arms = parseArms(form.arms, w.params[form.axis]).length; } catch { /* 잘못된 값은 접수할 때 칸에 알린다. */ }
  }
  const batch = Number(form.values.batch_size) > 1 ? Number(form.values.batch_size) : 0;
  return <VStack as="section" gap={4} aria-label="생성" style={{ minWidth: 0 }}>
    {(catalog.error || status.error) && <Failure message={(catalog.error || status.error)!.message} />}
    {!form.catalog && !catalog.error && <Loading label="불러오는 중…" />}
    <Grid gap={6} align="start" style={{ gridTemplateColumns: mobile ? 'minmax(0, 1fr)' : 'minmax(0, 1fr) 340px', minWidth: 0 }}>
      <form id="gen-form" style={{ minWidth: 0 }} onKeyDown={event => {
        // 포털의 프리셋 대화상자 등은 생성 폼의 단축키를 소유하지 않는다.
        if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.nativeEvent.isComposing
          && (event.target as HTMLElement).closest('form') === event.currentTarget) {
          event.preventDefault();
          event.currentTarget.requestSubmit();
        }
      }} onSubmit={event => {
        event.preventDefault();
        void queueGeneration(api).then(job => { if (job) { toast(`접수: ${job.id}`); events.emit({ type: 'job', id: job.id }); } });
      }}>
        <Card padding={0}>
          <FormLayout>
            <VStack role="region" aria-label="모델" gap={3} padding={4}>
              <HStack justify="between" align="center" gap={2} wrap="wrap">
                <Heading level={2}>모델</Heading>
                <PresetControls key={form.workflow} model={presets} />
              </HStack>
              {form.catalog && !choices.length && <Text color="secondary">이 화면에 쓸 워크플로가 없습니다 (workflows/*.json 의 ui.menu).</Text>}
              <Grid columns={{ minWidth: 200, repeat: 'fit' }} gap={2}>
                {choices.map(c => {
                  const names = (c.models ?? []).filter(m => m.label).map(m => m.label);
                  return <SelectableCard key={c.name} label={c.ui?.title ?? c.name} isSelected={c.name === form.workflow} padding={3}
                    onChange={() => {
                      if (c.name === form.workflow) return;
                      genForm.selectWorkflow(c.name);
                      try { localStorage.setItem(`wm.workflow.${menu}`, c.name); } catch { /* 저장소 사용 불가 */ }
                    }}>
                    <VStack gap={1} style={{ minWidth: 0 }}>
                      <Text weight="bold">{c.ui?.title ?? c.name}</Text>
                      {!!names.length && <Text size="sm" color="secondary" maxLines={2}>{names.join(' / ')}</Text>}
                      <Text size="sm" color="secondary" maxLines={2}>{c.description}</Text>
                    </VStack>
                  </SelectableCard>;
                })}
              </Grid>
              {!!groups?.model.length && <Grid columns={{ minWidth: 220, repeat: 'fit' }} gap={3}>{groups.model.map(field)}</Grid>}
              {active.length >= 2 && <Selector label="세션" value={form.sessionId} width="100%"
                options={[{ value: '', label: '자동 (GPU에 맞는 세션)' }, ...active.map(s => ({ value: s.id, label: s.name }))]}
                onChange={sessionId => genForm.set({ sessionId })} />}
            </VStack>
            {w && groups && <>
              {(!!groups.input.length || 'negative' in w.params) && <VStack role="region" aria-label="입력" gap={4} paddingInline={4}>
                <Heading level={2}>{'prompt' in w.params ? '무엇을' : '입력'}</Heading>
                {groups.input.filter(n => w.params[n].type === 'image').map(field)}
                {'prompt' in w.params && <ScenePanel w={w} />}
                {'prompt' in w.params && <PromptTools />}
                {schema && <VStack gap={2} role="group" aria-label="프롬프트 구조">
                  <Grid columns={{ minWidth: 220, repeat: 'fit' }} gap={2}>
                    {schema.fields.map(f => <TextInput key={f.key} label={f.label} placeholder={f.placeholder} width="100%"
                      value={form.promptFields[f.key] ?? ''} onChange={v => genForm.setPromptField(schema, f.key, v)} />)}
                  </Grid>
                  {!linked && <HStack gap={2} align="center" wrap="wrap">
                    <Text size="sm" color="secondary">프롬프트를 직접 고쳐서 위 칸과 연결이 끊겼습니다.</Text>
                    <Button type="button" size="sm" variant="secondary" label="칸 내용으로 다시 쓰기" onClick={() => genForm.rewritePrompt(schema)} />
                  </HStack>}
                </VStack>}
                {'prompt' in w.params && field('prompt')}
                {'negative' in w.params && field('negative')}
              </VStack>}
              {!!groups.slot.length && <VStack role="region" aria-label="LoRA" gap={2} padding={4}>
                <Heading level={2}>LoRA</Heading>
                {slots.map(name => <Grid key={name} columns={mobile ? 1 : 2} gap={3} align="end" style={{ gridTemplateColumns: mobile ? undefined : 'minmax(0, 2fr) minmax(0, 1fr)' }}>
                  {field(name)}{w.params[`${name}_strength`] && field(`${name}_strength`)}
                </Grid>)}
                {!!growable.length && <HStack gap={2} wrap="wrap">{growable.map(base => <Button key={base} type="button" size="sm" variant="secondary"
                  label={`+ ${LABELS[base] ?? base} 추가`} onClick={() => genForm.addSlot(base)} />)}</HStack>}
              </VStack>}
              {!!size.length && <VStack role="region" aria-label="크기" gap={2} padding={4} style={section}>
                <Heading level={2}>{video ? '크기와 길이' : '크기와 장수'}</Heading>
                {w.params.width && w.params.height && <HStack gap={1} wrap="wrap" role="group" aria-label="비율">
                  {ASPECTS.map(([label, ratio]) => <Button key={label} type="button" size="sm" variant="ghost" label={label} onClick={() => aspect(ratio)} />)}
                </HStack>}
                <Grid columns={{ minWidth: 140, repeat: 'fit' }} gap={3} align="start">{size.map(field)}</Grid>
              </VStack>}
              {!!settings.length && <VStack role="region" aria-label="생성 설정" gap={2} padding={4}>
                <HStack justify="between" align="center" gap={2} wrap="wrap">
                  <Heading level={2}>생성 설정</Heading>
                  <Button type="button" size="sm" variant="ghost" label="권장값으로" onClick={resetSettings} />
                </HStack>
                <Grid columns={{ minWidth: 140, repeat: 'fit' }} gap={3} align="start">{frequent.map(field)}</Grid>
                {!!advanced.length && <Collapsible trigger="고급" isOpen={advancedOpen} onOpenChange={setAdvancedOpen}>
                  {advancedOpen && <Grid role="region" aria-label="고급" columns={{ minWidth: 140, repeat: 'fit' }} gap={3} align="start">{advanced.map(field)}</Grid>}
                </Collapsible>}
                <Switch label="A/B 비교 — 한 가지만 바꿔 여러 장" value={form.ab} onChange={ab => genForm.set({ ab, errors: {} })} />
                {form.ab && <Grid columns={mobile ? 1 : 2} gap={4} align="start">
                  <Selector label="바꿀 것" value={form.axis} options={Object.keys(w.params).filter(k => w.params[k].type !== 'image').map(k => ({ value: k, label: labelOf(k) }))}
                    onChange={axis => genForm.set({ axis, errors: {} })} width="100%" />
                  <TextInput label="값들 (쉼표로 구분)" value={form.arms} placeholder="0.6, 0.8, 1.0" width="100%"
                    onChange={arms => genForm.set({ arms, errors: {} })} aria-invalid={!!form.errors.arms}
                    status={form.errors.arms ? { type: 'error', message: form.errors.arms } : undefined} />
                </Grid>}
              </VStack>}
            </>}
            {form.errors.submit && <Failure message={form.errors.submit} />}
            {form.notice && <Text role="status">{form.notice}</Text>}
            <HStack justify="between" align="center" gap={3} wrap="wrap" padding={4} style={{ position: 'sticky', bottom: mobile ? 'var(--wm-bottom-tabs-height)' : 0,
              zIndex: 10, background: 'var(--color-background-surface)', borderTop: '1px solid var(--color-border)' }}>
              <Text color="secondary" style={{ flex: '1 1 220px', minWidth: 0, overflowWrap: 'anywhere' }}>{hint}</Text>
              <HStack gap={2} align="center"><Kbd keys="ctrl+enter" />
                <Button type="submit" variant="primary" label={form.ab ? `A/B ${arms}장 만들기` : batch ? `${batch}장 만들기` : '만들기'}
                  isDisabled={!w || form.busy} isLoading={form.busy} />
              </HStack>
            </HStack>
          </FormLayout>
        </Card>
      </form>
      <RecentWork />
    </Grid>
  </VStack>;
}
