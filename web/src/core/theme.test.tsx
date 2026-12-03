import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useTheme } from '@astryxdesign/core/theme';
import { ThemePreferenceProvider, useThemePreference } from './theme';
import { mockMatchMedia } from '../test/matchMedia';

let media: ReturnType<typeof mockMatchMedia>;
beforeEach(() => {
  localStorage.clear();
  media = mockMatchMedia(false);
});
afterEach(() => { cleanup(); media.restore(); });

// public useTheme의 실제 소비 결과로 활성 테마와 색 모드를 확인한다.
function Preview() {
  const theme = useTheme();
  const preference = useThemePreference()!;
  return <>
    <p>{theme.name} · {theme.mode} · {preference.mode}</p>
    <svg role="img" aria-label="강조색 미리보기" fill={theme.token('--color-accent')} />
    <button onClick={() => preference.setMode('light')}>밝게</button>
    <button onClick={() => preference.setMode('dark')}>어둡게</button>
  </>;
}
const app = <ThemePreferenceProvider><Preview /></ThemePreferenceProvider>;

it.each([false, true])('기기 모드도 world-maker 테마를 쓰고 선택 후 재마운트해도 유지한다 (어두운 기기=%s)', async dark => {
  const original = window.matchMedia;
  vi.spyOn(window, 'matchMedia').mockImplementation(query => {
    const result = original(query);
    if (query === '(prefers-color-scheme: dark)') Object.defineProperty(result, 'matches', { value: dark });
    return result;
  });
  const user = userEvent.setup();
  const view = render(app);
  expect(screen.getByText(`world-maker · ${dark ? 'dark' : 'light'} · system`)).toBeVisible();
  expect(document.documentElement).toHaveAttribute('data-astryx-theme', 'world-maker');
  expect(document.documentElement).not.toHaveAttribute('data-theme');
  expect(screen.getByRole('img', { name: '강조색 미리보기' })).toHaveAttribute('fill', dark ? '#818cf8' : '#4f46e5');
  const selected = dark ? 'light' : 'dark';
  await user.click(screen.getByRole('button', { name: dark ? '밝게' : '어둡게' }));
  expect(screen.getByText(`world-maker · ${selected} · ${selected}`)).toBeVisible();
  expect(document.documentElement).toHaveAttribute('data-theme', selected);
  expect(localStorage.getItem('wm.theme')).toBe(selected);
  expect(screen.getByRole('img', { name: '강조색 미리보기' })).toHaveAttribute('fill', dark ? '#4f46e5' : '#818cf8');
  view.unmount();
  render(app);
  expect(screen.getByText(`world-maker · ${selected} · ${selected}`)).toBeVisible();
});

it('알 수 없는 저장값은 기기 모드로 돌아가고 저장 차단에도 현재 선택이 적용된다', async () => {
  localStorage.setItem('wm.theme', 'unknown');
  const user = userEvent.setup();
  render(app);
  expect(screen.getByText('world-maker · light · system')).toBeVisible();
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('저장 차단'); });
  await user.click(screen.getByRole('button', { name: '어둡게' }));
  expect(screen.getByText('world-maker · dark · dark')).toBeVisible();
  expect(document.documentElement).toHaveAttribute('data-astryx-theme', 'world-maker');
  expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
  expect(localStorage.getItem('wm.theme')).toBe('unknown');
});
