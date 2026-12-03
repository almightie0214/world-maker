import { useEffect, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { TextArea } from '@astryxdesign/core/TextArea';
import { Badge } from '@astryxdesign/core/Badge';
import { Grid } from '@astryxdesign/core/Grid';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { VStack } from '@astryxdesign/core/VStack';
import { Loading } from '../../../ui/status';
import { useCore, type ResourceEvent } from '../../../core';
import { DangerConfirm } from '../../../ui/danger/DangerConfirm';
import { getEditor, loadEditor, notifyEditors, observeEditor, saveEditor, useEditors, type Editor } from './editors';

export type OpenEditor = (url: string, path: string, draft?: { job: string; text: string }) => void;
export function PackEditor({ packId, editor: requestedEditor, onOpenEditor }: { packId: string | null; editor?: Editor; onOpenEditor: OpenEditor }) {
  const editor = requestedEditor && (packId === null
    ? requestedEditor.url.startsWith('/pack-registry/')
    : requestedEditor.url.startsWith(`/packs/${encodeURIComponent(packId)}/files/`)) ? requestedEditor : undefined;
  const { api, events, toast } = useCore();
  useEditors();
  const [discard, setDiscard] = useState(false);
  useEffect(() => {
    if (!editor) return;
    if (!editor.loaded) void loadEditor(api, editor); else void observeEditor(api, editor);
    const observe = (event: ResourceEvent) => {
      if (event.type === 'hello' || event.type === 'resync'
        || (event.type === 'pack' && editor.url.startsWith(`/packs/${encodeURIComponent(event.id ?? '')}/files/`))
        || (event.type === 'registry' && editor.url === `/pack-registry/${event.name}`)) {
        void observeEditor(api, editor);
      }
    };
    const off = ['pack', 'registry'].map(type => events.on(type, observe));
    return () => { off.forEach(unsubscribe => unsubscribe()); };
  }, [api, events, editor]);
  const reload = async () => {
    if (!editor) return;
    if (editor.fromJob) {
      toast('초안은 보관하고 최신 원본의 수동 편집기로 이동합니다');
      const manual = getEditor(editor.url, editor.path);
      await loadEditor(api, manual);
      onOpenEditor(editor.url, editor.path);
    } else await loadEditor(api, editor);
  };
  return <Card><VStack gap={4}>
    <Heading level={3} wordBreak="break-word">{editor ? editor.url : '원본 또는 레지스트리를 고르세요'}</Heading>
    {editor && <>
      {editor.loading && <Loading label="읽는 중" />}
      <Badge role="status" label={[editor.saving ? '저장 중' : '', editor.dirty ? '미저장' : '',
        editor.changed ? '서버 원본 변경됨 — 작성값은 보존됩니다' : '',
        editor.fromJob ? `반자동 채택 · ${editor.fromJob}` : '수동 쓰기'].filter(Boolean).join(' · ')} />
      <form onSubmit={event => { event.preventDefault(); if (editor.loaded && !editor.loading && !editor.saving) void saveEditor(api, editor).then(() => { if (!editor.error) toast('저장됨'); }); }}><FormLayout>
      <Grid columns={{ minWidth: 240, repeat: 'fit' }} gap={4}>
        {(editor.changed || editor.fromJob) && <TextArea label="현재 원본 (읽기 전용)" rows={18} value={editor.original} isReadOnly />}
        <TextArea label="작성값 (초안은 고쳐서 채택 가능)" rows={18} value={editor.text} hasSpellCheck={false}
          isDisabled={editor.loading || !editor.loaded} aria-invalid={!!editor.error}
          status={editor.error ? { type: 'error', message: editor.error } : undefined}
          onChange={text => { editor.text = text; editor.dirty = true; notifyEditors(); }} />
      </Grid>
      <HStack gap={4} justify="between" wrap="wrap">
        <Button type="submit" label="저장" isDisabled={!editor.loaded || editor.loading || editor.saving} />
        <HStack minHeight={44} align="center"><Button label="최신 원본 다시 읽기" variant="destructive" isDisabled={editor.loading || editor.saving}
          onClick={() => { if (editor.dirty || (editor.fromJob && getEditor(editor.url, editor.path).dirty)) setDiscard(true); else void reload(); }} /></HStack>
      </HStack>
      </FormLayout></form>
      <DangerConfirm key={editor.key} isOpen={discard} title="작성값 버리고 다시 읽기"
        description="이 대상의 작성값을 버리고 최신 원본을 읽습니다. 버린 작성값은 되돌릴 수 없습니다. 초안은 별도로 보관됩니다."
        actionLabel="작성값 버리고 다시 읽기" onOpenChange={setDiscard} onConfirm={reload} />
    </>}
  </VStack></Card>;
}
