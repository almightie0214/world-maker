import { Button } from '@astryxdesign/core/Button';
import { Badge } from '@astryxdesign/core/Badge';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { Timestamp } from '@astryxdesign/core/Timestamp';
import { Failure } from '../ui/status';
import { useCore } from '../core';
import { fillFormFrom, genForm, WEIGHT_FILE } from '../pages/media/generate/genForm';
import { useOutputs } from './OutputsProvider';
import { useOutputSelection } from './OutputSelection';
import { canTrashOutput, fmtVal, outLabel, outputItem, outputKey, VIDEO, type OutputItem } from './model';
import { outputPath, usePreviewPath, Video } from './media';

export function OutputTile({ item, items = [item], scope, restore = false, blocked = false }: {
  item: OutputItem; items?: OutputItem[]; scope?: string; restore?: boolean; blocked?: boolean;
}) {
  const { role, toast } = useCore();
  const outputs = useOutputs(), selection = useOutputSelection(scope);
  const { job, out } = item, video = VIDEO.test(out.name), key = outputKey(outputItem(item));
  const eligible = canTrashOutput(job, role) && !out.purging;
  const disabled = blocked || outputs.busy || selection?.busy;
  const selecting = !!selection?.count, selected = !!selection?.selected.has(key);
  const values = outputConditionsValues(item);
  const params = genForm.getSnapshot().catalog?.workflows.find(w => w.name === job.conditions?.workflow)?.params;
  const bits = Object.entries(values).flatMap(([name, value]) => {
    if (typeof value !== 'string' || !value || !(params?.[name]?.type === 'lora' || WEIGHT_FILE.test(value))) return [];
    const strength = values[`${name}_strength`];
    return [`${name} ${value.replace(WEIGHT_FILE, '')}${strength != null ? ` @${fmtVal(strength)}` : ''}`];
  });
  if (out.arm != null && !bits.some(bit => bit.startsWith(`${out.axis} `))) bits.push(`${out.axis}=${fmtVal(out.value)}`);
  return <figure className={`wm-output-tile${restore ? ' wm-output-restore' : ''}${out.purging ? ' wm-output-purging' : ''}${selecting ? ' wm-output-selecting' : ''}${selected ? ' wm-output-selected' : ''}`}>
    <div className="wm-output-media">
      <button type="button" className="wm-output-open" aria-label={`${outLabel(out)} ${restore ? '고르기' : '크게 보기'}`}
        disabled={restore ? disabled || !eligible || !selection : disabled}
        onClick={() => {
          if (selecting || restore) { if (eligible) selection?.toggle(key); }
          else outputs.openViewer(items, Math.max(0, items.findIndex(x => outputKey(outputItem(x)) === key)));
        }}>
        {!out.purging && <TilePreview item={item} restore={restore} />}
        {video && <span className="wm-video-play" aria-hidden="true">▶</span>}
      </button>
      {eligible && selection && <label className="wm-output-pick"><input type="checkbox" aria-label={`${outLabel(out)} 고르기`}
        checked={selected} disabled={disabled} onChange={() => selection.toggle(key)} /></label>}
      <HStack className="wm-output-quick" gap={1}>
        {restore ? eligible && <Button size="sm" label="복원" isDisabled={disabled}
          onClick={() => { void outputs.restoreOutputs([outputItem(item)]).catch(cause => toast(cause.message)); }} /> : <>
          {!video && <Button size="sm" label="비교" variant="ghost" onClick={() => outputs.compareAdd(item)} />}
          {job.conditions && <Button size="sm" label="조건 복제" variant="ghost" onClick={() => fillFormFrom(job, out)} />}
        </>}
      </HStack>
    </div>
    <figcaption className="wm-output-caption">
      <VStack gap={1}>
        <Text>{job.conditions?.workflow || job.kind}{bits.length ? ` · ${bits.join(' · ')}` : ''}</Text>
        <HStack gap={2} align="center" wrap="wrap">
          {(out.trashed_at || job.updated_at) && <Timestamp value={out.trashed_at || job.updated_at!} format="time" {...{ dateTime: out.trashed_at || job.updated_at }} />}
          {out.purging ? <Badge label="비우기 중단됨" /> : !out.verified && <Badge label="미대조" />}
        </HStack>
      </VStack>
    </figcaption>
  </figure>;
}
function TilePreview({ item, restore }: { item: OutputItem; restore: boolean }) {
  const path = restore ? `/jobs/${encodeURIComponent(item.job.id)}/trash/${item.out.name.split('/').map(encodeURIComponent).join('/')}` : outputPath(item);
  const preview = usePreviewPath(path);
  return <>
    {VIDEO.test(item.out.name) ? <Video src={preview?.url} /> : <img src={preview?.url} alt={item.out.name} loading="lazy" />}
    {preview?.error && <Failure compact message={`미리보기 실패: ${preview.error}`} />}
  </>;
}
function outputConditionsValues({ job, out }: OutputItem): Record<string, unknown> {
  const c = job.conditions;
  return { ...(c?.values || c?.fixed), ...(out.arm != null && out.axis ? { [out.axis]: out.value } : {}) };
}
