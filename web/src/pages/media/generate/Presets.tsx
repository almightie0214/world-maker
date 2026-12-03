import { useCallback, useRef, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Dialog, DialogHeader } from '@astryxdesign/core/Dialog';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { HStack } from '@astryxdesign/core/HStack';
import { DropdownMenu, DropdownMenuDivider, DropdownMenuItem, DropdownMenuRadioGroup, DropdownMenuRadioItem } from '@astryxdesign/core/DropdownMenu';
import { TextInput } from '@astryxdesign/core/TextInput';
import { VStack } from '@astryxdesign/core/VStack';
import { useCore, useResource } from '../../../core';
import { DangerConfirm } from '../../../ui/danger/DangerConfirm';
import { Failure, Loading } from '../../../ui/status';
import { applyPreset, castValue, genForm, presetValues, useGenForm } from './genForm';

export interface FormPreset {
  id: string; name: string; workflow: string; values: Record<string, unknown>;
  revision: number; updated_at: string; updated_by: string;
}

export function useFormPresets() {
  const { api, events } = useCore();
  const form = useGenForm();
  const load = useCallback(() => api<FormPreset[]>('/form-presets'), [api]);
  const resource = useResource('generate:form-presets', load, ['preset'], events);
  const list = resource.data?.filter(p => p.workflow === form.workflow) ?? [];
  const selected = list.find(p => p.id === form.presetId);
  const w = form.catalog?.workflows.find(w => w.name === form.workflow);
  const changed = selected && w ? Object.entries(w.params).filter(([name, p]) => {
    if (name === 'prompt' || p.type === 'image') return false;
    try { return castValue(p, form.values[name] ?? '') !== castValue(p, selected.values[name]); }
    catch { return true; }
  }).map(([name]) => name) : [];
  return { ...resource, list, selected, changed, workflow: w };
}

type PresetsModel = ReturnType<typeof useFormPresets>;
export function PresetControls({ model }: { model: PresetsModel }) {
  const { api } = useCore();
  const { selected, workflow: w } = model;
  const [naming, setNaming] = useState<{ target?: FormPreset } | null>(null);
  const [deleting, setDeleting] = useState<FormPreset | null>(null);
  const [pending, setPending] = useState(false);
  const inFlight = useRef(false);
  const [error, setError] = useState('');
  // 실패를 소유한 표면(폼·이름 입력 창·삭제 확인 창)에 재조회 결과까지 전달한다.
  const failure = async (cause: unknown): Promise<Error> => {
    if ((cause as { status?: number }).status === 409) {
      await model.refresh();
      return new Error('다른 곳에서 바뀌었습니다 — 목록을 다시 읽었습니다');
    }
    return cause instanceof Error ? cause : new Error(String(cause));
  };
  const update = async () => {
    if (!selected || !w || inFlight.current) return;
    inFlight.current = true; setPending(true); setError('');
    try {
      await api(`/form-presets/${encodeURIComponent(selected.id)}`, { method: 'PUT', body: {
        base_revision: selected.revision, values: presetValues(w, genForm.getSnapshot().values),
      } });
      await model.refresh();
    } catch (cause) {
      setError((await failure(cause)).message);
    } finally { inFlight.current = false; setPending(false); }
  };
  return <VStack gap={2}>
    <DropdownMenu button={{ label: `프리셋: ${selected?.name ?? '없음'} · ${model.changed.length}곳 바뀜`,
      isDisabled: pending || !model.data }}>
      <DropdownMenuRadioGroup label="프리셋 선택" value={selected?.id ?? ''} onChange={id => {
        const preset = model.list.find(p => p.id === id);
        if (preset) applyPreset(preset.id, preset.values);
        else genForm.set({ presetId: undefined });
        setError('');
      }}>
        <DropdownMenuRadioItem value="" label="(없음)" />
        {model.list.map(p => <DropdownMenuRadioItem key={p.id} value={p.id} label={p.name} />)}
      </DropdownMenuRadioGroup>
      <DropdownMenuDivider />
      <DropdownMenuItem label="지금 값을 프리셋으로 저장" isDisabled={!w || pending}
        onClick={() => { setError(''); setNaming({}); }} />
      {selected && <>
        <DropdownMenuItem label="프리셋 고치기" isDisabled={pending} onClick={() => { void update(); }} />
        <DropdownMenuItem label="이름 바꾸기" isDisabled={pending} onClick={() => { setError(''); setNaming({ target: selected }); }} />
        <DropdownMenuItem label="되돌리기" isDisabled={pending} onClick={() => {
          applyPreset(selected.id, selected.values); setError('');
        }} />
        <DropdownMenuDivider />
        <DropdownMenuItem label="지우기" variant="destructive" isDisabled={pending} onClick={() => setDeleting(selected)} />
      </>}
    </DropdownMenu>
    {model.loading && !model.data && <Loading label="프리셋 불러오는 중…" />}
    {model.error && <Failure message={`프리셋 읽기 실패: ${model.error.message}`} onRetry={() => { void model.refresh(); }} />}
    {error && <Failure message={error} />}
    {naming && w && <PresetName key={naming.target?.id ?? 'new'} target={naming.target}
      onClose={() => setNaming(null)} onSave={async name => {
        const target = naming.target;
        const saved = await api<FormPreset>(target ? `/form-presets/${encodeURIComponent(target.id)}` : '/form-presets', {
          method: target ? 'PUT' : 'POST', body: target ? { name, base_revision: target.revision }
            : { name, workflow: w.name, values: presetValues(w, genForm.getSnapshot().values) },
        }).catch(async cause => { throw await failure(cause); });
        await model.refresh();
        // 서버 응답은 목록만 갱신한다. 그 사이의 작성값은 다시 적용하지 않는다.
        if (genForm.getSnapshot().workflow === saved.workflow) genForm.set({ presetId: saved.id });
      }} />}
    <DangerConfirm key={deleting?.id ?? 'none'} isOpen={!!deleting} title="프리셋 지우기"
      description={`'${deleting?.name}' 프리셋을 지울까요? 현재 작성값은 남습니다. 되돌릴 수 없습니다.`}
      actionLabel="지우기" onOpenChange={open => { if (!open) setDeleting(null); }}
      onConfirm={async () => {
        await api(`/form-presets/${encodeURIComponent(deleting!.id)}?base_revision=${deleting!.revision}`, { method: 'DELETE', raw: true })
          .catch(async cause => { throw await failure(cause); });
        await model.refresh();
        if (genForm.getSnapshot().presetId === deleting!.id) genForm.set({ presetId: undefined });
      }} />
  </VStack>;
}

function PresetName({ target, onSave, onClose }: {
  target?: FormPreset; onSave: (name: string) => Promise<void>; onClose: () => void;
}) {
  const [name, setName] = useState(target?.name ?? '');
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const inFlight = useRef(false);
  const title = target ? '이름 바꾸기' : '지금 값을 프리셋으로 저장';
  const close = () => { if (!inFlight.current) onClose(); };
  const save = () => {
    if (inFlight.current) return;
    setError('');
    if (!name.trim() || name.trim().length > 80) { setError('이름은 앞뒤 공백을 뺀 1~80자여야 합니다'); return; }
    inFlight.current = true; setPending(true);
    void onSave(name.trim()).then(onClose).catch(cause => setError((cause as Error).message))
      .finally(() => { inFlight.current = false; setPending(false); });
  };
  return <Dialog isOpen purpose="form" aria-label={title} padding={4} onOpenChange={close}>
    <VStack gap={4}>
      <DialogHeader title={title} />
      <FormLayout>
        <TextInput label="프리셋 이름" value={name} width="100%" data-autofocus="true" isDisabled={pending}
          onChange={value => { setName(value); setError(''); }} aria-invalid={!!error}
          onKeyDown={event => {
            if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
              event.preventDefault(); event.stopPropagation(); save();
            }
          }}
          status={error ? { type: 'error', message: error } : undefined} />
        <HStack justify="between" gap={4}>
          <Button label="취소" isDisabled={pending} onClick={close} />
          <Button label="저장" variant="primary" isLoading={pending} onClick={save} />
        </HStack>
      </FormLayout>
    </VStack>
  </Dialog>;
}
