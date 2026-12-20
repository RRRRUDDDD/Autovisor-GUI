import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { usePlaybackWindowControl } from './usePlaybackWindowControl';
import { tauriApi } from '../../lib/tauriApi';

function Harness({ running, isWindows = true, onRender }) {
  const ctrl = usePlaybackWindowControl({ running, isWindows });
  onRender?.(ctrl.windowState);
  return (
    <div>
      <span data-testid="state">
        {ctrl.windowState.available ? (ctrl.windowState.hidden ? 'hidden' : 'visible') : 'unavailable'}
      </span>
      <button type="button" onClick={() => void ctrl.togglePlaybackWindow()}>
        toggle
      </button>
    </div>
  );
}

async function flushMicrotasks(rounds = 6) {
  for (let i = 0; i < rounds; i += 1) {
    await Promise.resolve();
  }
}

describe('usePlaybackWindowControl', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it('bails out on identical poll snapshots and ignores stale poll results after user toggle', async () => {
    let resolveStalePoll;
    const browserWindowSpy = vi
      .spyOn(tauriApi, 'browserWindow')
      .mockResolvedValueOnce({ available: true, supported: true, hidden: false, foreground: true })
      .mockResolvedValueOnce({ available: true, supported: true, hidden: false, foreground: true })
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveStalePoll = resolve;
          })
      )
      .mockResolvedValueOnce({ available: true, supported: true, hidden: true, foreground: false });

    const renders = [];
    render(<Harness running={true} onRender={(st) => renders.push(st)} />);

    await act(async () => {
      await flushMicrotasks();
    });
    expect(screen.getByTestId('state').textContent).toBe('visible');
    const rendersAfterFirstPoll = renders.length;

    // Identical second poll should not trigger a state update / re-render
    await act(async () => {
      vi.advanceTimersByTime(3000);
      await flushMicrotasks();
    });
    expect(browserWindowSpy).toHaveBeenCalledTimes(2);
    expect(renders.length).toBe(rendersAfterFirstPoll);

    // Third poll starts and hangs in-flight while user toggles to hide
    await act(async () => {
      vi.advanceTimersByTime(3000);
      await flushMicrotasks();
    });
    expect(browserWindowSpy).toHaveBeenCalledTimes(3);

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'toggle' }));
      await flushMicrotasks();
    });
    expect(browserWindowSpy).toHaveBeenLastCalledWith('hide');
    expect(screen.getByTestId('state').textContent).toBe('hidden');

    // Stale in-flight poll resolves with old hidden=false; must be ignored
    await act(async () => {
      resolveStalePoll({ available: true, supported: true, hidden: false, foreground: true });
      await flushMicrotasks();
    });
    expect(screen.getByTestId('state').textContent).toBe('hidden');
  });
});
