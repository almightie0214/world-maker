import type { ReactNode } from 'react';
import { Heading } from '@astryxdesign/core/Heading';
import { Text } from '@astryxdesign/core/Text';
import { HStack, VStack } from '@astryxdesign/core/Stack';

export function PageHeader({ title, description, actions }: {
  title: string; description?: ReactNode; actions?: ReactNode;
}) {
  return <HStack as="header" gap={4} align="center" justify="between" wrap="wrap">
    <VStack gap={1}>
      <Heading level={1}>{title}</Heading>
      {description != null && <Text color="secondary">{description}</Text>}
    </VStack>
    {actions}
  </HStack>;
}
