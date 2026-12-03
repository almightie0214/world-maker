import { useCallback, useEffect, useId, useState } from 'react';
import type { EventHub } from './events';

type Read = () => Promise<void>;
const reads = new Map<string, { next?: Read; promise: Promise<void> }>();

// 같은 자원의 변경 여러 개를 읽기 한 번으로 합치되, 진행 중인 읽기는 기다린다.
export function readResource(key: string, read: Read): Promise<void> {
  const current = reads.get(key);
  if (current) { current.next = read; return current.promise; }
  const entry = { next: read as Read | undefined, promise: Promise.resolve() };
  entry.promise = Promise.resolve().then(async () => {
    try {
      while (entry.next) {
        const next = entry.next;
        entry.next = undefined;
        try { await next(); } catch (error) { console.warn(error); }
      }
    } finally { reads.delete(key); }
  });
  reads.set(key, entry);
  return entry.promise;
}

// load는 useCallback으로 고정한다. 조회 입력이 바뀌면 key/load를 함께 바꾼다.
// events는 종류 목록이며 hello/resync는 EventHub가 모든 구독자에게 배포한다.
export function useResource<T>(key: string, load: () => Promise<T>, events: string[], hub: EventHub): {
  data: T | undefined; error: Error | undefined; loading: boolean; refresh: () => Promise<void>;
} {
  const instance = useId();
  const [state, setState] = useState<{ data?: T; error?: Error; loading: boolean }>({ loading: true });
  const [refresh, setRefresh] = useState<() => Promise<void>>(() => () => Promise.resolve());
  const eventKey = JSON.stringify(events);
  useEffect(() => {
    let active = true;
    setState({ loading: true });
    // 서로 다른 화면 소비자의 결과까지 합치지 않고 각 hook의 읽기를 직렬화한다.
    const read = () => readResource(`${instance}:${key}`, async () => {
      if (!active) return;
      setState((previous) => ({ ...previous, loading: true }));
      try {
        const data = await load();
        if (active) setState({ data, loading: false });
      } catch (error) {
        if (active) setState((previous) => ({ ...previous, error: error instanceof Error ? error : new Error(String(error)), loading: false }));
      }
    });
    setRefresh(() => read);
    const subscriptions = (JSON.parse(eventKey) as string[]).map((type) => hub.on(type, read));
    if (!subscriptions.length) subscriptions.push(hub.on('hello', read), hub.on('resync', read));
    void read();
    return () => { active = false; subscriptions.forEach((off) => off()); };
  }, [instance, key, load, hub, eventKey]);
  const refreshResource = useCallback(() => refresh(), [refresh]);
  return { ...state, data: state.data, error: state.error, refresh: refreshResource };
}
