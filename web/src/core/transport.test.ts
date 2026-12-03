import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createApi, type Api } from './api';
import { EventHub } from './events';
import { readResource, useResource } from './resources';
import { mockFetch } from '../test/fetch';
import { createEventStream } from '../test/eventStream';

const cleanups: Array<() => void> = [];
afterEach(() => {
  cleanups.splice(0).reverse().forEach((cleanup) => cleanup());
  vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers();
});
const deferred = <T,>() => {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
async function flush() { for (let i = 0; i < 30; i++) await Promise.resolve(); }
function server() {
  const mock = mockFetch(); cleanups.push(mock.restore);
  return mock;
}
function hub() {
  const value = new EventHub(); cleanups.push(() => value.stop()); return value;
}

describe('API 통신', () => {
  it('현재 토큰·JSON·FormData·바이트와 raw 응답을 전달한다', async () => {
    let token = 'first';
    const api = createApi(() => token, vi.fn());
    const fetch = vi.fn().mockImplementation(async () => new Response('{"ok":true}'));
    vi.stubGlobal('fetch', fetch);
    await expect(api('/json', { method: 'POST', headers: { 'X-Test': 'one' }, body: { value: 0 } })).resolves.toEqual({ ok: true });
    expect(fetch.mock.calls[0][1].body).toBe('{"value":0}');
    expect(fetch.mock.calls[0][1].headers.get('Authorization')).toBe('Bearer first');
    expect(fetch.mock.calls[0][1].headers.get('Content-Type')).toBe('application/json');
    expect(fetch.mock.calls[0][1].headers.get('X-Test')).toBe('one');
    token = 'second';
    const form = new FormData(); form.append('file', 'test');
    await api('/form', { method: 'POST', body: form });
    expect(fetch.mock.calls[1][1].body).toBe(form);
    expect(fetch.mock.calls[1][1].headers.has('Content-Type')).toBe(false);
    expect(fetch.mock.calls[1][1].headers.get('Authorization')).toBe('Bearer second');
    const bytes = new Uint8Array([0, 255]);
    await api('/bytes', { method: 'PUT', body: bytes });
    expect(fetch.mock.calls[2][1].body).toBe(bytes);
    expect(fetch.mock.calls[2][1].headers.get('Content-Type')).toBe('application/octet-stream');
    expect(await api('/raw', { raw: true })).toBeInstanceOf(Response);
  });

  it('detail·상태를 보존하고 401에서 로그인 콜백을 부른다', async () => {
    const mock = server(); const unauthorized = vi.fn();
    const api = createApi(() => 'token', unauthorized);
    mock.json('/bad', { detail: { field: 'bad' } }, 422);
    await expect(api('/bad')).rejects.toMatchObject({ message: '{"field":"bad"}', status: 422 });
    mock.on('/text', () => new Response('not json', { status: 500, statusText: 'Broken' }));
    await expect(api('/text')).rejects.toMatchObject({ message: 'Broken', status: 500 });
    mock.json('/login', {}, 401);
    await expect(api('/login')).rejects.toMatchObject({ message: '토큰이 올바르지 않습니다', status: 401 });
    expect(unauthorized).toHaveBeenCalledTimes(1);
    mock.fail('/offline');
    await expect(api('/offline')).rejects.toThrow('Failed to fetch');
    expect(unauthorized).toHaveBeenCalledTimes(1);
  });
});

describe('자원 읽기', () => {
  it('같은 자원을 직렬화하고 두 변경을 한 번으로 합치며 다른 자원은 기다리지 않는다', async () => {
    const pending = deferred<void>();
    const first = vi.fn(() => pending.promise);
    const second = vi.fn(async () => {});
    const other = vi.fn(async () => {});
    const initial = readResource('serial-test', first);
    await flush();
    expect(first).toHaveBeenCalledTimes(1);
    expect(readResource('serial-test', second)).toBe(initial);
    expect(readResource('serial-test', second)).toBe(initial);
    await readResource('independent', other);
    expect(other).toHaveBeenCalledTimes(1);
    expect(second).not.toHaveBeenCalled();
    pending.resolve(); await initial;
    expect(second).toHaveBeenCalledTimes(1);
    await readResource('serial-test', second);
    expect(second).toHaveBeenCalledTimes(2);
  });

  it('실패해도 대기한 읽기를 실행하고 다음 읽기를 막지 않는다', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    const pending = deferred<void>();
    const next = vi.fn(async () => {});
    const running = readResource('read-error', () => pending.promise);
    await flush();
    readResource('read-error', next);
    pending.reject(new Error('읽기 실패')); await running;
    expect(next).toHaveBeenCalledTimes(1);
    await readResource('read-error', next);
    expect(next).toHaveBeenCalledTimes(2);
  });

  it('hook이 처음 읽고 이벤트로 갱신하며 대상 변경·실패·unmount의 늦은 응답을 버린다', async () => {
    const events = hub();
    const old = deferred<string>(); const newer = deferred<string>();
    const firstLoad = vi.fn(() => old.promise);
    const newLoad = vi.fn(() => newer.promise);
    const { result, rerender, unmount } = renderHook(({ key, load }) => useResource(key, load, ['job'], events), {
      initialProps: { key: 'old', load: firstLoad },
    });
    await act(flush);
    rerender({ key: 'new', load: newLoad });
    await act(flush);
    await act(async () => { old.resolve('옛 값'); await flush(); });
    expect(result.current.data).toBeUndefined();
    await act(async () => { newer.resolve('새 값'); await flush(); });
    expect(result.current.data).toBe('새 값');
    await act(async () => { events.emit({ type: 'hello' }); await flush(); });
    expect(newLoad).toHaveBeenCalledTimes(2);
    await act(async () => { events.emit({ type: 'resync' }); await flush(); });
    expect(newLoad).toHaveBeenCalledTimes(3);
    await act(async () => { events.emit({ type: 'job' }); await flush(); });
    expect(newLoad).toHaveBeenCalledTimes(4);
    const failed = vi.fn(async () => { throw new Error('실패'); });
    rerender({ key: 'bad', load: failed });
    await act(flush);
    expect(result.current.error?.message).toBe('실패');
    const late = deferred<string>(); const lateLoad = vi.fn(() => late.promise);
    rerender({ key: 'late', load: lateLoad });
    await act(flush); unmount();
    await act(async () => { late.resolve('너무 늦음'); events.emit({ type: 'job' }); await flush(); });
    expect(lateLoad).toHaveBeenCalledTimes(1);
  });
});

describe('이벤트 구독', () => {
  it('하나의 스트림에서 UTF-8 조각·CRLF·event 필드를 읽고 hello/resync를 중복 없이 배포한다', async () => {
    const events = hub();
    let writer!: ReadableStreamDefaultController<Uint8Array>;
    const stream = new ReadableStream<Uint8Array>({ start(controller) { writer = controller; } });
    const api = vi.fn(async () => new Response(stream)) as unknown as Api;
    const handler = vi.fn(); const pack = vi.fn();
    events.on('job', handler); events.on('hello', handler); events.on('pack', pack);
    events.start(api); await flush();
    const bytes = new TextEncoder().encode('event: job\r\ndata: {"id":"한글"}\r\n\r\n: ping\r\n\r\ndata: {"type":"hello"}\r\n\r\ndata: {"type":"resync"}\r\n\r\n');
    for (const byte of bytes) writer.enqueue(new Uint8Array([byte]));
    for (let i = 0; i < bytes.length; i++) await Promise.resolve();
    expect(handler).toHaveBeenCalledTimes(3);
    expect(handler.mock.calls[0][0]).toEqual({ type: 'job', id: '한글' });
    expect(pack).toHaveBeenCalledTimes(2);
    expect(api).toHaveBeenCalledTimes(1);
  });

  it('끊기면 1·2·4·8·16·30초에 재연결하고 stop은 대기까지 취소한다', async () => {
    vi.useFakeTimers();
    const events = hub();
    const api = vi.fn(async () => new Response(new ReadableStream({ start(controller) { controller.close(); } }))) as unknown as Api;
    events.start(api); await flush();
    let count = 1;
    for (const delay of [1000, 2000, 4000, 8000, 16000, 30000, 30000]) {
      await vi.advanceTimersByTimeAsync(delay - 1);
      expect(api).toHaveBeenCalledTimes(count);
      await vi.advanceTimersByTimeAsync(1); count++;
      expect(api).toHaveBeenCalledTimes(count);
    }
    events.stop(); await vi.advanceTimersByTimeAsync(60000);
    expect(api).toHaveBeenCalledTimes(count);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('interrupt는 현재 읽기만 끊고 기존 backoff와 구독 수명을 유지한다', async () => {
    vi.useFakeTimers();
    const events = hub(), streams: ReturnType<typeof createEventStream>[] = [];
    const handler = vi.fn(); events.on('job', handler);
    const api = vi.fn(async () => {
      const stream = createEventStream(); streams.push(stream); return stream.response;
    }) as unknown as Api;
    events.interrupt();
    expect(api).not.toHaveBeenCalled();
    events.start(api); await flush();
    events.interrupt(); await flush();
    expect(() => streams[0].comment()).toThrow('닫혔습니다');
    await vi.advanceTimersByTimeAsync(500);
    events.interrupt();
    await vi.advanceTimersByTimeAsync(499); expect(api).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1); expect(api).toHaveBeenCalledTimes(2);
    streams[1].send({ type: 'job', id: 'kept' }); await flush();
    expect(handler).toHaveBeenCalledWith({ type: 'job', id: 'kept' });
    events.interrupt(); await flush();
    await vi.advanceTimersByTimeAsync(1999); expect(api).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1); expect(api).toHaveBeenCalledTimes(3);
    events.stop(); events.interrupt();
    await vi.advanceTimersByTimeAsync(60000);
    expect(api).toHaveBeenCalledTimes(3);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('이전 구독의 늦은 종료가 새 연결의 interrupt를 지우지 않는다', async () => {
    vi.useFakeTimers();
    const events = hub(), pending = deferred<Response>();
    const api = vi.fn().mockReturnValueOnce(pending.promise).mockImplementation(async () => createEventStream().response) as unknown as Api;
    events.start(api); await flush();
    events.start(api); await flush();
    pending.resolve(createEventStream().response); await flush();
    events.interrupt(); await flush();
    await vi.advanceTimersByTimeAsync(1000);
    expect(api).toHaveBeenCalledTimes(3);
    events.stop(); await flush();
    expect(vi.getTimerCount()).toBe(0);
  });

  it('45초 stall을 끊고 안정 연결 뒤에는 1초로 재시작한다', async () => {
    vi.useFakeTimers();
    const events = hub();
    const streams: ReturnType<typeof createEventStream>[] = [];
    const api = vi.fn(async () => {
      const stream = createEventStream(); streams.push(stream); return stream.response;
    }) as unknown as Api;
    events.start(api); await flush();
    streams[0].close(); await flush();
    await vi.advanceTimersByTimeAsync(1000);
    expect(api).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(44999);
    expect(api).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(() => streams[1].comment()).toThrow('닫혔습니다');
    await vi.advanceTimersByTimeAsync(999); expect(api).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1); expect(api).toHaveBeenCalledTimes(3);
    events.stop(); await flush();
    expect(() => streams[2].comment()).toThrow('닫혔습니다');
    expect(vi.getTimerCount()).toBe(0);
  });

  it('pending fetch를 즉시 중단하고 visibility/online 복귀도 같은 수명에서 정리한다', async () => {
    vi.useFakeTimers();
    const mock = server(); const events = hub();
    const streams: ReturnType<typeof createEventStream>[] = [];
    mock.on('/events', (request) => {
      const stream = createEventStream(request.signal); streams.push(stream); return stream.response;
    });
    const stop = events.start(createApi(() => 'token', vi.fn())); await flush();
    expect(mock.requests).toHaveLength(1);
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });
    cleanups.push(() => { Reflect.deleteProperty(document, 'hidden'); });
    document.dispatchEvent(new Event('visibilitychange')); await flush();
    expect(mock.requests).toHaveLength(2);
    expect(() => streams[0].comment()).toThrow('닫혔습니다');
    window.dispatchEvent(new Event('online')); await flush();
    expect(mock.requests).toHaveLength(3);
    stop(); await flush();
    window.dispatchEvent(new Event('online')); document.dispatchEvent(new Event('visibilitychange'));
    await vi.advanceTimersByTimeAsync(60000);
    expect(mock.requests).toHaveLength(3);
    expect(() => streams[2].comment()).toThrow('닫혔습니다');
    mock.on('/events', () => new Promise<Response>(() => {}));
    events.start(createApi(() => 'token', vi.fn())); await flush();
    const last = mock.requests.at(-1)!;
    events.stop(); await flush();
    expect(last.signal.aborted).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('미리보기 캐시', () => {
  it('중복 반납은 다른 소유자를 해제하지 않고 읽는 중 모두 포기한 URL도 정리한다', async () => {
    vi.resetModules();
    const { acquireUrl, evictUrls } = await import('./preview');
    let serial = 0;
    const revoke = vi.fn();
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = () => `blob:owned-${serial++}`;
      static revokeObjectURL = revoke;
    });
    const pinned = Array.from({ length: 300 }, (_, index) => acquireUrl(`owned-${index}`, async () => new Blob()));
    cleanups.push(() => pinned.forEach(lease => lease.release()));
    await Promise.all(pinned.map(lease => lease.promise));
    const pending = deferred<Blob>();
    const first = acquireUrl('shared-pending', () => pending.promise);
    const second = acquireUrl('shared-pending', async () => new Blob());
    first.release(); first.release();
    pending.resolve(new Blob());
    const url = await second.promise;
    evictUrls();
    expect(revoke).not.toHaveBeenCalled();
    second.release();
    expect(revoke).toHaveBeenCalledExactlyOnceWith(url);

    const abandoned = deferred<Blob>();
    const last = acquireUrl('abandoned', () => abandoned.promise);
    last.release();
    abandoned.resolve(new Blob());
    const unused = await last.promise;
    expect(revoke).toHaveBeenCalledTimes(2);
    expect(revoke).toHaveBeenLastCalledWith(unused);
  });

  it('상한을 넘는 동시 완료 URL을 DOM에 연결하기 전에 해제하지 않는다', async () => {
    vi.resetModules();
    const { acquireUrl, evictUrls } = await import('./preview');
    const revoked = new Set<string>();
    let serial = 0;
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = () => `blob:concurrent-${serial++}`;
      static revokeObjectURL = (url: string) => { revoked.add(url); };
    });
    const pending = deferred<Blob>();
    const media = Array.from({ length: 302 }, (_, index) => document.createElement(index % 2 ? 'video' : 'img'));
    document.body.append(...media);
    cleanups.push(() => media.forEach(element => element.remove()));
    const load = vi.fn(() => pending.promise);
    let extra!: Promise<void>;
    const consumers = media.slice(0, 301).map((element, index) => {
      const lease = acquireUrl(`concurrent-${index}`, load);
      return lease.promise.then(url => {
        // 새 로드 등록도 아직 전달 중인 다른 URL의 해제 경계가 되어서는 안 된다.
        if (index === 0) {
          const next = acquireUrl('concurrent-extra', async () => new Blob());
          extra = next.promise.then(url => { media[301].src = url; next.release(); });
        }
        expect(revoked.has(url)).toBe(false);
        element.src = url;
        lease.release();
      });
    });
    await flush();
    expect(load).toHaveBeenCalledTimes(301);
    pending.resolve(new Blob());
    await Promise.all(consumers); await extra;
    expect(serial).toBe(302);
    expect(media.every(element => !!element.src)).toBe(true);
    // 소비자가 DOM 반영을 마친 경계에서 정리해도 연결된 그림·영상은 모두 지킨다.
    evictUrls();
    expect(revoked.size).toBe(0);
    const removed = media.slice(0, 3).map(element => { const url = element.src; element.remove(); return url; });
    evictUrls();
    expect(revoked.size).toBe(2);
    expect([...revoked].every(url => removed.includes(url))).toBe(true);
    expect(media.slice(3).every(element => !revoked.has(element.src))).toBe(true);
  });

  it('로드를 공유하고 실패는 재시도하며 그림·영상 주소는 상한에서도 지킨다', async () => {
    vi.resetModules();
    const { acquireUrl, evictUrls } = await import('./preview');
    let serial = 0;
    const create = vi.fn(() => `blob:transport-${serial++}`);
    const revoke = vi.fn();
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = create;
      static revokeObjectURL = revoke;
    });
    const pending = deferred<Blob>(); const load = vi.fn(() => pending.promise);
    const first = acquireUrl('preview-pending', load), shared = acquireUrl('preview-pending', load);
    expect(shared.promise).toBe(first.promise);
    pending.resolve(new Blob(['one'])); const imageUrl = await first.promise;
    expect(load).toHaveBeenCalledTimes(1);
    const failed = vi.fn().mockRejectedValueOnce(new Error('실패')).mockResolvedValue(new Blob());
    const failure = acquireUrl('preview-fail', failed);
    await expect(failure.promise).rejects.toThrow('실패'); failure.release();
    const retry = acquireUrl('preview-fail', failed), videoUrl = await retry.promise;
    expect(failed).toHaveBeenCalledTimes(2);
    const image = document.createElement('img'); image.src = imageUrl;
    const video = document.createElement('video'); video.src = videoUrl; video.hidden = true;
    document.body.append(image, video);
    cleanups.push(() => { image.remove(); video.remove(); });
    first.release(); shared.release(); retry.release();
    for (let i = 0; i < 305; i++) {
      const lease = acquireUrl(`preview-${i}`, async () => new Blob());
      await lease.promise; lease.release();
    }
    evictUrls();
    expect(revoke).toHaveBeenCalledTimes(7);
    expect(revoke).not.toHaveBeenCalledWith(imageUrl);
    expect(revoke).not.toHaveBeenCalledWith(videoUrl);
    const unused = vi.fn(async () => new Blob());
    const reused = acquireUrl('preview-pending', unused);
    await reused.promise; reused.release();
    expect(unused).not.toHaveBeenCalled();
  });
});
