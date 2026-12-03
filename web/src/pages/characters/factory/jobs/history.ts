import { useEffect, useId, useRef, useState } from 'react';
import { readResource, useCore } from '../../../../core';

export interface FactoryJob {
  id: string; kind: string; state: string; created_at: string; updated_at?: string;
  params: Record<string, unknown>; conditions?: { mode?: string; model?: string; gpu?: string; target?: string };
  outputs: { name: string }[]; archived?: boolean; error?: string;
}
const eligible = (job: FactoryJob) => job.kind.startsWith('factory.') || job.kind.startsWith('kiln.');
export const outputUrl = (job: string, path: string) => `/jobs/${encodeURIComponent(job)}/outputs/${path.split('/').map(encodeURIComponent).join('/')}`;

// 목록 보충 읽기가 진행 중 도착한 개별 작업을 과거 상태로 되돌리지 않는다.
export function useHistory(onPackChanged: (id: string) => void) {
  const { api, events } = useCore();
  const instance = useId();
  const packChanged = useRef(onPackChanged); packChanged.current = onPackChanged;
  const [jobs, setJobs] = useState<FactoryJob[]>([]);
  const [error, setError] = useState<string>();
  const revisions = useRef(new Map<string, number>()).current;
  const updates = useRef(new Map<string, FactoryJob>()).current;
  const remember = (job: FactoryJob) => {
    revisions.set(job.id, (revisions.get(job.id) ?? 0) + 1); updates.set(job.id, job);
    setJobs(previous => [...previous.filter(item => item.id !== job.id), ...(eligible(job) ? [job] : [])]);
  };
  useEffect(() => {
    let active = true;
    const read = () => readResource(`${instance}:factory-history`, async () => {
      const before = new Map(revisions);
      try {
        const list = await api<FactoryJob[]>('/jobs?limit=1000');
        if (!active) return;
        const next = new Map(list.filter(eligible).map(job => [job.id, job]));
        for (const [id, job] of updates) if (before.get(id) !== revisions.get(id)) {
          if (eligible(job)) next.set(id, job); else next.delete(id);
        }
        setJobs([...next.values()]); setError(undefined);
      } catch (reason) { if (active) setError((reason as Error).message); }
    });
    const off = events.on('job', event => {
      if (event.type === 'hello' || event.type === 'resync') return read();
      if (!event.id) return;
      const id = event.id;
      return readResource(`${instance}:factory-job:${id}`, async () => {
        if (!active) return;
        try {
          const job = await api<FactoryJob>(`/jobs/${encodeURIComponent(id)}`);
          if (!active) return;
          revisions.set(id, (revisions.get(id) ?? 0) + 1); updates.set(id, job);
          setJobs(previous => [...previous.filter(item => item.id !== id), ...(eligible(job) ? [job] : [])]);
          setError(undefined);
          if (['factory.audit', 'kiln.bake', 'kiln.judge', 'kiln.export', 'factory.screen', 'factory.train_identity'].includes(job.kind) && typeof job.params.pack === 'string') packChanged.current(job.params.pack);
        } catch (reason) { if (active) setError((reason as Error).message); }
      });
    });
    void read();
    return () => { active = false; off(); };
  }, [api, events, instance, revisions, updates]);
  return { jobs, error, remember };
}
