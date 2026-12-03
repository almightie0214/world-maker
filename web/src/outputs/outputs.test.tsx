import { StrictMode, type ReactNode } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { CoreProvider } from '../core';
import { Shell } from '../shell/Shell';
import { mockMatchMedia } from '../test/matchMedia';
import { genForm } from '../pages/media/generate/genForm';
import { OutputsProvider, OutputTile, OutputSelectionScope, OutputSelectionBar, canTrashOutput, outputItem, type OutputItem } from './index';
import { mockPopover } from './testPopover';
import { Compare } from './Compare';
import outputCSS from './outputs.css?raw';
import { applyAstryxStyles } from './testStyles';

let items: OutputItem[];
let publicItems: OutputItem[];
let role: string;
let fetcher: ReturnType<typeof vi.fn<(path: string, options?: RequestInit) => Promise<Response>>>;
let streams: ReadableStreamDefaultController<Uint8Array>[];
let media: ReturnType<typeof mockMatchMedia>;
let restorePopover: () => void;
let failTrash: boolean;
let failRestore: boolean;
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
const posts = (path: string) => fetcher.mock.calls.filter(([p, init]) => p === path && init?.method === 'POST');
const postedItems = (path: string) => JSON.parse(posts(path).at(-1)![1]!.body as string).items;
function fixture(name: string, index = 0): OutputItem {
  const out = { name, sha256: 'a'.repeat(64), bytes: 1024, remote: name, verified: true };
  return { out, job: { id: `job-${index}`, kind: 'gen.image', state: 'succeeded', outputs: [out],
    conditions: { workflow: 'txt2img', template_sha256: 'b'.repeat(64), values: { prompt: 'a cat', seed: index, steps: 20 } } } };
}
function List({ scope = 'gallery:all' }: { scope?: string }) {
  return <OutputSelectionScope scope={scope} items={items}>
    <div data-testid="list">{items.map(item => <OutputTile key={item.job.id} item={item} items={items} scope={scope} />)}</div>
    <OutputSelectionBar scope={scope} />
  </OutputSelectionScope>;
}
function wrapper({ children }: { children: ReactNode }) {
  return <StrictMode><Theme theme={neutralTheme} mode="light"><CoreProvider><OutputsProvider>{children}</OutputsProvider></CoreProvider></Theme></StrictMode>;
}
async function ready() { const mounted = render(<List />, { wrapper }); await screen.findByTestId('list'); return mounted; }
async function open(name = 'first.png') {
  fireEvent.click(screen.getByRole('button', { name: `${name} 크게 보기` }));
  return screen.findByRole('dialog', { name: '크게 보기' });
}
async function confirm() {
  const dialog = await screen.findByRole('dialog', { name: '휴지통으로 옮길까요?' });
  fireEvent.click(within(dialog).getByRole('button', { name: '휴지통으로' }));
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '휴지통으로 옮길까요?' })).not.toBeInTheDocument());
}
async function openComparison() {
  await ready();
  for (const tile of screen.getByTestId('list').children) {
    fireEvent.click(within(tile as HTMLElement).getByRole('button', { name: '비교' }));
  }
  fireEvent.click(screen.getByRole('button', { name: '보기' }));
  const dialog = await screen.findByRole('dialog', { name: '결과 비교' });
  await waitFor(() => expect(dialog.querySelectorAll('img[src]')).toHaveLength(items.length));
  return dialog;
}
function zoomStage(image: HTMLElement, width: number, height: number, left = 0, top = 0) {
  const stage = image.parentElement!;
  vi.spyOn(stage, 'getBoundingClientRect').mockReturnValue({ width, height, left, top, right: left + width, bottom: top + height, x: left, y: top, toJSON() {} });
  Object.defineProperty(stage, 'setPointerCapture', { value: vi.fn(), configurable: true });
  return stage;
}
function expectView(image: HTMLElement, k: number, x = 0, y = 0) {
  const match = image.style.transform.match(/^translate\(([-\d.e+]+)px, ([-\d.e+]+)px\) scale\(([-\d.e+]+)\)$/)!;
  expect(match).not.toBeNull();
  expect(Number(match[1])).toBeCloseTo(x, 8);
  expect(Number(match[2])).toBeCloseTo(y, 8);
  expect(Number(match[3])).toBeCloseTo(k, 8);
}
function pointer(stage: HTMLElement, type: 'down' | 'move' | 'up' | 'cancel', id: number, x: number, y: number) {
  // jsdom의 PointerEvent 지원 여부와 무관하게 좌표와 pointerId를 실제 DOM 구독에 전달한다.
  const event = new MouseEvent(`pointer${type}`, { bubbles: true, clientX: x, clientY: y });
  Object.defineProperty(event, 'pointerId', { value: id });
  fireEvent(stage, event);
}
function emit(value: object) {
  act(() => streams.at(-1)!.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(value)}\n\n`)));
}
beforeEach(() => {
  localStorage.clear(); localStorage.setItem('wm.token', 'test'); genForm.reset();
  history.replaceState(null, '', '/'); media = mockMatchMedia(false);
  items = [fixture('first.png'), fixture('second.png', 1)]; publicItems = [...items];
  role = 'user'; streams = []; failTrash = false; failRestore = false; restorePopover = mockPopover();
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => 'blob:output');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  vi.stubGlobal('fetch', fetcher = vi.fn(async (path, init) => {
    if (path === '/me') return json({ role });
    if (path === '/ui-build') return json({ ok: true });
    if (path === '/events') return new Response(new ReadableStream<Uint8Array>({ start(c) { streams.push(c); } }));
    if (path === '/jobs' || path.startsWith('/jobs?')) return json([]);
    if (/^\/jobs\/[^/]+$/.test(path)) {
      const id = decodeURIComponent(path.split('/')[2]);
      const item = items.find(item => item.job.id === id);
      return item ? json({ ...item.job, outputs: publicItems.filter(item => item.job.id === id).map(item => item.out) }) : json({ detail: '없음' }, 404);
    }
    if (/^\/jobs\/[^/]+\/(outputs|trash)\//.test(path) || path.startsWith('/inputs/')) {
      const response = new Response('media');
      // Node Response and jsdom FormData use different Blob implementations.
      response.blob = async () => new Blob(['media']);
      return response;
    }
    if (path === '/outputs/trash' || path === '/outputs/restore') {
      if (path === '/outputs/trash' ? failTrash : failRestore) return json({ detail: '요청 실패' }, 500);
      const refs = JSON.parse(init!.body as string).items;
      const matches = (item: OutputItem) => refs.some((ref: { job: string; name: string }) => ref.job === item.job.id && ref.name === item.out.name);
      publicItems = path === '/outputs/trash' ? publicItems.filter(item => !matches(item)) : [...publicItems, ...items.filter(matches)];
      return json(path === '/outputs/trash' ? { trashed: refs.length } : { restored: refs.length });
    }
    if (path === '/workflows') return json([{ name: 'i2v', params: { image: { type: 'image' }, prompt: { type: 'text' } } }]);
    if (path === '/loras') return json([]);
    if (path === '/models') return json({ bundles: {} });
    if (path === '/inputs') return json({ ref: 'input:uploaded' });
    throw new Error(`예상하지 못한 요청: ${path}`);
  }));
});
afterEach(() => { cleanup(); restorePopover(); media.restore(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('칸에는 미디어와 덧칠 동작만 있고 영상은 첫 장면과 ▶만 보인다', async () => {
  items[1] = fixture('second.mp4', 1); publicItems = [...items];
  await ready();
  const list = screen.getByTestId('list');
  expect(within(list).queryByRole('button', { name: /삭제|휴지통/ })).not.toBeInTheDocument();
  expect(list.querySelector('video')).toHaveAttribute('preload', 'metadata');
  expect(list.querySelector('video')).not.toHaveAttribute('controls');
  expect(list.querySelector('video')).not.toHaveAttribute('autoplay');
  expect(within(list).getByText('▶')).toBeInTheDocument();
  for (const name of ['first.png', 'second.mp4']) {
    expect(within(list).getByRole('button', { name: name + ' 크게 보기' })).toBeInTheDocument();
    expect(within(list).getByRole('checkbox', { name: name + ' 고르기' })).toBeInTheDocument();
  }
  expect(within(list.children[0] as HTMLElement).getByRole('button', { name: '비교' })).toBeInTheDocument();
  expect(within(list.children[1] as HTMLElement).queryByRole('button', { name: '비교' })).not.toBeInTheDocument();
  expect(within(list).queryByRole('button', { name: '영상으로' })).not.toBeInTheDocument();
  expect(within(list).getByRole('button', { name: 'first.png 크게 보기' })).toContainElement(within(list).getByRole('img', { name: 'first.png' }));
  expect(within(list).getByRole('button', { name: 'second.mp4 크게 보기' })).toContainElement(list.querySelector('video'));
});

it.each(['일반 생성', 'A/B 고정 입력', 'A/B 입력 축'])('크게 보기의 접힌 파일 정보·조건 격자·입력 그림·레퍼런스·다운로드가 같은 결과를 설명한다 (%s)', async mode => {
  const inputHash = (mode === '일반 생성' ? 'c' : mode === 'A/B 고정 입력' ? 'd' : 'e').repeat(64);
  const inputRef = `input:${inputHash}`, otherInputRef = `input:${'f'.repeat(64)}`;
  const referenceRef = `input:${'b'.repeat(64)}`;
  items[0].job.updated_at = '2026-11-17T12:30:00Z';
  const conditions = items[0].job.conditions!;
  conditions.references = [{ ref: referenceRef, aspects: ['identity', 'style'] }];
  // gen._admit의 공개 조건: 입력 그림은 값에만 있고 file_params/files에는 LoKr만 있다.
  conditions.values = { ...conditions.values, image: inputRef, lora: 'adapter.safetensors', note: 'input:starting-image.png' };
  conditions.file_params = ['lora'];
  conditions.files = { 'adapter.safetensors': 'd'.repeat(64) };
  if (mode !== '일반 생성') {
    items[0].job.kind = 'gen.ab';
    conditions.axis = mode === 'A/B 고정 입력' ? 'steps' : 'image';
    conditions.arms = mode === 'A/B 고정 입력' ? [20, 30] : [inputRef, otherInputRef];
    conditions.fixed = Object.fromEntries(Object.entries(conditions.values).filter(([key]) => key !== conditions.axis));
    delete conditions.values;
    Object.assign(items[0].out, { arm: 0, axis: conditions.axis, value: conditions.arms[0] });
  }
  items[0].job.result = { inputs_verified: false };
  await ready();
  const time = screen.getByTestId('list').querySelector('time')!;
  expect(time).toHaveAttribute('datetime', items[0].job.updated_at);
  const viewer = await open();
  expect(within(viewer).getByRole('heading', { level: 3, name: 'first.png' })).toBeInTheDocument();
  const files = within(viewer).getByRole('button', { name: '파일 정보 · 원격 대조 OK' });
  expect(files).toHaveAttribute('aria-expanded', 'false');
  expect(within(viewer).queryByText('sha256')).not.toBeInTheDocument();
  fireEvent.click(files);
  expect(files).toHaveAttribute('aria-expanded', 'true');
  expect(within(viewer).getByText(items[0].out.sha256!)).toBeInTheDocument();
  expect(within(viewer).getByText(`${items[0].job.kind} · job-0`)).toBeInTheDocument();
  if (mode !== '일반 생성') expect(within(viewer).getByText(`A/B · ${items[0].out.axis}: ${items[0].out.value}`)).toBeInTheDocument();
  expect(within(viewer).getByText('입력 검증 안 됨 (그래프 직접 지정)')).toBeInTheDocument();
  const conditionGrid = within(viewer).getByRole('region', { name: '결과 조건' });
  expect(within(conditionGrid).getByText('seed').parentElement).toHaveTextContent('0');
  expect(within(conditionGrid).queryByText('prompt')).not.toBeInTheDocument();
  expect(within(conditionGrid).queryByText('a cat')).not.toBeInTheDocument();
  expect(within(viewer).getByRole('region', { name: '프롬프트' })).toHaveTextContent('a cat');
  expect(within(conditionGrid).getByText(inputRef)).toBeInTheDocument();
  expect(await within(conditionGrid).findByRole('img', { name: `입력 그림 ${inputRef}` })).toHaveAttribute('src', 'blob:output');
  expect(fetcher.mock.calls.some(([path]) => path === `/inputs/${inputHash}`)).toBe(true);
  expect(within(conditionGrid).getByText('adapter.safetensors @dddddddddddd')).toBeInTheDocument();
  expect(within(conditionGrid).getByText('input:starting-image.png')).toBeInTheDocument();
  expect(within(conditionGrid).getAllByRole('img')).toHaveLength(1);
  expect(fetcher.mock.calls.some(([path]) => path === `/inputs/${'f'.repeat(64)}` || path === '/inputs/starting-image.png')).toBe(false);
  expect(within(viewer).getByRole('region', { name: '레퍼런스 기록' })).toHaveTextContent('인물 동일성 · 화풍');
  expect(within(viewer).getByRole('img', { name: '레퍼런스 1' })).toBeInTheDocument();
  await userEvent.hover(within(viewer).getByText(`${'b'.repeat(12)}…`));
  expect(await screen.findByRole('tooltip')).toHaveTextContent(referenceRef);
  const download = await within(viewer).findByRole('link', { name: '다운로드' });
  expect(download).toHaveAttribute('href', 'blob:output');
  expect(download).toHaveAttribute('download', 'job-0-first.png');
});

it('미리보기 실패는 칸과 크게 보기에서 알리고 조건 없는 결과도 설명한다', async () => {
  items = [fixture('unavailable.png', 901)]; publicItems = [...items];
  delete items[0].job.conditions;
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, init) => path.includes('/outputs/unavailable.png') ? Promise.resolve(json({ detail: '미디어 없음' }, 500)) : original(path, init));
  await ready();
  expect(await within(screen.getByTestId('list')).findByRole('alert')).toHaveTextContent('미리보기 실패: 미디어 없음');
  const viewer = await open('unavailable.png');
  expect(await within(viewer).findByRole('alert')).toHaveTextContent('미리보기 실패: 미디어 없음');
  expect(within(viewer).getByText(/조건을 알 수 없습니다/)).toBeInTheDocument();
  expect(within(viewer).queryByRole('region', { name: '결과 조건' })).not.toBeInTheDocument();
  expect(within(viewer).getByRole('button', { name: '복사' })).toHaveAttribute('aria-disabled', 'true');
});

it('고르면 목록 그대로: 목록 DOM·순서·개수는 같고 막대는 목록 밖 양 끝에 있다', async () => {
  await ready();
  const list = screen.getByTestId('list');
  await waitFor(() => expect(list.querySelectorAll('img[src]')).toHaveLength(2));
  const children = [...list.children];
  fireEvent.click(screen.getByRole('checkbox', { name: 'first.png 고르기' }));
  const bar = screen.getByRole('region', { name: '고른 항목' });
  expect([...list.children]).toEqual(children);
  expect(list.contains(bar)).toBe(false); expect(bar.parentElement).toBe(document.body);
  expect(within(bar).getByText('1개 고름 ·')).toBeVisible();
  expect(bar.firstElementChild).toContainElement(within(bar).getByRole('button', { name: '고르기 해제' }));
  expect(bar.lastElementChild).toContainElement(within(bar).getByRole('button', { name: '휴지통으로' }));
});

it.each([false, true])('크게 보기의 위험 동작은 별도 끝 칸이고 권한이 없어도 안전한 동작이 그 칸을 채우지 않는다 (휴대폰=%s)', async mobile => {
  media.setMobile(mobile);
  await ready();
  let viewer = await open();
  const danger = within(viewer).getByRole('button', { name: '휴지통으로' });
  const end = danger.parentElement!, actions = end.parentElement!;
  const stylesheet = applyAstryxStyles([actions, end]);
  try {
    expect(actions.lastElementChild).toBe(end);
    expect(getComputedStyle(actions).display).toBe('flex');
    expect(getComputedStyle(actions).justifyContent).toBe('space-between');
    expect(getComputedStyle(end).minHeight).toBe('44px');
    expect(end).not.toContainElement(within(viewer).getByRole('button', { name: '영상으로' }));
    cleanup();
    role = 'runtime'; await ready(); viewer = await open();
    const safe = within(viewer).getByRole('button', { name: '영상으로' }).parentElement!;
    const emptyEnd = safe.parentElement!.lastElementChild!;
    expect(emptyEnd).not.toBe(safe);
    expect(emptyEnd).toBeEmptyDOMElement();
    expect(getComputedStyle(emptyEnd).minHeight).toBe('44px');
  } finally { stylesheet.remove(); }
});

it('확인 뒤 휴지통: 취소는 요청이 없고 명시적 확인은 고른 항목을 한 번만 보낸다', async () => {
  await ready();
  fireEvent.click(screen.getByRole('checkbox', { name: 'first.png 고르기' }));
  fireEvent.click(screen.getByRole('button', { name: '휴지통으로' }));
  const dialog = screen.getByRole('dialog', { name: '휴지통으로 옮길까요?' });
  expect(within(dialog).getByRole('button', { name: '취소' })).toHaveFocus();
  expect(posts('/outputs/trash')).toHaveLength(0);
  fireEvent.click(within(dialog).getByRole('button', { name: '취소' }));
  expect(posts('/outputs/trash')).toHaveLength(0);
  await waitFor(() => expect(screen.getByRole('button', { name: '휴지통으로' })).not.toHaveAttribute('aria-disabled', 'true'));
  fireEvent.click(screen.getByRole('button', { name: '휴지통으로' }));
  await confirm();
  expect(posts('/outputs/trash')).toHaveLength(1);
  expect(postedItems('/outputs/trash')).toEqual([outputItem(items[0])]);
  expect(screen.queryByRole('region', { name: '고른 항목' })).not.toBeInTheDocument();
});

it('되돌리기: 같은 항목을 복원 요청으로 한 번만 보낸다', async () => {
  await ready(); fireEvent.click(screen.getByRole('checkbox', { name: 'first.png 고르기' }));
  fireEvent.click(screen.getByRole('button', { name: '휴지통으로' })); await confirm();
  const undo = await screen.findByRole('button', { name: '되돌리기' });
  act(() => { fireEvent.click(undo); fireEvent.click(undo); });
  await waitFor(() => expect(posts('/outputs/restore')).toHaveLength(1));
  expect(postedItems('/outputs/restore')).toEqual(postedItems('/outputs/trash'));
});

it('크게 보기에서 지우면 다음 항목: 다음을 보이고 마지막을 지우면 닫는다', async () => {
  await ready(); const viewer = await open();
  fireEvent.click(within(viewer).getByRole('button', { name: '휴지통으로' })); await confirm();
  expect(within(viewer).getByRole('heading', { name: 'second.png' })).toBeVisible();
  fireEvent.click(within(viewer).getByRole('button', { name: '휴지통으로' })); await confirm();
  expect(screen.queryByRole('dialog', { name: '크게 보기' })).not.toBeInTheDocument();
});

it('다음 항목을 보여 주는 모달 안에서 되돌리기를 누르면 지운 같은 항목을 한 번 복원한다', async () => {
  await ready(); const viewer = await open();
  fireEvent.click(within(viewer).getByRole('button', { name: '휴지통으로' })); await confirm();
  expect(within(viewer).getByRole('heading', { name: 'second.png' })).toBeInTheDocument();
  const undo = await within(viewer).findByRole('button', { name: '되돌리기' });
  act(() => { fireEvent.click(undo); fireEvent.click(undo); });
  await waitFor(() => expect(posts('/outputs/restore')).toHaveLength(1));
  expect(postedItems('/outputs/restore')).toEqual([outputItem(items[0])]);
  expect(within(viewer).getByRole('heading', { name: 'second.png' })).toBeInTheDocument();
});

it('영상은 비교 없음: 크게 보기는 재생하며 닫을 때 멈춘다', async () => {
  items = [fixture('clip.mp4')]; publicItems = [...items];
  await ready(); const viewer = await open('clip.mp4');
  expect(within(viewer).queryByRole('button', { name: '비교에 추가' })).not.toBeInTheDocument();
  expect(within(viewer).queryByRole('button', { name: '영상으로' })).not.toBeInTheDocument();
  const video = viewer.querySelector('video')!;
  expect(video).toHaveAttribute('controls'); expect(video).toHaveAttribute('autoplay'); expect(video).toHaveAttribute('playsinline');
  Object.defineProperties(video, { videoWidth: { value: 1536 }, videoHeight: { value: 864 } });
  fireEvent.loadedMetadata(video);
  expect(within(viewer).getByText('1536×864')).toBeInTheDocument();
  const calls = vi.mocked(HTMLMediaElement.prototype.pause).mock.calls.length;
  fireEvent.click(within(viewer).getByRole('button', { name: '닫기' }));
  expect(vi.mocked(HTMLMediaElement.prototype.pause).mock.calls.length).toBeGreaterThan(calls);
});

it('이전/다음과 화살표는 그림·영상을 함께 넘기고 중첩 확인의 Escape는 뷰어를 닫지 않는다', async () => {
  const user = userEvent.setup(); items[1] = fixture('clip.webm', 1); publicItems = [...items];
  await ready(); const viewer = await open();
  await user.keyboard('{ArrowRight}'); expect(within(viewer).getByRole('heading', { name: 'clip.webm' })).toBeInTheDocument();
  fireEvent.click(within(viewer).getByRole('button', { name: '이전' }));
  expect(within(viewer).getByRole('heading', { name: 'first.png' })).toBeInTheDocument();
  fireEvent.click(within(viewer).getByRole('button', { name: '휴지통으로' }));
  await user.keyboard('{ArrowRight}{Escape}');
  expect(screen.queryByRole('dialog', { name: '휴지통으로 옮길까요?' })).not.toBeInTheDocument();
  expect(within(viewer).getByRole('heading', { name: 'first.png' })).toBeInTheDocument();
  expect(posts('/outputs/trash')).toHaveLength(0);
});

it.each([false, true])('크게 보기는 같은 테마의 어두운 모드이고 정보 버튼과 i 키로 정보만 숨긴다 (휴대폰=%s)', async mobile => {
  media.setMobile(mobile);
  const user = userEvent.setup();
  await ready(); const viewer = await open();
  expect(viewer.closest('[data-theme]')).toHaveAttribute('data-theme', 'dark');
  expect(viewer.closest('[data-astryx-theme]')).toHaveAttribute('data-astryx-theme', 'neutral');
  expect(document.documentElement).toHaveAttribute('data-theme', 'light');
  let toggle = within(viewer).getByRole('button', { name: '정보' });
  expect(toggle).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-pressed', 'false');
  expect(within(viewer).queryByRole('complementary', { name: '결과 정보' })).not.toBeInTheDocument();
  expect(within(viewer).getByRole('img', { name: 'first.png' })).toBeInTheDocument();
  await user.keyboard('i');
  expect(toggle).toHaveAttribute('aria-pressed', 'true');
  expect(within(viewer).getByRole('complementary', { name: '결과 정보' })).toBeInTheDocument();
  // 재생 중인 영상·그림을 바꾸지 않고 정보 칸만 켜고 끈다.
  fireEvent.click(within(viewer).getByRole('button', { name: '다음' }));
  toggle = within(viewer).getByRole('button', { name: '정보' });
  toggle.focus();
  await user.keyboard('i');
  expect(toggle).toHaveAttribute('aria-pressed', 'false');
  expect(within(viewer).getByRole('heading', { name: 'second.png' })).toBeInTheDocument();
  for (const name of ['다운로드', '비교에 추가', '조건 복제', '영상으로', '휴지통으로', '정보', '닫기']) {
    const control = within(viewer).getByRole(name === '다운로드' ? 'link' : 'button', { name });
    expect(control.querySelector('svg')).not.toBeNull();
    if (mobile) expect(control.textContent).toBe('');
  }
});

it('프롬프트 복사는 원문을 보내고 거부되면 열린 뷰어 안에 실패를 알린다', async () => {
  const user = userEvent.setup();
  const prompt = '첫 줄\n  들여 쓴 둘째 줄';
  items[0].job.conditions!.values!.prompt = prompt;
  await ready(); const viewer = await open();
  await user.click(within(viewer).getByRole('button', { name: '복사' }));
  expect(await navigator.clipboard.readText()).toBe(prompt);
  vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValueOnce(new Error('권한 없음'));
  await user.click(within(viewer).getByRole('button', { name: '복사' }));
  expect(await within(viewer).findByText('프롬프트 복사 실패', { selector: '[data-type] *' })).toBeVisible();
  expect(viewer).toBeInTheDocument();
});

it('정보 칸 입력은 화살표와 i 키를 소유하고 Esc는 크게 보기를 닫는다', async () => {
  const user = userEvent.setup();
  await ready(); const viewer = await open();
  const info = within(viewer).getByRole('complementary', { name: '결과 정보' });
  // 현재 정보는 읽기 전용이다. 입력이 생겨도 뷰어 단축키가 가로채지 않는 경계를 검증한다.
  const input = document.createElement('textarea'); info.append(input); input.focus();
  for (const key of ['{ArrowRight}', '{ArrowLeft}']) {
    await user.keyboard(key);
    expect(within(viewer).getByRole('heading', { name: 'first.png' })).toBeInTheDocument();
    expect(input).toHaveFocus();
  }
  await user.keyboard('i');
  expect(input.value).toBe('i');
  expect(within(viewer).getByRole('heading', { name: 'first.png' })).toBeInTheDocument();
  expect(within(viewer).getByRole('button', { name: '정보' })).toHaveAttribute('aria-pressed', 'true');
  input.remove();
  within(viewer).getByRole('button', { name: '정보' }).focus();
  await user.keyboard('{ArrowRight}');
  expect(within(viewer).getByRole('heading', { name: 'second.png' })).toBeInTheDocument();
  await user.keyboard('{ArrowLeft}');
  expect(within(viewer).getByRole('heading', { name: 'first.png' })).toBeInTheDocument();
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('dialog', { name: '크게 보기' })).not.toBeInTheDocument();
});

it('정보 안에서 i로 숨긴 뒤에도 키보드 초점과 넘기기·정보 복원이 이어진다', async () => {
  const user = userEvent.setup();
  await ready(); const viewer = await open();
  within(viewer).getByRole('button', { name: '복사' }).focus();
  await user.keyboard('i');
  expect(within(viewer).queryByRole('complementary', { name: '결과 정보' })).not.toBeInTheDocument();
  expect(viewer).toContainElement(document.activeElement as HTMLElement);
  await user.keyboard('{ArrowRight}');
  expect(within(viewer).getByRole('heading', { name: 'second.png' })).toBeInTheDocument();
  await user.keyboard('i');
  expect(within(viewer).getByRole('complementary', { name: '결과 정보' })).toBeInTheDocument();
});

it('그림 크기는 로드한 원본에서 읽고 확대 안내는 실제 확대와 항목 교체를 따른다', async () => {
  await ready(); const viewer = await open();
  const image = within(viewer).getByRole('img', { name: 'first.png' });
  await waitFor(() => expect(image).toHaveAttribute('src', 'blob:output'));
  Object.defineProperties(image, { naturalWidth: { value: 864 }, naturalHeight: { value: 1536 } });
  fireEvent.load(image);
  expect(within(viewer).getByText('864×1536')).toBeInTheDocument();
  expect(within(viewer).getByText('전체가 보이게 맞춤 · 휠·두 번 눌러 확대 · ←/→ 넘기기')).toBeInTheDocument();
  const stage = zoomStage(image, 200, 200);
  fireEvent.doubleClick(stage, { clientX: 100, clientY: 100 });
  expect(within(viewer).getByText('250% · 두 번 눌러 원래대로')).toBeInTheDocument();
  fireEvent.click(within(viewer).getByRole('button', { name: '다음' }));
  expect(within(viewer).queryByText('864×1536')).not.toBeInTheDocument();
  expect(within(viewer).getByText('전체가 보이게 맞춤 · 휠·두 번 눌러 확대 · ←/→ 넘기기')).toBeInTheDocument();
});

it('휴지통 실패는 확인 창과 선택을 유지하고 재시도하며 되돌리기 실패는 알린다', async () => {
  await ready(); failTrash = true;
  fireEvent.click(screen.getByRole('checkbox', { name: 'first.png 고르기' })); fireEvent.click(screen.getByRole('button', { name: '휴지통으로' }));
  const dialog = screen.getByRole('dialog', { name: '휴지통으로 옮길까요?' });
  fireEvent.click(within(dialog).getByRole('button', { name: '휴지통으로' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('요청 실패');
  expect(screen.getByRole('checkbox', { name: 'first.png 고르기' })).toBeChecked();
  failTrash = false; await confirm(); failRestore = true;
  fireEvent.click(await screen.findByRole('button', { name: '되돌리기' }));
  // 공유 live region의 선행 안내가 아니라 화면에 렌더된 오류 알림을 기다린다.
  const failure = await screen.findByText('되돌리기 실패: 요청 실패', { selector: '[data-type="error"] *' });
  expect(failure).toBeVisible();
  expect(failure.closest('[data-type]')).toHaveAttribute('data-type', 'error');
});

it('다른 사람의 삭제는 job·hello·resync 이벤트의 공개 outputs와 대조해 뷰어·비교함에서 뺀다', async () => {
  await ready(); const list = screen.getByTestId('list');
  fireEvent.click(within(list.children[0] as HTMLElement).getByRole('button', { name: '비교' }));
  fireEvent.click(within(list.children[1] as HTMLElement).getByRole('button', { name: '비교' }));
  await open(); publicItems = [items[1]]; emit({ type: 'job', id: items[0].job.id });
  await waitFor(() => expect(within(screen.getByRole('dialog', { name: '크게 보기' })).getByRole('heading', { name: 'second.png' })).toBeInTheDocument());
  expect(within(screen.getByRole('complementary', { name: '비교함' })).getByText('비교 1/6')).toBeInTheDocument();
  publicItems = []; emit({ type: 'resync' });
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '크게 보기' })).not.toBeInTheDocument());
  expect(screen.queryByRole('complementary', { name: '비교함' })).not.toBeInTheDocument();
});

it('다른 작업의 연속 삭제 이벤트는 지연된 읽기 뒤에도 뷰어·비교함에 모두 반영한다', async () => {
  items = [fixture('first.png'), fixture('second.png', 1), fixture('third.png', 2)];
  publicItems = [...items];
  await ready();
  for (const tile of screen.getByTestId('list').children) {
    fireEvent.click(within(tile as HTMLElement).getByRole('button', { name: '비교' }));
  }
  fireEvent.click(screen.getByRole('button', { name: '보기' }));
  const comparison = await screen.findByRole('dialog', { name: '결과 비교' });
  fireEvent.click(within(comparison).getByRole('button', { name: 'first.png 크게 보기' }));
  const viewer = await screen.findByRole('dialog', { name: '크게 보기' });
  const original = fetcher.getMockImplementation()!;
  let resolve!: (response: Response) => void;
  const delayed = new Promise<Response>(yes => { resolve = yes; });
  let holdFirst = true;
  fetcher.mockImplementation((path, init) => {
    if (path === '/jobs/job-0' && holdFirst) { holdFirst = false; return delayed; }
    return original(path, init);
  });
  const previousReads = fetcher.mock.calls.filter(([path]) => path === '/jobs/job-0').length;
  emit({ type: 'job', id: items[0].job.id });
  await waitFor(() => expect(fetcher.mock.calls.filter(([path]) => path === '/jobs/job-0')).toHaveLength(previousReads + 1));
  publicItems = [items[0]];
  emit({ type: 'job', id: items[1].job.id });
  emit({ type: 'job', id: items[2].job.id });
  await act(async () => resolve(json(items[0].job)));
  await waitFor(() => expect(JSON.parse(localStorage.getItem('wm.compare')!)).toEqual([outputItem(items[0])]));
  expect(within(comparison).getAllByRole('img')).toHaveLength(1);
  expect(within(viewer).getByText('1 / 1')).toBeInTheDocument();
  expect(within(viewer).getByRole('button', { name: '다음' })).toHaveAttribute('aria-disabled', 'true');
});

it('비교함은 그림만 최대 6개이고 다른 값은 강조하며 변수가 두 개 이상 다르면 알린다', async () => {
  items = Array.from({ length: 7 }, (_, i) => fixture(`${i}.png`, i)); publicItems = [...items];
  items[1].job.conditions!.values!.steps = 21;
  await ready(); const list = screen.getByTestId('list');
  for (const tile of list.children) fireEvent.click(within(tile as HTMLElement).getByRole('button', { name: '비교' }));
  expect(within(screen.getByRole('complementary', { name: '비교함' })).getByText('비교 6/6')).toBeInTheDocument();
  expect(screen.getAllByText('비교는 6개까지입니다').length).toBeGreaterThan(0);
  fireEvent.click(screen.getByRole('button', { name: '보기' }));
  const compare = await screen.findByRole('dialog', { name: '결과 비교' });
  expect(within(compare).getByText(/변수 2개가 다릅니다 \(seed, steps\)/)).toBeInTheDocument();
  const table = within(compare).getByRole('table', { name: '비교 조건' });
  const steps = within(table).getByRole('rowheader', { name: 'steps' }).parentElement!;
  expect(steps).toHaveStyle({ fontWeight: 'bold', background: 'var(--color-accent-muted)' });
  expect(within(steps).getAllByRole('cell')).toHaveLength(6);
  expect(within(table).getByRole('rowheader', { name: 'prompt' }).parentElement!.style.fontWeight).toBe('');
  const toggle = within(compare).getByRole('button', { name: '조건 (4개 중 2개 다름)' });
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  expect(within(compare).queryByRole('table', { name: '비교 조건' })).not.toBeInTheDocument();
  fireEvent.click(toggle);
  expect(within(compare).getByRole('table', { name: '비교 조건' })).toBeInTheDocument();
  expect(localStorage.getItem('wm.compare')).toContain('0.png');
});

it.each([false, true])('긴 비교 내용은 제한된 Dialog 안의 세로 스크롤 영역에 모두 남는다 (휴대폰=%s)', async mobile => {
  media.setMobile(mobile);
  items = Array.from({ length: 6 }, (_, i) => fixture(`${i}.png`, i)); publicItems = [...items];
  for (const item of items) Object.assign(item.job.conditions!.values!,
    Object.fromEntries(Array.from({ length: 60 }, (_, i) => [`조건-${i}`, '긴 비교 조건 '.repeat(10)])));
  render(<Compare items={items} onClose={vi.fn()} onRemove={vi.fn()} />, { wrapper });
  const dialog = await screen.findByRole('dialog', { name: '결과 비교' });
  const content = within(dialog).getByRole('heading', { name: '결과 비교' }).closest('section')!;
  // jsdom은 상자 크기·스크롤 이동을 실측하지 않는다. 실제 CSS의 스크롤 경계 연결을 검사한다.
  const stylesheet = applyAstryxStyles([content]);
  try {
    const css = getComputedStyle(content);
    expect(css.display).toBe('flex');
    expect(css.flexDirection).toBe('column');
    expect(css.overflow).toBe('auto');
    expect(css.minHeight).toBe('0px');
    expect(css.maxHeight).toBe('calc(100dvh - 96px)');
    expect(within(content).getAllByRole('button', { name: /크게 보기$/ })).toHaveLength(6);
    const table = within(content).getByRole('table', { name: '비교 조건' });
    expect(within(table).getByRole('rowheader', { name: '조건-59' })).toBeInTheDocument();
    expect(within(table).getAllByRole('row')).toHaveLength(65);
  } finally { stylesheet.remove(); }
});

it('비교 확대·이동은 크기가 다른 모든 무대에 같은 배율과 상대 위치를 적용하고 초기화한다', async () => {
  const dialog = await openComparison();
  const images = within(dialog).getAllByRole('img');
  const first = zoomStage(images[0], 200, 100, 20, 30), second = zoomStage(images[1], 400, 300, 300, 50);
  const stylesheet = document.createElement('style');
  stylesheet.textContent = outputCSS; document.head.append(stylesheet);
  try {
    for (const stage of [first, second]) {
      const frame = stage.parentElement!;
      expect(getComputedStyle(frame).position).toBe('relative');
      expect(getComputedStyle(frame).aspectRatio).toBe('1');
      expect(getComputedStyle(frame).overflow).toBe('hidden');
      expect(getComputedStyle(stage).position).toBe('absolute');
      expect(getComputedStyle(stage).height).toBe('100%');
      expect(getComputedStyle(stage).overflow).toBe('hidden');
    }
  } finally { stylesheet.remove(); }
  fireEvent.wheel(first, { deltaY: -1, clientX: 120, clientY: 80 });
  for (const image of images) expectView(image, 1.25, 0, 0);
  pointer(first, 'down', 1, 120, 80); pointer(first, 'move', 1, 130, 85); pointer(first, 'up', 1, 130, 85);
  expectView(images[0], 1.25, 10, 5);
  expectView(images[1], 1.25, 20, 15);
  // 다른 칸에서도 바로 이어서 조작한다. 처음 설치한 구독의 낡은 값을 쓰면 실패한다.
  fireEvent.wheel(second, { deltaY: -1, clientX: 500, clientY: 200 });
  expectView(images[0], 1.5625, 12.5, 6.25);
  expectView(images[1], 1.5625, 25, 18.75);
  fireEvent.click(within(dialog).getByRole('button', { name: '확대 초기화' }));
  for (const image of images) expectView(image, 1, 0, 0);
  fireEvent.wheel(second, { deltaY: -1, clientX: 500, clientY: 200 });
  for (const image of images) expectView(image, 1.25, 0, 0);
});

it('비교 핀치는 경계 근처에서 배율과 중심 이동을 함께 반영하고 두 번 누르기도 동기화한다', async () => {
  const dialog = await openComparison(), images = within(dialog).getAllByRole('img');
  const first = zoomStage(images[0], 200, 200); zoomStage(images[1], 400, 400);
  fireEvent.doubleClick(first, { clientX: 100, clientY: 100 });
  for (const image of images) expectView(image, 2.5, 0, 0);
  pointer(first, 'down', 1, 100, 100); pointer(first, 'move', 1, 200, 100); pointer(first, 'up', 1, 200, 100);
  expectView(images[0], 2.5, 100, 0);
  pointer(first, 'down', 1, 0, 100); pointer(first, 'down', 2, 200, 100);
  pointer(first, 'move', 2, 120, 100);
  // 100px × 0.6 - 40px = 20px. 확대만 먼저 제한하면 10px이 되어 잘못된다.
  expectView(images[0], 1.5, 20, 0);
  expectView(images[1], 1.5, 40, 0);
  pointer(first, 'cancel', 1, 0, 100); pointer(first, 'up', 2, 120, 100);
  pointer(first, 'move', 1, 50, 50);
  expectView(images[0], 1.5, 20, 0);
  fireEvent.doubleClick(first, { clientX: 100, clientY: 100 });
  for (const image of images) expectView(image, 1, 0, 0);
});

it('비교 그림은 크게 보기를 열지 않고 각 칸의 크게 보기 버튼만 해당 항목을 연다', async () => {
  const dialog = await openComparison();
  const image = within(dialog).getByRole('img', { name: 'second.png' });
  const stage = zoomStage(image, 200, 200);
  fireEvent.click(image); fireEvent.doubleClick(stage, { clientX: 100, clientY: 100 });
  expect(screen.queryByRole('dialog', { name: '크게 보기' })).not.toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('button', { name: 'second.png 크게 보기' }));
  const viewer = await screen.findByRole('dialog', { name: '크게 보기' });
  expect(within(viewer).getByRole('heading', { name: 'second.png' })).toBeInTheDocument();
  expectView(within(viewer).getByRole('img', { name: 'second.png' }), 1, 0, 0);
});

it('비교 칸을 빼거나 비교 창을 다시 열면 남은 그림은 1배에서 시작한다', async () => {
  const dialog = await openComparison();
  const image = within(dialog).getByRole('img', { name: 'second.png' });
  const stage = zoomStage(image, 200, 200);
  fireEvent.doubleClick(stage, { clientX: 100, clientY: 100 });
  expectView(image, 2.5, 0, 0);
  fireEvent.click(within(dialog).getAllByRole('button', { name: '비교에서 빼기' })[0]);
  expect(within(dialog).getAllByRole('img')).toHaveLength(1);
  expectView(image, 1, 0, 0);
  fireEvent.doubleClick(stage, { clientX: 100, clientY: 100 });
  expectView(image, 2.5, 0, 0);
  fireEvent.click(within(dialog).getByRole('button', { name: '비교 닫기' }));
  fireEvent.click(screen.getByRole('button', { name: '보기' }));
  const reopened = await screen.findByRole('dialog', { name: '결과 비교' });
  expectView(within(reopened).getByRole('img', { name: 'second.png' }), 1, 0, 0);
});

it('크게 보기의 비제어 확대·이동은 1~8배 경계를 지키고 항목 교체 때 초기화한다', async () => {
  await ready(); const viewer = await open();
  const image = within(viewer).getByRole('img', { name: 'first.png' });
  await waitFor(() => expect(image).toHaveAttribute('src', 'blob:output'));
  const stage = zoomStage(image, 200, 200);
  fireEvent.wheel(stage, { deltaY: -1, clientX: 100, clientY: 100 });
  pointer(stage, 'down', 1, 100, 100); pointer(stage, 'move', 1, 110, 90); pointer(stage, 'up', 1, 110, 90);
  expectView(image, 1.25, 10, -10);
  for (let i = 0; i < 20; i++) fireEvent.wheel(stage, { deltaY: -1, clientX: 100, clientY: 100 });
  expect(image.style.transform).toContain('scale(8)');
  for (let i = 0; i < 20; i++) fireEvent.wheel(stage, { deltaY: 1, clientX: 100, clientY: 100 });
  expectView(image, 1, 0, 0);
  fireEvent.doubleClick(stage, { clientX: 100, clientY: 100 });
  expectView(image, 2.5, 0, 0);
  fireEvent.click(within(viewer).getByRole('button', { name: '다음' }));
  expectView(within(viewer).getByRole('img', { name: 'second.png' }), 1, 0, 0);
  // 해제된 구독은 분리된 옛 무대의 이벤트를 더 이상 처리하지 않는다.
  fireEvent.doubleClick(stage, { clientX: 100, clientY: 100 });
  expectView(image, 2.5, 0, 0);
});

it('서버와 같은 끝난 생성 작업 자격을 적용하고 runtime 역할에는 변경을 숨긴다', async () => {
  for (const state of ['succeeded', 'failed', 'cancelled']) for (const kind of ['gen.image', 'gen.ab']) {
    expect(canTrashOutput({ ...items[0].job, state, kind }, 'agent')).toBe(true);
  }
  for (const state of ['queued', 'awaiting_confirm', 'running']) expect(canTrashOutput({ ...items[0].job, state }, 'user')).toBe(false);
  expect(canTrashOutput({ ...items[0].job, kind: 'factory.generate' }, 'user')).toBe(false);
  role = 'runtime'; await ready();
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  const viewer = await open(); expect(within(viewer).queryByRole('button', { name: '휴지통으로' })).not.toBeInTheDocument();
});

it('메뉴 전환 뒤 비교 상태와 되돌리기가 유지되고 같은 항목을 복원한다', async () => {
  render(<Shell header={<span>테스트</span>} menus={[
    { id: 'media', label: '그림·영상', mobile: true, icon: <span>그</span>, views: [{ id: 'media', label: '그림·영상', load: async () => ({ default: List }) }] },
    { id: 'results', label: '결과', mobile: true, icon: <span>결</span>, views: [{ id: 'outputs', label: '작업물', load: async () => ({ default: () => <p>다른 메뉴</p> }) }] },
  ]} />);
  const list = await screen.findByTestId('list');
  fireEvent.click(within(list.children[1] as HTMLElement).getByRole('button', { name: '비교' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'first.png 고르기' }));
  fireEvent.click(screen.getByRole('button', { name: '휴지통으로' })); await confirm();
  act(() => { window.location.hash = '#/results/outputs'; window.dispatchEvent(new HashChangeEvent('hashchange')); });
  await screen.findByText('다른 메뉴');
  expect(screen.queryByTestId('list')).not.toBeInTheDocument();
  expect(within(screen.getByRole('complementary', { name: '비교함' })).getByText('비교 1/6')).toBeInTheDocument();
  fireEvent.click(await screen.findByRole('button', { name: '되돌리기' }));
  await waitFor(() => expect(posts('/outputs/restore')).toHaveLength(1));
  expect(postedItems('/outputs/restore')).toEqual([outputItem(items[0])]);
});

it('필터 전환과 공개 목록 축소는 해당 범위의 선택만 정리한다', async () => {
  const mounted = await ready();
  fireEvent.click(screen.getByRole('checkbox', { name: 'first.png 고르기' }));
  mounted.rerender(<List scope="gallery:image" />);
  expect(screen.queryByRole('region', { name: '고른 항목' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('checkbox', { name: 'second.png 고르기' }));
  items = [items[0]];
  mounted.rerender(<List scope="gallery:image" />);
  expect(screen.queryByRole('region', { name: '고른 항목' })).not.toBeInTheDocument();
});

it('늦은 비교 읽기는 비운 비교함과 닫힌 비교 화면을 되살리지 않는다', async () => {
  await ready();
  fireEvent.click(within(screen.getByTestId('list').children[0] as HTMLElement).getByRole('button', { name: '비교' }));
  const original = fetcher.getMockImplementation()!;
  let resolve!: (response: Response) => void;
  const response = new Promise<Response>(yes => { resolve = yes; });
  fetcher.mockImplementation((path, init) => path === '/jobs/job-0' ? response : original(path, init));
  fireEvent.click(screen.getByRole('button', { name: '보기' }));
  fireEvent.click(screen.getByRole('button', { name: '비우기' }));
  await act(async () => resolve(json(items[0].job)));
  expect(screen.queryByRole('dialog', { name: '결과 비교' })).not.toBeInTheDocument();
  expect(localStorage.getItem('wm.compare')).toBe('[]');
});

it.each(['새 편집', '다음 항목'])('늦은 영상 입력 업로드는 %s을 덮지 않는다', async change => {
  await ready(); const viewer = await open();
  const original = fetcher.getMockImplementation()!;
  let resolve!: (response: Response) => void;
  const response = new Promise<Response>(yes => { resolve = yes; });
  fetcher.mockImplementation((path, init) => path === '/inputs' ? response : original(path, init));
  fireEvent.click(within(viewer).getByRole('button', { name: '영상으로' }));
  await waitFor(() => expect(posts('/inputs')).toHaveLength(1));
  if (change === '새 편집') act(() => genForm.set({ values: { prompt: '새 글' } }));
  else fireEvent.click(within(viewer).getByRole('button', { name: '다음' }));
  await act(async () => resolve(json({ ref: 'input:late' })));
  expect(genForm.getSnapshot().images).toEqual({});
  if (change === '새 편집') expect(genForm.getSnapshot().values.prompt).toBe('새 글');
  else expect(within(viewer).getByRole('heading', { name: 'second.png' })).toBeInTheDocument();
  expect(viewer).toBeInTheDocument();
});

it('고르는 동안 칸 클릭은 선택만 바꾸고 모두 해제한 뒤에만 크게 보기를 연다', async () => {
  await ready();
  fireEvent.click(screen.getByRole('checkbox', { name: 'first.png 고르기' }));
  fireEvent.click(screen.getByRole('button', { name: 'second.png 크게 보기' }));
  expect(screen.getByRole('checkbox', { name: 'second.png 고르기' })).toBeChecked();
  expect(screen.getByText('2개 고름 ·')).toBeInTheDocument();
  expect(screen.queryByRole('dialog', { name: '크게 보기' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'first.png 크게 보기' }));
  expect(screen.getByRole('checkbox', { name: 'first.png 고르기' })).not.toBeChecked();
  fireEvent.click(screen.getByRole('button', { name: 'second.png 크게 보기' }));
  expect(screen.queryByRole('region', { name: '고른 항목' })).not.toBeInTheDocument();
  await open('second.png');
});

it('비교함 막대는 항목이 있고 선택이 없을 때만 썸네일·보기·비우기를 보인다', async () => {
  const mounted = await ready();
  expect(screen.queryByRole('complementary', { name: '비교함' })).not.toBeInTheDocument();
  fireEvent.click(within(screen.getByTestId('list').children[0] as HTMLElement).getByRole('button', { name: '비교' }));
  let tray = screen.getByRole('complementary', { name: '비교함' });
  expect(within(tray).getByText('비교 1/6')).toBeInTheDocument();
  expect(await within(tray).findByRole('img', { name: 'first.png' })).toHaveAttribute('src', 'blob:output');
  fireEvent.click(screen.getByRole('checkbox', { name: 'second.png 고르기' }));
  expect(screen.queryByRole('complementary', { name: '비교함' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '고르기 해제' }));
  tray = screen.getByRole('complementary', { name: '비교함' });
  fireEvent.click(within(tray).getByRole('button', { name: '보기' }));
  const comparison = await screen.findByRole('dialog', { name: '결과 비교' });
  fireEvent.click(within(comparison).getByRole('button', { name: '비교 닫기' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'second.png 고르기' }));
  mounted.rerender(<p>목록에서 나감</p>);
  tray = screen.getByRole('complementary', { name: '비교함' });
  fireEvent.click(within(tray).getByRole('button', { name: '비우기' }));
  expect(screen.queryByRole('complementary', { name: '비교함' })).not.toBeInTheDocument();
});

it('선택 막대의 비교는 고른 그림만 최대 여섯 개를 비교함에 넣고 비교 창을 연다', async () => {
  items = [...Array.from({ length: 7 }, (_, i) => fixture(`picked-${i}.png`, i)), fixture('picked-video.mp4', 8)];
  publicItems = [...items];
  await ready();
  for (const checkbox of screen.getAllByRole('checkbox')) fireEvent.click(checkbox);
  const bar = screen.getByRole('region', { name: '고른 항목' });
  fireEvent.click(within(bar).getByRole('button', { name: '비교' }));
  const comparison = await screen.findByRole('dialog', { name: '결과 비교' });
  expect(within(comparison).getAllByRole('img')).toHaveLength(6);
  expect(JSON.parse(localStorage.getItem('wm.compare')!)).toEqual(items.slice(0, 6).map(outputItem));
  expect(within(comparison).queryByRole('img', { name: 'picked-video.mp4' })).not.toBeInTheDocument();
});

it('받기는 고른 결과의 원본 링크를 순서대로 누르고 선택을 유지한다', async () => {
  items = [fixture('download-first.png', 81), fixture('download-video.mp4', 82), fixture('not-picked.png', 83)];
  publicItems = [...items];
  let serial = 0;
  vi.mocked(URL.createObjectURL).mockImplementation(() => `blob:download-${++serial}`);
  const clicks: { href: string; name: string }[] = [];
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    clicks.push({ href: this.href, name: this.download });
  });
  await ready();
  const list = screen.getByTestId('list');
  await waitFor(() => expect(list.querySelectorAll('img[src], video[src]')).toHaveLength(3));
  const firstURL = within(list).getByRole('img', { name: 'download-first.png' }).getAttribute('src');
  const secondURL = list.querySelector('video')!.getAttribute('src');
  expect(firstURL).not.toBe(secondURL);
  fireEvent.click(screen.getByRole('checkbox', { name: 'download-first.png 고르기' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'download-video.mp4 고르기' }));
  fireEvent.click(screen.getByRole('button', { name: '받기' }));
  await waitFor(() => expect(clicks).toEqual([
    { href: firstURL, name: 'job-81-download-first.png' },
    { href: secondURL, name: 'job-82-download-video.mp4' },
  ]));
  expect(screen.getByRole('checkbox', { name: 'download-first.png 고르기' })).toBeChecked();
  expect(screen.getByRole('checkbox', { name: 'download-video.mp4 고르기' })).toBeChecked();
  expect(document.querySelector('a[download]')).toBeNull();
  for (const item of items.slice(0, 2)) expect(fetcher.mock.calls.some(([path]) => path === `/jobs/${item.job.id}/outputs/${item.out.name}`)).toBe(true);
});

it('받기 실패는 알림으로 보이고 선택과 재시도 버튼은 남는다', async () => {
  items = [fixture('download-failure.png', 89)]; publicItems = [...items];
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((path, init) => path.endsWith('/download-failure.png') ? Promise.resolve(json({ detail: '원본 없음' }, 500)) : original(path, init));
  await ready();
  await within(screen.getByTestId('list')).findByRole('alert');
  fireEvent.click(screen.getByRole('checkbox', { name: 'download-failure.png 고르기' }));
  fireEvent.click(screen.getByRole('button', { name: '받기' }));
  expect(await screen.findByText('받기 실패: 원본 없음', { selector: '[data-type] *' })).toBeVisible();
  expect(screen.getByRole('checkbox', { name: 'download-failure.png 고르기' })).toBeChecked();
  expect(screen.getByRole('button', { name: '받기' })).not.toHaveAttribute('aria-disabled', 'true');
});

it('조건 복제와 영상으로는 같은 생성 폼을 채운다', async () => {
  await ready(); let viewer = await open();
  fireEvent.click(within(viewer).getByRole('button', { name: '조건 복제' }));
  expect(genForm.getSnapshot().pendingCopy?.job.conditions?.values?.prompt).toBe('a cat');
  expect(window.location.hash).toBe('#/media/media');
  act(() => { genForm.reset(); window.history.replaceState(null, '', '/#/results/outputs'); }); viewer = await open();
  fireEvent.click(within(viewer).getByRole('button', { name: '영상으로' }));
  await waitFor(() => expect(genForm.getSnapshot().images.image?.ref).toBe('input:uploaded'));
  expect(genForm.getSnapshot().workflow).toBe('i2v'); expect(genForm.getSnapshot().values.prompt).toBe('a cat');
  expect(posts('/inputs')).toHaveLength(1);
  expect(window.location.hash).toBe('#/media/media');
});
