import { useCallback, useEffect, useId, useState, type ReactNode } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { Drawer, DrawerHeader } from '@astryxdesign/core/Drawer';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { TabList, Tab } from '@astryxdesign/core/TabList';
import { Table, TableHeader, TableBody, TableRow, TableHeaderCell, TableCell } from '@astryxdesign/core/Table';
import { TextInput } from '@astryxdesign/core/TextInput';
import { useCore, useResource } from '../../../core';
import { useMobile } from '../../../shell/useMobile';
import { Failure, Loading } from '../../../ui/status';
import { getEditor, type Editor } from './editors';
import { sources, sourceUrl } from './factoryState';
import { PackEditor, type OpenEditor } from './PackEditor';
import FactoryJobs from './FactoryJobs';
import type { JobPack } from './jobs/Kiln';

const tabs = [['progress', '진행'], ['sources', '원본'], ['visual', '그림'], ['history', '작업 기록'], ['training', '학습']] as const;
type DetailTab = typeof tabs[number][0];

// 부모가 주소의 팩으로 key를 준다. 열린 편집기·결과·탭은 다른 팩으로 넘어가지 않는다.
export function CharacterWorkspace({ id, progress, progressRequest = 0, refreshPacks }: {
  id?: string; progress: ReactNode; progressRequest?: number; refreshPacks: () => Promise<void>;
}) {
  const { api, events } = useCore();
  const mobile = useMobile();
  const panelId = useId();
  const [tab, setTab] = useState<DetailTab>('progress');
  useEffect(() => setTab('progress'), [progressRequest]);
  const [editor, setEditor] = useState<Editor>();
  const [selection, setSelection] = useState('');
  const [selectionError, setSelectionError] = useState<string>();
  const load = useCallback(() => id ? api<JobPack>(`/packs/${encodeURIComponent(id)}`) : Promise.resolve(null), [api, id]);
  const pack = useResource(`factory:pack:${id}`, load, ['job', 'pack', 'registry'], events);
  const current = id && pack.data?.id === id ? pack.data : null;
  const openEditor: OpenEditor = (url, path, draft) => {
    if (id && url.startsWith(`/packs/${encodeURIComponent(id)}/files/`)) setEditor(getEditor(url, path, draft));
  };
  const openSelection = () => {
    const path = selection.trim();
    if (!/^identity\/[a-z0-9][a-z0-9_-]*\/selection\.json$/.test(path)) {
      setSelectionError('identity/<작풍>/selection.json 경로를 입력하세요'); return;
    }
    setSelectionError(undefined);
    if (id) openEditor(sourceUrl(id, path), path);
  };
  const visibleTabs = id ? tabs : tabs.slice(0, 1);
  return <VStack gap={4} style={{ minWidth: 0 }}>
    <TabList role="tablist" aria-label="캐릭터 상세" value={tab} onChange={value => setTab(value as DetailTab)}>
      {visibleTabs.map(([value, label]) => <Tab key={value} value={value} label={label} panelId={`${panelId}-${value}`} />)}
    </TabList>
    <VStack role="tabpanel" id={`${panelId}-${tab}`} aria-label={tabs.find(([value]) => value === tab)![1]} gap={4} style={{ minWidth: 0 }}>
      {tab === 'progress' ? progress : <>
        {pack.error && <Failure message={`읽기 실패: ${pack.error.message}`} onRetry={() => void pack.refresh()} />}
        {!current && !pack.error && <Loading label={`${id} 읽는 중…`} />}
        {id && <FactoryJobs id={id} section={tab} pack={current} openEditor={openEditor} refreshPack={pack.refresh} refreshPacks={refreshPacks} />}
        {tab === 'sources' && current && <Card><VStack gap={4}>
          <Heading level={2}>원본</Heading>
          <section aria-label="원본 목록">
            <Table><TableHeader><TableRow>{['원본', '모드', '수정됨', '상태'].map(label => <TableHeaderCell key={label} scope="col">{label}</TableHeaderCell>)}</TableRow></TableHeader>
              <TableBody>{[...new Set([...sources, ...Object.keys(current.files)])].map(path => {
                const record = current.files[path];
                return <TableRow key={path}><TableCell><Button label={path} size="sm" onClick={() => openEditor(sourceUrl(current.id, path), path)} /></TableCell>
                  <TableCell>{record?.mode ?? '—'}</TableCell><TableCell>{record?.edited ? '수정됨' : '—'}</TableCell>
                  <TableCell>{current.stale.includes(path) ? '재실행 필요' : record ? '저장됨' : '미시작'}</TableCell></TableRow>;
              })}</TableBody></Table>
          </section>
          <TextInput label="추가 선정 원본 경로" placeholder="identity/<작풍>/selection.json" value={selection} onChange={setSelection}
            aria-invalid={!!selectionError} status={selectionError ? { type: 'error', message: selectionError } : undefined} />
          <HStack><Button label="선정 원본 열기" onClick={openSelection} /></HStack>
        </VStack></Card>}
      </>}
    </VStack>
    <Drawer label="원본 편집기" isOpen={!!editor} onOpenChange={open => { if (!open) setEditor(undefined); }} side="end"
      width={mobile ? '100vw' : 900} experimental={{ isFullWidthOnMobile: true }}>
      <VStack gap={4} style={{ minWidth: 0 }}>
        <DrawerHeader title="원본 편집기" onOpenChange={open => { if (!open) setEditor(undefined); }} />
        {editor && id && <PackEditor key={editor.key} packId={id} editor={editor} onOpenEditor={openEditor} />}
      </VStack>
    </Drawer>
  </VStack>;
}
