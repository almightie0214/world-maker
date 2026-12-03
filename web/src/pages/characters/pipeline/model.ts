/** `GET /pipeline`의 줄과 그 줄에서 접수하는 조건. 화면은 이 값만 읽는다. */
export interface PipelineRun {
  job: string;
  state: string;
  through: string;
  slots?: Record<string, string> | null;
  world?: string | null;
  model: string | null;
  gpu: string | null;
  style?: string | null;
  step: string | null;
  stop: { at: string; reason: string; job: string | null } | null;
}
export interface Bake {
  run: string; job: string; round: number;
  model: string; gpu: string; verified: boolean; pass: boolean | null;
}
export interface PipelineRow {
  pack: string | null; name: string | null; token: string | null; version: string | null;
  character: string; stale: string[]; run: PipelineRun | null; bake: Bake | null; open_bake: string | null;
}
export interface World { id: string; name: string; genre: string; cast: Record<string, string> }
export interface Profile { models: string[]; gpus: string[]; default_model: string; default_gpu: string }
export type Params = Record<string, unknown>;
export type Tone = 'neutral' | 'info' | 'success' | 'warning' | 'error';

export const message = (error: unknown) => error instanceof Error ? error.message : String(error);
export const rowKey = (row: PipelineRow) => (row.pack ? `pack:${row.pack}` : `job:${row.run?.job ?? '?'}`);
export const openRun = (run: PipelineRun | null) => !!run && ['queued', 'running'].includes(run.state);
/** 열린 실행이나 학습이 있으면 그 팩의 접수를 끈다. */
export const locked = (row: PipelineRow) => openRun(row.run) || !!row.open_bake;
export const verdict = (bake: Bake) =>
  !bake.verified || bake.pass === null ? '판정 없음' : bake.pass ? '합격' : '불합격';

export const steps: Record<string, string> = {
  concept: '컨셉 만드는 중', canon: '설정 문서 만드는 중', coverage: '학습 계획표 만드는 중',
  items: '질문·답 만드는 중', eval: '시험 문항 만드는 중', audit: '전체 검사 중',
  repair: '검사에 걸린 질문·답 고치는 중', 'bake-wait': '학습 차례 대기', bake: '학습 중',
};

export function rowStatus(row: PipelineRow): { text: string; tone: Tone } {
  if (openRun(row.run)) {
    const run = row.run!;
    return { text: run.state === 'queued' ? '차례 대기' : steps[run.step ?? ''] || '진행 중', tone: 'info' };
  }
  if (row.open_bake) return { text: '학습 중', tone: 'info' };
  if (row.bake) {
    const bake = row.bake;
    return {
      text: `${verdict(bake)} (${bake.round}회차)`,
      tone: !bake.verified || bake.pass === null ? 'warning' : bake.pass ? 'success' : 'error',
    };
  }
  return row.character === 'ready'
    ? { text: '생성 끝 · 학습 전', tone: 'success' }
    : { text: '생성 미완', tone: 'neutral' };
}

/** 이어 가기는 팩이 없으면 같은 world 또는 slots을, 이전 실행이 있으면 그 through·model·gpu를 쓴다. */
export function continueParams(row: PipelineRow): Params {
  const run = row.run;
  const params: Params = row.pack ? { pack: row.pack }
    : run?.world ? { world: run.world } : { slots: run?.slots ?? {} };
  params.through = run?.through || 'character';
  if (run?.style) params.style = run.style;
  if (params.through === 'bake') Object.assign(params, { model: run?.model, gpu: run?.gpu });
  return params;
}

export function rowName(row: PipelineRow, worlds: World[]) {
  if (row.name) return row.name;
  const run = row.run;
  const world = run?.world
    ? worlds.find((item) => item.id === run.world)?.name || '지워진 세계'
    : [run?.slots?.genre, run?.slots?.world].filter(Boolean).join(' · ');
  return `새 캐릭터 · ${world || '세계 미지정'}`;
}

export function rowCast(row: PipelineRow, worlds: World[]) {
  if (!row.pack) return [];
  const pack = row.pack;
  return ['home', 'cameo'].flatMap((role) => worlds.filter((world) => world.cast[pack] === role)
    .map((world) => `${role === 'home' ? '소속' : '까메오'} · ${world.name}`));
}
