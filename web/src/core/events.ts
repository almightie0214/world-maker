import type { Api } from './api';

export interface ResourceEvent { type: string; id?: string; [key: string]: unknown }
type Handler = (event: ResourceEvent) => void | Promise<void>;

export class EventHub {
  private handlers = new Map<string, Set<Handler>>();
  private cleanup?: () => void;
  private interruptRead?: () => void;

  interrupt(): void {
    this.interruptRead?.();
  }

  on(type: string, handler: Handler): () => void {
    let handlers = this.handlers.get(type);
    if (!handlers) this.handlers.set(type, handlers = new Set());
    handlers.add(handler);
    return () => {
      handlers.delete(handler);
      if (!handlers.size && this.handlers.get(type) === handlers) this.handlers.delete(type);
    };
  }

  emit(event: ResourceEvent): void {
    const handlers = event.type === 'hello' || event.type === 'resync'
      ? new Set([...this.handlers.values()].flatMap((set) => [...set]))
      : new Set(this.handlers.get(event.type));
    for (const handler of handlers) {
      try { Promise.resolve(handler(event)).catch(console.warn); } catch (error) { console.warn(error); }
    }
  }

  start(api: Api): () => void {
    this.stop();
    let controller: AbortController;
    const reconnect = () => {
      controller?.abort();
      controller = new AbortController();
      void this.subscribe(api, controller.signal);
    };
    const resume = () => { if (!document.hidden) reconnect(); };
    const cleanup = () => {
      controller.abort();
      document.removeEventListener('visibilitychange', resume);
      window.removeEventListener('online', resume);
    };
    this.cleanup = cleanup;
    document.addEventListener('visibilitychange', resume);
    window.addEventListener('online', resume);
    reconnect();
    return () => { if (this.cleanup === cleanup) this.stop(); };
  }

  stop(): void {
    this.cleanup?.();
    this.cleanup = undefined;
    this.interruptRead = undefined;
  }

  private async subscribe(api: Api, signal: AbortSignal): Promise<void> {
    let delay = 1000;
    while (!signal.aborted) {
      let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
      let stall: ReturnType<typeof setTimeout> | undefined;
      let connectedAt: number | undefined;
      const connection = new AbortController();
      const interrupt = () => {
        connection.abort();
        void reader?.cancel().catch(() => {});
      };
      this.interruptRead = interrupt;
      const alive = () => { clearTimeout(stall); stall = setTimeout(interrupt, 45000); };
      signal.addEventListener('abort', interrupt, { once: true });
      try {
        alive();
        const response = await api('/events', { raw: true, signal: connection.signal });
        if (signal.aborted) { await response.body?.cancel(); return; }
        if (!response.body) throw new Error('이벤트 응답 본문이 없습니다');
        reader = response.body.getReader();
        connectedAt = Date.now();
        const decoder = new TextDecoder();
        let buffer = '', type = '';
        let data: string[] = [];
        while (!signal.aborted && !connection.signal.aborted) {
          alive();
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          let newline: number;
          while ((newline = buffer.indexOf('\n')) >= 0) {
            const line = buffer.slice(0, newline).replace(/\r$/, '');
            buffer = buffer.slice(newline + 1);
            if (!line) {
              if (data.length) {
                const event = JSON.parse(data.join('\n')) as ResourceEvent;
                if (!event.type) event.type = type;
                if (!signal.aborted) this.emit(event);
              }
              data = []; type = '';
            } else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''));
            else if (line.startsWith('event:')) type = line.slice(6).trim();
          }
        }
      } catch (error) {
        if (!signal.aborted) console.warn('이벤트 연결을 다시 시도합니다', error);
      } finally {
        if (this.interruptRead === interrupt) this.interruptRead = undefined;
        clearTimeout(stall);
        signal.removeEventListener('abort', interrupt);
        if (reader) { await reader.cancel().catch(() => {}); reader.releaseLock(); }
      }
      if (signal.aborted) return;
      if (connectedAt !== undefined && Date.now() - connectedAt >= 30000) delay = 1000;
      await new Promise<void>((resolve) => {
        const finish = () => { clearTimeout(timer); signal.removeEventListener('abort', finish); resolve(); };
        const timer = setTimeout(finish, delay);
        signal.addEventListener('abort', finish, { once: true });
      });
      delay = Math.min(delay * 2, 30000);
    }
  }
}
