export type FetchHandler = (request: Request) => Response | Promise<Response>;

/** 모르는 요청은 실패시켜 예상하지 못한 서버 호출도 시험에서 드러낸다. */
export function mockFetch() {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'fetch');
  const routes = new Map<string, FetchHandler>();
  const requests: Request[] = [];

  const fetch: typeof globalThis.fetch = async (input, init) => {
    const source = input instanceof Request ? input : new URL(String(input), window.location.href);
    const request = new Request(source, init);
    requests.push(request.clone());
    request.signal.throwIfAborted();
    const url = new URL(request.url);
    const key = `${request.method} ${url.pathname}${url.search}`;
    const handler = routes.get(key);
    if (!handler) throw new Error(`등록하지 않은 요청: ${key}`);

    return new Promise<Response>((resolve, reject) => {
      const abort = () => reject(request.signal.reason);
      request.signal.addEventListener('abort', abort, { once: true });
      Promise.resolve().then(() => handler(request)).then(resolve, reject).finally(() => {
        request.signal.removeEventListener('abort', abort);
      });
    });
  };

  Object.defineProperty(globalThis, 'fetch', { configurable: true, writable: true, value: fetch });

  const mock = {
    fetch,
    requests,
    on(path: string, handler: FetchHandler, method = 'GET') {
      routes.set(`${method.toUpperCase()} ${path}`, handler);
      return mock;
    },
    json(path: string, body: unknown, status = 200, method = 'GET') {
      return mock.on(path, () => new Response(JSON.stringify(body), {
        status, headers: { 'Content-Type': 'application/json' },
      }), method);
    },
    fail(path: string, error: Error = new TypeError('Failed to fetch'), method = 'GET') {
      return mock.on(path, () => { throw error; }, method);
    },
    restore() {
      if (original) Object.defineProperty(globalThis, 'fetch', original);
      else Reflect.deleteProperty(globalThis, 'fetch');
    },
  };
  return mock;
}
