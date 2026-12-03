import type { ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Button } from '@astryxdesign/core/Button';
import { HStack } from '@astryxdesign/core/HStack';
import { Stack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { VStack } from '@astryxdesign/core/VStack';
import { useMobile } from '../../shell/useMobile';
import './danger.css';

/** 선택 여부와 무관하게 막대 자리를 항상 확보한다. 목록 자체가 아닌 바깥에 둔다. */
export function SelectionArea({ children }: { children: ReactNode }) {
  return <VStack gap={0} className="wm-selection-area">{children}</VStack>;
}

export interface SelectionBarProps {
  count: number;
  actionLabel: string;
  onClear: () => void;
  onAction: () => void;
  busy?: boolean;
  /** 해제와 끝 칸 사이의 안전한 동작. 각 동작의 잠금은 호출자가 적용한다. */
  actions?: ReactNode;
  /** 복원처럼 위험하지 않은 실행은 primary를 쓴다. */
  destructive?: boolean;
}

export function SelectionBar({ count, actionLabel, onClear, onAction, busy = false, destructive = true, actions }: SelectionBarProps) {
  const mobile = useMobile();
  if (count === 0) return null;
  return createPortal(<HStack as="section" className="wm-selection-bar" aria-label="고른 항목" aria-busy={busy}
    gap={mobile ? 2 : 4} justify="between" align="center" paddingBlock={2} paddingInline={4}>
    <Stack direction={mobile ? 'vertical' : 'horizontal'} gap={mobile ? 1 : 2}
      align={mobile ? 'start' : 'center'} style={{ minWidth: 0, flexShrink: 0 }}>
      <Text aria-live="polite" textWrap="nowrap">{count}개 고름 ·</Text>
      <Button className="wm-selection-button" label="고르기 해제" isDisabled={busy} onClick={onClear} />
    </Stack>
    {actions && <HStack className="wm-selection-actions" gap={2} style={{ minWidth: 0, overflowX: 'auto' }} role="group" aria-label="선택 동작">{actions}</HStack>}
    <HStack maxWidth="45%" minHeight={44} style={{ flexShrink: 0 }}>
      <Button className="wm-selection-button" label={actionLabel} variant={destructive ? 'destructive' : 'primary'}
        isDisabled={busy} onClick={onAction} />
    </HStack>
  </HStack>, document.body);
}
