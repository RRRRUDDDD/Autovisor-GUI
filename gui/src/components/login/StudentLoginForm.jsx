import { useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Eye,
  EyeOff,
  Loader2,
  RefreshCw,
  Search,
  X,
} from 'lucide-react';
import Input from '../ui/Input';
import Label from '../ui/Label';
import { tauriApi } from '../../lib/tauriApi';

const ERROR_INPUT_CLS = 'border-error focus:border-error focus:ring-error/25';

export default function StudentLoginForm({
  schoolQuery,
  onChangeSchoolQuery,
  onBlurSchool,
  selectedSchool,
  onSelectSchool,
  studentId,
  onChangeStudentId,
  onBlurStudentId,
  password,
  onChangePassword,
  onBlurPassword,
  showPassword,
  onToggleShowPassword,
  rememberCredentials,
  onChangeRemember,
  hasSavedStudent,
  effectiveProxy,
  loading,
  clearingSaved,
  mountedRef,
  onClearRemembered,
  fieldErrors = {},
  schoolHint = '',
  schoolInputRef,
  studentIdInputRef,
  passwordInputRef,
  passwordPlaceholder = '请输入密码',
}) {
  const [schoolOptions, setSchoolOptions] = useState([]);
  const [schoolLoading, setSchoolLoading] = useState(false);
  const [schoolFetchError, setSchoolFetchError] = useState('');
  const [schoolDropdownOpen, setSchoolDropdownOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [searchNonce, setSearchNonce] = useState(0);
  const [capsLockOn, setCapsLockOn] = useState(false);
  const schoolBoxRef = useRef(null);
  const schoolOptionsQueryRef = useRef(null);

  const tryAutoBindExactSchool = (query, options) => {
    const trimmed = String(query || '').trim();
    if (!trimmed || selectedSchool?.schoolId) return;
    if (schoolOptionsQueryRef.current !== trimmed) return;
    const exact = options.find((item) => item?.name?.trim() === trimmed);
    if (exact) {
      onSelectSchool(exact);
    }
  };

  useEffect(() => {
    if (!schoolDropdownOpen) return undefined;
    const onPointerDown = (e) => {
      if (schoolBoxRef.current && !schoolBoxRef.current.contains(e.target)) {
        setSchoolDropdownOpen(false);
      }
    };
    document.addEventListener('mousedown', onPointerDown);
    return () => document.removeEventListener('mousedown', onPointerDown);
  }, [schoolDropdownOpen]);

  useEffect(() => {
    if (!schoolDropdownOpen) return undefined;
    let cancelled = false;
    const trimmedQuery = schoolQuery.trim();
    setSchoolLoading(true);
    setSchoolFetchError('');
    const timer = setTimeout(async () => {
      try {
        const list = await tauriApi.searchSchools(trimmedQuery, effectiveProxy);
        if (!cancelled && mountedRef.current) {
          const nextList = Array.isArray(list) ? list : [];
          schoolOptionsQueryRef.current = trimmedQuery;
          setSchoolOptions(nextList);
          setActiveIndex(nextList.length > 0 ? 0 : -1);
          setSchoolFetchError('');
        }
      } catch (err) {
        if (!cancelled && mountedRef.current) {
          schoolOptionsQueryRef.current = null;
          setSchoolOptions([]);
          setActiveIndex(-1);
          setSchoolFetchError(err?.message || '高校列表加载失败，请检查网络或代理设置');
        }
      } finally {
        if (!cancelled && mountedRef.current) {
          setSchoolLoading(false);
        }
      }
    }, 180);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [schoolQuery, schoolDropdownOpen, effectiveProxy, mountedRef, searchNonce]);

  const pickSchool = (item) => {
    onSelectSchool(item);
    onChangeSchoolQuery(item.name);
    setSchoolDropdownOpen(false);
    setActiveIndex(-1);
  };

  const handleSchoolKeyDown = (e) => {
    if (e.nativeEvent?.isComposing) return;
    if (!schoolDropdownOpen) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setSchoolDropdownOpen(true);
      }
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (schoolOptions.length > 0) {
        setActiveIndex((prev) => (prev + 1) % schoolOptions.length);
      }
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (schoolOptions.length > 0) {
        setActiveIndex((prev) => (prev <= 0 ? schoolOptions.length - 1 : prev - 1));
      }
    } else if (e.key === 'Enter' && schoolOptions.length > 0 && activeIndex >= 0) {
      e.preventDefault();
      const target = schoolOptions[activeIndex];
      if (target) {
        pickSchool(target);
        studentIdInputRef?.current?.focus();
      }
    } else if (e.key === 'Escape') {
      e.preventDefault();
      setSchoolDropdownOpen(false);
    }
  };

  const handlePasswordKeyEvent = (e) => {
    if (typeof e.getModifierState === 'function') {
      setCapsLockOn(e.getModifierState('CapsLock'));
    }
  };

  const schoolErr = fieldErrors.school || '';
  const studentIdErr = fieldErrors.studentId || '';
  const passwordErr = fieldErrors.password || '';
  const showSchoolHint = !schoolErr && !schoolDropdownOpen && Boolean(schoolHint);
  const schoolDescribedBy = schoolErr
    ? 'login-school-error'
    : showSchoolHint
      ? 'login-school-hint'
      : undefined;
  const passwordDescribedBy =
    [
      passwordErr ? 'login-student-password-error' : '',
      capsLockOn ? 'login-student-password-capslock' : '',
    ]
      .filter(Boolean)
      .join(' ') || undefined;
  const activeOptionId =
    schoolDropdownOpen && activeIndex >= 0 && schoolOptions[activeIndex]
      ? `login-school-opt-${schoolOptions[activeIndex].schoolId}`
      : undefined;

  return (
    <>
      <div className="space-y-1.5" ref={schoolBoxRef}>
        <Label htmlFor="login-school">学校</Label>
        <div className="relative">
          <Search
            className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-on-surface-variant"
            aria-hidden="true"
          />
          <Input
            ref={schoolInputRef}
            id="login-school"
            name="school"
            type="text"
            role="combobox"
            aria-expanded={schoolDropdownOpen}
            aria-autocomplete="list"
            aria-controls="login-school-listbox"
            aria-activedescendant={activeOptionId}
            aria-invalid={Boolean(schoolErr)}
            aria-describedby={schoolDescribedBy}
            autoComplete="off"
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            enterKeyHint="next"
            placeholder="输入学校名称关键字搜索（如：清华大学）"
            value={schoolQuery}
            disabled={loading}
            onFocus={() => setSchoolDropdownOpen(true)}
            onKeyDown={handleSchoolKeyDown}
            onBlur={(e) => {
              const nextTarget = e.relatedTarget;
              if (nextTarget && schoolBoxRef.current?.contains(nextTarget)) {
                return;
              }
              tryAutoBindExactSchool(schoolQuery, schoolOptions);
              setSchoolDropdownOpen(false);
              onBlurSchool?.();
            }}
            onChange={(e) => {
              onChangeSchoolQuery(e.target.value);
              onSelectSchool(null);
              setSchoolDropdownOpen(true);
            }}
            className={`pl-10 pr-9 ${schoolErr ? ERROR_INPUT_CLS : ''}`}
          />
          {schoolQuery && !loading && (
            <button
              type="button"
              tabIndex={-1}
              onClick={() => {
                onChangeSchoolQuery('');
                onSelectSchool(null);
                setSchoolDropdownOpen(true);
                schoolInputRef?.current?.focus();
              }}
              aria-label="清空学校"
              className="absolute inset-y-0 right-0 flex w-9 items-center justify-center rounded-r-xl text-on-surface-variant hover:text-on-surface"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}

          {schoolDropdownOpen && (
            <div
              id="login-school-listbox"
              role="listbox"
              aria-label="匹配学校列表"
              className="absolute left-0 right-0 top-[calc(100%+6px)] z-30 max-h-52 overflow-y-auto rounded-2xl bg-surface-container-high p-1.5 shadow-elevation-3"
            >
              {schoolLoading ? (
                <div className="flex items-center justify-center gap-2 py-4 text-xs text-on-surface-variant">
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" aria-hidden="true" />
                  正在检索智慧树高校库...
                </div>
              ) : schoolFetchError ? (
                <div className="flex flex-col items-center gap-2 px-3 py-3 text-center text-xs text-error">
                  <span className="inline-flex items-center gap-1.5">
                    <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    {schoolFetchError}
                  </span>
                  <button
                    type="button"
                    onClick={() => setSearchNonce((n) => n + 1)}
                    className="inline-flex items-center gap-1 rounded-full bg-surface-container-highest px-2.5 py-1 text-[11px] font-medium text-on-surface hover:bg-on-surface/10"
                  >
                    <RefreshCw className="h-3 w-3" aria-hidden="true" />
                    重试
                  </button>
                </div>
              ) : schoolOptions.length === 0 ? (
                <p className="px-3 py-3 text-center text-xs text-on-surface-variant">
                  未找到匹配学校，可直接输入完整校名继续登录
                </p>
              ) : (
                schoolOptions.map((item, idx) => {
                  const picked = selectedSchool?.schoolId === item.schoolId;
                  const highlighted = idx === activeIndex;
                  return (
                    <button
                      key={item.schoolId}
                      id={`login-school-opt-${item.schoolId}`}
                      type="button"
                      role="option"
                      aria-selected={picked}
                      onMouseEnter={() => setActiveIndex(idx)}
                      onClick={() => pickSchool(item)}
                      className={`flex w-full items-center justify-between rounded-xl px-3.5 py-2.5 text-left text-[13px] transition-colors ${
                        picked
                          ? 'bg-secondary-container font-medium text-on-secondary-container'
                          : highlighted
                            ? 'bg-on-surface/[0.08] text-on-surface'
                            : 'text-on-surface hover:bg-on-surface/[0.06]'
                      }`}
                    >
                      <span className="truncate">{item.name}</span>
                      {picked && (
                        <CheckCircle2 className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                      )}
                    </button>
                  );
                })
              )}
            </div>
          )}
        </div>
        {schoolErr ? (
          <p id="login-school-error" className="flex items-center gap-1.5 text-xs text-error">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{schoolErr}</span>
          </p>
        ) : selectedSchool?.schoolId ? (
          <p className="flex items-center gap-1.5 text-[11px] font-medium text-success">
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            已选择：{selectedSchool.name}
          </p>
        ) : showSchoolHint ? (
          <p id="login-school-hint" className="flex items-center gap-1.5 text-[11px] text-warning">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{schoolHint}</span>
          </p>
        ) : null}
      </div>

      <div className="space-y-1.5">
        <Label htmlFor="login-student-id">大学学号</Label>
        <div className="relative">
          <Input
            ref={studentIdInputRef}
            id="login-student-id"
            name="studentId"
            type="text"
            autoComplete="username"
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            enterKeyHint="next"
            placeholder="请输入学号"
            value={studentId}
            disabled={loading}
            aria-invalid={Boolean(studentIdErr)}
            aria-describedby={studentIdErr ? 'login-student-id-error' : undefined}
            onChange={(e) => onChangeStudentId(e.target.value)}
            onBlur={onBlurStudentId}
            className={`${studentId && !loading ? 'pr-9' : ''} ${studentIdErr ? ERROR_INPUT_CLS : ''}`}
          />
          {studentId && !loading && (
            <button
              type="button"
              tabIndex={-1}
              onClick={() => {
                onChangeStudentId('');
                studentIdInputRef?.current?.focus();
              }}
              aria-label="清空学号"
              className="absolute inset-y-0 right-0 flex w-9 items-center justify-center rounded-r-xl text-on-surface-variant hover:text-on-surface"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
        </div>
        {studentIdErr && (
          <p id="login-student-id-error" className="flex items-center gap-1.5 text-xs text-error">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{studentIdErr}</span>
          </p>
        )}
      </div>

      <div className="space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <Label htmlFor="login-student-password">密码</Label>
          {capsLockOn && (
            <span
              id="login-student-password-capslock"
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
            id="login-student-password"
            name="studentPassword"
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
          <p
            id="login-student-password-error"
            className="flex items-center gap-1.5 text-xs text-error"
          >
            <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{passwordErr}</span>
          </p>
        )}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
        <label className="flex cursor-pointer items-center gap-2.5 text-xs text-on-surface-variant">
          <input
            id="login-remember-student-credentials"
            name="rememberStudentCredentials"
            type="checkbox"
            checked={rememberCredentials}
            disabled={loading}
            onChange={(e) => onChangeRemember(e.target.checked)}
            className="h-4 w-4 rounded accent-primary"
          />
          <span>记住学校、学号和密码</span>
        </label>
        {hasSavedStudent && (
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
