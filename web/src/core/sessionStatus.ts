import { useCallback, useEffect, useRef, useState } from 'react';
import { useCore } from './Core';
import { useResource } from './resources';
import type { Job } from '../jobs/types';
import type { Billing, Session } from '../pages/sessions/types';

const STATE_EVENTS = ['job', 'session'];
const START_EVENTS = ['job'];

/** 위 줄과 만들기 안내가 함께 쓰는 공개 세션 사실. */
export function useSessionStatus() {
  const { api, events } = useCore();
  const revision = useRef(0);
  const [liveBilling, setLiveBilling] = useState<{ revision: number; billing: Billing }>();
  useEffect(() => events.on('billing', event => {
    if (event.type !== 'billing') return;
    setLiveBilling({ revision: ++revision.current, billing: event.billing as Billing });
  }), [events]);
  const loadState = useCallback(async () => {
    const at = revision.current;
    return { state: await api<{ sessions: Session[]; billing: Billing }>('/state'), revision: at };
  }, [api]);
  const loadStart = useCallback(() => api<Job[]>('/jobs?kind=session.start&limit=1'), [api]);
  const state = useResource('core:state', loadState, STATE_EVENTS, events);
  const start = useResource('core:start', loadStart, START_EVENTS, events);
  return {
    sessions: state.data?.state.sessions ?? [],
    start: start.data?.[0],
    billing: liveBilling && liveBilling.revision > (state.data?.revision ?? -1)
      ? liveBilling.billing : state.data?.state.billing,
    sessionsError: state.error,
    sessionsLoading: state.loading,
    error: state.error || start.error,
    loading: state.loading || start.loading,
    refresh: state.refresh,
  };
}
