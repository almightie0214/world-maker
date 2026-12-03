import { useEffect, useId, useRef, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Dialog, DialogHeader } from '@astryxdesign/core/Dialog';
import { HStack } from '@astryxdesign/core/HStack';
import { Text } from '@astryxdesign/core/Text';
import { VStack } from '@astryxdesign/core/VStack';
import { Failure } from '../status';

export interface DangerConfirmProps {
  isOpen: boolean;
  title: string;
  /** 결과와 되돌릴 수 있는지를 함께 안내한다. */
  description: string;
  actionLabel: string;
  onOpenChange: (open: boolean) => void;
  onConfirm: () => void | Promise<void>;
}

/** 대상이 바뀌는 경우 호출부에서 대상 id를 key로 준다. */
export function DangerConfirm(props: DangerConfirmProps) {
  return props.isOpen ? <Confirmation {...props} /> : null;
}

function Confirmation({ title, description, actionLabel, onOpenChange, onConfirm }: DangerConfirmProps) {
  const descriptionId = useId();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const mounted = useRef(false);
  const cancelRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    mounted.current = true;
    // DialogHeader의 StrictMode 재실행 뒤에도 이 확인 창의 처음 초점은 취소다.
    if (cancelRef.current?.closest('dialog')?.open) cancelRef.current.focus();
    return () => { mounted.current = false; };
  }, []);

  const close = () => { if (!inFlight.current) onOpenChange(false); };
  const confirm = async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setPending(true);
    setError(null);
    try {
      await onConfirm();
      if (mounted.current) onOpenChange(false);
    } catch (cause) {
      if (mounted.current) setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      inFlight.current = false;
      if (mounted.current) setPending(false);
    }
  };

  return <Dialog isOpen onOpenChange={close} purpose="form" aria-label={title}
    aria-describedby={descriptionId} padding={4}>
    <VStack gap={4} isScrollable aria-busy={pending}>
      <DialogHeader title={title} />
      <Text as="p" id={descriptionId} wordBreak="break-word">{description}</Text>
      {error !== null && <Failure message={error} />}
      <HStack gap={4} justify="between">
        <Button ref={cancelRef} label="취소" data-autofocus="true" isDisabled={pending} onClick={close} />
        <Button label={actionLabel} variant="destructive" isLoading={pending} onClick={() => { void confirm(); }} />
      </HStack>
    </VStack>
  </Dialog>;
}
