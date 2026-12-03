import { useEffect, useId, useRef, useState } from 'react';
import { readResource, useCore } from '../core';
import { Collapsible } from '@astryxdesign/core/Collapsible';
import { CodeBlock } from '@astryxdesign/core/CodeBlock';
import { Failure } from '../ui/status';

export function JobLog({ id, open: controlledOpen, onOpenChange }: {
  id: string;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  const { api, events } = useCore();
  const instance = useId();
  const [internalOpen, setInternalOpen] = useState(false);
  const open = controlledOpen ?? internalOpen;
  const [display, setDisplay] = useState({ id, text: '', error: '' });
  const log = useRef({ id, offset: 0, text: '' });
  const pre = useRef<HTMLPreElement>(null);
  useEffect(() => {
    if (!open) return;
    let active = true;
    if (log.current.id !== id) log.current = { id, offset: 0, text: '' };
    const read = () => readResource(`jobs:log:${instance}:${id}`, async () => {
      if (!active) return;
      const entry = log.current;
      try {
        const response = await api(`/jobs/${encodeURIComponent(id)}/logs?offset=${entry.offset}`, { raw: true });
        const chunk = await response.text();
        if (log.current !== entry) return;
        entry.text += chunk;
        const offset = Number(response.headers.get('X-Log-Offset'));
        if (Number.isFinite(offset) && offset >= entry.offset) entry.offset = offset;
        if (active) setDisplay({ id, text: entry.text, error: '' });
      } catch (error) {
        if (active) setDisplay({ id, text: entry.text, error: (error as Error).message });
      }
    });
    const off = events.on('job.log', event => { if (!event.id || event.id === id) return read(); });
    void read();
    return () => { active = false; off(); };
  }, [api, events, id, instance, open]);
  useEffect(() => {
    if (!open || !pre.current) return;
    // 공개 ref 안에서만 찾는다. CodeBlock의 스크롤 소유자는 pre가 아닌 내부 viewport다.
    const root = pre.current;
    const followEnd = () => {
      let element = root.querySelector<HTMLElement>('code');
      while (element) {
        if (/^(auto|scroll)$/.test(getComputedStyle(element).overflowY) && element.scrollHeight > element.clientHeight) {
          element.scrollTop = element.scrollHeight;
          break;
        }
        if (element === root) break;
        element = element.parentElement;
      }
    };
    followEnd();
    // CodeBlock이 내용 변경 뒤 overflow 측정을 반영하는 시점도 따른다.
    const observer = new MutationObserver(followEnd);
    observer.observe(root, { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['class', 'style'] });
    return () => observer.disconnect();
  }, [display, open]);
  return <Collapsible trigger="로그" isOpen={open} onOpenChange={nextOpen => {
    if (controlledOpen === undefined) setInternalOpen(nextOpen);
    onOpenChange?.(nextOpen);
  }}>
    {open && <>
      <CodeBlock ref={pre} code={display.id === id ? display.text : ''} isWrapped maxHeight={320} hasCopyButton />
      {display.id === id && display.error && <Failure message={display.error} />}
    </>}
  </Collapsible>;
}
