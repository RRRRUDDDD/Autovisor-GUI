import { inferBrowserDriver } from '../../lib/configModel';

const MAINLAND_PHONE_RE = /^1[3-9]\d{9}$/;
const PURE_DIGITS_RE = /^\d+$/;
const CHINESE_CHAR_RE = /[\u4e00-\u9fa5]/;
const ALLOWED_ACCOUNT_RE = /^[A-Za-z0-9_.@-]+$/;

export function validatePhoneAccount(raw) {
  const trimmed = String(raw || '').trim();
  if (!trimmed) {
    return '请输入手机号或账号';
  }
  if (/\s/.test(trimmed)) {
    return '手机号或账号不能包含空格';
  }
  if (PURE_DIGITS_RE.test(trimmed)) {
    if (!MAINLAND_PHONE_RE.test(trimmed)) {
      return '请输入有效的 11 位中国大陆手机号';
    }
    return '';
  }
  if (CHINESE_CHAR_RE.test(trimmed) || !ALLOWED_ACCOUNT_RE.test(trimmed)) {
    return '手机号或账号格式不正确';
  }
  if (trimmed.length < 4) {
    return '请输入完整的手机号或账号';
  }
  return '';
}

export function validateLoginPassword(raw, { useSavedPassword = false, mode = 'phone' } = {}) {
  if (useSavedPassword && !raw) {
    return '';
  }
  if (!raw) {
    return mode === 'student' ? '请输入学号登录密码' : '请输入登录密码';
  }
  return '';
}

export function validateSchoolName({ schoolQuery, selectedSchool }) {
  const name = String(selectedSchool?.name || schoolQuery || '').trim();
  if (!name) {
    return '请输入并选择你的学校';
  }
  return '';
}

export function getUnboundSchoolHint({ schoolQuery, selectedSchool }) {
  const trimmed = String(schoolQuery || '').trim();
  if (trimmed && !selectedSchool?.schoolId) {
    return '建议从下拉列表中选择学校，以确保精准匹配';
  }
  return '';
}

export function validateStudentId(raw) {
  const trimmed = String(raw || '').trim();
  if (!trimmed) {
    return '请输入大学学号';
  }
  if (/\s/.test(trimmed)) {
    return '学号不能包含空格';
  }
  if (CHINESE_CHAR_RE.test(trimmed)) {
    return '学号格式不正确，请勿输入中文字符';
  }
  return '';
}

export function resolveActiveBrowser(detectedBrowsers, config) {
  const list = Array.isArray(detectedBrowsers) ? detectedBrowsers : [];
  const configuredExe = String(config?.exePath || '').trim();
  if (configuredExe) {
    const matched = list.find(
      (b) => b?.exePath && b.exePath.toLowerCase() === configuredExe.toLowerCase()
    );
    if (matched) return matched;
    const fileName = configuredExe.split(/[\\/]/).pop() || configuredExe;
    const lower = configuredExe.toLowerCase();
    const inferredDriver = config?.driver || inferBrowserDriver(configuredExe);
    const name = lower.includes('msedge')
      ? 'Microsoft Edge（自定义）'
      : lower.includes('chrome')
        ? 'Google Chrome（自定义）'
        : `${fileName}（自定义）`;
    return {
      id: 'custom',
      name,
      driver: inferredDriver,
      exePath: configuredExe,
      custom: true,
    };
  }
  return list[0] || null;
}
