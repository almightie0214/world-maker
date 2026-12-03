import { useEffect, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { TextArea } from '@astryxdesign/core/TextArea';
import { TextInput } from '@astryxdesign/core/TextInput';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { VStack } from '@astryxdesign/core/VStack';
import { Empty, Failure, Loading } from '../../../ui/status';
import { readResource, useCore } from '../../../core';
import { encPath } from './factoryState';
import { getPackDraft, notifyNewPack, useNewPackState, type ConceptCandidate, type CandidateResult } from './newPackState';

interface ConceptJob { id: string; kind: string; state: string; params: { target?: string }; conditions?: { mode?: string }; archived?: boolean }
const eligible = (job: ConceptJob) => !job.archived && job.kind === 'factory.generate'
  && job.state === 'succeeded' && job.params.target === 'concept' && job.conditions?.mode === 'semi';
function CreatePack({ draftKey, candidate, job, onCreated }: { draftKey: string; candidate?: ConceptCandidate; job?: string; onCreated: (id: string) => void }) {
  const { api, toast } = useCore();
  useNewPackState();
  const draft = getPackDraft(draftKey, candidate);
  const { concept, token, busy, error } = draft;
  const create = async () => {
    if (draft.busy) return;
    draft.busy = true; draft.error = undefined; notifyNewPack();
    try {
      const pack = await api<{ id: string }>('/packs', { method: 'POST', body: {
        concept: JSON.parse(concept), token: token.trim(), ...(job ? { mode: 'semi', from_job: job } : {}),
      } });
      toast(job ? '반자동 컨셉 채택됨' : '팩을 만들었습니다');
      onCreated(pack.id);
    } catch (reason) { draft.error = (reason as Error).message; }
    finally { draft.busy = false; notifyNewPack(); }
  };
  return <form onSubmit={event => { event.preventDefault(); void create(); }}><FormLayout>
    <TextArea label={job ? '컨셉 후보 (수정 가능)' : '컨셉 JSON (name·identity·place·seeds 2~3개)'} rows={7}
      value={concept} onChange={value => { draft.concept = value; notifyNewPack(); }} isDisabled={busy} hasSpellCheck={false}
      aria-invalid={!!error} status={error ? { type: 'error', message: error } : undefined} />
    <TextInput label={job ? '토큰' : '토큰 (ch_ + 이름에서 도출한 3~6자)'} value={token}
      onChange={value => { draft.token = value; notifyNewPack(); }}
      isDisabled={busy} aria-invalid={!!error} status={error ? { type: 'error', message: error } : undefined} />
    <HStack gap={2} wrap="wrap"><Button type="submit" label={job ? '이 후보로 새 팩 만들기' : '수동 팩 만들기'}
      isDisabled={busy} /></HStack>
  </FormLayout></form>;
}

// 작업 결과 화면에서도 같은 후보 편집/채택 부품을 사용한다.
export function ConceptCandidates({ job, candidates, onCreated }: { job: string; candidates: ConceptCandidate[]; onCreated: (id: string) => void }) {
  return <VStack gap={4}>{candidates.map((candidate, index) =>
    <CreatePack key={`${job}:${index}`} draftKey={`${job}:${index}`} candidate={candidate} job={job} onCreated={onCreated} />)}</VStack>;
}
export function NewPack({ onCreated }: { onCreated: (id: string) => void }) {
  const { api, events } = useCore();
  const [jobs, setJobs] = useState<ConceptJob[]>([]);
  const state = useNewPackState();
  const selected = state.selectedJob;
  const result = selected ? state.results.get(selected) : undefined;
  const [error, setError] = useState<string>();
  useEffect(() => {
    let active = true;
    const revisions = new Map<string, number>();
    const updates = new Map<string, ConceptJob>();
    const read = () => readResource('factory:concept-jobs', async () => {
      const before = new Map(revisions);
      try {
        const list = await api<ConceptJob[]>('/jobs?limit=1000');
        if (active) setJobs(() => {
          const next = new Map(list.filter(eligible).map(job => [job.id, job]));
          for (const [id, job] of updates) if (before.get(id) !== revisions.get(id)) {
            if (eligible(job)) next.set(id, job); else next.delete(id);
          }
          return [...next.values()];
        });
      } catch (reason) { if (active) setError((reason as Error).message); }
    });
    const off = events.on('job', event => {
      if (event.type === 'hello' || event.type === 'resync') return read();
      if (!event.id) return;
      const id = event.id;
      return readResource(`factory:concept-job:${id}`, async () => {
        try {
          const job = await api<ConceptJob>(`/jobs/${encodeURIComponent(id)}`);
          if (active) {
            revisions.set(id, (revisions.get(id) ?? 0) + 1); updates.set(id, job);
            setJobs(previous => [...previous.filter(item => item.id !== id), ...(eligible(job) ? [job] : [])]);
          }
        } catch (reason) { if (active) setError((reason as Error).message); }
      });
    });
    void read();
    return () => { active = false; off(); };
  }, [api, events]);
  const show = async (job: string) => {
    state.selectedJob = job; setError(undefined); notifyNewPack();
    if (state.results.get(job)?.loading || state.results.get(job)?.candidates) return;
    const request: CandidateResult = { loading: true };
    state.results.set(job, request); notifyNewPack();
    try {
      request.candidates = await api<ConceptCandidate[]>(`/jobs/${encodeURIComponent(job)}/outputs/${encPath('concepts.json')}`);
    } catch (reason) { request.error = (reason as Error).message; }
    finally { request.loading = false; notifyNewPack(); }
  };
  return <>
    <Card><VStack gap={4}><Heading level={2}>새 팩 · 수동 컨셉</Heading><CreatePack draftKey="manual" onCreated={onCreated} /></VStack></Card>
    <Card><VStack gap={4}><Heading level={2}>새 팩 · 컨셉 후보</Heading>
      <HStack gap={2} wrap="wrap">{jobs.map(job => <Button key={job.id} label={`${job.id} · 컨셉 후보 보기`}
        aria-pressed={selected === job.id} onClick={() => void show(job.id)} />)}</HStack>
      {!jobs.length && <Empty title="표시할 컨셉 후보 없음" />}
      {error && <Failure message={`읽기 실패: ${error} — 탭을 다시 열면 재시도합니다.`} />}
      {result?.loading && <Loading label={`${selected} 결과 읽는 중…`} />}
      {result?.error && <Failure message={`읽기 실패: ${result.error}`} />}
      {selected && result?.candidates && <ConceptCandidates job={selected} candidates={result.candidates} onCreated={onCreated} />}
    </VStack></Card>
  </>;
}
