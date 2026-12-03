import { useId, useState } from 'react';
import { Drawer, DrawerHeader } from '@astryxdesign/core/Drawer';
import { TabList, Tab } from '@astryxdesign/core/TabList';
import { Text } from '@astryxdesign/core/Text';
import { VStack } from '@astryxdesign/core/Stack';
import { useMobile } from '../../../shell/useMobile';
import { getEditor } from './editors';
import { PackEditor } from './PackEditor';

const registries = ['_tags.json', '_boundary.json'];
export function RegistryDrawer({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const mobile = useMobile();
  const panelId = useId();
  const [name, setName] = useState(registries[0]);
  return <Drawer label="공통 레지스트리" isOpen={open} onOpenChange={onOpenChange} side="end"
    width={mobile ? '100vw' : 900} experimental={{ isFullWidthOnMobile: true }}>
    <VStack gap={4} style={{ minWidth: 0 }}>
      <DrawerHeader title="공통 레지스트리" onOpenChange={onOpenChange} />
      <Text>모든 팩이 공유하며 user·agent 모두 편집할 수 있습니다.</Text>
      <TabList role="tablist" aria-label="공통 레지스트리 파일" value={name} onChange={setName}>
        {registries.map(value => <Tab key={value} value={value} label={value} panelId={`${panelId}-${value}`} />)}
      </TabList>
      {open && <VStack role="tabpanel" id={`${panelId}-${name}`} aria-label={name}>
        <PackEditor key={name} packId={null} editor={getEditor(`/pack-registry/${name}`, name)} onOpenEditor={(_url, path) => setName(path)} />
      </VStack>}
    </VStack>
  </Drawer>;
}
