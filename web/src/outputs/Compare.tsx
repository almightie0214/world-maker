import { useLayoutEffect, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Collapsible } from '@astryxdesign/core/Collapsible';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Table, TableBody, TableHeader, TableRow, TableCell, TableHeaderCell } from '@astryxdesign/core/Table';
import { Text } from '@astryxdesign/core/Text';
import { Failure } from '../ui/status';
import { Dialog } from '@astryxdesign/core/Dialog';
import { useOutputs } from './OutputsProvider';
import { fmtVal, outputConditions, outputItem, outputKey, unknownReason, type OutputItem } from './model';
import { usePreview } from './media';
import { ZoomImage, type ZoomView } from './ZoomImage';

export function Compare({ items, onClose, onRemove }: { items: OutputItem[]; onClose: () => void; onRemove: (item: OutputItem) => void }) {
  const outputs = useOutputs();
  const [conditionsOpen, setConditionsOpen] = useState(true);
  const [view, setView] = useState<ZoomView>({ k: 1, x: 0, y: 0 });
  const itemKeys = JSON.stringify(items.map(item => outputKey(outputItem(item))));
  useLayoutEffect(() => { setView({ k: 1, x: 0, y: 0 }); }, [itemKeys]);
  const known = items.map(item => outputConditions(item.job, item.out));
  const conditions = known.map(c => c || { workflow: null, compare: {} as Record<string, unknown> });
  const keys = [...new Set(conditions.flatMap(c => Object.keys(c.compare)))];
  const differs = (key: string) => new Set(conditions.map(c => fmtVal(c.compare[key]))).size > 1;
  const diffKeys = keys.filter(differs), workflows = new Set(conditions.map(c => fmtVal(c.workflow)));
  const verdict = known.some(c => !c) ? `조건을 알 수 없는 결과가 있어 같은 조건인지 판단할 수 없습니다 (${[...new Set(items.filter((_, i) => !known[i]).map(item => unknownReason(item.job)))].join(', ')}).`
    : workflows.size > 1 ? '워크플로가 서로 다릅니다 — 같은 조건 비교가 아닙니다.'
    : diffKeys.length === 0 ? '조건이 모두 같습니다 (seed 까지 같으면 재현 확인).'
    : diffKeys.length === 1 ? `변수 하나만 다릅니다: ${diffKeys[0]}`
    : `변수 ${diffKeys.length}개가 다릅니다 (${diffKeys.join(', ')}) — 한 번에 하나만 바꾸는 비교가 아닙니다.`;
  return <Dialog isOpen onOpenChange={open => { if (!open) onClose(); }} aria-label="결과 비교" width="min(1164px, calc(100vw - 32px))" maxHeight="calc(100dvh - 32px)" padding={4}>
    <VStack as="section" gap={4} minHeight={0} isScrollable style={{ maxHeight: 'calc(100dvh - 96px)' }}>
      <HStack gap={2} align="center" wrap="wrap"><Heading level={2}>결과 비교</Heading><Button label="확대 초기화" onClick={() => setView({ k: 1, x: 0, y: 0 })} /><Button label="비교 닫기" onClick={onClose} /></HStack>
      <Text role="status">{verdict}</Text>
      <Grid columns={{ minWidth: 180, repeat: 'fit' }} gap={4}>
        {items.map((item, index) => <CompareColumn key={outputKey(outputItem(item))} item={item} view={view} onView={setView} onOpen={() => outputs.openViewer(items, index)}
          title={diffKeys.length ? diffKeys.map(key => `${key}=${fmtVal(conditions[index].compare[key])}`).join(', ') : `#${index + 1}`} onRemove={() => onRemove(item)} />)}
      </Grid>
      <Collapsible trigger={`조건 (${keys.length}개 중 ${diffKeys.length}개 다름)`} isOpen={conditionsOpen} onOpenChange={setConditionsOpen}>
        {conditionsOpen && <Table aria-label="비교 조건"><TableHeader>
          <TableRow isHeaderRow><TableHeaderCell scope="col">조건</TableHeaderCell>{items.map((item, index) => <TableHeaderCell scope="col" key={outputKey(outputItem(item))}>#{index + 1}</TableHeaderCell>)}</TableRow>
        </TableHeader><TableBody>{keys.map(key => <TableRow key={key} style={differs(key) ? { background: 'var(--color-accent-muted)', fontWeight: 'bold' } : undefined}>
          <TableHeaderCell scope="row">{key}</TableHeaderCell>{conditions.map((c, index) => <TableCell key={index}><Text weight={differs(key) ? 'bold' : 'normal'}>{fmtVal(c.compare[key])}</Text></TableCell>)}
        </TableRow>)}</TableBody></Table>}
      </Collapsible>
    </VStack>
  </Dialog>;
}
function CompareColumn({ item, title, onRemove, onOpen, view, onView }: {
  item: OutputItem; title: string; onRemove: () => void; onOpen: () => void; view: ZoomView; onView: (view: ZoomView) => void;
}) {
  const preview = usePreview(item);
  return <VStack gap={2}>
    <Text weight="bold">{title}</Text><Button label="비교에서 빼기" variant="ghost" onClick={onRemove} />
    <VStack className="wm-comparison-media"><ZoomImage src={preview?.url} name={item.out.name} view={view} onView={onView} /></VStack>
    <Button label="크게 보기" aria-label={`${item.out.name} 크게 보기`} onClick={onOpen} />
    <Text>{item.out.sha256?.slice(0, 12)}… · {item.job.id.slice(-6)}</Text>
    {preview?.error && <Failure compact message={preview.error} />}
  </VStack>;
}
