import { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Badge } from '@astryxdesign/core/Badge';
import { Card } from '@astryxdesign/core/Card';
import { CheckboxList, CheckboxListItem } from '@astryxdesign/core/CheckboxList';
import { Grid } from '@astryxdesign/core/Grid';
import { HStack } from '@astryxdesign/core/HStack';
import { VStack } from '@astryxdesign/core/VStack';
import { FileInput } from '@astryxdesign/core/FileInput';
import { Selector } from '@astryxdesign/core/Selector';
import { acquireUrl, evictUrls, useCore, useResource } from '../../../core';
import { genForm, useGenForm, type DraftReference } from '../generate/genForm';
import { undoPrompt, watchPromptJob, writePrompt } from './promptJob';
import { Failure } from '../../../ui/status';

const ASPECTS = { content: '내용·분위기', composition: '구도·포즈', style: '화풍', identity: '인물 동일성' };
interface PromptModel { name: string; note?: string }

export default function PromptTools() {
  const { api, events } = useCore(), form = useGenForm();
  const load = useCallback(() => api<PromptModel[]>('/prompt-models'), [api]);
  const models = useResource('prompt-models', load, [], events);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!models.data?.length) return;
    if (models.data.some(m => m.name === genForm.getSnapshot().promptModel && !m.note)) return;
    let saved = ''; try { saved = localStorage.getItem('wm.promptModel') ?? ''; } catch { /* 저장소 사용 불가 */ }
    genForm.set({ promptModel: models.data.find(m => m.name === saved && !m.note)?.name
      ?? models.data.find(m => !m.note)?.name ?? '' });
  }, [models.data]);
  useEffect(() => {
    if (form.promptPendingId && form.promptRequest) return watchPromptJob(api, events, form.promptPendingId, form.promptRequest);
  }, [api, events, form.promptPendingId, form.promptRequest]);
  const changeReferences = (references: DraftReference[]) => genForm.set({ references, promptError: '' });
  const busy = !!form.promptRequest;
  return <VStack as="section" gap={4} aria-label="프롬프트 도구">
    {models.error && <Failure message={models.error.message} />}
    {!!models.data?.length && <>
      <VStack as="section" gap={4} aria-label="레퍼런스 그림">
        {(!!form.references.length || !!form.promptJob) && <Badge role="status" aria-label="레퍼런스 반영 상태" label={form.promptApplied ? '반영됨' : '반영 안 됨'} />}
        <FileInput label="레퍼런스 추가" placeholder={`그림 고르기 · ${form.references.length}/4장, 선택`} accept="image/png,image/jpeg,image/gif,image/webp"
          isMultiple value={[]} isDisabled={form.references.length >= 4} width="100%" aria-invalid={!!form.promptError}
          status={form.promptError ? { type: 'error', message: form.promptError } : undefined}
          onChange={files => {
            const added = Array.isArray(files) ? files : files ? [files] : [];
            const current = genForm.getSnapshot().references;
            if (current.length + added.length > 4) { genForm.set({ promptError: '레퍼런스는 최대 4장입니다' }); return; }
            changeReferences([...current, ...added.map(file => ({ file, aspects: ['content'] }))]);
          }} />
        <Grid ref={list} columns={{ minWidth: 240, repeat: 'fit' }} gap={4}>
          {form.references.map((reference, index) => <Card key={index}>
            <VStack gap={2} height="100%">
              <ReferencePreview reference={reference} index={index} />
              <CheckboxList label={`레퍼런스 ${index + 1} · 글로 옮김`} value={reference.aspects}
                onChange={aspects => changeReferences(form.references.map((r, i) => i !== index ? r : { ...r,
                  aspects: Object.keys(ASPECTS).filter(a => aspects.includes(a)) }))}>
                {Object.entries(ASPECTS).map(([id, label]) => <CheckboxListItem key={id} label={label} value={id} />)}
              </CheckboxList>
              <HStack gap={2} justify="end" style={{ marginTop: 'auto' }}><Button type="button" size="sm" variant="secondary" label="지우기" aria-label={`레퍼런스 ${index + 1} 지우기`}
              onClick={() => {
                changeReferences(form.references.filter((_, i) => i !== index));
                requestAnimationFrame(() => {
                  const buttons = list.current?.querySelectorAll<HTMLButtonElement>('button');
                  (buttons?.[Math.min(index, buttons.length - 1)] ?? list.current?.parentElement?.querySelector<HTMLButtonElement>('button[aria-label="레퍼런스 추가"]'))?.focus({ preventScroll: true });
                });
              }} /></HStack>
            </VStack>
          </Card>)}
        </Grid>
      </VStack>
      <HStack gap={2} wrap="wrap" align="end">
        <Selector label="프롬프트를 쓸 모델" value={form.promptModel}
          options={models.data.map(m => ({ value: m.name, disabled: !!m.note, description: m.note,
            label: m.note ? `${m.name} (${m.note.includes('세션') ? '세션 필요' : '설정 필요'})` : m.name }))}
          onChange={promptModel => {
            genForm.set({ promptModel });
            try { localStorage.setItem('wm.promptModel', promptModel); } catch { /* 저장소 사용 불가 */ }
          }} />
        <Button type="button" size="sm" variant="secondary" label={form.promptRequest?.mode === 'write' ? '쓰는 중…' : '프롬프트 써 줘'}
          isDisabled={busy || !form.promptModel} onClick={() => { void writePrompt(api, 'write'); }} />
        {!!form.values.prompt?.trim() && !!form.references.length && <Button type="button" size="sm" variant="secondary"
          label={form.promptRequest?.mode === 'apply' ? '반영 중…' : '레퍼런스 반영'} isDisabled={busy || !form.promptModel}
          onClick={() => { void writePrompt(api, 'apply'); }} />}
        {form.promptUndo && <Button type="button" size="sm" variant="secondary" label="되돌리기" isDisabled={busy} onClick={undoPrompt} />}
      </HStack>
    </>}
  </VStack>;
}

function ReferencePreview({ reference, index }: { reference: DraftReference; index: number }) {
  const { api } = useCore();
  const { file, ref } = reference;
  const [preview, setPreview] = useState<{ source: File | string; url: string }>();
  useEffect(() => {
    let active = true;
    if (file) {
      const url = URL.createObjectURL(file);
      setPreview({ source: file, url });
      return () => { URL.revokeObjectURL(url); };
    }
    if (ref) {
      const lease = acquireUrl(`in:${ref}`, () => api(`/inputs/${ref.slice(6)}`, { raw: true }).then(r => r.blob()));
      void lease.promise.then(url => { if (active) setPreview({ source: ref, url }); }).catch(() => {});
      return () => { active = false; lease.release(); };
    }
  }, [api, file, ref]);
  useEffect(() => { evictUrls(); }, [preview]);
  return <img alt={`레퍼런스 ${index + 1}`} style={{ width: '100%', height: 160, objectFit: 'contain' }}
    src={preview?.source === (file ?? ref) ? preview?.url : undefined} />;
}
