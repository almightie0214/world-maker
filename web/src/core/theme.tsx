import { createContext, useContext, useState, type ReactNode } from 'react';
import { defineTheme, Theme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { storedValue, storeValue } from './token';

// 목업의 밝게/어둡게 값은 이 테마 한 곳에서만 Astryx 의미 토큰에 연결한다.
export const worldMakerTheme = defineTheme({
  name: 'world-maker',
  extends: neutralTheme,
  typography: {
    body: { family: 'Pretendard', fallbacks: '-apple-system, "Segoe UI", "Malgun Gothic", sans-serif' },
    heading: { family: 'Pretendard', fallbacks: '-apple-system, "Segoe UI", "Malgun Gothic", sans-serif' },
  },
  tokens: {
    '--color-background-body': ['#f7f7f8', '#0f0f11'],
    '--color-background-surface': ['#fff', '#17171a'],
    '--color-background-card': 'var(--color-background-surface)',
    '--color-background-popover': 'var(--color-background-surface)',
    '--color-background-muted': ['#f0f0f2', '#1e1e22'],
    '--color-neutral': 'var(--color-background-muted)',
    '--color-border': ['#e4e4e8', '#2a2a30'],
    '--color-border-emphasized': ['#d4d4da', '#36363d'],
    '--color-text-primary': ['#18181b', '#ececf0'],
    '--color-text-secondary': ['#6b6b76', '#a0a0aa'],
    '--color-text-disabled': ['#9a9aa4', '#71717a'],
    '--color-icon-primary': 'var(--color-text-primary)',
    '--color-icon-secondary': 'var(--color-text-secondary)',
    '--color-icon-disabled': 'var(--color-text-disabled)',
    '--color-accent': ['#4f46e5', '#818cf8'],
    '--color-accent-muted': ['#eef0ff', '#25264a'],
    '--color-on-accent': ['#fff', '#0f0f11'],
    '--color-text-accent': 'var(--color-accent)',
    '--color-icon-accent': 'var(--color-accent)',
    '--color-success': ['#16a34a', '#4ade80'],
    '--color-success-muted': ['#e8f6ed', '#16291d'],
    '--color-warning': ['#b45309', '#fbbf24'],
    '--color-warning-muted': ['#fdf3e2', '#2e2412'],
    '--color-error': ['#dc2626', '#f87171'],
    '--color-error-muted': ['#fdeceb', '#311717'],
    '--color-info': ['#2563eb', '#60a5fa'],
    '--color-info-muted': ['#e8effd', '#16233a'],
    '--color-text-success': 'var(--color-success)',
    '--color-text-warning': 'var(--color-warning)',
    '--color-text-error': 'var(--color-error)',
    '--color-text-info': 'var(--color-info)',
    '--color-on-success-muted': 'var(--color-success)',
    '--color-on-warning-muted': 'var(--color-warning)',
    '--color-on-error-muted': 'var(--color-error)',
    '--color-on-info-muted': 'var(--color-info)',
    '--color-on-success': 'var(--color-on-accent)',
    '--color-on-warning': 'var(--color-on-accent)',
    '--color-on-error': 'var(--color-on-accent)',
    '--color-on-info': 'var(--color-on-accent)',
    '--color-background-gray': 'var(--color-background-muted)',
    '--color-text-gray': 'var(--color-text-secondary)',
    '--radius-container': '10px',
    '--radius-element': '8px',
    '--shadow-low': '0 1px 2px light-dark(rgba(0,0,0,.05), rgba(0,0,0,.4)), 0 4px 16px light-dark(rgba(0,0,0,.06), rgba(0,0,0,.35))',
  },
  // neutral의 지역 대비 보정 대신 부모의 새 테마 값을 이어받는다.
  components: {
    item: { selected: { '--color-text-secondary': 'inherit' } },
    'tree-list-item': { selected: { '--color-text-secondary': 'inherit' } },
    'file-input': { 'mode:dropzone': { '--color-text-secondary': 'inherit' } },
    citation: { 'variant:number': { '--color-text-secondary': 'inherit' } },
    'segmented-control-item': { base: { '--color-text-secondary': 'inherit' } },
  },
});

type Mode = 'light' | 'dark';
const ThemePreference = createContext<{ mode: Mode | 'system'; setMode: (mode: Mode) => void } | null>(null);

export function useThemePreference() { return useContext(ThemePreference); }

export function ThemePreferenceProvider({ children }: { children: ReactNode }) {
  const [mode, setState] = useState<Mode | 'system'>(() => {
    const saved = storedValue('wm.theme');
    return saved === 'light' || saved === 'dark' ? saved : 'system';
  });
  const setMode = (value: Mode) => { setState(value); storeValue('wm.theme', value); };
  return <ThemePreference.Provider value={{ mode, setMode }}>
    <Theme theme={worldMakerTheme} mode={mode}>{children}</Theme>
  </ThemePreference.Provider>;
}
