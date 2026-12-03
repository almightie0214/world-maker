import { useCallback } from 'react';
import { useCore, useResource } from '../core';
import type { Job } from './types';

export function useGenWork() {
  const { api, events } = useCore();
  const load = useCallback(async () => {
    const [open, failed] = await Promise.all([
      api<Job[]>('/jobs?kind=gen.image&kind=gen.ab&state=queued&state=awaiting_confirm&state=running&limit=1000'),
      api<Job[]>('/jobs?kind=gen.image&kind=gen.ab&state=failed&limit=1000'),
    ]);
    return { open, failed, capped: { open: open.length === 1000, failed: failed.length === 1000 } };
  }, [api]);
  const resource = useResource('gen-work', load, ['job'], events);
  return {
    open: resource.data?.open ?? [], failed: resource.data?.failed ?? [],
    capped: resource.data?.capped ?? { open: false, failed: false },
    error: resource.error, refresh: resource.refresh, loading: resource.loading,
  };
}
