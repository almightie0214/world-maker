import { useContext, useRef, useState, type KeyboardEvent } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Badge } from '@astryxdesign/core/Badge';
import { Code } from '@astryxdesign/core/Code';
import { Collapsible } from '@astryxdesign/core/Collapsible';
import { Dialog } from '@astryxdesign/core/Dialog';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { Link } from '@astryxdesign/core/Link';
import { MetadataList, MetadataListItem } from '@astryxdesign/core/MetadataList';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { Tooltip } from '@astryxdesign/core/Tooltip';
import { Theme, ThemeContext } from '@astryxdesign/core/theme';
import { useCore } from '../core';
import { useMobile } from '../shell/useMobile';
import { Failure } from '../ui/status';
import { fillFormFrom } from '../pages/media/generate/genForm';
import { useOutputs } from './OutputsProvider';
import { canTrashOutput, fmtSize, fmtVal, outputConditions, outputItem, outputKey, unknownReason, VIDEO, type OutputItem } from './model';
import { useToVideo, usePreview, usePreviewPath, Video } from './media';
import { ZoomImage } from './ZoomImage';

function icon(path: string) {
  return <svg viewBox="0 0 24 24" width={20} height={20} fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false"><path d={path} /></svg>;
}

export function OutputViewer({ viewer, onClose, onStep, blocked }: {
  viewer: { items: OutputItem[]; index: number }; onClose: () => void; onStep: (delta: number) => void; blocked: boolean;
}) {
  const theme = useContext(ThemeContext)!.theme;
  const [infoOpen, setInfoOpen] = useState(true);
  const focusRef = useRef<HTMLDivElement>(null);
  // 항목 교체로 단추·미디어가 사라져도 다음 키 입력의 초점은 뷰어에 남긴다.
  const step = (delta: number) => { focusRef.current?.focus(); onStep(delta); };
  const item = viewer.items[viewer.index];
  const keydown = (event: KeyboardEvent) => {
    // 중첩 확인 창·입력/재생 컨트롤이 키를 소유하면 바깥 뷰어가 먼저 넘기지 않는다.
    if (blocked || event.nativeEvent.isComposing
      || (event.target as HTMLElement).closest('input, textarea, select, video, [contenteditable]:not([contenteditable="false"])')) return;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault(); step(event.key === 'ArrowLeft' ? -1 : 1);
    } else if (event.key.toLowerCase() === 'i' && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      // 정보 안의 단추에서 숨겨도 제거될 요소가 초점을 가져가지 않게 한다.
      if (infoOpen && (event.target as HTMLElement).closest('.wm-viewer-info')) focusRef.current?.focus();
      setInfoOpen(open => !open);
    }
  };
  return <Theme theme={theme} mode="dark"><Dialog isOpen variant="fullscreen" padding={0}
    onOpenChange={open => { if (!open && !blocked) onClose(); }} aria-label="크게 보기">
    <div className="wm-output-viewer" onKeyDown={keydown} ref={focusRef} tabIndex={-1} data-autofocus>
      <ViewerItem key={outputKey(outputItem(item))} item={item} onClose={onClose} onStep={step}
        blocked={blocked} canStep={viewer.items.length > 1} counter={`${viewer.index + 1} / ${viewer.items.length}`}
        infoOpen={infoOpen} onToggleInfo={() => setInfoOpen(open => !open)} />
    </div>
  </Dialog></Theme>;
}
function ViewerItem({ item, onClose, onStep, blocked, canStep, counter, infoOpen, onToggleInfo }: {
  item: OutputItem; onClose: () => void; onStep: (delta: number) => void; blocked: boolean; canStep: boolean;
  counter: string; infoOpen: boolean; onToggleInfo: () => void;
}) {
  const { role, toast } = useCore();
  const mobile = useMobile();
  const outputs = useOutputs(), preview = usePreview(item);
  const conversion = useToVideo(item, onClose);
  const [dimensions, setDimensions] = useState('');
  const [scale, setScale] = useState(1);
  const { job, out } = item, video = VIDEO.test(out.name), conditions = outputConditions(job, out);
  return <>
    <HStack as="header" className="wm-viewer-toolbar" gap={2} align="center" padding={2}>
      <Text>{counter}</Text>
      <Heading level={3} className="wm-viewer-filename">{out.name}</Heading>
      {dimensions && <Text>{dimensions}</Text>}
      <HStack className="wm-viewer-actions" gap={2} align="center" justify="between">
        <HStack gap={2} align="center">
          <Link className="wm-viewer-download" label="다운로드" href={preview?.url} download={`${job.id}-${out.name.replace(/\//g, '_')}`}
            isDisabled={!preview?.url || blocked}><HStack as="span" gap={2} align="center">{icon('M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5')}{!mobile && '다운로드'}</HStack></Link>
          {!video && <Button label="비교에 추가" icon={icon('M4 4h6v16H4zM14 4h6v16h-6z')} isIconOnly={mobile} isDisabled={blocked} onClick={() => outputs.compareAdd(item)} />}
          {conditions && <Button label="조건 복제" icon={icon('M9 9h12v12H9zM15 5V3H3v12h2')} isIconOnly={mobile} isDisabled={blocked} onClick={() => { onClose(); fillFormFrom(job, out); }} />}
          {!video && <Button label="영상으로" icon={icon('M3 5h12v14H3zM15 10l6-4v12l-6-4')} isIconOnly={mobile} isDisabled={blocked} isLoading={conversion.busy} onClick={() => { void conversion.convert(); }} />}
        </HStack>
        <HStack minHeight={44}>
          {canTrashOutput(job, role) && <Button label="휴지통으로" variant="destructive" icon={icon('M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7')}
            isIconOnly={mobile} isDisabled={outputs.busy || blocked} onClick={() => { void outputs.trashOutputs([outputItem(item)]); }} />}
        </HStack>
      </HStack>
      <Button label="정보" icon={icon('M12 11v6m0-10h.01M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0')} isIconOnly={mobile} aria-pressed={infoOpen} isDisabled={blocked} onClick={onToggleInfo} />
      <Button label="닫기" icon={icon('m6 6 12 12M6 18 18 6')} isIconOnly={mobile} isDisabled={blocked} onClick={onClose} />
    </HStack>
    <div className={`wm-viewer-body${infoOpen ? ' wm-viewer-with-info' : ''}`}>
      <div className="wm-viewer-media" onLoadCapture={event => {
        const image = event.target;
        if (image instanceof HTMLImageElement && image.naturalWidth && image.naturalHeight) setDimensions(`${image.naturalWidth}×${image.naturalHeight}`);
      }} onLoadedMetadataCapture={event => {
        const media = event.target;
        if (media instanceof HTMLVideoElement && media.videoWidth && media.videoHeight) setDimensions(`${media.videoWidth}×${media.videoHeight}`);
      }}>
        {video ? <Video src={preview?.url} playing /> : <ZoomImage src={preview?.url} name={out.name} onView={view => setScale(view.k)} />}
        {preview?.error && <VStack className="wm-viewer-preview-error"><Failure message={`미리보기 실패: ${preview.error}`} /></VStack>}
        <Button className="wm-viewer-previous" label="이전" icon={icon('m15 6-6 6 6 6')} isIconOnly isDisabled={blocked || !canStep} onClick={() => onStep(-1)} />
        <Button className="wm-viewer-next" label="다음" icon={icon('m9 6 6 6-6 6')} isIconOnly isDisabled={blocked || !canStep} onClick={() => onStep(1)} />
        {!video && <Text className="wm-viewer-zoom-hint">{scale === 1 ? '전체가 보이게 맞춤 · 휠·두 번 눌러 확대 · ←/→ 넘기기' : `${Math.round(scale * 100)}% · 두 번 눌러 원래대로`}</Text>}
      </div>
      {infoOpen && <ViewerInfo item={item} onCopy={async prompt => {
        try { await navigator.clipboard.writeText(prompt); toast('프롬프트를 복사했습니다'); }
        catch { toast('프롬프트 복사 실패'); }
      }} />}
    </div>
  </>;
}
function ViewerInfo({ item, onCopy }: { item: OutputItem; onCopy: (prompt: string) => Promise<void> }) {
  const [fileOpen, setFileOpen] = useState(false);
  const { job, out } = item, conditions = outputConditions(job, out);
  const prompt = conditions?.values.prompt;
  return <VStack as="aside" aria-label="결과 정보" className="wm-viewer-info" gap={4} padding={4}>
    <VStack as="section" aria-label="프롬프트" gap={2}>
      <HStack gap={2} align="center" justify="between"><Heading level={4}>프롬프트</Heading>
        <Button label="복사" isDisabled={typeof prompt !== 'string'} onClick={() => { if (typeof prompt === 'string') void onCopy(prompt); }} /></HStack>
      <Text className="wm-viewer-prompt">{typeof prompt === 'string' ? prompt : '프롬프트 기록 없음'}</Text>
    </VStack>
    {conditions ? <VStack as="section" aria-label="결과 조건" gap={2}>
      <Heading level={4}>조건 · {conditions.workflow}</Heading>
      <Grid columns={2} gap={2} className="wm-viewer-conditions">
        {Object.entries(conditions.compare).filter(([key]) => key !== 'prompt').map(([key, value]) => <VStack key={key} gap={1} padding={2} className="wm-viewer-condition">
          <Text color="secondary">{key}</Text>
          {/* file_params는 LoKr 대조용이다. 입력 그림은 값 자체에 SHA-256 참조로 남는다. */}
          {typeof conditions.values[key] === 'string' && /^input:[0-9a-f]{64}$/.test(conditions.values[key])
            ? <InputPreview reference={conditions.values[key]} /> : <Text>{fmtVal(value)}</Text>}
        </VStack>)}
      </Grid>
    </VStack> : <Text>조건을 알 수 없습니다 ({unknownReason(job)})</Text>}
    {out.arm != null && <Text>A/B · {out.axis || '변수'}: {fmtVal(out.value)}</Text>}
    <ReferenceRecord item={item} />
    {job.result?.inputs_verified === false && <Badge label="입력 검증 안 됨 (그래프 직접 지정)" />}
    <Collapsible trigger={`파일 정보 · 원격 대조 ${out.verified ? 'OK' : '미대조'}`} isOpen={fileOpen} onOpenChange={setFileOpen}>
      {fileOpen && <MetadataList>
        <MetadataListItem label="작업">{job.kind} · {job.id}</MetadataListItem>
        <MetadataListItem label="크기">{fmtSize(out.bytes)}</MetadataListItem>
        <MetadataListItem label="sha256"><Code>{out.sha256}</Code></MetadataListItem>
        <MetadataListItem label="원격">{out.remote}</MetadataListItem>
      </MetadataList>}
    </Collapsible>
  </VStack>;
}
function InputPreview({ reference }: { reference: string }) {
  const preview = usePreviewPath(`/inputs/${encodeURIComponent(reference.replace(/^input:/, ''))}`);
  return <VStack gap={1} style={{ minWidth: 0 }}><img className="wm-viewer-input" src={preview?.url} alt={`입력 그림 ${reference}`} loading="lazy" />
    <Text>{reference}</Text>{preview?.error && <Failure compact message={`입력 그림 미리보기 실패: ${preview.error}`} />}</VStack>;
}
function ReferenceRecord({ item }: { item: OutputItem }) {
  const c = item.job.conditions;
  if (!c?.references?.length) return null;
  return <VStack as="section" aria-label="레퍼런스 기록" gap={2}><Text>레퍼런스 · 글로 옮김 {c.prompt_edited && '프롬프트 수정됨'}</Text>
    <Grid columns={{ minWidth: 140, repeat: 'fit' }} gap={4}>{c.references.map((ref, i) => <ReferencePreview key={`${ref.ref}:${i}`} reference={ref} index={i} />)}</Grid>
  </VStack>;
}
function ReferencePreview({ reference, index }: { reference: { ref: string; aspects: string[] }; index: number }) {
  const preview = usePreviewPath(`/inputs/${encodeURIComponent(reference.ref.replace(/^input:/, ''))}`);
  const labels: Record<string, string> = { content: '내용·분위기', composition: '구도·포즈', style: '화풍', identity: '인물 동일성' };
  return <figure className="wm-output-reference"><img src={preview?.url} alt={`레퍼런스 ${index + 1}`} loading="lazy" />
    <figcaption><VStack gap={1}><Text>{reference.aspects.map(aspect => labels[aspect] || aspect).join(' · ')}</Text>
      <Tooltip content={reference.ref}><Code tabIndex={0}>{reference.ref.slice(6, 18)}…</Code></Tooltip></VStack></figcaption>
  </figure>;
}
