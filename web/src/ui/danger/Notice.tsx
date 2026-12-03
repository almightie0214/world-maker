import { useEffect, useId, useRef, type ReactNode } from 'react';
import { ToastViewport, useToast } from '@astryxdesign/core/Toast';
import './danger.css';

type NoticeProps = { message: string; error?: boolean; onDismiss: () => void; children?: ReactNode };

/** 인증 경계에 한 번 배치한다. 모든 알림의 쌓기와 모달 간 호스팅을 함께 소유한다. */
export function NoticeProvider({ children }: { children: ReactNode }) {
  return <ToastViewport position="topEnd">{children}</ToastViewport>;
}

/** 수명은 호출 부품이 소유한다. 알림마다 별도 viewport를 만들지 않는다. */
export function Notice({ message, error = false, onDismiss, children }: NoticeProps) {
  const show = useToast(), uniqueID = useId();
  const dismiss = useRef<(() => void) | undefined>(undefined);
  const alive = useRef(false), onDismissRef = useRef(onDismiss);
  onDismissRef.current = onDismiss;
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; dismiss.current?.(); };
  }, []);
  useEffect(() => {
    // 같은 카드만 갱신한다. UndoToast의 기한과 한 번 실행 상태는 재호스팅과 독립적이다.
    dismiss.current = show({ uniqueID, collisionBehavior: 'overwrite', body: message, type: error ? 'error' : 'info',
      isAutoHide: false, autoHideDuration: 0, endContent: children,
      onHide: () => { if (alive.current) onDismissRef.current(); } });
  }, [show, uniqueID, message, error, children]);
  return null;
}
