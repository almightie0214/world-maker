import { lazy, Suspense, useCallback, useEffect, useId, useMemo, useState, type ReactNode } from 'react';
import { AppShell } from '@astryxdesign/core/AppShell';
import { SideNav, SideNavItem } from '@astryxdesign/core/SideNav';
import { Button } from '@astryxdesign/core/Button';
import { Badge } from '@astryxdesign/core/Badge';
import { Text } from '@astryxdesign/core/Text';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Theme } from '@astryxdesign/core/theme';
import { pathFor, readRoute, RouteContext } from '../nav/route';
import { menus, type MenuDef, type ViewDef } from '../nav/menus';
import { CoreProvider, useCore } from '../core/Core';
import { useResource } from '../core/resources';
import { useGenWork } from '../jobs/useGenWork';
import { CoreHeader } from '../core/CoreHeader';
import { ThemePreferenceProvider, useThemePreference, worldMakerTheme } from '../core/theme';
import { OutputsProvider } from '../outputs';
import { Loading } from '../ui/status';
import { useMobile } from './useMobile';
import './shell.css';

// Only the mobile layout uses the sheet; desktop never downloads its gesture stack.
const BottomSheet = lazy(() => import('@astryxdesign/core/BottomSheet').then(module => ({ default: module.BottomSheet })));
export { useMobile, MOBILE_QUERY } from './useMobile';

export interface ShellProps {
  menus?: MenuDef[];
  /** web-core supplies role, summary, media visibility, gates and build status here. */
  header?: ReactNode;
}

export function Shell(props: ShellProps) {
  return <ThemePreferenceProvider><CoreProvider>
    <OutputsProvider><ShellContent {...props} /></OutputsProvider>
  </CoreProvider></ThemePreferenceProvider>;
}

type MenuCount = { value: number; capped?: boolean };
export interface ShellLayoutProps extends ShellProps {
  counts?: Readonly<Record<string, MenuCount>>;
}

function ShellContent(props: ShellProps) {
  const { api, events } = useCore();
  const work = useGenWork();
  const load = useCallback(() => api<{ sessions: { id: string }[] }>('/state'), [api]);
  const state = useResource('shell:sessions', load, ['session'], events);
  const capped = work.capped.open || work.capped.failed;
  return <ShellLayout {...props} header={<><CoreHeader />{props.header}</>} counts={{
    results: { value: capped ? 1000 : work.open.length + work.failed.length, capped },
    sessions: { value: state.data?.sessions.length ?? 0 },
  }} />;
}

function countLabel(count: MenuCount) {
  return `${count.value}${count.capped ? '+' : ''}`;
}

/** 화면 배치만 검사할 때 쓰는 로그인 경계 안쪽 뼈대. */
export function ShellLayout({ menus: definitions = menus, header, counts = {} }: ShellLayoutProps) {
  const badgePrefix = useId();
  const badgeId = (id: string) => `${badgePrefix}-${id}`;
  const badgeName = (menu: MenuDef) => {
    const count = counts[menu.id];
    return count?.value ? `${menu.label} ${countLabel(count)}개${menu.id === 'results' ? ' 진행·실패' : menu.id === 'sessions' ? ' 켜짐' : ''}` : undefined;
  };
  const badge = (menu: MenuDef) => badgeName(menu) ? <Badge id={badgeId(menu.id)} role="img"
    aria-label={badgeName(menu)} label={countLabel(counts[menu.id])} /> : undefined;
  const describedBy = (menu: MenuDef) => badgeName(menu) ? badgeId(menu.id) : undefined;
  const mobile = useMobile();
  const themePreference = useThemePreference();
  const [route, setRoute] = useState(() => readRoute(definitions, mobile));
  const [moreOpen, setMoreOpen] = useState(false);
  useEffect(() => {
    const update = () => { setRoute(readRoute(definitions, mobile)); setMoreOpen(false); };
    window.addEventListener('hashchange', update);
    update();
    return () => window.removeEventListener('hashchange', update);
  }, [definitions, mobile]);

  // Creating lazy wrappers does not fetch pages; only the mounted page calls load.
  const pages = useMemo(() => new Map(definitions.flatMap(menu => menu.views.map(view =>
    [view, lazy(view.load)] as const))), [definitions]);
  const Page = pages.get(route.view);
  const mobileMenus = definitions.filter(menu => menu.mobile);
  const tabCount = mobileMenus.length <= 5 ? mobileMenus.length : 4;
  const visible = mobileMenus.slice(0, tabCount);
  const overflow = mobileMenus.slice(tabCount);
  const moreCount = overflow.reduce<MenuCount>((sum, menu) => ({
    value: sum.value + (counts[menu.id]?.value ?? 0),
    capped: sum.capped || counts[menu.id]?.capped,
  }), { value: 0 });
  const navigate = (menu: MenuDef, view?: ViewDef) => {
    window.location.hash = pathFor(menu, view);
    setMoreOpen(false);
  };

  const sideNav = !mobile ? (
    <SideNav aria-label="왼쪽 메뉴">
      {definitions.map(menu => <SideNavItem key={menu.id} label={menu.label} icon={menu.icon}
        href={pathFor(menu)} isSelected={route.menu.id === menu.id && menu.views.length === 1}
        endContent={badge(menu)} aria-describedby={describedBy(menu)}>
        {menu.views.length > 1 && menu.views.map(view => <SideNavItem key={view.id} label={view.label}
          href={pathFor(menu, view)} isSelected={route.view === view} />)}
      </SideNavItem>)}
    </SideNav>
  ) : undefined;

  return <Theme theme={worldMakerTheme} mode={themePreference?.mode ?? 'system'}>
    <AppShell height="fill" variant="section" contentPadding={4}
      mobileNav={{ breakpoint: 'none', hasToggle: false }} sideNav={sideNav}
      topNav={<header className="wm-header" aria-label="공통 상태" tabIndex={0}>
        {header}
      </header>}>
      <VStack gap={4} className={mobile ? 'wm-page-mobile' : undefined}>
        {mobile && route.menu.views.length > 1 && <HStack as="nav" gap={1} wrap="wrap" aria-label={`${route.menu.label} 하위 메뉴`}>
          {route.menu.views.map(view => <Button key={view.id} label={view.label} size="sm"
            variant={route.view === view ? 'secondary' : 'ghost'} aria-current={route.view === view ? 'page' : undefined}
            onClick={() => navigate(route.menu, view)} />)}
        </HStack>}
        <RouteContext.Provider value={route}>
          <Suspense fallback={<Loading label="불러오는 중…" />}>
            {Page && <Page />}
          </Suspense>
        </RouteContext.Provider>
      </VStack>
    </AppShell>
    {mobile && <>
      <nav className="wm-bottom-tabs" aria-label="아래 탭">
        {visible.map(menu => <Button className="wm-bottom-tab" key={menu.id} label={menu.label}
          variant={route.menu.id === menu.id ? 'secondary' : 'ghost'}
          aria-current={route.menu.id === menu.id ? 'page' : undefined}
          aria-describedby={describedBy(menu)}
          onClick={() => navigate(menu)}>
          <span className="wm-bottom-tab-content">
            {menu.icon}<HStack as="span" gap={1} align="center"><Text>{menu.label}</Text>{badge(menu)}</HStack>
          </span>
        </Button>)}
        {overflow.length > 0 && <Button className="wm-bottom-tab" label="더보기" variant="ghost" aria-haspopup="dialog"
          aria-expanded={moreOpen} aria-describedby={moreCount.value ? badgeId('more') : undefined}
          onClick={() => setMoreOpen(true)}>
          <HStack as="span" gap={1} align="center"><Text>더보기</Text>{moreCount.value > 0 &&
            <Badge id={badgeId('more')} role="img" aria-label={`숨은 메뉴 합계 ${countLabel(moreCount)}개`}
              label={countLabel(moreCount)} />}</HStack>
        </Button>}
      </nav>
      <Suspense fallback={null}><BottomSheet label="더보기" isOpen={moreOpen} onOpenChange={setMoreOpen}>
        <VStack as="nav" gap={2} className="wm-more-menus" aria-label="더보기 메뉴">
          {overflow.map(menu => <Button className="wm-more-menu-button" key={menu.id} label={menu.label} icon={menu.icon}
            aria-current={route.menu.id === menu.id ? 'page' : undefined}
            aria-label={menu.label} aria-describedby={describedBy(menu)} endContent={badge(menu)}
            onClick={() => navigate(menu)} />)}
          <Button className="wm-more-menu-button" label="닫기" variant="ghost" onClick={() => setMoreOpen(false)} />
        </VStack>
      </BottomSheet></Suspense>
    </>}
  </Theme>;
}
