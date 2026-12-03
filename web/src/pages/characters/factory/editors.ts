import { useSyncExternalStore } from 'react';
import { readResource, type Api } from '../../../core';
import { sha256 } from './sha256';

export interface Editor {
  key: string; url: string; path: string; fromJob?: string;
  text: string; original: string; base: string; dirty: boolean; changed: boolean;
  loaded: boolean; loading: boolean; saving: boolean; revision: number; error?: string; observeAfterLoad?: boolean;
}
export const editors = new Map<string, Editor>();
const listeners = new Set<() => void>();
let version = 0;
let guarding = false;
const guard = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ''; };
export function notifyEditors() {
  // 작성값 소유 수명에 묶는다. 다른 메뉴로 이동해 편집기가 unmount되어도 보호한다.
  const unsaved = [...editors.values()].some(editor => editor.dirty || editor.saving);
  if (unsaved && !guarding) window.addEventListener('beforeunload', guard);
  if (!unsaved && guarding) window.removeEventListener('beforeunload', guard);
  guarding = unsaved;
  version++; listeners.forEach(listener => listener());
}
export function useEditors() {
  useSyncExternalStore(listener => { listeners.add(listener); return () => { listeners.delete(listener); }; }, () => version);
}
export function getEditor(url: string, path: string, draft?: { job: string; text: string }): Editor {
  const key = `${url}|${draft?.job ?? 'manual'}`;
  let editor = editors.get(key);
  if (!editor) {
    editor = { key, url, path, fromJob: draft?.job, text: draft?.text ?? '', original: '', base: '',
      dirty: !!draft, changed: false, loaded: false, loading: false, saving: false, revision: 0 };
    editors.set(key, editor);
  }
  return editor;
}
export async function readSource(api: Api, url: string) {
  try {
    const response = await api(url, { raw: true });
    const sha = response.headers.get('X-Sha256');
    if (sha === null) throw new Error('X-Sha256 헤더가 없습니다');
    return { text: await response.text(), sha };
  } catch (error) {
    if ((error as { status?: number }).status === 404) return { text: '', sha: '' };
    throw error;
  }
}
export async function loadEditor(api: Api, editor: Editor) {
  if (editor.loading || editor.saving) return;
  editor.loading = true; editor.error = undefined;
  const revision = ++editor.revision;
  notifyEditors();
  try {
    const source = await readSource(api, editor.url);
    if (revision !== editor.revision) return;
    editor.base = source.sha; editor.original = source.text; editor.changed = false; editor.loaded = true;
    if (!editor.fromJob) { editor.text = source.text; editor.dirty = false; }
  } catch (error) { editor.error = (error as Error).message; }
  finally {
    editor.loading = false; notifyEditors();
    if (editor.observeAfterLoad) { editor.observeAfterLoad = false; void observeEditor(api, editor); }
  }
}
export function observeEditor(api: Api, editor: Editor) {
  if (editor.loading) { editor.observeAfterLoad = true; return Promise.resolve(); }
  return readResource(`factory:editor:${editor.key}`, async () => {
    if (!editor.loaded || editor.loading || editor.saving) return;
    const revision = editor.revision;
    try {
      const current = await readSource(api, editor.url);
      if (editor.saving || editor.revision !== revision) return;
      editor.original = current.text; editor.changed = current.sha !== editor.base;
    } catch (error) {
      if (editor.saving || editor.revision !== revision) return;
      editor.error = (error as Error).message;
    }
    notifyEditors();
  });
}
export async function saveEditor(api: Api, editor: Editor) {
  if (!editor.loaded || editor.loading || editor.saving) return;
  // 해시 계산 중 작성/선택이 바뀌어도 실제로 보내는 본문과 기준은 이 snapshot이다.
  const text = editor.text, base = editor.base;
  editor.saving = true; editor.error = undefined; ++editor.revision;
  notifyEditors();
  try {
    const body = new TextEncoder().encode(text), sha = await sha256(body);
    const suffix = editor.url.startsWith('/packs/')
      ? `?mode=${editor.fromJob ? 'semi' : 'manual'}${editor.fromJob ? `&from_job=${encodeURIComponent(editor.fromJob)}` : ''}` : '';
    await api(editor.url + suffix, { method: 'PUT', body, headers: { 'X-Sha256': sha, 'X-Base-Sha256': base } });
    editor.base = sha; editor.original = text; editor.changed = false;
    editor.dirty = editor.text !== text;
  } catch (error) {
    if ((error as { status?: number }).status === 409) {
      editor.changed = true;
      editor.error = `${editor.fromJob ? '생성 뒤 원본이 바뀜 — ' : ''}충돌: 작성값을 복사한 뒤 ‘최신 원본 다시 읽기’로 기준을 갱신하세요.`;
      try { editor.original = (await readSource(api, editor.url)).text; }
      catch (readError) { editor.error += ` 비교 읽기 실패: ${(readError as Error).message}`; }
    } else editor.error = (error as Error).message;
  } finally {
    editor.saving = false; notifyEditors();
  }
  // 저장 중 도착한 이벤트도 놓치지 않는다. 충돌은 위 비교를 유지한다.
  if (!editor.error) await observeEditor(api, editor);
}
