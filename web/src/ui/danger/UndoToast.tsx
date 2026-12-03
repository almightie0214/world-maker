import { useEffect, useRef, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Notice } from './Notice';

export interface UndoToastProps {
  message: string;
  onUndo: () => void | Promise<void>;
}

/** 한 작업에 한 인스턴스를 사용한다. 새 작업은 작업 id를 key로 주어 새로 연다. */
export function UndoToast({ message, onUndo }: UndoToastProps) {
  const [visible, setVisible] = useState(true);
  const [used, setUsed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const invoked = useRef(false);
  const mounted = useRef(false), available = useRef(true);
  useEffect(() => {
    mounted.current = true; available.current = true;
    const timer = setTimeout(() => { available.current = false; setVisible(false); }, 10_000);
    return () => { mounted.current = false; available.current = false; clearTimeout(timer); };
  }, []);

  const undo = async () => {
    // 공유 viewport의 종료 애니메이션에 버튼이 남아도 원래 기한 밖에서는 실행하지 않는다.
    if (invoked.current || !available.current) return;
    invoked.current = true;
    setUsed(true);
    try {
      await onUndo();
    } catch (cause) {
      if (mounted.current) {
        setVisible(false);
        setError(`되돌리기 실패: ${cause instanceof Error ? cause.message : String(cause)}`);
      }
    }
  };

  if (error !== null) return <Notice message={error} error onDismiss={() => setError(null)} />;
  if (!visible) return null;
  return <Notice message={message} onDismiss={() => { available.current = false; setVisible(false); }}>
    <Button label="되돌리기" variant="ghost" isDisabled={used} onClick={() => { void undo(); }} />
  </Notice>;
}
