import type { ReactNode } from 'react';
import { Banner } from '@astryxdesign/core/Banner';
import { Button } from '@astryxdesign/core/Button';
import { EmptyState, type EmptyStateProps } from '@astryxdesign/core/EmptyState';
import { Spinner } from '@astryxdesign/core/Spinner';
import { Text } from '@astryxdesign/core/Text';

export function Loading({ label }: { label: string }) {
  return <Spinner label={label} />;
}

export function Empty({ title, description, actions, headingLevel = 3 }: {
  title: string; description?: string; actions?: ReactNode; headingLevel?: EmptyStateProps['headingLevel'];
}) {
  return <EmptyState isCompact title={title} description={description} actions={actions} headingLevel={headingLevel} />;
}

export function Failure({ message, onRetry, compact = false }: { message: string; onRetry?: () => void; compact?: boolean }) {
  const retry = onRetry && <Button label="다시 시도" onClick={onRetry} />;
  if (compact) return <Text role="alert">{message}{retry && <> {retry}</>}</Text>;
  return <Banner status="error" role="alert" title={message} endContent={retry} />;
}
