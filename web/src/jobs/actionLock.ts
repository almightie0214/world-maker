import { useSyncExternalStore } from 'react';
import type { Api } from '../core/api';

/** 접수와 후속 처리는 표시 위치·마운트가 아니라 로그인 API와 작업 id가 소유한다. */
function createLocks() {
  const pending = new Set<string>();
  const listeners = new Set<() => void>();
  const notify = () => listeners.forEach(listener => listener());
  return {
    pending,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    async run(id: string, operation: () => Promise<void>) {
      if (pending.has(id)) return;
      pending.add(id); notify();
      try { await operation(); }
      finally { pending.delete(id); notify(); }
    },
  };
}
const locksByApi = new WeakMap<Api, ReturnType<typeof createLocks>>();

export function useJobActionLock(api: Api, id: string) {
  let locks = locksByApi.get(api);
  if (!locks) { locks = createLocks(); locksByApi.set(api, locks); }
  const state = locks;
  const busy = useSyncExternalStore(state.subscribe, () => state.pending.has(id));
  return { busy, run: (operation: () => Promise<void>) => state.run(id, operation) };
}
