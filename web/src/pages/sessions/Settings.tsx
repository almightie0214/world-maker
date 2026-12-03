import { useEffect, useRef, useState } from 'react';
import { TextInput } from '@astryxdesign/core/TextInput';
import { Failure, Loading } from '../../ui/status';
import { useCore } from '../../core';
import { message } from './types';

interface Values { gpu_retry_wait: number }
export function Settings({ visible }: { visible: boolean }) {
  const { api } = useCore();
  const [values, setValues] = useState<Values>();
  const [error, setError] = useState<string>();
  useEffect(() => {
    const controller = new AbortController();
    void api<Values>('/settings', { signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) setValues(value);
    }).catch(cause => { if (!controller.signal.aborted) setError(message(cause)); });
    return () => controller.abort();
  }, [api]);
  return <>
    {visible && error && <Failure message={error} />}
    {values ? <>
      <Setting key="retry" visible={visible} name="gpu_retry_wait" initial={values.gpu_retry_wait / 60} min={1} max={60}
        label="GPU 할당이 안 되면" description="분 뒤 다시 요청 (1~60 정수 분)" success="GPU 할당 다시 요청 간격을 저장했습니다" />
    </> : visible && !error && <Loading label="설정 불러오는 중…" />}
  </>;
}
function Setting({ visible, name, initial, min, max, label, description, success }: {
  visible: boolean; name: keyof Values; initial: number; min: number; max: number;
  label: string; description: string; success: string;
}) {
  const { api, toast } = useCore();
  const [value, setValue] = useState(String(initial));
  const saved = useRef(initial);
  const inFlight = useRef(false);
  const alive = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const save = async () => {
    if (inFlight.current) return;
    const number = value.trim() ? Number(value) : NaN;
    if (!Number.isInteger(number) || number < min || number > max) {
      setError(`${min}~${max} 정수 분을 입력하세요`);
      return;
    }
    if (number === saved.current) return;
    inFlight.current = true; setBusy(true); setError(undefined);
    try {
      const result = await api<Values>('/settings', { method: 'PUT', body: { [name]: name === 'gpu_retry_wait' ? number * 60 : number } });
      if (!alive.current) return;
      saved.current = name === 'gpu_retry_wait' ? result[name] / 60 : result[name];
      setValue(String(saved.current)); toast(success);
    } catch (cause) { if (alive.current) setError(message(cause)); }
    finally { inFlight.current = false; if (alive.current) setBusy(false); }
  };
  // NumberInput의 범위 밖 자동 보정 대신 원문을 보존하고 검증 후에만 저장한다.
  return visible ? <TextInput label={label} description={description} inputMode="numeric" value={value}
    onChange={next => { setValue(next); setError(undefined); }} onBlur={() => { void save(); }} onEnter={() => { void save(); }}
    isDisabled={busy} isLoading={busy} aria-invalid={!!error}
    status={error ? { type: 'error', message: error } : undefined} statusVariant="detached" /> : null;
}
