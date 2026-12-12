import { createContext, useContext, useEffect, useId, type ReactNode } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { HStack } from '@astryxdesign/core/Stack';
import { acquireUrl, useCore } from '../core';
import { outputPath } from './media';
import { SelectionArea, SelectionBar, useSelection } from '../ui/danger';
import { useOutputs } from './OutputsProvider';
import { canTrashOutput, outputKey, outputItem, type OutputItem } from './model';

type Selection = ReturnType<typeof useSelection> & { scope: string; items: OutputItem[]; restore: boolean };
const Context = createContext<Selection | undefined>(undefined);

/** 목록/필터 하나당 한 번 배치한다. scope가 바뀌면 선택을 비운다. */
export function OutputSelectionScope({ scope, items, restore = false, children }: {
  scope: string; items: OutputItem[]; restore?: boolean; children: ReactNode;
}) {
  const { role } = useCore();
  const selection = useSelection(scope);
  const { setSelectionActive } = useOutputs();
  const id = useId(), active = selection.count > 0;
  useEffect(() => {
    setSelectionActive(id, active);
    return () => setSelectionActive(id, false);
  }, [id, active, setSelectionActive]);
  const available = items.filter(item => canTrashOutput(item.job, role) && !item.out.purging);
  const keys = JSON.stringify(available.map(item => outputKey(outputItem(item))));
  // eslint-disable-next-line react-hooks/exhaustive-deps -- selection is a fresh object each render; pruning keys only on item/scope changes is intended.
  useEffect(() => { selection.prune(JSON.parse(keys) as string[]); }, [keys, scope]);
  return <Context.Provider value={{ ...selection, scope, items: available, restore }}>
    <SelectionArea>{children}{selection.notice}</SelectionArea>
  </Context.Provider>;
}
export function useOutputSelection(scope?: string) {
  const value = useContext(Context);
  return value && (!scope || value.scope === scope) ? value : undefined;
}
export function OutputSelectionBar({ scope }: { scope: string }) {
  const selection = useOutputSelection(scope), outputs = useOutputs();
  const { api, toast } = useCore();
  if (!selection) return null;
  const chosen = selection.items.filter(item => selection.selected.has(outputKey(outputItem(item))));
  const busy = selection.busy || outputs.busy;
  const download = () => {
    void selection.run(async () => {
      for (const item of chosen) {
        const path = selection.restore ? `/jobs/${encodeURIComponent(item.job.id)}/trash/${item.out.name.split('/').map(encodeURIComponent).join('/')}` : outputPath(item);
        const lease = acquireUrl(path, () => api(path, { raw: true }).then(response => response.blob()));
        const link = document.createElement('a');
        try {
          link.href = await lease.promise;
          link.download = `${item.job.id}-${item.out.name.replace(/\//g, '_')}`;
          document.body.append(link); link.click();
        } finally {
          link.remove();
          // 브라우저가 원본 다운로드를 시작할 때까지 lease를 유지한다.
          setTimeout(lease.release, 1000);
        }
      }
    }).catch(error => toast(`받기 실패: ${error.message}`));
  };
  return <SelectionBar count={selection.count} actionLabel={selection.restore ? '복원' : '휴지통으로'} destructive={!selection.restore}
    busy={busy} onClear={selection.clear} actions={<HStack gap={1}>
      {!selection.restore && <Button className="wm-selection-button" label="비교" isDisabled={busy}
        onClick={() => { void outputs.openCompare(chosen); }} />}
      <Button className="wm-selection-button" label="받기" isDisabled={busy} onClick={download} />
    </HStack>} onAction={() => {
      void selection.run(async keys => {
        const selected = new Set(keys);
        const refs = selection.items.map(outputItem).filter(ref => selected.has(outputKey(ref)));
        const success = await (selection.restore ? outputs.restoreOutputs(refs) : outputs.trashOutputs(refs));
        if (success) selection.prune(selection.items.map(outputItem).map(outputKey).filter(key => !selected.has(key)));
      }).catch(error => toast(error.message));
    }} />;
}
