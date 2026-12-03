/** fetch('/events') 응답에 쓸 수 있는 UTF-8 SSE 스트림. */
export function createEventStream(signal?: AbortSignal) {
  const encoder = new TextEncoder();
  let controller: ReadableStreamDefaultController<Uint8Array>;
  let closed = false;
  const detach = () => signal?.removeEventListener('abort', abort);
  const abort = () => {
    if (closed) return;
    closed = true;
    controller.error(signal?.reason);
    detach();
  };
  const stream = new ReadableStream<Uint8Array>({
    start(value) { controller = value; },
    cancel() { closed = true; detach(); },
  });
  if (signal?.aborted) abort();
  else signal?.addEventListener('abort', abort, { once: true });

  const write = (text: string) => {
    if (closed) throw new Error('이벤트 스트림이 닫혔습니다');
    controller.enqueue(encoder.encode(text));
  };

  return {
    stream,
    response: new Response(stream, { headers: { 'Content-Type': 'text/event-stream' } }),
    send(data: unknown) { write(`data: ${JSON.stringify(data)}\n\n`); },
    comment(text = 'ping') {
      write(`${text.split(/\r\n|\r|\n/).map((line) => `: ${line}`).join('\n')}\n\n`);
    },
    close() {
      if (closed) return;
      closed = true;
      controller.close();
      detach();
    },
    error(reason: unknown) {
      if (closed) return;
      closed = true;
      controller.error(reason);
      detach();
    },
  };
}
