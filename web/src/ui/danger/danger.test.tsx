import { StrictMode, useState, type ReactNode } from 'react';
import { act, cleanup, fireEvent, render, renderHook, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { Dialog } from '@astryxdesign/core/Dialog';
import { Button } from '@astryxdesign/core/Button';
import { mockPopover } from '../../outputs/testPopover';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { mockMatchMedia } from '../../test/matchMedia';
import { DangerConfirm, SelectionArea, SelectionBar, UndoToast, useSelection } from './index';
import dangerCSS from './danger.css?raw';
import astryxCSS from '@astryxdesign/core/astryx.css?raw';
import { NoticeProvider } from './Notice';

function themed({ children }: { children: ReactNode }) {
  return <StrictMode><Theme theme={neutralTheme} mode="light"><NoticeProvider>{children}</NoticeProvider></Theme></StrictMode>;
}

// jsdom에는 CSS 전환이 없다. 실제 종료 이벤트 이후에만 공유 호스트가 행을 제거한다.
function finishToastExit(content: Element) {
  const event = new Event('transitionend', { bubbles: true });
  Object.defineProperty(event, 'propertyName', { value: 'grid-template-rows' });
  fireEvent(content.closest('[data-toast-id]')!, event);
}

function deferred() {
  let resolve!: () => void;
  let reject!: (cause: Error) => void;
  const promise = new Promise<void>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

let media: ReturnType<typeof mockMatchMedia>;
let stylesheet: HTMLStyleElement;
let restorePopover: () => void;
beforeEach(() => {
  media = mockMatchMedia(false);
  restorePopover = mockPopover();
  stylesheet = document.createElement('style');
  stylesheet.textContent = dangerCSS;
  document.head.append(stylesheet);
});

function applyAstryxStyles() {
  stylesheet.textContent = astryxCSS;
  // jsdom은 @layer 안의 규칙으로 계산값을 만들지 않는다. Astryx 원문의 레이어만
  // 펼쳐 실제 선택자와 선언으로 Stack 배치를 검사한다(브라우저 배치 실측은 아님).
  const rules = [...stylesheet.sheet!.cssRules].flatMap(rule =>
    rule.cssText.startsWith('@layer') && 'cssRules' in rule
      ? [...(rule as CSSGroupingRule).cssRules].map(inner => inner.cssText)
      : [rule.cssText]);
  stylesheet.textContent = `${rules.join('\n')}\n${dangerCSS}`;
}
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  stylesheet.remove();
  media.restore();
  restorePopover();
});

function ListExample() {
  const selection = useSelection('outputs:all');
  return <SelectionArea>
    <div data-testid="list">{['첫 그림', '둘째 영상'].map(key => <div key={key}>
      <label><input type="checkbox" checked={selection.selected.has(key)}
        onChange={() => selection.toggle(key)} />{key} 고르기</label>
      <p>{key}</p>
    </div>)}</div>
    <SelectionBar count={selection.count} actionLabel="휴지통으로" onClear={selection.clear} onAction={() => {}} />
    {selection.notice}
  </SelectionArea>;
}

function ConfirmationExample({ onConfirm }: { onConfirm: () => void | Promise<void> }) {
  const [isOpen, setOpen] = useState(false);
  return <>
    <button onClick={() => setOpen(true)}>확인 창 열기</button>
    <DangerConfirm isOpen={isOpen} title="휴지통으로 옮길까요?" description="같은 항목을 되돌릴 수 있습니다."
      actionLabel="휴지통으로" onOpenChange={setOpen} onConfirm={onConfirm} />
  </>;
}

describe('고정 선택 막대', () => {
  it('막대는 목록 밖이며 고르기 전후 목록 자식 개수·순서·내용과 노드를 유지한다', async () => {
    const user = userEvent.setup();
    render(<ListExample />, { wrapper: themed });
    const list = screen.getByTestId('list');
    const nodes = [...list.children];
    const contents = nodes.map(node => node.outerHTML);
    const area = list.parentElement!;
    const padding = getComputedStyle(area).paddingBottom;
    expect(padding).not.toBe('');
    expect(screen.queryByRole('region', { name: '고른 항목' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('checkbox', { name: '첫 그림 고르기' }));
    const bar = screen.getByRole('region', { name: '고른 항목' });
    expect(bar.parentElement).toBe(document.body);
    expect(list.contains(bar)).toBe(false);
    expect([...list.children]).toEqual(nodes);
    expect([...list.children].map(node => node.outerHTML)).toEqual(contents);
    expect(getComputedStyle(area).paddingBottom).toBe(padding);
    expect(within(bar).getByText('1개 고름 ·')).toBeVisible();
    expect(within(list).queryByRole('button', { name: /삭제/ })).not.toBeInTheDocument();
    await user.click(within(bar).getByRole('button', { name: '고르기 해제' }));
    expect(screen.getByRole('checkbox', { name: '첫 그림 고르기' })).not.toBeChecked();
    expect(screen.queryByRole('region', { name: '고른 항목' })).not.toBeInTheDocument();
    expect([...list.children].map(node => node.outerHTML)).toEqual(contents);
    expect(getComputedStyle(area).paddingBottom).toBe(padding);
  });

  it.each([false, true])('해제와 실행은 양 끝이고 고정·터치 크기와 반응형 배치를 유지한다 (휴대폰=%s)', mobile => {
    media.setMobile(mobile);
    applyAstryxStyles();
    const onClear = vi.fn();
    const onAction = vi.fn();
    const { rerender } = render(<SelectionBar count={3} actionLabel="복원" destructive={false}
      onClear={onClear} onAction={onAction} />, { wrapper: themed });
    const bar = screen.getByRole('region', { name: '고른 항목' });
    const buttons = within(bar).getAllByRole('button');
    expect(buttons[0]).toHaveAccessibleName('고르기 해제');
    expect(buttons.at(-1)).toHaveAccessibleName('복원');
    expect(buttons[0].parentElement).not.toBe(buttons[1].parentElement);
    expect(bar.firstElementChild).toContainElement(buttons[0]);
    expect(bar.lastElementChild).toContainElement(buttons[1]);
    expect(getComputedStyle(bar).position).toBe('fixed');
    expect(getComputedStyle(bar).zIndex).toBe('30');
    expect(getComputedStyle(bar).justifyContent).toBe('space-between');
    expect(getComputedStyle(bar).display).toBe('flex');
    expect(getComputedStyle(buttons[0].parentElement!).flexDirection).toBe(mobile ? 'column' : 'row');
    expect(getComputedStyle(buttons[0]).minHeight).toBe('44px');
    expect(getComputedStyle(buttons[1]).flexShrink).toBe('0');
    fireEvent.click(buttons[1]);
    expect(onAction).toHaveBeenCalledTimes(1);
    rerender(<SelectionBar count={3} actionLabel="복원" busy onClear={onClear} onAction={onAction} />);
    for (const button of buttons) {
      expect(button).toHaveAttribute('aria-disabled', 'true');
      fireEvent.click(button);
    }
    expect(onClear).not.toHaveBeenCalled();
    expect(onAction).toHaveBeenCalledTimes(1);
  });

  it.each([false, true])('추가 동작은 해제와 위험 끝 칸 사이에 있고 사라져도 끝 칸을 유지한다 (휴대폰=%s)', async mobile => {
    media.setMobile(mobile);
    applyAstryxStyles();
    const user = userEvent.setup();
    const compare = vi.fn(), download = vi.fn(), trash = vi.fn(), clear = vi.fn();
    const props = { count: 2, actionLabel: '휴지통으로', onClear: clear, onAction: trash };
    const { rerender } = render(<SelectionBar {...props} actions={<>
      <Button label="비교" onClick={compare} /><Button label="받기" onClick={download} />
    </>} />, { wrapper: themed });
    const bar = screen.getByRole('region', { name: '고른 항목' });
    const actions = within(bar).getByRole('group', { name: '선택 동작' });
    const end = bar.lastElementChild;
    expect(within(bar).getAllByRole('button').map(button => button.getAttribute('aria-label') ?? button.textContent))
      .toEqual(['고르기 해제', '비교', '받기', '휴지통으로']);
    expect(bar.firstElementChild).toContainElement(within(bar).getByRole('button', { name: '고르기 해제' }));
    expect(end).toContainElement(within(bar).getByRole('button', { name: '휴지통으로' }));
    expect(getComputedStyle(actions).minWidth).toBe('0');
    expect(getComputedStyle(actions).overflowX).toBe('auto');
    for (const button of within(actions).getAllByRole('button')) expect(getComputedStyle(button).minHeight).toBe('44px');
    await user.click(within(actions).getByRole('button', { name: '비교' }));
    await user.click(within(actions).getByRole('button', { name: '받기' }));
    expect(compare).toHaveBeenCalledTimes(1);
    expect(download).toHaveBeenCalledTimes(1);
    expect(trash).not.toHaveBeenCalled();
    expect(clear).not.toHaveBeenCalled();
    rerender(<SelectionBar {...props} />);
    expect(bar.lastElementChild).toBe(end);
    expect(within(bar).queryByRole('group', { name: '선택 동작' })).not.toBeInTheDocument();
    expect(end).toContainElement(within(bar).getByRole('button', { name: '휴지통으로' }));
  });

  it('휴대폰 규칙은 shell의 아래 탭 높이 위에 두며 동일한 상시 여백을 확보한다', () => {
    // jsdom은 실제 상자나 media query 배치를 계산하지 않으므로 CSSOM 연결만 확인한다.
    const rule = [...stylesheet.sheet!.cssRules].find(rule => rule instanceof CSSMediaRule
      && rule.conditionText === '(max-width: 768px)') as CSSMediaRule;
    media.setMobile(true);
    expect(window.matchMedia(rule.conditionText).matches).toBe(true);
    const rules = [...rule.cssRules] as CSSStyleRule[];
    const bar = rules.find(rule => rule.selectorText === '.wm-selection-bar')!;
    const area = rules.find(rule => rule.selectorText === '.wm-selection-area')!;
    expect(bar.style.bottom).toBe('var(--wm-bottom-tabs-height, calc(64px + env(safe-area-inset-bottom, 0px)))');
    expect(bar.style.height).toBe(area.style.paddingBottom);
    media.setMobile(false);
    expect(window.matchMedia(rule.conditionText).matches).toBe(false);
  });
});

describe('위험한 조작 확인', () => {
  it.each(['취소', 'Escape'])('열릴 때 취소에 초점이 있고 %s로 닫으면 실행하지 않는다', async how => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    render(<ConfirmationExample onConfirm={onConfirm} />, { wrapper: themed });
    const opener = screen.getByRole('button', { name: '확인 창 열기' });
    await user.click(opener);
    const dialog = screen.getByRole('dialog', { name: '휴지통으로 옮길까요?' });
    expect(dialog).toHaveAccessibleDescription('같은 항목을 되돌릴 수 있습니다.');
    expect(within(dialog).getByRole('heading', { level: 2, name: '휴지통으로 옮길까요?' })).toBeVisible();
    const cancel = within(dialog).getByRole('button', { name: '취소' });
    expect(cancel).toHaveFocus();
    expect(onConfirm).not.toHaveBeenCalled();
    if (how === '취소') await user.click(cancel);
    else await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it('명시적 확인만 한 번 실행하고 요청 중 취소·Esc·중복 실행을 잠근다', async () => {
    const user = userEvent.setup();
    const pending = deferred();
    const onConfirm = vi.fn(() => pending.promise);
    render(<ConfirmationExample onConfirm={onConfirm} />, { wrapper: themed });
    await user.click(screen.getByRole('button', { name: '확인 창 열기' }));
    const dialog = screen.getByRole('dialog');
    const action = within(dialog).getByRole('button', { name: '휴지통으로' });
    act(() => { fireEvent.click(action); fireEvent.click(action); });
    await user.keyboard('{Escape}');
    await user.click(within(dialog).getByRole('button', { name: '취소' }));
    expect(dialog).toBeInTheDocument();
    expect(onConfirm).toHaveBeenCalledTimes(1);
    await act(async () => pending.resolve());
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('실패는 확인 창에 남기고 재시도할 수 있다', async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn().mockRejectedValueOnce(new Error('서버 오류')).mockResolvedValueOnce(undefined);
    render(<ConfirmationExample onConfirm={onConfirm} />, { wrapper: themed });
    await user.click(screen.getByRole('button', { name: '확인 창 열기' }));
    await user.click(screen.getByRole('button', { name: '휴지통으로' }));
    expect(within(screen.getByRole('dialog')).getByRole('alert')).toHaveTextContent('서버 오류');
    expect(screen.getByRole('dialog')).toHaveAccessibleDescription('같은 항목을 되돌릴 수 있습니다.');
    await user.click(screen.getByRole('button', { name: '휴지통으로' }));
    expect(onConfirm).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('되돌리기 알림', () => {
  it.each(['기한', '닫기'])('%s 뒤 종료 애니메이션에 남은 되돌리기는 실행하지 않는다', how => {
    vi.useFakeTimers();
    const onUndo = vi.fn();
    render(<UndoToast message="옮겼습니다" onUndo={onUndo} />, { wrapper: themed });
    const undo = screen.getByRole('button', { name: '되돌리기' });
    if (how === '기한') act(() => vi.advanceTimersByTime(10_000));
    else fireEvent.click(within(undo.closest('.astryx-toast') as HTMLElement).getByRole('button', { name: 'Dismiss notification' }));
    fireEvent.click(undo);
    expect(onUndo).not.toHaveBeenCalled();
    finishToastExit(undo);
    expect(undo).not.toBeInTheDocument();
  });

  it('열린 모달·중첩 확인·남은 뷰어·모달 바깥으로 같은 알림이 이동하고 원래 10초 기한을 지킨다', () => {
    vi.useFakeTimers();
    const onUndo = vi.fn();
    function Example() {
      const [viewer, setViewer] = useState(true), [confirm, setConfirm] = useState(false);
      return <>
        {viewer && <Dialog isOpen onOpenChange={setViewer} aria-label="결과 뷰어">
          <button onClick={() => setConfirm(true)}>중첩 확인 열기</button>
          <button onClick={() => setViewer(false)}>뷰어 닫기</button>
        </Dialog>}
        <DangerConfirm isOpen={confirm} title="중첩 확인" description="되돌릴 수 있습니다" actionLabel="옮기기"
          onOpenChange={setConfirm} onConfirm={() => {}} />
        <UndoToast message="같은 알림" onUndo={onUndo} />
      </>;
    }
    render(<Example />, { wrapper: themed });
    const viewer = screen.getByRole('dialog', { name: '결과 뷰어' });
    const undo = screen.getByRole('button', { name: '되돌리기' });
    expect(viewer).toContainElement(undo);
    act(() => vi.advanceTimersByTime(4000));
    fireEvent.click(screen.getByRole('button', { name: '중첩 확인 열기' }));
    const confirm = screen.getByRole('dialog', { name: '중첩 확인' });
    expect(confirm).toContainElement(undo);
    expect(screen.getAllByRole('button', { name: '되돌리기' })).toHaveLength(1);
    fireEvent.click(within(confirm).getByRole('button', { name: '취소' }));
    expect(viewer).toContainElement(undo);
    fireEvent.click(within(viewer).getByRole('button', { name: '뷰어 닫기' }));
    expect(undo).toBeInTheDocument(); expect(undo.closest('dialog')).toBeNull();
    fireEvent.click(undo); fireEvent.click(undo); expect(onUndo).toHaveBeenCalledTimes(1);
    act(() => vi.advanceTimersByTime(5999)); expect(undo).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(1));
    finishToastExit(undo);
    expect(undo).not.toBeInTheDocument();
  });
  it('두 번 눌러도 한 번만 실행하고 10초 뒤 사라진다', async () => {
    vi.useFakeTimers();
    const pending = deferred();
    const onUndo = vi.fn(() => pending.promise);
    render(<UndoToast message="휴지통으로 옮겼습니다 (2개)" onUndo={onUndo} />, { wrapper: themed });
    const undo = screen.getByRole('button', { name: '되돌리기' });
    act(() => { fireEvent.click(undo); fireEvent.click(undo); });
    expect(onUndo).toHaveBeenCalledTimes(1);
    await act(async () => pending.resolve());
    fireEvent.click(undo);
    expect(onUndo).toHaveBeenCalledTimes(1);
    act(() => vi.advanceTimersByTime(9_999));
    expect(screen.getByText('휴지통으로 옮겼습니다 (2개)')).toBeVisible();
    act(() => vi.advanceTimersByTime(1));
    finishToastExit(undo);
    expect(screen.queryByText('휴지통으로 옮겼습니다 (2개)')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '되돌리기' })).not.toBeInTheDocument();
  });

  it('다시 렌더해도 기한을 늘리지 않고 새 작업 인스턴스는 다시 10초를 준다', () => {
    vi.useFakeTimers();
    const onUndo = vi.fn();
    const { rerender } = render(<UndoToast key="first" message="첫 작업" onUndo={onUndo} />, { wrapper: themed });
    act(() => vi.advanceTimersByTime(6_000));
    rerender(<UndoToast key="first" message="첫 작업" onUndo={() => {}} />);
    act(() => vi.advanceTimersByTime(4_000));
    finishToastExit(screen.getByText('첫 작업'));
    expect(screen.queryByText('첫 작업')).not.toBeInTheDocument();
    rerender(<UndoToast key="second" message="둘째 작업" onUndo={onUndo} />);
    act(() => vi.advanceTimersByTime(9_999));
    expect(screen.getByText('둘째 작업')).toBeVisible();
    act(() => vi.advanceTimersByTime(1));
    finishToastExit(screen.getByText('둘째 작업'));
    expect(screen.queryByText('둘째 작업')).not.toBeInTheDocument();
    expect(onUndo).not.toHaveBeenCalled();
  });

  it.each([false, true])('실패는 오류 알림으로 보이며 자동 재실행하지 않는다 (기한 뒤 실패=%s)', async expired => {
    vi.useFakeTimers();
    const pending = deferred();
    const onUndo = vi.fn(() => pending.promise);
    render(<UndoToast message="옮겼습니다" onUndo={onUndo} />, { wrapper: themed });
    fireEvent.click(screen.getByRole('button', { name: '되돌리기' }));
    if (expired) {
      const undo = screen.getByRole('button', { name: '되돌리기' });
      act(() => vi.advanceTimersByTime(10_000));
      finishToastExit(undo);
    }
    await act(async () => pending.reject(new Error('복원 요청 실패')));
    expect(screen.getByText('되돌리기 실패: 복원 요청 실패').closest('.astryx-toast')).toHaveAttribute('data-type', 'error');
    expect(screen.queryByRole('button', { name: '되돌리기' })).not.toBeInTheDocument();
    expect(onUndo).toHaveBeenCalledTimes(1);
  });
});

describe('선택 상태', () => {
  it('1000개까지 고르고 1001번째는 고르지 않으며 알림을 띄운다', () => {
    function Example() {
      const selection = useSelection('gallery:all');
      return <><button onClick={() => {
        for (let n = 0; n < 1000; n++) selection.toggle(String(n));
      }}>1000개 고르기</button>
        <button onClick={() => selection.toggle('1000')}>1001번째 고르기</button>
        <button onClick={() => selection.toggle('0')}>첫 항목 해제</button>
        <output>{selection.count}개 · 마지막 {selection.selected.has('1000') ? '고름' : '안 고름'}</output>
        {selection.notice}</>;
    }
    render(<Example />, { wrapper: themed });
    fireEvent.click(screen.getByRole('button', { name: '1000개 고르기' }));
    expect(screen.getByText('1000개 · 마지막 안 고름')).toBeInTheDocument();
    expect(screen.queryByText('한 번에 1000개까지 고를 수 있습니다')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '1001번째 고르기' }));
    expect(screen.getByText('1000개 · 마지막 안 고름')).toBeInTheDocument();
    expect(screen.getByText('한 번에 1000개까지 고를 수 있습니다')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '첫 항목 해제' }));
    fireEvent.click(screen.getByRole('button', { name: '1001번째 고르기' }));
    expect(screen.getByText('1000개 · 마지막 고름')).toBeInTheDocument();
  });

  it('필터를 바꾸면 비우고 이전 필터로 돌아가도 옛 선택을 복구하지 않는다', () => {
    const { result, rerender } = renderHook(({ scope }) => useSelection(scope), { initialProps: { scope: 'gallery:all' } });
    act(() => result.current.toggle('a'));
    expect([...result.current.selected]).toEqual(['a']);
    rerender({ scope: 'gallery:image' });
    expect(result.current.count).toBe(0);
    act(() => result.current.toggle('b'));
    rerender({ scope: 'gallery:all' });
    expect(result.current.count).toBe(0);
  });

  it('목록에서 사라진 항목만 정리하며 다른 목록과는 독립적이다', () => {
    const { result } = renderHook(() => ({ a: useSelection('room'), b: useSelection('gallery') }));
    act(() => { result.current.a.toggle('x'); result.current.a.toggle('y'); result.current.b.toggle('x'); });
    act(() => result.current.a.prune(['y', 'z']));
    expect([...result.current.a.selected]).toEqual(['y']);
    expect([...result.current.b.selected]).toEqual(['x']);
    act(() => result.current.a.prune([]));
    expect(result.current.a.count).toBe(0);
  });

  it.each([false, true])('진행 중 변경·중복 실행을 막고 성공·실패 모두 잠금을 푼다 (실패=%s)', async fail => {
    const { result } = renderHook(() => useSelection('gallery:all'));
    const pending = deferred();
    const action = vi.fn(() => pending.promise);
    const other = vi.fn();
    act(() => result.current.toggle('a'));
    let operation!: Promise<boolean>;
    let duplicate!: Promise<boolean>;
    act(() => {
      operation = result.current.run(action);
      duplicate = result.current.run(other);
      result.current.toggle('b');
      result.current.clear();
    });
    expect(result.current.busy).toBe(true);
    expect([...result.current.selected]).toEqual(['a']);
    expect(action).toHaveBeenCalledWith(['a']);
    expect(await duplicate).toBe(false);
    expect(other).not.toHaveBeenCalled();
    await act(async () => {
      if (fail) {
        const rejection = expect(operation).rejects.toThrow('실패');
        pending.reject(new Error('실패'));
        await rejection;
      } else {
        pending.resolve();
        expect(await operation).toBe(true);
      }
    });
    expect(result.current.busy).toBe(false);
    act(() => result.current.toggle('b'));
    expect([...result.current.selected]).toEqual(['a', 'b']);
  });

  it('필터 전환 중에도 요청은 원래 snapshot으로만 실행하며 사라진 항목을 정리한다', async () => {
    const { result, rerender } = renderHook(({ scope }) => useSelection(scope), { initialProps: { scope: 'room:a' } });
    const pending = deferred();
    const action = vi.fn(() => pending.promise);
    let operation!: Promise<boolean>;
    act(() => result.current.toggle('a'));
    act(() => { operation = result.current.run(action); });
    act(() => result.current.prune([]));
    expect(result.current.count).toBe(0);
    rerender({ scope: 'room:b' });
    expect(result.current.busy).toBe(true);
    act(() => result.current.toggle('b'));
    expect(result.current.count).toBe(0);
    await act(async () => { pending.resolve(); await operation; });
    expect(action).toHaveBeenCalledWith(['a']);
    expect(result.current.count).toBe(0);
    act(() => result.current.toggle('b'));
    expect([...result.current.selected]).toEqual(['b']);
  });

  it('선택이 없으면 실행하지 않는다', async () => {
    const { result } = renderHook(() => useSelection('empty'));
    const action = vi.fn();
    expect(await result.current.run(action)).toBe(false);
    expect(action).not.toHaveBeenCalled();
    expect(result.current.busy).toBe(false);
  });
});
