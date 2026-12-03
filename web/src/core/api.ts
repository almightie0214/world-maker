export type ApiOptions = Omit<RequestInit, 'body'> & { body?: unknown; raw?: false };
export interface Api {
  <T = unknown>(path: string, options?: ApiOptions): Promise<T>;
  (path: string, options: Omit<ApiOptions, 'raw'> & { raw: true }): Promise<Response>;
}

export function createApi(getToken: () => string | null, unauthorized: () => void): Api {
  return (async (path: string, options: Omit<ApiOptions, 'raw'> & { raw?: boolean } = {}) => {
    const { raw, ...init } = options;
    const headers = new Headers(init.headers);
    headers.set('Authorization', `Bearer ${getToken() ?? ''}`);
    let body: BodyInit | undefined;
    if (init.body instanceof Uint8Array) {
      headers.set('Content-Type', 'application/octet-stream');
      body = init.body as Uint8Array<ArrayBuffer>;
    } else if (init.body instanceof FormData) {
      body = init.body;
    } else if (init.body !== undefined && init.body !== null) {
      headers.set('Content-Type', 'application/json');
      body = JSON.stringify(init.body);
    }
    const response = await fetch(path, { ...init, body, headers });
    if (response.status === 401) {
      unauthorized();
      throw Object.assign(new Error('토큰이 올바르지 않습니다'), { status: 401 });
    }
    if (!response.ok) {
      let detail: unknown = response.statusText;
      try { detail = (await response.json()).detail || detail; } catch { /* HTTP 오류 문구 유지 */ }
      throw Object.assign(new Error(typeof detail === 'string' ? detail : JSON.stringify(detail)), { status: response.status });
    }
    return raw ? response : response.json();
  }) as Api;
}
