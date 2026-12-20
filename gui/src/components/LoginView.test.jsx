import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import LoginView from './LoginView';
import { defaultConfig } from '../lib/configModel';
import { tauriApi } from '../lib/tauriApi';

afterEach(() => {
  vi.useRealTimers();
  cleanup();
  vi.restoreAllMocks();
});

const baseRuntime = {
  platform: 'windows',
  cookieExists: false,
  detectedBrowsers: [
    {
      id: 'edge',
      name: 'Microsoft Edge',
      driver: 'Edge',
      exePath: 'C:\\msedge.exe',
      recommended: true,
    },
  ],
  savedLogin: null,
};

describe('LoginView', () => {
  it('walks QR login state machine: waiting -> scanned -> confirmed -> triggers cookie login', async () => {
    vi.useFakeTimers();
    vi.spyOn(tauriApi, 'listenLoginStatus').mockResolvedValue(() => {});
    vi.spyOn(tauriApi, 'startQrLogin').mockResolvedValue({
      sessionId: 'qr-1',
      imageBase64: 'ZmFrZQ==',
    });
    const pollSpy = vi
      .spyOn(tauriApi, 'pollQrLogin')
      .mockResolvedValueOnce({ status: 'scanned' })
      .mockResolvedValueOnce({ status: 'confirmed' });
    const loginSpy = vi.spyOn(tauriApi, 'zhsLogin').mockResolvedValue({
      profile: { loggedIn: true, displayName: '扫码同学' },
      courses: [],
      cookieCount: 5,
    });
    const onLoginSuccess = vi.fn().mockResolvedValue(undefined);

    render(
      <LoginView
        runtime={baseRuntime}
        config={defaultConfig()}
        autoRestoreCookie={false}
        onLoginSuccess={onLoginSuccess}
      />
    );

    await act(async () => {
      fireEvent.click(screen.getByRole('tab', { name: /扫码登录/ }));
      await Promise.resolve();
    });
    expect(screen.getByText('请使用智慧树 / 知到 App 扫码')).toBeTruthy();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(pollSpy).toHaveBeenCalledTimes(1);
    expect(screen.getByText('已扫码，请在手机端确认登录')).toBeTruthy();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(pollSpy).toHaveBeenCalledTimes(2);
    expect(loginSpy).toHaveBeenCalledWith(
      expect.objectContaining({ mode: 'cookie', browserExe: 'C:\\msedge.exe' })
    );
    expect(onLoginSuccess).toHaveBeenCalledTimes(1);
  });

  it('submits encrypted saved password with useSavedPassword=true without plaintext and clears remembered login', async () => {
    vi.spyOn(tauriApi, 'listenLoginStatus').mockResolvedValue(() => {});
    const loginSpy = vi.spyOn(tauriApi, 'zhsLogin').mockResolvedValue({
      profile: { loggedIn: true, displayName: '张同学' },
      courses: [],
      cookieCount: 3,
    });
    const onLoginSuccess = vi.fn().mockResolvedValue(undefined);
    const onClearSavedLogin = vi.fn().mockResolvedValue({
      ...baseRuntime,
      savedLogin: null,
    });

    render(
      <LoginView
        runtime={{
          ...baseRuntime,
          savedLogin: {
            loginMode: 'phone',
            rememberPhone: true,
            phoneUsername: '13800138000',
            hasSavedPhonePassword: true,
          },
        }}
        config={defaultConfig()}
        autoRestoreCookie={false}
        onLoginSuccess={onLoginSuccess}
        onClearSavedLogin={onClearSavedLogin}
      />
    );

    const passwordInput = screen.getByLabelText('密码');
    expect(passwordInput.value).toBe('');
    expect(passwordInput.placeholder).toContain('已加密保存密码');

    // Submit directly without retyping password
    fireEvent.click(screen.getByRole('button', { name: /登录并自动识别课程/ }));
    await waitFor(() => expect(loginSpy).toHaveBeenCalledTimes(1));
    expect(loginSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        mode: 'phone',
        username: '13800138000',
        password: '',
        useSavedPassword: true,
        rememberCredentials: true,
      })
    );

    // Clear remembered credentials resets inputs and saved flag
    fireEvent.click(screen.getByRole('button', { name: '清除已记住' }));
    await waitFor(() => expect(onClearSavedLogin).toHaveBeenCalledWith('phone'));
    expect(screen.getByLabelText('手机号').value).toBe('');
    expect(screen.getByLabelText('密码').placeholder).toBe('请输入密码');
  });

  it('omits verbose credential persistence copy across modes and remember checkbox states', () => {
    vi.spyOn(tauriApi, 'listenLoginStatus').mockResolvedValue(() => {});

    render(
      <LoginView
        runtime={baseRuntime}
        config={defaultConfig()}
        autoRestoreCookie={false}
        onLoginSuccess={vi.fn()}
      />
    );

    expect(screen.queryByText(/不落盘/)).toBeNull();
    expect(screen.queryByText(/cookies\.json/)).toBeNull();
    expect(screen.queryByText(/已勾选记住/)).toBeNull();

    fireEvent.click(screen.getByRole('checkbox', { name: /记住账号密码/ }));
    expect(screen.queryByText(/cookies\.json/)).toBeNull();
    expect(screen.queryByText(/已勾选记住/)).toBeNull();

    fireEvent.click(screen.getByRole('tab', { name: '学号登录' }));
    fireEvent.click(screen.getByRole('checkbox', { name: /记住学校、学号和密码/ }));
    expect(screen.queryByText(/cookies\.json/)).toBeNull();
    expect(screen.queryByText(/已勾选记住/)).toBeNull();
  });

  it('validates phone login fields after interaction, clears on fix, and focuses first invalid field on submit', () => {
    vi.spyOn(tauriApi, 'listenLoginStatus').mockResolvedValue(() => {});
    const loginSpy = vi.spyOn(tauriApi, 'zhsLogin');

    render(
      <LoginView
        runtime={baseRuntime}
        config={defaultConfig()}
        autoRestoreCookie={false}
        onLoginSuccess={vi.fn()}
      />
    );

    const phoneInput = screen.getByLabelText('手机号');
    const passwordInput = screen.getByLabelText('密码');

    // No premature errors on initial load
    expect(phoneInput.getAttribute('aria-invalid')).toBe('false');
    expect(screen.queryByText(/请输入有效的 11 位中国大陆手机号/)).toBeNull();

    // Invalid 10-digit phone triggers error after blur and clears once corrected
    fireEvent.change(phoneInput, { target: { value: '1380013800' } });
    fireEvent.blur(phoneInput);
    expect(screen.getByText('请输入有效的 11 位中国大陆手机号')).toBeTruthy();
    expect(phoneInput.getAttribute('aria-invalid')).toBe('true');

    fireEvent.change(phoneInput, { target: { value: '13800138000' } });
    expect(screen.queryByText('请输入有效的 11 位中国大陆手机号')).toBeNull();
    expect(phoneInput.getAttribute('aria-invalid')).toBe('false');

    // Submit with missing password routes focus to password input
    fireEvent.click(screen.getByRole('button', { name: /登录并自动识别课程/ }));
    expect(screen.getByText('请输入登录密码')).toBeTruthy();
    expect(document.activeElement).toBe(passwordInput);
    expect(loginSpy).not.toHaveBeenCalled();
  });

  it('validates student login inputs, detects school search failure, and hints unbound school names', async () => {
    vi.spyOn(tauriApi, 'listenLoginStatus').mockResolvedValue(() => {});
    const searchSpy = vi
      .spyOn(tauriApi, 'searchSchools')
      .mockRejectedValueOnce(new Error('网络超时'))
      .mockResolvedValueOnce([{ schoolId: '1001', name: '清华大学' }]);
    const loginSpy = vi.spyOn(tauriApi, 'zhsLogin');

    render(
      <LoginView
        runtime={baseRuntime}
        config={defaultConfig()}
        autoRestoreCookie={false}
        onLoginSuccess={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole('tab', { name: '学号登录' }));

    const schoolInput = screen.getByLabelText('学校');
    fireEvent.focus(schoolInput);
    fireEvent.change(schoolInput, { target: { value: '清华' } });

    expect(await screen.findByText('网络超时')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    expect(await screen.findByText('清华大学')).toBeTruthy();
    expect(searchSpy).toHaveBeenCalledTimes(2);

    // Blur without selecting from dropdown shows unbound school hint
    fireEvent.blur(schoolInput);
    expect(screen.getByText('建议从下拉列表中选择学校，以确保精准匹配')).toBeTruthy();

    // Invalid student ID containing Chinese characters is rejected on blur
    const studentIdInput = screen.getByLabelText('大学学号');
    fireEvent.change(studentIdInput, { target: { value: '学号2024' } });
    fireEvent.blur(studentIdInput);
    expect(screen.getByText('学号格式不正确，请勿输入中文字符')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /登录并自动识别课程/ }));
    expect(document.activeElement).toBe(studentIdInput);
    expect(loginSpy).not.toHaveBeenCalled();
  });

  it('detects custom browser exePath, backend failures, offline state, and Caps Lock on password input', async () => {
    vi.spyOn(tauriApi, 'listenLoginStatus').mockResolvedValue(() => {});
    const onRestartBackend = vi.fn();

    const { rerender } = render(
      <LoginView
        runtime={{
          ...baseRuntime,
          detectedBrowsers: [],
          backendPhase: 'failed',
          backendError: '端口被占用',
        }}
        config={defaultConfig()}
        autoRestoreCookie={false}
        onLoginSuccess={vi.fn()}
        onRestartBackend={onRestartBackend}
      />
    );

    // Missing browser guidance & disabled submit
    expect(screen.getByText('未检测到 Edge / Chrome')).toBeTruthy();
    expect(screen.getByRole('button', { name: '选择浏览器' })).toBeTruthy();
    expect(screen.getByRole('button', { name: /登录并自动识别课程/ }).disabled).toBe(true);

    // Backend failure banner with retry action
    expect(screen.getByText('端口被占用')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '重试启动引擎' }));
    expect(onRestartBackend).toHaveBeenCalledTimes(1);

    // Custom browser exePath unlocks login even when detectedBrowsers is empty
    rerender(
      <LoginView
        runtime={{ ...baseRuntime, detectedBrowsers: [], backendPhase: 'ready' }}
        config={{ ...defaultConfig(), exePath: 'D:\\Portable\\chrome.exe', driver: 'Chrome' }}
        autoRestoreCookie={false}
        onLoginSuccess={vi.fn()}
        onRestartBackend={onRestartBackend}
      />
    );
    expect(screen.getByText('Google Chrome（自定义）')).toBeTruthy();
    expect(screen.getByRole('button', { name: /登录并自动识别课程/ }).disabled).toBe(false);

    // Caps Lock detection on password field
    const passwordInput = screen.getByLabelText('密码');
    const capsEvent = new KeyboardEvent('keydown', { key: 'A', bubbles: true });
    Object.defineProperty(capsEvent, 'getModifierState', {
      value: (key) => key === 'CapsLock',
    });
    act(() => {
      passwordInput.dispatchEvent(capsEvent);
    });
    expect(screen.getByText('大写锁定已开启')).toBeTruthy();

    // Offline / online network detection
    act(() => {
      window.dispatchEvent(new Event('offline'));
    });
    expect(screen.getByText(/当前网络已断开/)).toBeTruthy();
    act(() => {
      window.dispatchEvent(new Event('online'));
    });
    expect(screen.queryByText(/当前网络已断开/)).toBeNull();
  });
});
