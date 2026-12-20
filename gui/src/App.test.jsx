import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { cleanup, render, screen, fireEvent, waitFor } from '@testing-library/react';
import App from './App';
import WindowBehaviorCard from './components/settings/WindowBehaviorCard';
import { tauriApi } from './lib/tauriApi';
import { defaultConfig } from './lib/configModel';
import { PRE_REVIEW_LIMIT_STORAGE_KEY } from './lib/reviewLimitStore';

describe('App UI flows', () => {
  beforeEach(async () => {
    window.localStorage.clear();
    document.documentElement.classList.remove('dark');
    await tauriApi.clearCookies();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('shows pre-login screen with auto-detected browser, supports student ID login, auto-populates courses, navigates M3 rail, toggles dark theme, and logs out cleanly', async () => {
    render(<App />);

    // 1. Starts on pre-login view and displays auto-detected device browser
    await waitFor(() => {
      expect(screen.getByText('知到 · 智慧树自动化学习助手')).toBeTruthy();
    });
    expect(screen.queryByText(/v1\.0\.0/i)).toBeNull();
    expect(screen.getByText('Google Chrome')).toBeTruthy();

    // 2. Switch to 学号登录 tab, search & select school, fill student ID + password
    fireEvent.click(screen.getByRole('tab', { name: '学号登录' }));
    const schoolInput = screen.getByLabelText('学校');
    fireEvent.focus(schoolInput);
    fireEvent.change(schoolInput, { target: { value: '清华' } });

    await waitFor(() => {
      expect(screen.getByText('清华大学')).toBeTruthy();
    });
    fireEvent.click(screen.getByText('清华大学'));

    fireEvent.change(screen.getByLabelText('大学学号'), { target: { value: '20230001' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'secret123' } });

    fireEvent.click(screen.getByRole('button', { name: /登录并自动识别课程/ }));

    // 3. Enters workspace with auto-discovered courses and AI mastery controls
    await waitFor(() => {
      expect(screen.getByText('选择课程并配置刷课参数')).toBeTruthy();
    });
    expect(screen.queryByText(/Autovisor v/i)).toBeNull();
    expect(screen.getByText('高等数学（上）')).toBeTruthy();
    expect(screen.getByText('人工智能导论')).toBeTruthy();
    expect(screen.getByText(/已选 0 \/ 共 2/)).toBeTruthy();
    expect(screen.getByRole('radio', { name: '标准学习' }).getAttribute('aria-checked')).toBe('true');
    expect(screen.getByRole('radio', { name: '复习刷分' })).toBeTruthy();
    expect(screen.getByRole('radio', { name: '仅做题' })).toBeTruthy();
    expect(screen.getByText('刷课任务完成后自动关机')).toBeTruthy();
    expect(screen.queryByText('AI 智慧课自动刷掌握度')).toBeNull();
    expect(screen.queryByText('运行环境与进阶配置')).toBeNull();
    const studyRegion = screen.getByRole('region', { name: '任务参数' });
    const studySwitches = Array.from(studyRegion.querySelectorAll('input[type="checkbox"]')).map((el) => el.id);
    expect(studySwitches).toEqual([
      'enableAutoCaptcha',
      'soundOff',
      'enableHideWindow',
      'fullResourceRecheck',
      'shutdownOnComplete',
    ]);
    fireEvent.click(screen.getByRole('radio', { name: '复习刷分' }));
    expect(screen.getByRole('button', { name: '开始复习刷分' })).toBeTruthy();
    expect(screen.getByLabelText('单门课程时长限制（分钟，0 为不限）').value).toBe('30');
    fireEvent.click(screen.getByRole('radio', { name: '仅做题' }));
    expect(screen.getByRole('button', { name: '开始做题检测' })).toBeTruthy();
    expect(screen.getByRole('radio', { name: '复习刷分' }).getAttribute('aria-checked')).toBe('false');
    fireEvent.click(screen.getByRole('radio', { name: '标准学习' }));
    expect(screen.getByRole('button', { name: '开始刷课' })).toBeTruthy();
    expect(screen.getByLabelText('单门课程时长限制（分钟，0 为不限）').value).toBe('0');

    // 4. Navigates to 系统设置, verifies categorized settings tabs & controls, and toggles dark theme from rail
    fireEvent.click(screen.getByText('系统设置'));
    expect(screen.getByText('AI 答题、浏览器、推送通知与凭证日志')).toBeTruthy();
    const settingsTabs = screen.getAllByRole('tab').map((el) => el.textContent);
    expect(settingsTabs).toEqual(['答题与 AI', '浏览器与窗口', '通知与账号', '日志与系统']);
    expect(screen.getAllByRole('heading', { level: 2 }).map((el) => el.textContent)).toEqual([
      '智能答题引擎',
      '课程作答策略',
    ]);
    expect(screen.getByText('AI 智慧课自动刷掌握度')).toBeTruthy();
    expect(screen.getByLabelText('掌握度目标（%）')).toBeTruthy();
    expect(screen.getByText('已作答保存的题目仍重新作答')).toBeTruthy();
    expect(screen.getByLabelText('模型服务商')).toBeTruthy();
    expect(screen.getByLabelText('接口协议')).toBeTruthy();
    expect(screen.getByLabelText('API Base URL')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('模型服务商'), { target: { value: 'anthropic' } });
    expect(screen.getByLabelText('接口协议').value).toBe('anthropic');
    expect(screen.getByLabelText('API Base URL').value).toBe('https://api.anthropic.com');
    fireEvent.change(screen.getByLabelText('模型服务商'), { target: { value: 'ollama' } });
    expect(screen.getByLabelText('接口协议').value).toBe('ollama');
    fireEvent.click(screen.getByRole('button', { name: '测试模型连接' }));
    await waitFor(() => {
      expect(screen.getByText(/连接成功/)).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('tab', { name: '浏览器与窗口' }));
    expect(screen.getAllByRole('heading', { level: 2 }).map((el) => el.textContent)).toEqual([
      '浏览器与网络',
      '桌面窗口',
    ]);

    fireEvent.click(screen.getByRole('tab', { name: '通知与账号' }));
    expect(screen.getAllByRole('heading', { level: 2 }).map((el) => el.textContent)).toEqual([
      '消息推送通知',
      '智慧树登录 Cookie 管理',
    ]);
    expect(screen.getByLabelText('通知服务').value).toBe('Windows');
    expect(screen.queryByLabelText('通知 URL')).toBeNull();
    fireEvent.change(screen.getByLabelText('通知服务'), { target: { value: 'Telegram' } });
    expect(screen.getByLabelText('通知 URL')).toBeTruthy();
    expect(screen.getByLabelText('Chat ID')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('通知服务'), { target: { value: 'Windows' } });
    expect(screen.queryByLabelText('通知 URL')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '发送测试推送' }));
    await waitFor(() => {
      expect(screen.getByText(/Windows 系统通知发送成功/)).toBeTruthy();
    });
    expect(screen.getByRole('button', { name: '从 JSON 文件导入 Cookie' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '清除本地 Cookie' })).toBeTruthy();

    fireEvent.click(screen.getByRole('tab', { name: '日志与系统' }));
    expect(screen.getAllByRole('heading', { level: 2 }).map((el) => el.textContent)).toEqual([
      '运行环境与版本',
      '历史运行日志',
    ]);
    expect(screen.getByText('暂无历史日志文件')).toBeTruthy();
    expect(screen.queryByText('环境与诊断')).toBeNull();
    expect(screen.queryByText('依赖下载镜像源')).toBeNull();
    expect(screen.queryByText('应用外观与运行环境')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: '切换到深色模式' }));
    expect(document.documentElement.classList.contains('dark')).toBe(true);

    // 5. Navigates to 运行监控 (idle empty state)
    fireEvent.click(screen.getByText('运行监控'));
    expect(screen.getByText('当前暂无运行中的学习任务')).toBeTruthy();

    // 6. Logs out back to pre-login screen
    fireEvent.click(screen.getByRole('button', { name: /退出登录/ }));
    await waitFor(() => {
      expect(screen.getByRole('tab', { name: '手机号登录' })).toBeTruthy();
    });
  });

  it('preserves custom autoHideOnBlurSeconds in WindowBehaviorCard and gates non-Windows platforms', () => {
    const onUpdateConfig = vi.fn();
    const { rerender } = render(
      <WindowBehaviorCard
        closeBehavior="ask"
        onChangeCloseBehavior={vi.fn()}
        config={{ autoHideOnBlurSeconds: 120 }}
        onUpdateConfig={onUpdateConfig}
        isWindows={true}
      />
    );

    const select = screen.getByLabelText('浏览器失焦后');
    expect(select.disabled).toBe(false);
    expect(select.value).toBe('120');
    expect(screen.getByRole('option', { name: /自定义（2 分钟后移出屏幕外）/ })).toBeTruthy();

    rerender(
      <WindowBehaviorCard
        closeBehavior="ask"
        onChangeCloseBehavior={vi.fn()}
        config={{ autoHideOnBlurSeconds: 45 }}
        onUpdateConfig={onUpdateConfig}
        isWindows={false}
      />
    );

    const disabledSelect = screen.getByLabelText('浏览器失焦后（仅 Windows 可用）');
    expect(disabledSelect.disabled).toBe(true);
    expect(disabledSelect.value).toBe('45');
    expect(screen.getByRole('option', { name: /自定义（45 秒后移出屏幕外）/ })).toBeTruthy();
    expect(screen.getByText(/仅支持 Windows 系统/)).toBeTruthy();
  });

  it('surfaces criticalFailure warning badge and persistent alert in App progress view after completion', async () => {
    vi.spyOn(tauriApi, 'getRunState').mockResolvedValue({
      status: 'completed',
      mode: 'study',
      reviewMode: false,
      shutdownOnComplete: false,
      shutdown: null,
      startedAt: 1700000000,
      finishedAt: 1700000120,
      exitCode: 0,
      stage: '已结束',
      courseIndex: 1,
      courseTotal: 1,
      currentCourse: '高等数学',
      catalogType: 'shared',
      currentLesson: '正式考试',
      lessonProgress: 100,
      progressDesc: '',
      remainingMinutes: 0,
      courseElapsedMin: 2,
      completedLessons: [],
      needsAttention: '',
      criticalFailure: true,
      criticalFailureReason: '正式考试自动作答异常，请人工核对并交卷',
      errorMessage: '',
      logFilePath: '',
      logs: [{ seq: 1, timestamp: 1700000120, level: 'warning', message: '考试失败' }],
      logsTruncated: false,
    });

    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole('tab', { name: '手机号登录' })).toBeTruthy();
    });
    fireEvent.click(screen.getByRole('tab', { name: '手机号登录' }));
    fireEvent.change(screen.getByLabelText('手机号'), { target: { value: '13800138000' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'secret123' } });
    fireEvent.click(screen.getByRole('button', { name: /登录并自动识别课程/ }));

    await waitFor(() => {
      expect(screen.getByText('选择课程并配置刷课参数')).toBeTruthy();
    });

    fireEvent.click(screen.getByText('运行监控'));

    await waitFor(() => {
      expect(screen.getByText('已完成（考试异常）')).toBeTruthy();
    });
    const alertBanner = screen.getByRole('alert', { name: '正式考试异常提醒' });
    expect(alertBanner.textContent).toContain('正式考试自动作答异常，请人工核对并交卷');
  });

  it('restores persisted pre-review limitMaxTime when App restarts in review mode and switches back to standard', async () => {
    window.localStorage.setItem(PRE_REVIEW_LIMIT_STORAGE_KEY, '0');
    vi.spyOn(tauriApi, 'loadConfig').mockResolvedValue({
      ...defaultConfig(),
      reviewMode: true,
      quizOnlyMode: false,
      limitMaxTime: 25,
    });

    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole('tab', { name: '手机号登录' })).toBeTruthy();
    });
    fireEvent.click(screen.getByRole('tab', { name: '手机号登录' }));
    fireEvent.change(screen.getByLabelText('手机号'), { target: { value: '13800138000' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'secret123' } });
    fireEvent.click(screen.getByRole('button', { name: /登录并自动识别课程/ }));

    await waitFor(() => {
      expect(screen.getByRole('radio', { name: '复习刷分' }).getAttribute('aria-checked')).toBe('true');
    });
    expect(screen.getByLabelText('单门课程时长限制（分钟，0 为不限）').value).toBe('25');

    fireEvent.click(screen.getByRole('radio', { name: '标准学习' }));
    expect(screen.getByRole('radio', { name: '标准学习' }).getAttribute('aria-checked')).toBe('true');
    expect(screen.getByLabelText('单门课程时长限制（分钟，0 为不限）').value).toBe('0');
    expect(window.localStorage.getItem(PRE_REVIEW_LIMIT_STORAGE_KEY)).toBeNull();
  });
});
