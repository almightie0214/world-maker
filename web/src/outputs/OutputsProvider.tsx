import { createContext, lazy, Suspense, useCallback, useContext, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { HStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { readResource, useCore, type ResourceEvent } from '../core';
import { DangerConfirm, UndoToast } from '../ui/danger';
import { usePreviewPath } from './media';
import { IMAGE, canEditOutputs, loadCompare, outputItem, outputKey, removeViewerItems, type OutputItem, type OutputJob, type OutputRef } from './model';
import './outputs.css';

// Viewer and comparison overlays open on demand, so they load on first use instead of with the app shell.
const Compare = lazy(() => import('./Compare').then(module => ({ default: module.Compare })));
const OutputViewer = lazy(() => import('./OutputViewer').then(module => ({ default: module.OutputViewer })));

type Viewer = { items: OutputItem[]; index: number };
type Pending = { items: OutputRef[]; resolve: (success: boolean) => void };
interface OutputsValue {
  busy: boolean;
  setSelectionActive: (id: string, active: boolean) => void;
  openViewer: (items: OutputItem[], index?: number) => void;
  compareAdd: (item: OutputItem) => void;
  openCompare: (items?: OutputItem[]) => Promise<void>;
  trashOutputs: (items: OutputRef[]) => Promise<boolean>;
  restoreOutputs: (items: OutputRef[]) => Promise<boolean>;
}
const Context = createContext<OutputsValue | null>(null);
export function useOutputs() {
  const value = useContext(Context);
  if (!value) throw new Error('OutputsProvider가 필요합니다');
  return value;
}

/** 인증 경계 안에 한 번 배치한다. 메뉴가 바뀌어도 확인/되돌리기와 비교함은 유지한다. */
export function OutputsProvider({ children }: { children: ReactNode }) {
  const { api, events, role, toast } = useCore();
  const instance = useId();
  const [viewer, setViewer] = useState<Viewer>();
  const [compare, setCompare] = useState(loadCompare);
  const [comparison, setComparison] = useState<OutputItem[]>();
  const [pending, setPending] = useState<Pending>();
  const [busy, setBusy] = useState(false);
  const [selecting, setSelecting] = useState<Set<string>>(() => new Set());
  const setSelectionActive = useCallback((id: string, active: boolean) => {
    setSelecting(previous => {
      if (previous.has(id) === active) return previous;
      const next = new Set(previous);
      if (active) next.add(id); else next.delete(id);
      return next;
    });
  }, []);
  const [undo, setUndo] = useState<{ id: number; items: OutputRef[]; count: number }>();
  const lock = useRef(false), alive = useRef(false), revision = useRef(0), compareRead = useRef(0), undoId = useRef(0);
  const pendingRef = useRef<Pending | undefined>(undefined);
  const media = useRef({ viewer, compare });
  media.current = { viewer, compare };
  useEffect(() => {
    alive.current = true;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- unmount-only cleanup; bumping the live counters is exactly what it should do.
    return () => { alive.current = false; ++revision.current; ++compareRead.current; pendingRef.current?.resolve(false); };
  }, []);
  useEffect(() => {
    try { localStorage.setItem('wm.compare', JSON.stringify(compare)); } catch { /* 저장 불가 시 현재 대화 동안 유지 */ }
  }, [compare]);

  const removed = useCallback((items: OutputRef[]) => {
    ++revision.current; ++compareRead.current;
    const keys = new Set(items.map(outputKey));
    setViewer(previous => removeViewerItems(previous, keys));
    setCompare(previous => previous.filter(ref => !keys.has(outputKey(ref))));
    setComparison(previous => {
      const next = previous?.filter(item => !keys.has(outputKey(outputItem(item))));
      return next?.length ? next : undefined;
    });
  }, []);

  useEffect(() => {
    let active = true;
    const refs = () => [...media.current.compare, ...(media.current.viewer?.items.map(outputItem) ?? [])];
    // readResource의 대기 읽기는 같은 자원의 최신 요청으로 교체된다.
    // 작업별 키로 분리해야 서로 다른 작업의 변경이 덮이지 않는다.
    const readJob = (id: string): Promise<void> => readResource(`outputs:media:${instance}:${id}`, async () => {
      if (!active) return;
      const version = revision.current;
      const selected = refs().filter(ref => ref.job === id);
      if (!selected.length) return;
      let missing: OutputRef[];
      try {
        const job = await api<OutputJob>(`/jobs/${encodeURIComponent(id)}`);
        const names = new Set(job.outputs.map(out => out.name));
        missing = selected.filter(ref => !names.has(ref.name));
      } catch (error) {
        if ((error as { status?: number }).status === 404) missing = selected;
        else throw error;
      }
      if (!active) return;
      if (version !== revision.current) { void readJob(id); return; }
      if (missing.length) removed(missing);
    });
    const refresh = async (event: ResourceEvent) => {
      await Promise.all([...new Set(refs().map(ref => ref.job))]
        .filter(id => !event.id || event.id === id).map(readJob));
    };
    const off = events.on('job', refresh);
    void refresh({ type: 'hello' });
    return () => { active = false; off(); };
  }, [api, events, instance, removed]);

  const notify = (items: OutputRef[]) => {
    for (const id of new Set(items.map(ref => ref.job))) events.emit({ type: 'job', id });
  };
  const restoreOutputs = async (items: OutputRef[]): Promise<boolean> => {
    if (lock.current || !canEditOutputs(role) || !items.length) return false;
    lock.current = true; setBusy(true); ++revision.current;
    try {
      const result = await api<{ restored: number }>('/outputs/restore', { method: 'POST', body: { items } });
      if (alive.current) toast(`복원했습니다 (${result.restored}개)`);
      return true;
    } finally {
      lock.current = false;
      if (alive.current) { setBusy(false); notify(items); }
    }
  };
  const trashOutputs = (items: OutputRef[]) => {
    if (lock.current || !canEditOutputs(role) || !items.length) return Promise.resolve(false);
    lock.current = true; setBusy(true);
    return new Promise<boolean>(resolve => {
      const operation = { items: items.map(item => ({ ...item })), resolve };
      pendingRef.current = operation; setPending(operation);
    });
  };
  const cancel = () => {
    pendingRef.current?.resolve(false); pendingRef.current = undefined; setPending(undefined);
    lock.current = false; setBusy(false);
  };
  const confirm = async () => {
    const operation = pendingRef.current;
    if (!operation) return;
    ++revision.current;
    try {
      const result = await api<{ trashed: number }>('/outputs/trash', { method: 'POST', body: { items: operation.items } });
      if (!alive.current) return;
      removed(operation.items);
      setUndo({ id: ++undoId.current, items: operation.items, count: result.trashed });
      operation.resolve(true);
      pendingRef.current = undefined; setPending(undefined); lock.current = false; setBusy(false);
    } finally {
      if (alive.current) notify(operation.items);
    }
    // 요청 실패는 DangerConfirm이 표시하고 동일 snapshot으로 재시도한다.
  };
  const openViewer = (items: OutputItem[], index = 0) => {
    ++revision.current;
    setViewer(items.length ? { items: [...items], index: Math.max(0, Math.min(index, items.length - 1)) } : undefined);
  };
  const compareAdd = (item: OutputItem) => {
    if (!IMAGE.test(item.out.name)) return;
    const ref = outputItem(item), refs = media.current.compare;
    if (refs.some(other => outputKey(other) === outputKey(ref))) { toast('이미 비교함에 있습니다'); return; }
    if (refs.length >= 6) { toast('비교는 6개까지입니다'); return; }
    ++revision.current; ++compareRead.current;
    const next = [...refs, ref];
    media.current = { ...media.current, compare: next };
    setCompare(next); toast(`비교함 ${next.length}개`);
  };
  const openCompare = async (items: OutputItem[] = []) => {
    const refs = [...media.current.compare];
    const keys = new Set(refs.map(outputKey));
    for (const item of items) {
      const ref = outputItem(item), key = outputKey(ref);
      if (!IMAGE.test(item.out.name) || keys.has(key) || refs.length >= 6) continue;
      keys.add(key); refs.push(ref);
    }
    if (refs.length !== media.current.compare.length) {
      ++revision.current;
      media.current = { ...media.current, compare: refs };
      setCompare(refs);
    }
    const request = ++compareRead.current;
    try {
      const jobs = new Map<string, OutputJob>();
      for (const id of new Set(refs.map(ref => ref.job))) {
        try { jobs.set(id, await api<OutputJob>(`/jobs/${encodeURIComponent(id)}`)); }
        catch (error) { if ((error as { status?: number }).status !== 404) throw error; }
      }
      if (!alive.current || request !== compareRead.current) return;
      const items = refs.flatMap(ref => {
        const job = jobs.get(ref.job), out = job?.outputs.find(out => out.name === ref.name);
        return job && out && IMAGE.test(out.name) ? [{ job, out }] : [];
      });
      ++revision.current;
      setCompare(items.map(outputItem)); setComparison(items.length ? items : undefined);
      if (!items.length) toast('비교할 결과가 없습니다');
    } catch (error) { if (alive.current && request === compareRead.current) toast((error as Error).message); }
  };
  const clearCompare = () => { ++revision.current; ++compareRead.current; setCompare([]); setComparison(undefined); };
  return <Context.Provider value={{ busy, setSelectionActive, openViewer, compareAdd, openCompare, trashOutputs, restoreOutputs }}>
    {children}
    {compare.length > 0 && selecting.size === 0 && <HStack as="aside" className="wm-compare-tray" aria-label="비교함" gap={2} align="center" padding={2}>
      <HStack className="wm-compare-thumbnails" gap={1}>
        {compare.map(ref => <CompareThumbnail key={outputKey(ref)} item={ref} />)}
      </HStack>
      <Text textWrap="nowrap">비교 {compare.length}/6</Text>
      <Button label="보기" onClick={() => { void openCompare(); }} />
      <Button label="비우기" variant="ghost" onClick={clearCompare} />
    </HStack>}
    <Suspense fallback={null}>
    {comparison && <Compare items={comparison} onClose={() => { ++compareRead.current; setComparison(undefined); }}
      onRemove={item => {
        ++revision.current; ++compareRead.current;
        const key = outputKey(outputItem(item));
        setCompare(previous => previous.filter(ref => outputKey(ref) !== key));
        setComparison(previous => { const next = previous?.filter(x => outputKey(outputItem(x)) !== key); return next?.length ? next : undefined; });
      }} />}
    {viewer && <OutputViewer viewer={viewer} onClose={() => setViewer(undefined)}
      onStep={delta => setViewer(previous => previous && ({ ...previous, index: (previous.index + delta + previous.items.length) % previous.items.length }))}
      blocked={!!pending} />}
    </Suspense>
    <DangerConfirm isOpen={!!pending} title="휴지통으로 옮길까요?"
      description={`${pending?.items.length ?? 0}개를 휴지통으로 옮깁니다. 옮긴 뒤 되돌릴 수 있습니다.`}
      actionLabel="휴지통으로" onOpenChange={open => { if (!open) cancel(); }} onConfirm={confirm} />
    {undo && <UndoToast key={undo.id} message={`휴지통으로 옮겼습니다 (${undo.count}개)`}
      onUndo={async () => { if (!await restoreOutputs(undo.items)) throw new Error('다른 결과 조작이 진행 중입니다'); }} />}
  </Context.Provider>;
}

function CompareThumbnail({ item }: { item: OutputRef }) {
  const preview = usePreviewPath(`/jobs/${encodeURIComponent(item.job)}/outputs/${item.name.split('/').map(encodeURIComponent).join('/')}`);
  return <img src={preview?.url} alt={item.name} />;
}
