import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import ProgressView from './ProgressView';
import { defaultConfig } from '../lib/configModel';
import { tauriApi } from '../lib/tauriApi';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('ProgressView', () => {
  it('renders idle empty state and navigates back to course queue', () => {
    const onBack = vi.fn();
    render(
      <ProgressView
        runState={{ status: 'idle', logs: [] }}
        config={defaultConfig()}
        onBack={onBack}
      />
    );

    expect(screen.getByText('当前暂无运行中的学习任务')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /前往课程队列/ }));
    expect(onBack).toHaveBeenCalledTimes(1);
  });

  it('requires two-click confirmation before invoking onStop while running', () => {
    const onStop = vi.fn();
    render(
      <ProgressView
        runState={{
          status: 'running',
          mode: 'study',
          stage: '播放视频',
          courseIndex: 1,
          courseTotal: 2,
          currentCourse: '高等数学',
          currentLesson: '1.1 极限',
          lessonProgress: 60,
          startedAt: Math.floor(Date.now() / 1000) - 90,
          logs: [{ seq: 1, timestamp: 1700000000, level: 'info', message: '开始播放视频' }],
        }}
        config={defaultConfig()}
        onStop={onStop}
        onBack={vi.fn()}
      />
    );

    expect(screen.getByText('学习中')).toBeTruthy();
    expect(screen.getByText('高等数学')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /停止任务/ }));
    expect(onStop).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: /确认停止/ }));
    expect(onStop).toHaveBeenCalledTimes(1);
  });

  it('shows terminal restart button and completed status when finished', () => {
    const onRestart = vi.fn();
    render(
      <ProgressView
        runState={{
          status: 'completed',
          mode: 'study',
          stage: '已结束',
          courseIndex: 1,
          courseTotal: 1,
          currentCourse: '大学物理',
          lessonProgress: 100,
          startedAt: 1700000000,
          finishedAt: 1700000600,
          logs: [{ seq: 1, timestamp: 1700000600, level: 'success', message: '全部课程完成' }],
        }}
        config={defaultConfig()}
        onRestart={onRestart}
        onBack={vi.fn()}
      />
    );

    expect(screen.getByText('已完成')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /再次运行/ }));
    expect(onRestart).toHaveBeenCalledTimes(1);
  });

  it('shows persistent warning banner and warning badge when completed with criticalFailure', () => {
    render(
      <ProgressView
        runState={{
          status: 'completed',
          mode: 'study',
          stage: '已结束',
          courseIndex: 1,
          courseTotal: 1,
          currentCourse: '高等数学',
          lessonProgress: 100,
          criticalFailure: true,
          criticalFailureReason: '期末考试存在图片题未作答，未自动交卷',
          logs: [{ seq: 1, timestamp: 1700000600, level: 'warning', message: '考试未交卷' }],
        }}
        config={defaultConfig()}
        onRestart={vi.fn()}
        onBack={vi.fn()}
      />
    );

    expect(screen.getByText('已完成（考试异常）')).toBeTruthy();
    expect(screen.queryByText(/^已完成$/)).toBeNull();
    const banner = screen.getByRole('alert', { name: '正式考试异常提醒' });
    expect(banner.textContent).toContain('期末考试存在图片题未作答，未自动交卷');
  });

  it('keeps criticalFailure banner visible after stopped/cancelled with fallback text', () => {
    render(
      <ProgressView
        runState={{
          status: 'stopped',
          mode: 'study',
          stage: '已停止',
          criticalFailure: true,
          criticalFailureReason: '',
          logs: [{ seq: 1, timestamp: 1700000600, level: 'warning', message: '已停止' }],
        }}
        config={defaultConfig()}
        onRestart={vi.fn()}
        onBack={vi.fn()}
      />
    );

    const banner = screen.getByRole('alert', { name: '正式考试异常提醒' });
    expect(banner.textContent).toContain('正式考试存在未完成或异常项，请人工检查');
  });

  it('gates mastery progress bar to AI-smart non-review study runs or known masteryTotal > 0', () => {
    const baseState = {
      status: 'running',
      mode: 'study',
      stage: '播放视频',
      logs: [{ seq: 1, timestamp: 1700000000, level: 'info', message: '运行中' }],
    };

    // Non-AI-smart course -> hidden
    const { rerender } = render(
      <ProgressView
        runState={{ ...baseState, catalogType: 'shared', masteryTotal: 0 }}
        config={defaultConfig()}
        onBack={vi.fn()}
      />
    );
    expect(screen.queryByLabelText('掌握度达标进度')).toBeNull();

    // AI-smart in review mode -> hidden
    rerender(
      <ProgressView
        runState={{ ...baseState, catalogType: 'ai-smart', reviewMode: true, masteryTotal: 0 }}
        config={defaultConfig()}
        onBack={vi.fn()}
      />
    );
    expect(screen.queryByLabelText('掌握度达标进度')).toBeNull();

    // Diagnostics mode -> hidden
    rerender(
      <ProgressView
        runState={{ ...baseState, mode: 'check_course', catalogType: 'ai-smart', masteryTotal: 0 }}
        config={defaultConfig()}
        onBack={vi.fn()}
      />
    );
    expect(screen.queryByLabelText('掌握度达标进度')).toBeNull();

    // AI-smart study mode -> visible
    rerender(
      <ProgressView
        runState={{ ...baseState, catalogType: 'ai-smart', reviewMode: false, masteryTotal: 0 }}
        config={defaultConfig()}
        onBack={vi.fn()}
      />
    );
    expect(screen.getByLabelText('掌握度达标进度')).toBeTruthy();

    // AI-smart quizOnlyMode -> visible and displays quiz-only status
    rerender(
      <ProgressView
        runState={{ ...baseState, catalogType: 'ai-smart', quizOnlyMode: true, masteryTotal: 0 }}
        config={defaultConfig()}
        onBack={vi.fn()}
      />
    );
    expect(screen.getByText('做题模式进度监控（仅作业/考试）')).toBeTruthy();
    expect(screen.getByText('做题中')).toBeTruthy();
    expect(screen.getByLabelText('掌握度达标进度')).toBeTruthy();

    // Non-AI-smart with masteryTotal > 0 -> visible
    rerender(
      <ProgressView
        runState={{
          ...baseState,
          catalogType: '',
          masteryTotal: 10,
          masteryDone: 8,
          masteryPercent: 80,
        }}
        config={defaultConfig()}
        onBack={vi.fn()}
      />
    );
    expect(screen.getByLabelText('掌握度达标进度')).toBeTruthy();
    expect(screen.getByText(/8 \/ 10/)).toBeTruthy();
  });

  it('hides Windows-only playback window controls on non-Windows and when unsupported/unavailable, omits redundant hotkey hint, and surfaces toggle errors', async () => {
    const runningState = {
      status: 'running',
      mode: 'study',
      stage: '播放视频',
      logs: [{ seq: 1, timestamp: 1700000000, level: 'info', message: '运行中' }],
    };

    // 1. Non-Windows platform: no window controls or hotkey hint
    const { rerender } = render(
      <ProgressView
        runState={runningState}
        config={{ ...defaultConfig(), autoHideOnBlurSeconds: 15 }}
        runtime={{ platform: 'linux' }}
        onBack={vi.fn()}
      />
    );
    expect(screen.queryByText(/播放窗口/)).toBeNull();
    expect(screen.queryByText(/Ctrl\+Alt\+H/)).toBeNull();

    // 2. Windows platform with unavailable browser: no "前台" label, active button, or redundant auto-hide/hotkey hint
    const windowSpy = vi
      .spyOn(tauriApi, 'browserWindow')
      .mockResolvedValueOnce({ available: false, supported: true, hidden: false, foreground: false });

    rerender(
      <ProgressView
        runState={runningState}
        config={{ ...defaultConfig(), autoHideOnBlurSeconds: 15 }}
        runtime={{ platform: 'windows' }}
        onBack={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(windowSpy).toHaveBeenCalledWith('status');
    });
    expect(screen.getByText('播放窗口 · 等待浏览器就绪')).toBeTruthy();
    expect(screen.queryByText(/前台/)).toBeNull();
    expect(screen.queryByRole('button', { name: /移出屏幕/ })).toBeNull();
    expect(screen.queryByText(/自动移出/)).toBeNull();
    expect(screen.queryByText(/Ctrl\+Alt\+H/)).toBeNull();

    // 3. Available window toggle returning ok: false surfaces error feedback
    cleanup();
    const toggleSpy = vi
      .spyOn(tauriApi, 'browserWindow')
      .mockResolvedValueOnce({ available: true, supported: true, hidden: false, foreground: true })
      .mockResolvedValueOnce({
        ok: false,
        available: true,
        supported: true,
        hidden: false,
        foreground: true,
        error: '无法定位播放窗口句柄',
      });

    render(
      <ProgressView
        runState={runningState}
        config={{ ...defaultConfig(), autoHideOnBlurSeconds: 90 }}
        runtime={{ platform: 'windows' }}
        onBack={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /移出屏幕/ })).toBeTruthy();
    });
    expect(screen.queryByText(/自动移出/)).toBeNull();
    expect(screen.queryByText(/Ctrl\+Alt\+H/)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /移出屏幕/ }));
    await waitFor(() => {
      expect(toggleSpy).toHaveBeenCalledWith('hide');
      expect(screen.getByText('无法定位播放窗口句柄')).toBeTruthy();
    });
  });
});
