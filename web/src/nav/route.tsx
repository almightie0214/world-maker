import { createContext, useContext } from 'react';
import { loadToken } from '../core/token';
import type { MenuDef, ViewDef } from './menus';

export type Route = { menu: MenuDef; view: ViewDef; param?: string };
export const RouteContext = createContext<Route | null>(null);

export function useRouteParam() { return useContext(RouteContext)?.param; }

export const pathFor = (menu: MenuDef, view = menu.views[0], param?: string) =>
  `#/${menu.id}/${view.id}${param === undefined ? '' : `/${encodeURIComponent(param)}`}`;

export function readRoute(definitions: MenuDef[], mobile: boolean): Route {
  const hash = window.location.hash;
  // Server-issued token links take precedence over routing and never remain in history.
  if (hash.startsWith('#token=')) loadToken();
  const parts = hash.slice(2).split('/');
  let found: Route | undefined;
  if (hash.startsWith('#/') && (parts.length === 2 || parts.length === 3)) {
    const menu = definitions.find(item => item.id === parts[0]);
    const view = menu?.views.find(item => item.id === parts[1]);
    if (menu && view && parts.length === 2) found = { menu, view };
    else if (menu && view?.param && parts[2]) {
      try { found = { menu, view, param: decodeURIComponent(parts[2]) }; }
      catch { /* Malformed URL components use the same default as unknown routes. */ }
    }
  }
  const menu = definitions.find(item => item.id === (mobile ? 'results' : 'media')) ?? definitions[0];
  const route = found ?? { menu, view: menu.views[0] };
  const canonical = pathFor(route.menu, route.view, route.param);
  if (hash !== canonical) window.history.replaceState(null, '', canonical);
  return route;
}
