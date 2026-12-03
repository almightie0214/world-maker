import { readResource, type Api, type EventHub } from '../../../core';
import { genForm, type Reference, type PromptRequest } from '../generate/genForm';

interface PromptJob { id: string; state: string; error?: string; result?: { text: string } }

export async function writePrompt(api: Api, mode: 'write' | 'apply') {
  const form = genForm.getSnapshot(), text = form.values.prompt ?? '';
  if (form.promptRequest) return;
  const fail = (promptError: string) => genForm.set({ promptError });
  if (!text.trim() && !form.references.length) return fail('프롬프트 칸에 메모를 먼저 적으세요');
  if (form.references.some(r => !r.aspects.length)) return fail('레퍼런스마다 따라갈 항목을 하나 이상 고르세요');
  if (mode === 'apply' && (!text.trim() || !form.references.length)) return;
  const request: PromptRequest = { mode, epoch: form.promptEpoch, revision: form.promptRevision,
    referenceRevision: form.referenceRevision, hasReferences: !!form.references.length,
    before: { text, job: form.promptJob, applied: form.promptApplied, referenceRevision: form.referenceRevision } };
  const refs = form.references.map(entry => ({ entry, aspects: [...entry.aspects] }));
  genForm.set({ promptRequest: request, promptPendingId: undefined, promptError: '' });
  try {
    const references: Reference[] = [];
    for (const { entry, aspects } of refs) {
      let ref = entry.ref;
      if (!ref) {
        const fd = new FormData(); fd.append('file', entry.file!);
        ref = (await api<{ ref: string }>('/inputs', { method: 'POST', body: fd })).ref;
        // 서버 참조만 보충한다. 체크 변경이나 파일 교체를 되돌리지 않는다.
        entry.ref = ref;
      }
      references.push({ ref, aspects });
    }
    const accepted = await api<{ id: string }>('/jobs', { method: 'POST', body: { kind: 'prompt.write', params: {
      mode, model: form.promptModel, text, workflow: form.workflow,
      ...(references.length ? { references } : {}),
    } } });
    if (genForm.getSnapshot().promptRequest === request) genForm.set({ promptPendingId: accepted.id });
  } catch (error) {
    if (genForm.getSnapshot().promptRequest === request) genForm.set({ promptRequest: undefined, promptError: (error as Error).message });
  }
}

// 화면을 다시 열면 genForm의 접수 id로 대기를 이어 간다. 구독을 먼저 등록해 초기 조회 중의 변경도 보충한다.
export function watchPromptJob(api: Api, events: EventHub, id: string, request: PromptRequest) {
  let active = true;
  const controller = new AbortController();
  const finish = () => { active = false; off(); };
  const read = () => readResource(`prompt:${id}`, async () => {
    if (!active) return;
    try {
      const job = await api<PromptJob>(`/jobs/${id}`, { signal: controller.signal });
      if (!active || genForm.getSnapshot().promptRequest !== request) return;
      if (!['succeeded', 'failed', 'cancelled'].includes(job.state)) return;
      finish();
      const form = genForm.getSnapshot();
      if (job.state !== 'succeeded') throw new Error(job.error || '프롬프트를 쓰지 못했습니다');
      if (request.epoch !== form.promptEpoch || request.revision !== form.promptRevision || form.values.prompt !== request.before.text) {
        genForm.set({ promptRequest: undefined, promptPendingId: undefined,
          promptError: '프롬프트가 바뀌어 쓰기 결과를 적용하지 않았습니다' });
        return;
      }
      genForm.set({ values: { ...form.values, prompt: job.result!.text }, promptJob: request.hasReferences ? job.id : undefined,
        promptApplied: request.hasReferences && request.referenceRevision === form.referenceRevision,
        promptUndo: request.before, promptRequest: undefined, promptPendingId: undefined, promptError: '' });
    } catch (error) {
      if (controller.signal.aborted || genForm.getSnapshot().promptRequest !== request) return;
      if ((error as { status?: number }).status || !active) {
        finish();
        genForm.set({ promptRequest: undefined, promptPendingId: undefined, promptError: (error as Error).message });
      } else events.interrupt();
    }
  });
  const off = events.on('job', event => {
    if (event.type === 'hello' || event.type === 'resync' || event.id === id) return read();
  });
  void read();
  return () => { finish(); controller.abort(); };
}

export function undoPrompt() {
  const form = genForm.getSnapshot(), saved = form.promptUndo;
  if (!saved || form.promptRequest) return;
  genForm.set({ values: { ...form.values, prompt: saved.text }, promptJob: saved.job,
    promptApplied: saved.applied && saved.referenceRevision === form.referenceRevision, promptUndo: undefined, promptError: '' });
}
