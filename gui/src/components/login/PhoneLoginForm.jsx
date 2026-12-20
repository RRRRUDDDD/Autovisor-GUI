import { useState } from 'react';
import { AlertCircle, AlertTriangle, Eye, EyeOff, X } from 'lucide-react';
import Input from '../ui/Input';
import Label from '../ui/Label';

const ERROR_INPUT_CLS = 'border-error focus:border-error focus:ring-error/25';

export default function PhoneLoginForm({
  username,
  onChangeUsername,
  onBlurUsername,
  password,
  onChangePassword,
  onBlurPassword,
  showPassword,
  onToggleShowPassword,
  rememberCredentials,
  onChangeRemember,
  hasSavedPhone,
  loading,
  clearingSaved,
  onClearRemembered,
  fieldErrors = {},
  usernameInputRef,
  passwordInputRef,
  passwordPlaceholder = '请输入密码',
}) {
  const [capsLockOn, setCapsLockOn] = useState(false);

  const handlePasswordKeyEvent = (e) => {
    if (typeof e.getModifierState === 'function') {
      setCapsLockOn(e.getModifierState('CapsLock'));
    }
  };

  const usernameErr = fieldErrors.username || '';
  const passwordErr = fieldErrors.password || '';
  const passwordDescribedBy = [
    passwordErr ? 'login-password-error' : '',
    capsLockOn ? 'login-password-capslock' : '',
  ]
    .filter(Boolean)
    .join(' ') || undefined;

  return (
    <>
      <div className="space-y-1.5">
        <Label htmlFor="login-phone">手机号</Label>
        <div className="relative">
          <Input
            ref={usernameInputRef}
            id="login-phone"
            name="username"
            type="tel"
            inputMode="tel"
            autoComplete="username"
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            enterKeyHint="next"
            placeholder="请输入智慧树绑定手机号"
            value={username}
            disabled={loading}
            aria-invalid={Boolean(usernameErr)}
            aria-describedby={usernameErr ? 'login-phone-error' : undefined}
            onChange={(e) => onChangeUsername(e.target.value)}
            onBlur={onBlurUsername}
            className={`${username && !loading ? 'pr-9' : ''} ${usernameErr ? ERROR_INPUT_CLS : ''}`}
          />
          {username && !loading && (
            <button
              type="button"
              tabIndex={-1}
              onClick={() => {
                onChangeUsername('');
                usernameInputRef?.current?.focus();
              }}
              aria-label="清空手机号"
              className="absolute inset-y-0 right-0 flex w-9 items-center justify-center rounded-r-xl text-on-surface-variant hover:text-on-surface"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
        </div>
        {usernameErr && (
          <p id="login-phone-error" className="flex items-center gap-1.5 text-xs text-error">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{usernameErr}</span>
          </p>
        )}
      </div>

      <div className="space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <Label htmlFor="login-password">密码</Label>
          {capsLockOn && (
            <span
              id="login-password-capslock"
              className="inline-flex items-center gap-1 text-[11px] font-medium text-warning"
            >
              <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
              大写锁定已开启
            </span>
          )}
        </div>
        <div className="relative">
          <Input
            ref={passwordInputRef}
            id="login-password"
            name="password"
            type={showPassword ? 'text' : 'password'}
            autoComplete="current-password"
            enterKeyHint="done"
            placeholder={passwordPlaceholder}
            value={password}
            disabled={loading}
            aria-invalid={Boolean(passwordErr)}
            aria-describedby={passwordDescribedBy}
            onChange={(e) => onChangePassword(e.target.value)}
            onKeyDown={handlePasswordKeyEvent}
            onKeyUp={handlePasswordKeyEvent}
            onBlur={() => {
              setCapsLockOn(false);
              onBlurPassword?.();
            }}
            className={`pr-11 ${passwordErr ? ERROR_INPUT_CLS : ''}`}
          />
          <button
            type="button"
            onClick={onToggleShowPassword}
            disabled={loading}
            aria-pressed={showPassword}
            aria-label={showPassword ? '隐藏密码' : '显示密码'}
            className="absolute inset-y-0 right-0 flex w-11 items-center justify-center rounded-r-xl text-on-surface-variant hover:text-on-surface"
          >
            {showPassword ? (
              <EyeOff className="h-4 w-4" aria-hidden="true" />
            ) : (
              <Eye className="h-4 w-4" aria-hidden="true" />
            )}
          </button>
        </div>
        {passwordErr && (
          <p id="login-password-error" className="flex items-center gap-1.5 text-xs text-error">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{passwordErr}</span>
          </p>
        )}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
        <label className="flex cursor-pointer items-center gap-2.5 text-xs text-on-surface-variant">
          <input
            id="login-remember-credentials"
            name="rememberCredentials"
            type="checkbox"
            checked={rememberCredentials}
            disabled={loading}
            onChange={(e) => onChangeRemember(e.target.checked)}
            className="h-4 w-4 rounded accent-primary"
          />
          <span>记住账号密码</span>
        </label>
        {hasSavedPhone && (
          <button
            type="button"
            disabled={loading || clearingSaved}
            onClick={onClearRemembered}
            className="rounded-full px-2 py-0.5 text-[11px] font-medium text-on-surface-variant hover:bg-on-surface/[0.06] hover:text-error disabled:opacity-50"
          >
            清除已记住
          </button>
        )}
      </div>
    </>
  );
}
