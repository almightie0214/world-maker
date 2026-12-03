import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Button } from '@astryxdesign/core/Button';
import { mockMatchMedia } from '../test/matchMedia';
import { PageHeader } from './PageHeader';

let media: ReturnType<typeof mockMatchMedia>;
beforeEach(() => { media = mockMatchMedia(false); });
afterEach(() => { cleanup(); media.restore(); });

describe('화면 머리', () => {
  it('제목 1수준과 보조 글자, 오른쪽 동작을 함께 제공한다', async () => {
    const action = vi.fn();
    render(<PageHeader title="화면" description="보조 설명" actions={<Button label="동작" onClick={action} />} />);
    expect(screen.getByRole('heading', { level: 1, name: '화면' })).toBeVisible();
    expect(screen.getByText('보조 설명')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: '동작' }));
    expect(action).toHaveBeenCalledOnce();
  });
});
