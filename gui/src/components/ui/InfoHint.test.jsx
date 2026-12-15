import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import InfoHint from './InfoHint';

afterEach(() => {
  cleanup();
});

describe('InfoHint', () => {
  it('shows the explanation on hover and hides it when leaving', () => {
    render(<InfoHint text="这里的掌握度和 App 不同，以 App 为准" />);
    const button = screen.getByRole('button', { name: '查看说明' });

    fireEvent.mouseEnter(button);
    const tooltip = screen.getByRole('tooltip');
    expect(tooltip.textContent).toContain('以 App 为准');

    fireEvent.mouseLeave(button);
    expect(screen.queryByRole('tooltip')).toBeNull();
  });

  it('shows again on the second hover (native title used to fail here)', () => {
    render(<InfoHint text="第二次悬停也要显示" />);
    const button = screen.getByRole('button', { name: '查看说明' });

    fireEvent.mouseEnter(button);
    expect(screen.getByRole('tooltip').textContent).toContain('第二次悬停');
    fireEvent.mouseLeave(button);
    expect(screen.queryByRole('tooltip')).toBeNull();

    fireEvent.mouseEnter(button);
    expect(screen.getByRole('tooltip').textContent).toContain('第二次悬停');
  });

  it('is reachable by keyboard focus', () => {
    render(<InfoHint text="键盘也能看" />);
    const button = screen.getByRole('button', { name: '查看说明' });
    fireEvent.focus(button);
    expect(screen.getByRole('tooltip').textContent).toContain('键盘也能看');
  });

  it('renders nothing when no text is provided', () => {
    const { container } = render(<InfoHint text="" />);
    expect(container.firstChild).toBeNull();
  });
});