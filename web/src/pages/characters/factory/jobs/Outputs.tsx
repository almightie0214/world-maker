import { useEffect, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { TextArea } from '@astryxdesign/core/TextArea';
import { CodeBlock } from '@astryxdesign/core/CodeBlock';
import { Collapsible } from '@astryxdesign/core/Collapsible';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { Markdown } from '@astryxdesign/core/Markdown';
import { VStack } from '@astryxdesign/core/VStack';
import { Failure, Loading } from '../../../../ui/status';
import { useCore } from '../../../../core';
import { ConceptCandidates } from '../NewPack';
import type { ConceptCandidate } from '../newPackState';
import type { OpenEditor } from '../PackEditor';
import { sources, sourceUrl } from '../factoryState';
import { outputUrl, type FactoryJob } from './history';

interface Output { name: string; text: string; original?: string; candidates?: ConceptCandidate[] }
// 부모가 선택 팩/작업으로 key를 바꾼다. 이전 요청은 현재 화면에 쓰지 않는다.
export function JobOutputs({ job, openEditor, onCreated }: { job: FactoryJob; openEditor: OpenEditor; onCreated: (id: string) => void }) {
  const { api } = useCore();
  const [outputs, setOutputs] = useState<Output[]>();
  const [error, setError] = useState<string>();
  const [opened, setOpened] = useState<Record<string, boolean>>({});
  useEffect(() => {
    let active = true;
    const semi = job.state === 'succeeded' && job.kind === 'factory.generate' && job.conditions?.mode === 'semi';
    void Promise.all(job.outputs.map(async out => {
      const response = await api(outputUrl(job.id, out.name), { raw: true });
      const text = await response.text();
      const output: Output = { name: out.name, text };
      if (semi && out.name === 'concepts.json') output.candidates = JSON.parse(text);
      else if (semi && sources.includes(out.name) && typeof job.params.pack === 'string') {
        try {
          const current = await api(sourceUrl(job.params.pack, out.name), { raw: true }); output.original = await current.text();
        } catch (reason) { if ((reason as { status?: number }).status === 404) output.original = ''; else throw reason; }
      }
      return output;
    })).then(value => { if (active) setOutputs(value); }).catch(reason => { if (active) setError(reason.message); });
    return () => { active = false; };
  }, [api, job]);
  return <section aria-label={`${job.id} 결과`}><VStack gap={3}><Heading level={3}>{job.id}</Heading>
    {error ? <Failure message={`읽기 실패: ${error}`} /> : !outputs && <Loading label={`${job.id} 결과 읽는 중…`} />}
    {outputs?.map(out => <Collapsible key={out.name} trigger={out.name} isOpen={!!opened[out.name]}
      onOpenChange={isOpen => setOpened(previous => ({ ...previous, [out.name]: isOpen }))}>
      {opened[out.name] && <VStack gap={3}>
        {out.name === 'report.md' ? <Markdown density="compact">{out.text}</Markdown> : <CodeBlock code={out.text} isWrapped maxHeight={400} hasCopyButton />}
        {out.candidates && <ConceptCandidates job={job.id} candidates={out.candidates} onCreated={onCreated} />}
        {out.original !== undefined && <>
          <Grid columns={{ minWidth: 240, repeat: 'fit' }} gap={3}><TextArea label="현재 원본" rows={10} value={out.original} isReadOnly /><TextArea label="생성 초안" rows={10} value={out.text} isReadOnly /></Grid>
          <HStack gap={2}><Button label="초안을 편집·채택" onClick={() => openEditor(sourceUrl(String(job.params.pack), out.name), out.name, { job: job.id, text: out.text })} /></HStack>
        </>}
      </VStack>}
    </Collapsible>)}
  </VStack></section>;
}
