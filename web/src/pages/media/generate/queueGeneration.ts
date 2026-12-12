import type { Api } from '../../../core';
import { castValue, genForm, parseArms, sceneSlots, sceneStyle } from './genForm';

export async function queueGeneration(api: Api) {
  const snapshot = genForm.getSnapshot();
  if (snapshot.busy) return;
  const w = snapshot.catalog?.workflows.find(w => w.name === snapshot.workflow);
  if (!w) return;
  const values: Record<string, string | number | null> = {}, errors: Record<string, string> = {};
  let arms: (string | number | null)[] | undefined;
  // 캐릭터가 맡는 LoKr 칸은 서버가 채운다 — 폼에 남은 값은 보내지 않는다.
  const bound = snapshot.scene.characters.length ? sceneStyle(snapshot, w) : undefined;
  const occupied = bound ? sceneSlots(bound.slot, snapshot.scene.characters.length) : [];
  for (const [name, spec] of Object.entries(w.params)) {
    if (snapshot.ab && name === snapshot.axis || spec.type === 'image' || occupied.includes(name)) continue;
    const raw = snapshot.values[name];
    if (raw === '' || raw == null) continue;
    try { values[name] = castValue(spec, raw); }
    catch (error) { errors[name] = (error as Error).message; }
  }
  if (snapshot.ab) {
    try {
      const spec = w.params[snapshot.axis];
      if (!spec || spec.type === 'image') throw new Error('바꿀 것을 고르세요');
      if (occupied.includes(snapshot.axis)) throw new Error('캐릭터가 쓰는 LoKr 칸은 비교할 수 없습니다');
      arms = parseArms(snapshot.arms, spec);
    } catch (error) { errors.arms = (error as Error).message; }
  }
  if (snapshot.scene.characters.length && !bound) errors.submit = '이 모델에는 캐릭터를 넣을 수 없습니다 — 캐릭터를 빼거나 작풍의 모델을 고르세요';
  genForm.set({ errors, notice: '' });
  if (Object.keys(errors).length) return;
  genForm.set({ busy: true });
  try {
    // 업로드를 기다리는 동안 바뀐 프롬프트/축/세션이 요청에 섞이지 않는다.
    const params = { workflow: w.name, values,
      ...(snapshot.promptJob ? { prompt_job: snapshot.promptJob } : {}),
      ...(snapshot.sessionId ? { session_id: snapshot.sessionId } : {}),
      ...(snapshot.ab ? { axis: snapshot.axis, arms } : {}),
      ...(bound ? { characters: [...snapshot.scene.characters], style: bound.style } : {}),
      ...(snapshot.scene.world ? { world: snapshot.scene.world } : {}) };
    for (const [name, spec] of Object.entries(w.params)) {
      if (spec.type !== 'image') continue;
      const image = snapshot.images[name];
      if (image?.ref) { values[name] = image.ref; continue; }
      if (!image?.file) continue;
      const fd = new FormData(); fd.append('file', image.file);
      let ref: string;
      try { ref = (await api<{ ref: string }>('/inputs', { method: 'POST', body: fd })).ref; }
      catch (error) { genForm.set({ errors: { [name]: (error as Error).message } }); return; }
      values[name] = ref;
      if (genForm.getSnapshot().images[name] === image) genForm.setImage(name, { ...image, ref });
    }
    const job = await api<{ id: string }>('/jobs', { method: 'POST', body: { kind: snapshot.ab ? 'gen.ab' : 'gen.image', params } });
    genForm.set({ notice: `접수: ${job.id}` });
    return job;
  } catch (error) { genForm.set({ errors: { submit: (error as Error).message } }); }
  finally { genForm.set({ busy: false }); }
}
