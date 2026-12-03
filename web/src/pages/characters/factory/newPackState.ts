import { useSyncExternalStore } from 'react';

export interface ConceptCandidate { concept: unknown; token: string }
interface PackDraft { concept: string; token: string; busy: boolean; error?: string }
export interface CandidateResult { candidates?: ConceptCandidate[]; loading: boolean; error?: string }

// 수동 폼과 작업·후보별 작성값은 화면이 아니라 공장 작업공간 수명에 속한다.
export const newPackState = {
  drafts: new Map<string, PackDraft>(),
  selectedJob: undefined as string | undefined,
  results: new Map<string, CandidateResult>(),
};
const listeners = new Set<() => void>();
let version = 0;
export function notifyNewPack() { version++; listeners.forEach(listener => listener()); }
export function useNewPackState() {
  useSyncExternalStore(listener => { listeners.add(listener); return () => { listeners.delete(listener); }; }, () => version);
  return newPackState;
}
export function getPackDraft(key: string, candidate?: ConceptCandidate): PackDraft {
  let draft = newPackState.drafts.get(key);
  if (!draft) {
    draft = { concept: JSON.stringify(candidate?.concept ?? { name: '', identity: '', place: '', seeds: ['', ''] }, null, 2),
      token: candidate?.token ?? '', busy: false };
    newPackState.drafts.set(key, draft);
  }
  return draft;
}
