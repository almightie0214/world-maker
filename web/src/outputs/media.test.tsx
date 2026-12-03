import { StrictMode, Suspense, type ReactNode } from 'react';
import { act, cleanup, render, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CoreProvider } from '../core';
import { usePreviewPath } from './media';

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(yes => { resolve = yes; });
  return { promise, resolve };
}
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); localStorage.clear(); });

it('상한 초과 URL은 다른 소비자가 정리되어도 지연 commit과 마지막 소유자 종료까지 유지한다', async () => {
  localStorage.setItem('wm.token', 'test');
  const revoked = new Set<string>(), delivered = new Map<string, string>();
  let serial = 0;
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => `blob:lease-${serial++}`);
  const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(url => { revoked.add(url); });
  const authentication = deferred<{ role: string }>();
  const initial = Array.from({ length: 300 }, () => deferred<Response>());
  const late = deferred<Response>(), commit = deferred<void>();
  // 실제 Response.blob 처리는 유지하되 시험이 그 완료를 명시적으로 기다린다.
  const imageResponse = (text: string) => {
    const response = new Response(new Blob([text]));
    const consumed = deferred<void>();
    const read = response.blob.bind(response);
    response.blob = async () => {
      const blob = await read();
      consumed.resolve();
      return blob;
    };
    return { response, consumed: consumed.promise };
  };
  let hold = true;
  const json = (value: unknown) => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } });
  const fetcher = vi.fn(async (path: string) => {
    if (path === '/me') return Object.assign(json({ role: 'user' }), { json: () => authentication.promise });
    if (path === '/ui-build') return json({ ok: true });
    if (path === '/events') return new Response(new ReadableStream());
    if (path === '/preview/late') return late.promise;
    if (path.startsWith('/preview/')) return initial[Number(path.slice('/preview/'.length))].promise;
    throw new Error(`예상하지 못한 요청: ${path}`);
  });
  vi.stubGlobal('fetch', fetcher);
  function Preview({ name, path, delayed = false }: { name: string; path: string; delayed?: boolean }) {
    const preview = usePreviewPath(path);
    if (delayed && preview?.url && hold) {
      delivered.set(name, preview.url);
      // 실제 hook의 setState는 받았지만 이 소비자의 src commit은 아직 완료되지 않았다.
      throw commit.promise;
    }
    return <img data-testid={name} src={preview?.url} alt={name} />;
  }
  function App({ cleaner = true, first = true, second = true }) {
    return <>
      {Array.from({ length: 300 }, (_, index) => <Preview key={index} name={`pinned-${index}`} path={`/preview/${index}`} />)}
      {cleaner && <Preview name="cleaner" path="/preview/0" />}
      <Suspense fallback={<span>첫 번째 반영 대기</span>}>{first && <Preview name="late-a" path="/preview/late" delayed />}</Suspense>
      <Suspense fallback={<span>두 번째 반영 대기</span>}>{second && <Preview name="late-b" path="/preview/late" delayed />}</Suspense>
    </>;
  }
  const wrapper = ({ children }: { children: ReactNode }) => <StrictMode><CoreProvider>{children}</CoreProvider></StrictMode>;
  const mounted = render(<App />, { wrapper });
  await act(async () => { authentication.resolve({ role: 'user' }); await authentication.promise; });
  // 인증과 hook의 요청 접수는 끝났지만 아직 preview 응답을 주지 않은 경계다.
  expect(mounted.container.querySelectorAll('img')).toHaveLength(303);
  expect(mounted.container.querySelectorAll('img[src]')).toHaveLength(0);
  expect(fetcher.mock.calls.filter(([path]) => path.startsWith('/preview/') && path !== '/preview/late')).toHaveLength(300);
  expect(serial).toBe(0);
  const prepared = initial.map(() => imageResponse('image'));
  await act(async () => {
    initial.forEach((pending, index) => pending.resolve(prepared[index].response));
    await Promise.all(prepared.map(value => value.consumed));
  });
  expect(mounted.container.querySelectorAll('img[src]')).toHaveLength(301);
  expect(serial).toBe(300);
  expect(revoke).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.filter(([path]) => path === '/preview/late')).toHaveLength(1);
  const preparedLate = imageResponse('late');
  await act(async () => { late.resolve(preparedLate.response); await preparedLate.consumed; });
  await waitFor(() => expect(delivered.size).toBe(2));
  const url = delivered.get('late-b')!;
  expect(delivered.get('late-a')).toBe(url);
  expect(serial).toBe(301);
  expect([...mounted.container.querySelectorAll('img')].some(img => img.src === url)).toBe(false);
  expect(revoked.has(url)).toBe(false);

  // 다른 소비자의 commit/unmount는 반영 대기 중인 소비자의 URL을 회수하지 않는다.
  mounted.rerender(<App cleaner={false} first={false} />);
  expect(mounted.container.querySelectorAll('img[src]')).toHaveLength(300);
  expect(revoked.has(url)).toBe(false);
  await act(async () => { hold = false; commit.resolve(); });
  await waitFor(() => expect(mounted.getByTestId('late-b')).toHaveAttribute('src', url));
  expect(revoked.has(url)).toBe(false);

  // 마지막 소유자와 DOM이 모두 사라지면 새 URL만 회수해 300개로 돌아간다.
  mounted.rerender(<App cleaner={false} first={false} second={false} />);
  expect(revoke).toHaveBeenCalledExactlyOnceWith(url);
  expect(mounted.container.querySelectorAll('img[src]')).toHaveLength(300);
});
