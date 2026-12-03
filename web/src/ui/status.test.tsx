import type { ReactNode } from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { Theme } from '@astryxdesign/core/theme';
import { Button } from '@astryxdesign/core/Button';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';
import { Empty, Failure, Loading } from './status';

function themed({ children }: { children: ReactNode }) {
  return <Theme theme={neutralTheme} mode="light">{children}</Theme>;
}

describe('공용 상태 표시', () => {
  it('읽는 중에는 보이는 글과 같은 이름의 진행 표시를 제공한다', () => {
    const { rerender } = render(<Loading label="불러오는 중…" />, { wrapper: themed });
    expect(screen.getByRole('progressbar', { name: '불러오는 중…' })).toBeVisible();
    expect(screen.getByText('불러오는 중…')).toBeVisible();
    rerender(<Loading label="읽는 중…" />);
    expect(screen.getByRole('progressbar', { name: '읽는 중…' })).toBeVisible();
    expect(screen.getByText('읽는 중…')).toBeVisible();
    expect(screen.queryByText('불러오는 중…')).not.toBeInTheDocument();
  });

  it('빈 목록의 제목과 선택적인 설명·동작을 표시한다', () => {
    const onAdd = vi.fn();
    const { rerender } = render(<Empty title="아직 없습니다" />, { wrapper: themed });
    expect(screen.getByRole('heading', { name: '아직 없습니다', level: 3 })).toBeVisible();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    rerender(<Empty title="세션 기록 없음" description="세션을 먼저 열어 주세요." headingLevel={2}
      actions={<Button label="세션 추가" onClick={onAdd} />} />);
    expect(screen.getByRole('heading', { name: '세션 기록 없음', level: 2 })).toBeVisible();
    expect(screen.queryByRole('heading', { level: 3 })).not.toBeInTheDocument();
    expect(screen.getByText('세션을 먼저 열어 주세요.')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '세션 추가' }));
    expect(onAdd).toHaveBeenCalledTimes(1);
  });

  it.each([false, true])('실패는 알림으로 남고 재시도가 있을 때만 버튼으로 실행한다 (짧은 표시=%s)', compact => {
    const onRetry = vi.fn();
    const { rerender, container } = render(<Failure message="읽기 실패" compact={compact} />, { wrapper: themed });
    expect(within(container).getByRole('alert')).toHaveTextContent('읽기 실패');
    expect(screen.queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument();
    rerender(<Failure message="요청 실패" onRetry={onRetry} compact={compact} />);
    expect(within(container).getByRole('alert')).toHaveTextContent('요청 실패');
    fireEvent.click(screen.getByRole('button', { name: '다시 시도' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(within(container).getByRole('alert')).toBeVisible();
  });

  it('칸 안의 짧은 실패도 동일한 알림 역할로 전달한다', () => {
    const { container } = render(<Failure message="미리보기 실패" compact />, { wrapper: themed });
    const alert = within(container).getByRole('alert');
    expect(alert).toHaveTextContent('미리보기 실패');
    expect(alert).toBeVisible();
    expect(within(alert).queryByRole('button')).not.toBeInTheDocument();
  });
});
