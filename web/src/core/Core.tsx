import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { TextInput } from '@astryxdesign/core/TextInput';
import { Code } from '@astryxdesign/core/Code';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Heading } from '@astryxdesign/core/Heading';
import { Text } from '@astryxdesign/core/Text';
import { VStack } from '@astryxdesign/core/VStack';
import { Failure, Loading } from '../ui/status';
import { Notice, NoticeProvider } from '../ui/danger/Notice';
import { createApi, type Api } from './api';
import { EventHub } from './events';
import { loadToken, storedValue, storeValue } from './token';
import './core.css';

export interface BuildStatus { ok: boolean; built: boolean; error: string | null; log: string | null }
interface CoreValue {
  api: Api;
  events: EventHub;
  role: string;
  build: BuildStatus | undefined;
  hidden: boolean;
  setHidden: (value: boolean) => void;
  toast: (message: string) => void;
}
const CoreContext = createContext<CoreValue | null>(null);
export function useCore() {
  const core = useContext(CoreContext);
  if (!core) throw new Error('CoreProvider가 필요합니다');
  return core;
}

export function CoreProvider({ children }: { children: ReactNode }) {
  const [attempt, setAttempt] = useState(() => ({ token: loadToken(), id: 0 }));
  const [loginError, setLoginError] = useState<string>();
  const login = (token: string) => {
    storeValue('wm.token', token);
    setLoginError(undefined);
    setAttempt(previous => ({ token, id: previous.id + 1 }));
  };
  const expire = (message: string) => {
    setLoginError(message);
    setAttempt(previous => ({ token: null, id: previous.id + 1 }));
  };
  if (!attempt.token) return <Login onLogin={login} error={loginError} />;
  return <Session key={attempt.id} token={attempt.token} expire={expire}>{children}</Session>;
}

function Login({ onLogin, error }: { onLogin: (token: string) => void; error?: string }) {
  const [token, setToken] = useState(() => storedValue('wm.token') ?? '');
  return <VStack align="center" paddingBlock={8}>
    <VStack as="section" aria-label="로그인" width="100%" maxWidth={640} padding={4} gap={4}>
      <Heading level={1}>world-maker</Heading>
      <Text as="p">토큰이 필요합니다. 서버를 띄울 때 출력된 UI 주소(<Code>#token=…</Code>)로 열거나 아래에 붙여 넣으세요.</Text>
      <form onSubmit={event => { event.preventDefault(); if (token.trim()) onLogin(token.trim()); }}>
        <FormLayout>
          <TextInput label="토큰" placeholder="wm_user_…" autoComplete="off" value={token} onChange={setToken}
            status={error ? { type: 'error', message: error } : undefined} aria-invalid={!!error} />
          <Button label="저장" type="submit" />
        </FormLayout>
      </form>
    </VStack>
  </VStack>;
}

function Session({ token, expire, children }: { token: string; expire: (message: string) => void; children: ReactNode }) {
  const [role, setRole] = useState<string>();
  const [error, setError] = useState<string>();
  const [build, setBuild] = useState<BuildStatus>();
  const [hidden, setHiddenState] = useState(() => !!storedValue('wm.hide'));
  const [notice, setNotice] = useState<{ id: number; message: string }>();
  const alive = useRef(true);
  const [events] = useState(() => new EventHub());
  const api = useMemo(() => createApi(() => token, () => {
    if (!alive.current) return;
    events.stop();
    expire('토큰이 올바르지 않습니다');
  // eslint-disable-next-line react-hooks/exhaustive-deps -- expire is re-created each render; the API must only rebuild when the token changes.
  }), [token, events]);
  const toast = useCallback((message: string) => setNotice(previous => ({ id: (previous?.id ?? 0) + 1, message })), []);
  useEffect(() => {
    alive.current = true;
    const controller = new AbortController();
    api<{ role: string }>('/me', { signal: controller.signal }).then(me => {
      if (controller.signal.aborted) return;
      setRole(me.role);
      void api<BuildStatus>('/ui-build', { signal: controller.signal }).then(status => {
        if (!controller.signal.aborted) setBuild(status);
      }).catch(reason => { if (!controller.signal.aborted) toast(reason.message); });
    }).catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => { alive.current = false; controller.abort(); events.stop(); };
  }, [api, events, toast]);
  useEffect(() => {
    if (role === 'user' || role === 'agent') return events.start(api);
  }, [role, events, api]);
  useEffect(() => {
    document.body.classList.toggle('hide-media', hidden);
    return () => document.body.classList.remove('hide-media');
  }, [hidden]);
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(undefined), 4000);
    return () => clearTimeout(timer);
  }, [notice]);
  const setHidden = (value: boolean) => { setHiddenState(value); storeValue('wm.hide', value ? '1' : ''); };
  return <NoticeProvider>
    {role ? <CoreContext.Provider value={{ api, events, role, build, hidden, setHidden, toast }}>{children}</CoreContext.Provider>
      : <VStack align="center" paddingBlock={8}>
        <VStack as="section" width="100%" maxWidth={640} padding={4} gap={4}>
          {error ? <><Failure message={error} /><Button label="다시 로그인" onClick={() => expire(error)} /></>
            : <Loading label="불러오는 중…" />}
        </VStack>
      </VStack>}
    {notice && <Notice key={notice.id} message={notice.message} onDismiss={() => setNotice(undefined)} />}
  </NoticeProvider>;
}
