import { afterEach, describe, expect, it, vi } from 'vitest';
import { mockMatchMedia } from './matchMedia';
import { mockFetch } from './fetch';
import { createEventStream } from './eventStream';

const restores: Array<() => void> = [];
afterEach(() => restores.splice(0).reverse().forEach((restore) => restore()));

describe('시험용 브라우저 도구', () => {
  it('폭이 실제로 달라진 쿼리에만 change를 보내고 표준·옛 listener를 해제한다', () => {
    const media = mockMatchMedia(false);
    restores.push(media.restore);
    const query = window.matchMedia('(max-width: 768px)');
    const inverse = window.matchMedia('(min-width: 769px)');
    const change = vi.fn();
    const legacy = vi.fn();
    const onchange = vi.fn();
    query.addEventListener('change', change, { once: true });
    query.addListener(legacy);
    query.onchange = onchange;
    expect(query.matches).toBe(false);
    expect(inverse.matches).toBe(true);
    media.setMobile(true);
    expect(query.matches).toBe(true);
    expect(inverse.matches).toBe(false);
    expect(change).toHaveBeenCalledTimes(1);
    expect(change.mock.calls[0][0]).toMatchObject({ matches: true, media: query.media });
    expect(legacy).toHaveBeenCalledTimes(1);
    expect(onchange).toHaveBeenCalledTimes(1);
    media.setMobile(true);
    expect(onchange).toHaveBeenCalledTimes(1);
    query.removeListener(legacy);
    media.setMobile(false);
    expect(change).toHaveBeenCalledTimes(1);
    expect(legacy).toHaveBeenCalledTimes(1);
    expect(onchange).toHaveBeenCalledTimes(2);
  });

  it('경로·method별 응답과 요청 본문을 기록하고 HTTP 실패와 통신 실패를 구별한다', async () => {
    const mock = mockFetch();
    restores.push(mock.restore);
    mock.json('/items?limit=2', { items: [] });
    mock.json('/items', { error: '권한 없음' }, 403, 'POST');
    mock.fail('/broken');
    const success = await fetch('/items?limit=2');
    expect(await success.json()).toEqual({ items: [] });
    const denied = await fetch('/items', {
      method: 'POST', headers: { Authorization: 'Bearer abc' }, body: '{"id":"one"}',
    });
    expect(denied.status).toBe(403);
    expect(denied.ok).toBe(false);
    expect(await denied.json()).toEqual({ error: '권한 없음' });
    expect(mock.requests[1].method).toBe('POST');
    expect(mock.requests[1].headers.get('Authorization')).toBe('Bearer abc');
    expect(await mock.requests[1].text()).toBe('{"id":"one"}');
    await expect(fetch('/broken')).rejects.toThrow('Failed to fetch');
    await expect(fetch('/missing')).rejects.toThrow('등록하지 않은 요청');
    expect(mock.requests).toHaveLength(4);
  });

  it('응답을 기다리는 fetch도 AbortSignal로 중단한다', async () => {
    const mock = mockFetch();
    restores.push(mock.restore);
    mock.on('/pending', () => new Promise<Response>(() => {}));
    const abort = new AbortController();
    const pending = fetch('/pending', { signal: abort.signal });
    abort.abort();
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('SSE를 fetch 응답의 UTF-8 bytes로 보내고 주석·JSON·종료를 재현한다', async () => {
    const mock = mockFetch();
    restores.push(mock.restore);
    const events = createEventStream();
    mock.on('/events', () => events.response);
    const response = await fetch('/events');
    expect(response.headers.get('Content-Type')).toBe('text/event-stream');
    const reader = response.body!.getReader();
    events.comment('첫 줄\n둘째 줄');
    events.send({ type: 'hello', seq: 1 });
    const comment = await reader.read();
    const data = await reader.read();
    expect(Object.prototype.toString.call(comment.value)).toBe('[object Uint8Array]');
    expect(new TextDecoder().decode(comment.value)).toBe(': 첫 줄\n: 둘째 줄\n\n');
    expect(new TextDecoder().decode(data.value)).toBe('data: {"type":"hello","seq":1}\n\n');
    events.close();
    events.close();
    expect((await reader.read()).done).toBe(true);
    expect(() => events.send({})).toThrow('닫혔습니다');
  });

  it('SSE 응답을 읽는 도중 신호가 중단되면 대기 중인 read도 실패한다', async () => {
    const abort = new AbortController();
    const events = createEventStream(abort.signal);
    const reader = events.stream.getReader();
    const pending = reader.read();
    abort.abort();
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
    expect(() => events.comment()).toThrow('닫혔습니다');
  });

  it('SSE 소비자가 cancel하면 더 보내지 못한다', async () => {
    const events = createEventStream();
    await events.stream.cancel();
    expect(() => events.comment()).toThrow('닫혔습니다');
    events.close();
  });
});
