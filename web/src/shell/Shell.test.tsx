import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { MenuDef } from '../nav/menus';
import { useRouteParam } from '../nav/route';
import { mockMatchMedia } from '../test/matchMedia';
import { ShellLayout, type ShellLayoutProps } from './Shell';
import shellCSS from './shell.css?raw';

// 실제 보기 id나 본문과 독립된 뼈대 계약만 검사한다.
const layoutMenus: MenuDef[] = [
  ['media', '만들기'], ['results', '결과'], ['characters', '캐릭터'], ['worlds', '세계'], ['sessions', '세션'],
].map(([id, label]) => ({
  id, label, icon: <svg aria-hidden="true" />, mobile: true,
  views: [{ id: 'main', label: '처음', load: async () => ({ default: () => <p>{label} 시험 페이지</p> }) }],
}));
function Shell(props: ShellLayoutProps) { return <ShellLayout {...props} menus={props.menus ?? layoutMenus} />; }

let media: ReturnType<typeof mockMatchMedia>;
let stylesheet: HTMLStyleElement;
beforeEach(() => {
  // 실제 화면 CSS 원문을 붙여 선택자와 렌더된 요소의 연결을 검사한다.
  // jsdom에서는 선택자 연결과 선언값만 확인하며 위치·크기는 실측하지 않는다.
  stylesheet = document.createElement('style');
  stylesheet.textContent = shellCSS;
  document.head.append(stylesheet);
  window.history.replaceState(null, '', '/');
  localStorage.clear();
  media = mockMatchMedia(false);
});
afterEach(() => { cleanup(); media.restore(); stylesheet.remove(); });

function extras(count = 2): MenuDef[] {
  return [...layoutMenus, ...['추가 하나', '추가 둘'].slice(0, count).map((label, index) => ({
    id: `extra-${index}`, label, icon: null, mobile: true,
    views: [{ id: 'main', label, load: async () => ({ default: () => <p>{label} 화면</p> }) }],
  }))];
}

async function go(hash: string) {
  act(() => {
    window.history.replaceState(null, '', hash);
    window.dispatchEvent(new HashChangeEvent('hashchange'));
  });
}

describe('메뉴 목록으로 만드는 화면 뼈대', () => {
  it('숨은 메뉴 배지와 더보기 합계는 숨은 mobile 메뉴만 세고 갱신한다', async () => {
    media.setMobile(true);
    const user = userEvent.setup();
    const definitions = [...layoutMenus.filter(menu => !['results', 'sessions'].includes(menu.id)),
      ...extras().slice(5), ...layoutMenus.filter(menu => ['results', 'sessions'].includes(menu.id))];
    definitions[4] = { ...definitions[4], mobile: false };
    const { rerender } = render(<Shell menus={definitions} counts={{
      results: { value: 3 }, sessions: { value: 1 }, 'extra-0': { value: 10 }, 'extra-1': { value: 99 },
    }} />);
    const tabs = screen.getByRole('navigation', { name: '아래 탭' });
    expect(within(tabs).getByRole('img', { name: '숨은 메뉴 합계 4개' })).toHaveTextContent('4');
    expect(within(tabs).queryByRole('button', { name: '결과' })).not.toBeInTheDocument();
    await user.click(within(tabs).getByRole('button', { name: '더보기' }));
    const more = await screen.findByRole('navigation', { name: '더보기 메뉴' });
    expect(within(more).getByRole('img', { name: '결과 3개 진행·실패' })).toHaveTextContent('3');
    expect(within(more).getByRole('img', { name: '세션 1개 켜짐' })).toHaveTextContent('1');
    expect(within(more).queryByRole('button', { name: '추가 둘' })).not.toBeInTheDocument();
    rerender(<Shell menus={definitions} counts={{ results: { value: 1000, capped: true }, sessions: { value: 2 } }} />);
    expect(within(more).getByRole('img', { name: '결과 1000+개 진행·실패' })).toHaveTextContent('1000+');
    expect(within(tabs).getByRole('img', { name: '숨은 메뉴 합계 1002+개' })).toHaveTextContent('1002+');
    rerender(<Shell menus={definitions} counts={{ results: { value: 0 }, sessions: { value: 0 } }} />);
    expect(within(more).queryByRole('img')).not.toBeInTheDocument();
    expect(within(tabs).queryByRole('img')).not.toBeInTheDocument();
  });

  it.each([false, true])('메뉴 목록에서 왼쪽 메뉴와 아래 탭이 나온다 (휴대폰=%s)', (mobile) => {
    media.setMobile(mobile);
    render(<Shell />);
    const nav = screen.getByRole('navigation', { name: mobile ? '아래 탭' : '왼쪽 메뉴' });
    for (const menu of layoutMenus) {
      expect(within(nav).getByRole(mobile ? 'button' : 'link', { name: menu.label })).toBeVisible();
    }
    expect(within(nav).getAllByRole(mobile ? 'button' : 'link')).toHaveLength(5);
    expect(screen.queryByRole('button', { name: '더보기' })).not.toBeInTheDocument();
  });

  it('메뉴를 더하면 왼쪽 메뉴에도 따라온다', () => {
    render(<Shell menus={extras()} />);
    const nav = screen.getByRole('navigation', { name: '왼쪽 메뉴' });
    expect(within(nav).getAllByRole('link')).toHaveLength(7);
    expect(within(nav).getByRole('link', { name: '추가 둘' })).toHaveAttribute('href', '#/extra-1/main');
  });

  it.each([1, 2])('아래 탭: 6개 이상이면 앞 4개와 더보기로 나머지를 연다 (추가=%s)', async (count) => {
    media.setMobile(true);
    const user = userEvent.setup();
    render(<Shell menus={extras(count)} />);
    const nav = screen.getByRole('navigation', { name: '아래 탭' });
    expect(within(nav).getAllByRole('button')).toHaveLength(5);
    for (const menu of layoutMenus.slice(0, 4)) expect(within(nav).getByRole('button', { name: menu.label })).toBeVisible();
    expect(within(nav).queryByRole('button', { name: '세션' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '추가 하나' })).not.toBeInTheDocument();
    await user.click(within(nav).getByRole('button', { name: '더보기' }));
    const more = await screen.findByRole('dialog', { name: '더보기' });
    expect(within(more).getByRole('button', { name: '세션' })).toBeVisible();
    expect(within(more).getByRole('button', { name: '추가 하나' })).toBeVisible();
    const label = count === 1 ? '추가 하나' : '추가 둘';
    await user.click(within(more).getByRole('button', { name: label }));
    await waitFor(() => expect(window.location.hash).toBe(`#/extra-${count - 1}/main`));
    expect(await screen.findByText(`${label} 화면`)).toBeVisible();
  });

  it.each([false, true])('휴대폰 버튼에 배치와 터치 최소 크기 규칙이 적용된다 (더보기=%s)', async (overflow) => {
    media.setMobile(true);
    const user = userEvent.setup();
    render(<Shell menus={overflow ? extras() : layoutMenus} />);
    const tabs = screen.getByRole('navigation', { name: '아래 탭' });
    expect(stylesheet.sheet!.cssRules.length).toBeGreaterThan(0);
    for (const button of within(tabs).getAllByRole('button')) {
      const style = getComputedStyle(button);
      expect(style.flexGrow).toBe('1');
      expect(style.flexShrink).toBe('1');
      expect(style.flexBasis).toBe('0px');
      expect(style.flexDirection).toBe('column');
      expect(style.minWidth).toBe('44px');
      expect(style.minHeight).toBe('44px');
      expect(style.height).toBe('auto');
      const content = button.querySelector('.wm-bottom-tab-content');
      if (content) {
        expect(getComputedStyle(content).display).toBe('flex');
        expect(getComputedStyle(content).flexDirection).toBe('column');
        expect(getComputedStyle(content).alignItems).toBe('center');
        expect(content.querySelector('svg')).toBeInTheDocument();
        expect(within(content as HTMLElement).getByText(button.getAttribute('aria-label')!)).toBeVisible();
      } else {
        expect(button).toHaveAccessibleName('더보기');
      }
    }
    if (overflow) {
      await user.click(within(tabs).getByRole('button', { name: '더보기' }));
      const more = await screen.findByRole('navigation', { name: '더보기 메뉴' });
      for (const button of within(more).getAllByRole('button')) {
        expect(getComputedStyle(button).minHeight).toBe('44px');
      }
    }
  });

  it('mobile:false 메뉴는 아래 탭과 더보기에서 제외한다', async () => {
    media.setMobile(true);
    const user = userEvent.setup();
    const definitions = extras();
    const index = definitions.findIndex(menu => menu.id === 'extra-0');
    definitions[index] = { ...definitions[index], mobile: false };
    render(<Shell menus={definitions} />);
    expect(screen.queryByRole('button', { name: '추가 하나' })).not.toBeInTheDocument();
    expect(within(screen.getByRole('navigation', { name: '아래 탭' })).getAllByRole('button')).toHaveLength(5);
    await user.click(screen.getByRole('button', { name: '더보기' }));
    const more = await screen.findByRole('dialog', { name: '더보기' });
    expect(within(more).queryByRole('button', { name: '추가 하나' })).not.toBeInTheDocument();
    expect(within(more).getByRole('button', { name: '추가 둘' })).toBeVisible();
  });

  it('화면 제목과 보기 전환은 Shell이 그리지 않는다', async () => {
    const definitions: MenuDef[] = [{ ...layoutMenus[0], views: [
      ...layoutMenus[0].views,
      { id: 'other', label: '다음', load: async () => ({ default: () => <p>다음 본문</p> }) },
    ] }];
    render(<Shell menus={definitions} />);
    expect(await screen.findByText('만들기 시험 페이지')).toBeVisible();
    expect(screen.queryByRole('heading', { level: 1 })).not.toBeInTheDocument();
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument();
  });

  it.each([
    [false, '', '#/media/main'], [true, '', '#/results/main'],
    [false, '#/unknown/missing', '#/media/main'], [true, '#/unknown/missing', '#/results/main'],
    [false, '#/results/missing', '#/media/main'], [true, '#/results/missing', '#/results/main'],
    [false, '#/media/main/forbidden', '#/media/main'], [true, '#/media/main/forbidden', '#/results/main'],
  ])('첫 화면: 휴대폰=%s, 경로=%s', async (mobile, initial, expected) => {
    media.setMobile(mobile);
    window.history.replaceState(null, '', `/${initial}`);
    render(<Shell />);
    expect(window.location.hash).toBe(expected);
    expect(await screen.findByText(`${mobile ? '결과' : '만들기'} 시험 페이지`)).toBeVisible();
  });

  it('param 보기의 인자를 읽고 같은 보기에서 인자 변경과 제거를 따른다', async () => {
    function ParamPage() { return <p>인자: {useRouteParam() ?? '없음'}</p>; }
    const load = vi.fn(async () => ({ default: ParamPage }));
    const definitions: MenuDef[] = [{ ...layoutMenus[0], views: [
      { id: 'detail', label: '상세', param: true, load },
    ] }];
    window.history.replaceState(null, '', '/#/media/detail/pack-a');
    render(<Shell menus={definitions} />);
    expect(await screen.findByText('인자: pack-a')).toBeVisible();
    await go(`#/media/detail/${encodeURIComponent('팩 나')}`);
    expect(await screen.findByText('인자: 팩 나')).toBeVisible();
    expect(window.location.hash).toBe(`#/media/detail/${encodeURIComponent('팩 나')}`);
    await go('#/media/detail');
    expect(await screen.findByText('인자: 없음')).toBeVisible();
    expect(load).toHaveBeenCalledTimes(1);
  });

  it.each(['#/media/detail/', '#/media/detail/a/b', '#/media/detail/%ZZ'])('잘못된 인자 주소는 기본 화면으로 간다 (%s)', async hash => {
    function ParamPage() { return <p>인자: {useRouteParam() ?? '없음'}</p>; }
    const definitions: MenuDef[] = [{ ...layoutMenus[0], views: [
      layoutMenus[0].views[0],
      { id: 'detail', label: '상세', param: true, load: async () => ({ default: ParamPage }) },
    ] }];
    window.history.replaceState(null, '', `/${hash}`);
    render(<Shell menus={definitions} />);
    expect(window.location.hash).toBe('#/media/main');
    expect(await screen.findByText('만들기 시험 페이지')).toBeVisible();
  });

  it('유효한 직접 경로는 폭이 바뀌어도 유지한다', async () => {
    window.history.replaceState(null, '', '/#/characters/main');
    render(<Shell />);
    expect(window.location.hash).toBe('#/characters/main');
    act(() => media.setMobile(true));
    expect(screen.getByRole('navigation', { name: '아래 탭' })).toBeVisible();
    expect(window.location.hash).toBe('#/characters/main');
  });

  it.each([false, true])('토큰 읽기: 저장하고 주소에서 지운다 (휴대폰=%s)', (mobile) => {
    media.setMobile(mobile);
    window.history.replaceState(null, '', '/#token=abc');
    render(<Shell />);
    expect(localStorage.getItem('wm.token')).toBe('abc');
    expect(window.location.hash).toBe(mobile ? '#/results/main' : '#/media/main');
    expect(window.location.href).not.toContain('token');
  });

  it('페이지를 읽는 동안 이름 있는 로딩 표시를 보인다', async () => {
    let finish!: (value: { default: () => React.ReactNode }) => void;
    const definitions: MenuDef[] = [{ id: 'media', label: '만들기', icon: null, mobile: true,
      views: [{ id: 'main', label: '처음', load: () => new Promise(resolve => { finish = resolve; }) }] }];
    render(<Shell menus={definitions} />);
    expect(screen.getByRole('progressbar', { name: '불러오는 중…' })).toBeVisible();
    expect(screen.getByText('불러오는 중…')).toBeVisible();
    await act(async () => finish({ default: () => <p>읽은 페이지</p> }));
    expect(await screen.findByText('읽은 페이지')).toBeVisible();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });

  it('페이지는 처음 열 때만 load하고 다시 열면 재사용한다', async () => {
    const first = vi.fn(async () => ({ default: () => <p>첫 페이지</p> }));
    const second = vi.fn(async () => ({ default: () => <p>둘째 페이지</p> }));
    const definitions: MenuDef[] = [{ id: 'media', label: '만들기', icon: null, mobile: true,
      views: [{ id: 'main', label: '처음', load: first }, { id: 'other', label: '다음', load: second }] }];
    render(<Shell menus={definitions} />);
    expect(await screen.findByText('첫 페이지')).toBeVisible();
    expect(first).toHaveBeenCalledTimes(1);
    expect(second).not.toHaveBeenCalled();
    await go('#/media/other');
    expect(await screen.findByText('둘째 페이지')).toBeVisible();
    await go('#/media/main');
    expect(await screen.findByText('첫 페이지')).toBeVisible();
    expect(first).toHaveBeenCalledTimes(1);
    expect(second).toHaveBeenCalledTimes(1);
  });

  it('머리 영역은 모든 메뉴에서 같은 자리에 남고 기기 테마를 따른다', async () => {
    render(<Shell header={<p>역할·요약 자리</p>} />);
    const header = screen.getByText('역할·요약 자리');
    const region = header.closest('header')!;
    expect(region).toHaveAccessibleName('공통 상태');
    expect(region).toHaveAttribute('tabindex', '0');
    expect(getComputedStyle(region).maxHeight).toBe('50dvh');
    expect(getComputedStyle(region).overflowY).toBe('auto');
    expect(document.documentElement).not.toHaveAttribute('data-theme');
    expect(document.documentElement).toHaveAttribute('data-astryx-theme', 'world-maker');
    await go('#/worlds/main');
    expect(screen.getByText('역할·요약 자리')).toBe(header);
  });
});
