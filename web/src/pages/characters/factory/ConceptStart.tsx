import { VStack } from '@astryxdesign/core/VStack';
import { useCore } from '../../../core';
import { ConceptGenerate } from './jobs/Generate';
import { NewPack } from './NewPack';

export function ConceptStart({ onCreated }: { onCreated: (id: string) => void }) {
  const { api, events, toast } = useCore();
  return <VStack gap={4}>
    <ConceptGenerate submit={async (kind, params) => {
      const job = await api<{ id: string }>('/jobs', { method: 'POST', body: { kind, params } });
      toast(`접수: ${job.id}`); events.emit({ type: 'job', id: job.id });
    }} />
    <NewPack onCreated={onCreated} />
  </VStack>;
}
