import { useEffect, useRef, useState } from 'react';
import { acquireUrl, evictUrls, useCore, type Api } from '../core';
import { genForm, type Catalog } from '../pages/media/generate/genForm';
import type { OutputItem } from './model';

export function outputPath(item: OutputItem) {
  return `/jobs/${encodeURIComponent(item.job.id)}/outputs/${item.out.name.split('/').map(encodeURIComponent).join('/')}`;
}
export function usePreview(item: OutputItem) {
  return usePreviewPath(outputPath(item));
}
export function usePreviewPath(path: string) {
  const { api } = useCore();
  const [preview, setPreview] = useState<{ path: string; url?: string; error?: string }>();
  useEffect(() => {
    let active = true;
    const lease = acquireUrl(path, () => api(path, { raw: true }).then(r => r.blob()));
    lease.promise.then(url => { if (active) setPreview({ path, url }); })
      .catch(error => { if (active) setPreview({ path, error: error.message }); });
    return () => { active = false; lease.release(); };
  }, [path, api]);
  useEffect(() => { evictUrls(); });
  return preview?.path === path ? preview : undefined;
}

export function Video({ src, playing = false }: { src?: string; playing?: boolean }) {
  const ref = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const video = ref.current;
    return () => { video?.pause(); };
  }, [src]);
  return <video ref={ref} src={src} controls={playing} autoPlay={playing} muted={!playing} playsInline preload="metadata" />;
}

// 결과 화면에서 그림·영상을 아직 열지 않았어도 생성 폼의 카탈로그/상태 소유자를 사용한다.
async function toVideo(api: Api, item: OutputItem, signal: AbortSignal) {
  const snapshot = genForm.getSnapshot(), route = window.location.hash;
  let catalog = snapshot.catalog;
  if (!catalog) {
    const [workflows, loras, models] = await Promise.all([
      api<Catalog['workflows']>('/workflows', { signal }), api<Catalog['loras']>('/loras', { signal }),
      api<{ bundles: Catalog['bundles'] }>('/models', { signal }),
    ]);
    catalog = { workflows, loras, bundles: models.bundles };
  }
  const acceptsImage = (w: Catalog['workflows'][number]) => Object.values(w.params).some(p => p.type === 'image');
  const target = catalog.workflows.find(w => /i2v/i.test(w.name) && acceptsImage(w)) || catalog.workflows.find(acceptsImage);
  if (!target) throw new Error('그림을 받는 워크플로가 없습니다');
  const blob = await api(outputPath(item), { raw: true, signal }).then(r => r.blob());
  const fd = new FormData(); fd.append('file', blob, item.out.name.split('/').pop());
  const { ref } = await api<{ ref: string }>('/inputs', { method: 'POST', body: fd, signal });
  signal.throwIfAborted();
  if (genForm.getSnapshot() !== snapshot || window.location.hash !== route) throw new Error('작성값이 바뀌어 시작 그림을 넣지 않았습니다. 다시 시도하세요.');
  if (!snapshot.catalog) genForm.setCatalog(catalog);
  genForm.selectWorkflow(target.name);
  genForm.set({ references: [], promptJob: undefined, ab: false });
  const name = Object.keys(target.params).find(k => target.params[k].type === 'image')!;
  genForm.setImage(name, { ref });
  const c = item.job.conditions, prompt = c?.values?.prompt ?? c?.fixed?.prompt;
  if (target.params.prompt && typeof prompt === 'string') genForm.setValue('prompt', prompt);
  window.location.hash = '#/media/media';
  document.getElementById('gen-form')?.scrollIntoView({ behavior: 'smooth' });
  return `${target.name} 의 시작 그림으로 넣었습니다 — 프롬프트를 움직임 위주로 고쳐 만드세요`;
}

export function useToVideo(item: OutputItem, onSuccess?: () => void) {
  const { api, toast } = useCore();
  const current = useRef<AbortController | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  useEffect(() => () => { current.current?.abort(); current.current = undefined; }, [item.job.id, item.out.name]);
  const convert = async () => {
    if (current.current) return;
    const controller = new AbortController(); current.current = controller; setBusy(true);
    try {
      const message = await toVideo(api, item, controller.signal);
      if (!controller.signal.aborted) { toast(message); onSuccess?.(); }
    } catch (error) {
      if (!controller.signal.aborted) toast((error as Error).message);
    } finally {
      if (current.current === controller) { current.current = undefined; setBusy(false); }
    }
  };
  return { busy, convert };
}
