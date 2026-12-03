import { useSyncExternalStore } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { Selector } from '@astryxdesign/core/Selector';
import { TextArea } from '@astryxdesign/core/TextArea';
import { TextInput } from '@astryxdesign/core/TextInput';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { Text } from '@astryxdesign/core/Text';
import { VStack } from '@astryxdesign/core/VStack';
import { Failure } from '../../../../ui/status';

// 작성값과 접수 잠금의 수명은 서버 조회나 메뉴 왕복과 분리한다.
const forms = new Map<string, { target: string; mode: string; cells: string; busy: boolean; error: string }>();
const packForm = (id: string) => {
  if (!forms.has(id)) forms.set(id, { target: 'canon', mode: 'semi', cells: '', busy: false, error: '' });
  return forms.get(id)!;
};
const conceptForm = { mode: 'semi', genre: '', world: '', count: '1', busy: false, error: '' };
let revision = 0;
const listeners = new Set<() => void>();
const notify = () => { revision++; listeners.forEach(listener => listener()); };
const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };
const targets = [['canon', 'S2 정본'], ['coverage', 'S5 셀 배정'], ['items', 'S5 학습 항목'], ['eval', 'S5 평가·동의 표현']];
type Submit = (kind: string, params: Record<string, unknown>) => Promise<void>;
const modes = [{ value: 'semi', label: '반자동 (초안 검토 후 채택)' }, { value: 'auto', label: '자동 (통과분만 원본에 쓰기)' }];
export function Generate({ id, submit }: { id: string; submit: Submit }) {
  useSyncExternalStore(subscribe, () => revision);
  const form = packForm(id);
  const change = (key: 'cells' | 'target' | 'mode', value: string) => { form[key] = value; form.error = ''; notify(); };
  const generate = async () => {
    if (form.busy) return;
    form.busy = true; form.error = ''; notify();
    try {
      if (!id) throw new Error('먼저 팩을 선택하세요');
      const params: Record<string, unknown> = { target: form.target, mode: form.mode, pack: id };
      if (form.target === 'items' && form.cells.trim()) params.cells = JSON.parse(form.cells);
      await submit('factory.generate', params);
    } catch (reason) { form.error = (reason as Error).message; }
    finally { form.busy = false; notify(); }
  };
  return <Card><VStack gap={4}><Heading level={2}>원본 생성</Heading>
    <form onSubmit={event => event.preventDefault()}><FormLayout>
      <HStack gap={2} wrap="wrap">
        <Selector label="단계" value={form.target} isDisabled={form.busy} onChange={value => change('target', value)} options={targets.map(([value, label]) => ({ value, label }))} />
        <Selector label="모드" value={form.mode} isDisabled={form.busy} onChange={value => change('mode', value)} options={modes} />
      </HStack>
      {form.target === 'items' && <TextArea label="셀 JSON (비우면 빈 셀 전부)" rows={3} placeholder={'[{"element":"A", "format":"시연"}]'}
        value={form.cells} onChange={value => change('cells', value)} isDisabled={form.busy} hasSpellCheck={false}
        status={form.error ? { type: 'error', message: form.error } : undefined} aria-invalid={!!form.error} />}
      {form.error && <Failure message={form.error} />}
      <HStack gap={2}><Button label="생성 접수" type="button" isDisabled={form.busy} onClick={() => void generate()} /></HStack>
    </FormLayout></form>
    <Text>선택한 팩에 접수합니다. 컨셉 후보 생성은 새 캐릭터의 컨셉부터 출발을 사용하세요. 수동은 원본 편집기를 사용하세요.</Text>
  </VStack></Card>;
}

export function ConceptGenerate({ submit }: { submit: Submit }) {
  useSyncExternalStore(subscribe, () => revision);
  const change = (key: 'genre' | 'world' | 'count' | 'mode', value: string) => { conceptForm[key] = value; conceptForm.error = ''; notify(); };
  const generate = async () => {
    if (conceptForm.busy) return;
    conceptForm.busy = true; conceptForm.error = ''; notify();
    try {
      await submit('factory.generate', { target: 'concept', mode: conceptForm.mode,
        slots: { genre: conceptForm.genre, world: conceptForm.world }, count: Number(conceptForm.count) });
    } catch (reason) { conceptForm.error = (reason as Error).message; }
    finally { conceptForm.busy = false; notify(); }
  };
  return <Card><VStack gap={4}><Heading level={2}>컨셉 후보 생성</Heading>
    <form onSubmit={event => { event.preventDefault(); void generate(); }}><FormLayout>
      <Selector label="컨셉 생성 모드" value={conceptForm.mode} isDisabled={conceptForm.busy} onChange={value => change('mode', value)} options={modes} />
      <TextInput label="장르" value={conceptForm.genre} onChange={value => change('genre', value)} isDisabled={conceptForm.busy} />
      <TextInput label="세계" value={conceptForm.world} onChange={value => change('world', value)} isDisabled={conceptForm.busy} />
      <TextInput label="후보 수" inputMode="numeric" value={conceptForm.count} onChange={value => change('count', value)} isDisabled={conceptForm.busy} />
      {conceptForm.error && <Failure message={conceptForm.error} />}
      <Button label="컨셉 후보 생성" type="submit" isDisabled={conceptForm.busy} />
    </FormLayout></form>
  </VStack></Card>;
}
