import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import InfoHint from './InfoHint';

afterEach(() => {
  cleanup();
});

describe('InfoHint', () => {
  it('renders a help icon with the explanation as native tooltip', () => {
    render(<InfoHint text="这里的掌握度和 App 不同，以 App 为准" />);
    const button = screen.getByRole('button', { name: '查看说明' });
    expect(button).toBeTruthy();
    expect(button.getAttribute('title')).toContain('以 App 为准');
  });

  it('renders nothing when no text is provided', () => {
    const { container } = render(<InfoHint text="" />);
    expect(container.firstChild).toBeNull();
  });
});