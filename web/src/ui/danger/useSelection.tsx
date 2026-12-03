import { useEffect, useRef, useState } from 'react';
import { Notice } from './Notice';

const LIMIT = 1000;

/** scope는 목록과 필터를 합친 안정적인 키다. 항목 키는 화면이 정한다(예: JSON.stringify([job, name])). */
export function useSelection(scope: string) {
  const [snapshot, setSnapshot] = useState(() => ({ scope, keys: new Set<string>() }));
  const current = useRef(snapshot);
  const locked = useRef(false);
  const [busy, setBusy] = useState(false);
  const [limitNotice, setLimitNotice] = useState(false);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  // 필터가 바뀐 렌더에서 옛 선택이 노출되지 않게 한다. 진행 중인 요청의 잠금은 유지한다.
  if (snapshot.scope !== scope) {
    current.current = { scope, keys: new Set() };
    setSnapshot(current.current);
    setLimitNotice(false);
  }
  const update = (keys: Set<string>) => {
    current.current = { scope, keys };
    setSnapshot(current.current);
  };
  const toggle = (key: string) => {
    if (locked.current || current.current.scope !== scope) return;
    const keys = new Set(current.current.keys);
    if (!keys.delete(key)) {
      if (keys.size >= LIMIT) { setLimitNotice(true); return; }
      keys.add(key);
    }
    update(keys);
  };
  const clear = () => {
    if (!locked.current && current.current.scope === scope) update(new Set());
  };
  // 공개 목록 갱신에 연결한다. 잠금 중에도 서버에서 사라진 항목은 정리한다.
  const prune = (available: Iterable<string>) => {
    if (current.current.scope !== scope) return;
    const valid = new Set(available);
    const keys = new Set([...current.current.keys].filter(key => valid.has(key)));
    if (keys.size !== current.current.keys.size) update(keys);
  };
  const run = async (action: (keys: string[]) => void | Promise<void>): Promise<boolean> => {
    if (locked.current || current.current.scope !== scope || current.current.keys.size === 0) return false;
    const keys = [...current.current.keys];
    locked.current = true;
    setBusy(true);
    try {
      await action(keys);
      return true;
    } finally {
      locked.current = false;
      if (mounted.current) setBusy(false);
    }
  };

  return {
    selected: snapshot.keys as ReadonlySet<string>,
    count: snapshot.keys.size,
    toggle, clear, prune, run, busy,
    notice: limitNotice ? <Notice message="한 번에 1000개까지 고를 수 있습니다" onDismiss={() => setLimitNotice(false)} /> : null,
  };
}
