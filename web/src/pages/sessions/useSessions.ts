import { useCallback, useEffect, useRef, useState } from 'react';
import { useCore, useResource } from '../../core';
import type { Billing, Models, Probe, Session, StartJob } from './types';

export function useSessions() {
  const { api, events } = useCore();
  const revision = useRef(0);
  const [probes, setProbes] = useState(new Map<string, { revision: number; probe: Probe }>());
  const [liveBilling, setLiveBilling] = useState<{ revision: number; billing: Billing }>();
  useEffect(() => {
    const offProbe = events.on('session.probe', event => {
      const value = { revision: ++revision.current, probe: event.probe as Probe };
      setProbes(previous => new Map(previous).set(event.id!, value));
    });
    const offBilling = events.on('billing', event => {
      setLiveBilling({ revision: ++revision.current, billing: event.billing as Billing });
    });
    return () => { offProbe(); offBilling(); };
  }, [events]);
  const loadSessions = useCallback(async () => {
    const at = revision.current;
    const [sessions, archived] = await Promise.all([
      api<Session[]>('/sessions?probe=true'), api<Session[]>('/sessions?archived=true'),
    ]);
    return { sessions, archived, revision: at };
  }, [api]);
  const sessions = useResource('sessions', loadSessions, ['session'], events);
  useEffect(() => {
    if (!sessions.data) return;
    const at = sessions.data.revision;
    // 늦게 끝난 GET보다 그 사이 도착한 Monitor 이벤트가 우선이다.
    setProbes(previous => new Map([...previous].filter(([, value]) => value.revision > at)));
  }, [sessions.data]);
  const loadBilling = useCallback(async () => {
    const at = revision.current;
    return { billing: await api<Billing>('/billing'), revision: at };
  }, [api]);
  const billing = useResource('sessions-billing', loadBilling, [], events);
  const loadModels = useCallback(() => api<Models>('/models'), [api]);
  const models = useResource('sessions-models', loadModels, [], events);
  const loadStart = useCallback(() => api<StartJob[]>('/jobs?kind=session.start&limit=1'), [api]);
  const start = useResource('sessions-start', loadStart, ['job'], events);
  return {
    sessions: (sessions.data?.sessions ?? []).map(session => {
      const event = probes.get(session.id);
      return event && event.revision > (sessions.data?.revision ?? -1) ? { ...session, probe: event.probe } : session;
    }),
    archived: sessions.data?.archived ?? [],
    billing: liveBilling && liveBilling.revision > (billing.data?.revision ?? -1) ? liveBilling.billing : billing.data?.billing,
    models: models.data, start: start.data?.[0],
    loading: sessions.loading, loaded: sessions.data !== undefined,
    errors: [sessions.error, billing.error, models.error, start.error].filter(Boolean),
    refreshSessions: sessions.refresh, refreshStart: start.refresh,
  };
}
