import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { defaultConfig } from './configModel';
import { getLlmProvider, isLocalLlmEndpoint } from './llmProviders';

/**
 * @typedef {import('./configModel').AutovisorConfig} AutovisorConfig
 * @typedef {import('./configModel').CourseItem} CourseItem
 * @typedef {import('./configModel').LlmConfig} LlmConfig
 *
 * @typedef {'ask' | 'minimize' | 'tray' | 'exit'} CloseBehavior
 * @typedef {'minimize' | 'tray' | 'exit' | 'cancel'} CloseAction
 *
 * @typedef {Object} DetectedBrowser
 * @property {string} id
 * @property {string} name
 * @property {'Edge' | 'Chrome' | 'Chromium' | string} driver
 * @property {string} exePath
 * @property {string} [source]
 * @property {boolean} [recommended]
 * @property {boolean} [custom]
 *
 * @typedef {Object} SchoolItem
 * @property {string} schoolId
 * @property {string} name
 * @property {string} [letter]
 *
 * @typedef {Object} UserSession
 * @property {boolean} loggedIn
 * @property {string} displayName
 * @property {string} [account]
 * @property {'phone' | 'student' | 'qrcode' | 'cookie' | string} [loginMode]
 * @property {string} [schoolName]
 * @property {string} [schoolId]
 * @property {number | null} [lastSyncedAt]
 *
 * @typedef {Object} SavedLoginState
 * @property {'phone' | 'student' | 'qrcode' | string} [loginMode]
 * @property {boolean} [rememberPhone]
 * @property {string} [phoneUsername]
 * @property {string} [phonePassword]
 * @property {boolean} [hasSavedPhonePassword]
 * @property {boolean} [rememberStudent]
 * @property {string} [schoolId]
 * @property {string} [schoolName]
 * @property {string} [studentId]
 * @property {string} [studentPassword]
 * @property {boolean} [hasSavedStudentPassword]
 *
 * @typedef {Object} RuntimeInfo
 * @property {'starting' | 'ready' | 'failed' | string} backendPhase
 * @property {string} backendError
 * @property {'windows' | 'macos' | 'linux' | string} [platform]
 * @property {string} baseDir
 * @property {string} configPath
 * @property {string} [logsDir]
 * @property {boolean} cookieExists
 * @property {number} cookieCount
 * @property {number | string | null} [cookieModifiedAt]
 * @property {string} version
 * @property {string} backendVersion
 * @property {CloseBehavior} closeBehavior
 * @property {DetectedBrowser[]} detectedBrowsers
 * @property {UserSession | null} [session]
 * @property {SavedLoginState | null} [savedLogin]
 *
 * @typedef {Object} ZhsLoginRequest
 * @property {'phone' | 'student' | 'qrcode' | 'cookie'} mode
 * @property {string} [username]
 * @property {string} [schoolId]
 * @property {string} [schoolName]
 * @property {string} [studentId]
 * @property {string} [password]
 * @property {boolean} [useSavedPassword]
 * @property {string} [browserExe]
 * @property {string} [proxy]
 * @property {boolean} [rememberCredentials]
 *
 * @typedef {Object} SessionResult
 * @property {UserSession} profile
 * @property {CourseItem[]} courses
 * @property {number} cookieCount
 *
 * @typedef {Object} LogEntry
 * @property {number} seq
 * @property {number} timestamp
 * @property {'debug' | 'info' | 'warning' | 'error' | 'success' | string} level
 * @property {string} message
 *
 * @typedef {Object} CompletedLessonItem
 * @property {string} title
 * @property {string} time
 *
 * @typedef {Object} ShutdownInfo
 * @property {'scheduled' | 'cancelled' | 'failed' | string} state
 * @property {number} [delaySeconds]
 * @property {number} [scheduledAt]
 * @property {number} [shutdownAt]
 * @property {string} [error]
 *
 * @typedef {'idle' | 'running' | 'stopping' | 'completed' | 'time_limit' | 'error' | 'cancelled' | 'stopped'} RunStatus
 *
 * @typedef {Object} RunState
 * @property {number} [runId]
 * @property {number} [revision]
 * @property {RunStatus} status
 * @property {'study' | 'check_browser' | 'check_course' | 'import_cookies' | string} mode
 * @property {boolean} [reviewMode]
 * @property {boolean} [quizOnlyMode]
 * @property {boolean} [shutdownOnComplete]
 * @property {ShutdownInfo | null} [shutdown]
 * @property {number | null} [startedAt]
 * @property {number | null} [finishedAt]
 * @property {number | null} [exitCode]
 * @property {string} [stage]
 * @property {number} [courseIndex]
 * @property {number} [courseTotal]
 * @property {string} [currentCourse]
 * @property {string} [catalogType]
 * @property {string} [currentLesson]
 * @property {number} [lessonProgress]
 * @property {string} [progressDesc]
 * @property {number | null} [remainingMinutes]
 * @property {number} [courseElapsedMin]
 * @property {number} [masteryTotal]
 * @property {number} [masteryDone]
 * @property {number} [masteryPercent]
 * @property {number} [masteryAverage]
 * @property {CompletedLessonItem[]} [completedLessons]
 * @property {string} [needsAttention]
 * @property {string} [attentionMessage]
 * @property {boolean} criticalFailure
 * @property {string} criticalFailureReason
 * @property {string} [errorMessage]
 * @property {string} [logFilePath]
 * @property {LogEntry[]} [logs]
 * @property {boolean} [logsTruncated]
 *
 * @typedef {Object} RunStateLogDelta
 * @property {'log'} __delta
 * @property {number} [runId]
 * @property {number} [revision]
 * @property {LogEntry[]} entries
 * @property {boolean} [logsTruncated]
 *
 * @typedef {Partial<RunState> & { __delta: 'state' }} RunStatePatchDelta
 * @typedef {RunState | RunStateLogDelta | RunStatePatchDelta} RunStatePayload
 *
 * @typedef {Object} BackendStatusEvent
 * @property {string} [phase]
 * @property {string} [error]
 * @property {string} [version]
 * @property {string} [backendVersion]
 *
 * @typedef {Object} LoginStatusEvent
 * @property {string} [phase]
 * @property {string} message
 * @property {boolean} [needsAction]
 *
 * @typedef {Object} LogFileEntry
 * @property {string} name
 * @property {string} path
 * @property {string} [sizeLabel]
 * @property {string} [modifiedAt]
 *
 * @typedef {Object} QrStartResult
 * @property {boolean} [ok]
 * @property {string} sessionId
 * @property {string} imageBase64
 * @property {string} [savedPath]
 *
 * @typedef {Object} QrPollResult
 * @property {boolean} [ok]
 * @property {'waiting' | 'scanned' | 'confirmed' | 'expired' | 'cancelled' | string} status
 *
 * @typedef {Object} QrSaveResult
 * @property {boolean} [ok]
 * @property {string} savedPath
 *
 * @typedef {Object} UpdateInfo
 * @property {boolean} [ok]
 * @property {string} currentVersion
 * @property {string} latestVersion
 * @property {boolean} hasUpdate
 * @property {string} [releaseName]
 * @property {string} [releaseUrl]
 * @property {string} [downloadUrl]
 * @property {string} [notes]
 * @property {string} [publishedAt]
 *
 * @typedef {Object} BrowserWindowState
 * @property {boolean} [ok]
 * @property {boolean} available
 * @property {boolean} [supported]
 * @property {boolean} hidden
 * @property {boolean} foreground
 * @property {string} [error]
 *
 * @typedef {Object} QuestionCacheImportResult
 * @property {boolean} [ok]
 * @property {number} [zhidao_questions]
 * @property {number} [ai_questions]
 * @property {number} [zhidaoQuestions]
 * @property {number} [aiQuestions]
 *
 * @typedef {Object} QuestionCacheClearResult
 * @property {boolean} [ok]
 * @property {number} [zhidao_questions]
 * @property {number} [ai_questions]
 * @property {number} [json_files]
 *
 * @typedef {() => void} UnlistenFn
 */

/**
 * Normalize raw run-state snapshots or incremental state deltas from Tauri IPC.
 * @template T
 * @param {T} raw
 * @returns {T}
 */
export function normalizeRunState(raw) {
  if (!raw || typeof raw !== 'object') return raw;
  if (raw.__delta === 'log') return raw;
  const rawFlag = raw.criticalFailure;
  const hasStringFlag = typeof rawFlag === 'string' && rawFlag.trim().length > 0;
  const criticalFailure = Boolean(hasStringFlag || rawFlag === true);
  const criticalFailureReason = String(
    raw.criticalFailureReason || (hasStringFlag ? rawFlag.trim() : '')
  ).trim();
  if (raw.__delta === 'state') {
    if (!('criticalFailure' in raw) && !('criticalFailureReason' in raw)) {
      return raw;
    }
    return {
      ...raw,
      criticalFailure,
      criticalFailureReason,
    };
  }
  return {
    ...raw,
    criticalFailure,
    criticalFailureReason,
  };
}

/**
 * @returns {boolean}
 */
export function isTauriEnv() {
  return typeof window !== 'undefined' && Boolean(window.__TAURI_INTERNALS__);
}

const MOCK_SCHOOLS = [
  { schoolId: '1001', name: '清华大学', letter: 'q' },
  { schoolId: '1002', name: '北京大学', letter: 'b' },
  { schoolId: '1003', name: '浙江大学', letter: 'z' },
  { schoolId: '1004', name: '复旦大学', letter: 'f' },
  { schoolId: '1005', name: '上海交通大学', letter: 's' },
  { schoolId: '1006', name: '电子科技大学', letter: 'd' },
];

const MOCK_DISCOVERED_COURSES = [
  {
    id: 'auto-demo-1',
    title: '高等数学（上）',
    url: 'https://studyvideoh5.zhihuishu.com/stuStudy?recruitAndCourseId=demo0001',
    enabled: false,
    teacher: '李教授',
    school: '示范大学',
    progress: '42%',
    courseType: '智慧共享课',
    autoDetected: true,
  },
  {
    id: 'auto-demo-2',
    title: '人工智能导论',
    url: 'https://fusioncourseh5.zhihuishu.com/stuStudy?recruitAndCourseId=demo0002',
    enabled: false,
    teacher: '王老师',
    school: '示范大学',
    progress: '15%',
    courseType: '融合共享课',
    autoDetected: true,
  },
];

// Browser-only mock state so `npm run dev` / Vitest works cleanly outside Tauri.
const mockState = {
  runtime: {
    backendPhase: 'ready',
    backendError: '',
    platform: 'windows',
    baseDir: 'C:\\Autovisor\\userdata',
    configPath: 'C:\\Autovisor\\userdata\\config.ini',
    logsDir: 'C:\\Autovisor\\userdata\\logs',
    cookieExists: false,
    cookieCount: 0,
    cookieModifiedAt: null,
    version: '1.4.0',
    backendVersion: '3.22.3(Autovisor GUI Edition)',
    closeBehavior: 'ask',
    detectedBrowsers: [
      {
        id: 'chrome',
        name: 'Google Chrome',
        driver: 'Chrome',
        exePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
        source: 'registry',
        recommended: true,
      },
    ],
    session: null,
    savedLogin: null,
  },
  config: {
    ...defaultConfig(),
    driver: 'Chrome',
    exePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  },
  runState: {
    status: 'idle',
    mode: 'study',
    reviewMode: false,
    quizOnlyMode: false,
    shutdownOnComplete: false,
    shutdown: null,
    startedAt: null,
    finishedAt: null,
    exitCode: null,
    stage: '就绪',
    courseIndex: 0,
    courseTotal: 0,
    currentCourse: '',
    catalogType: '',
    currentLesson: '',
    lessonProgress: 0,
    progressDesc: '',
    remainingMinutes: null,
    courseElapsedMin: 0,
    completedLessons: [],
    needsAttention: '',
    criticalFailure: false,
    criticalFailureReason: '',
    errorMessage: '',
    logFilePath: '',
    logs: [],
    logsTruncated: false,
  },
  logFiles: [],
};

async function call(cmd, args = {}) {
  if (isTauriEnv()) {
    return invoke(cmd, args);
  }
  switch (cmd) {
    case 'get_runtime_info':
      return structuredClone(mockState.runtime);
    case 'restart_backend':
      mockState.runtime.backendPhase = 'ready';
      mockState.runtime.backendError = '';
      return structuredClone(mockState.runtime);
    case 'search_schools': {
      const q = String(args.query || '').trim().toLowerCase();
      if (!q) return structuredClone(MOCK_SCHOOLS);
      return structuredClone(
        MOCK_SCHOOLS.filter((s) => s.name.toLowerCase().includes(q) || s.letter === q)
      );
    }
    case 'zhs_login': {
      const req = args.request || {};
      if (req.mode === 'cookie' && !mockState.runtime.cookieExists) {
        throw new Error('本地暂无保存的登录凭证');
      }
      const displayName =
        req.mode === 'student'
          ? req.studentId || '演示学号'
          : req.mode === 'phone'
            ? req.username || '138****0000'
            : '演示学员';
      const profile = {
        loggedIn: true,
        displayName,
        account: req.mode === 'student' ? req.studentId || '' : req.username || '',
        loginMode: req.mode || 'phone',
        schoolName: req.schoolName || '示范大学',
        schoolId: req.schoolId || '1001',
        lastSyncedAt: Math.floor(Date.now() / 1000),
      };
      mockState.runtime.cookieExists = true;
      mockState.runtime.cookieCount = 12;
      mockState.runtime.session = profile;
      if (req.mode && req.mode !== 'cookie') {
        const prevSaved = mockState.runtime.savedLogin || {
          loginMode: 'phone',
          rememberPhone: false,
          phoneUsername: '',
          phonePassword: '',
          rememberStudent: false,
          schoolId: '',
          schoolName: '',
          studentId: '',
          studentPassword: '',
        };
        const nextSaved = { ...prevSaved, loginMode: req.mode };
        if (req.mode === 'phone') {
          if (req.rememberCredentials) {
            nextSaved.rememberPhone = true;
            nextSaved.phoneUsername = String(req.username || '').trim();
            nextSaved.phonePassword = String(req.password || '');
          } else {
            nextSaved.rememberPhone = false;
            nextSaved.phoneUsername = '';
            nextSaved.phonePassword = '';
          }
        } else if (req.mode === 'student') {
          if (req.rememberCredentials) {
            nextSaved.rememberStudent = true;
            nextSaved.schoolId = String(req.schoolId || '').trim();
            nextSaved.schoolName = String(req.schoolName || '').trim();
            nextSaved.studentId = String(req.studentId || '').trim();
            nextSaved.studentPassword = String(req.password || '');
          } else {
            nextSaved.rememberStudent = false;
            nextSaved.schoolId = '';
            nextSaved.schoolName = '';
            nextSaved.studentId = '';
            nextSaved.studentPassword = '';
          }
        }
        mockState.runtime.savedLogin = nextSaved;
      }
      mockState.config.courses = structuredClone(MOCK_DISCOVERED_COURSES);
      return {
        profile: structuredClone(profile),
        courses: structuredClone(mockState.config.courses),
        cookieCount: 12,
      };
    }
    case 'cancel_zhs_login':
      return null;
    case 'refresh_courses': {
      mockState.config.courses = structuredClone(MOCK_DISCOVERED_COURSES);
      return {
        profile: structuredClone(
          mockState.runtime.session || {
            loggedIn: true,
            displayName: '演示学员',
            account: '',
            loginMode: 'cookie',
            schoolName: '示范大学',
            schoolId: '',
            lastSyncedAt: Math.floor(Date.now() / 1000),
          }
        ),
        courses: structuredClone(mockState.config.courses),
        cookieCount: mockState.runtime.cookieCount || 12,
      };
    }
    case 'logout_zhs':
      mockState.runtime.cookieExists = false;
      mockState.runtime.cookieCount = 0;
      mockState.runtime.session = null;
      return structuredClone(mockState.runtime);
    case 'clear_saved_login': {
      const m = String(args.mode || '').trim();
      if (m === 'phone' && mockState.runtime.savedLogin) {
        mockState.runtime.savedLogin = {
          ...mockState.runtime.savedLogin,
          rememberPhone: false,
          phoneUsername: '',
          phonePassword: '',
        };
      } else if (m === 'student' && mockState.runtime.savedLogin) {
        mockState.runtime.savedLogin = {
          ...mockState.runtime.savedLogin,
          rememberStudent: false,
          schoolId: '',
          schoolName: '',
          studentId: '',
          studentPassword: '',
        };
      } else {
        mockState.runtime.savedLogin = null;
      }
      return structuredClone(mockState.runtime);
    }
    case 'load_config':
      return structuredClone(mockState.config);
    case 'save_config':
      mockState.config = structuredClone(args.config);
      return structuredClone(mockState.config);
    case 'get_run_state':
      return structuredClone(mockState.runState);
    case 'start_autovisor':
      mockState.runState = {
        ...mockState.runState,
        status: 'running',
        mode: 'study',
        reviewMode: mockState.config.quizOnlyMode ? false : Boolean(mockState.config.reviewMode),
        quizOnlyMode: Boolean(mockState.config.quizOnlyMode),
        shutdownOnComplete: Boolean(mockState.config.shutdownOnComplete),
        shutdown: null,
        startedAt: Date.now() / 1000,
        finishedAt: null,
        stage: '初始化',
        needsAttention: '',
        criticalFailure: false,
        criticalFailureReason: '',
        errorMessage: '',
        logs: [{ seq: 1, timestamp: Date.now() / 1000, level: 'info', message: '[演示模式] 正在启动 Autovisor GUI...' }],
      };
      return structuredClone(mockState.runState);
    case 'stop_autovisor':
      mockState.runState = { ...mockState.runState, status: 'cancelled', finishedAt: Date.now() / 1000 };
      return structuredClone(mockState.runState);
    case 'cancel_shutdown':
      mockState.runState = {
        ...mockState.runState,
        shutdownOnComplete: false,
        shutdown: { state: 'cancelled' },
      };
      return structuredClone(mockState.runState);
    case 'run_diagnostic':
      mockState.runState = {
        ...mockState.runState,
        status: 'completed',
        mode: args.kind || 'check_browser',
        stage: '诊断完成',
        needsAttention: '',
        criticalFailure: false,
        criticalFailureReason: '',
        errorMessage: '',
        logs: [{ seq: 1, timestamp: Date.now() / 1000, level: 'success', message: '[演示模式] 诊断命令已执行' }],
      };
      return structuredClone(mockState.runState);
    case 'list_log_files':
      return structuredClone(mockState.logFiles);
    case 'clear_cookies':
      mockState.runtime.cookieExists = false;
      mockState.runtime.cookieCount = 0;
      mockState.runtime.session = null;
      return structuredClone(mockState.runtime);
    case 'set_close_behavior': {
      if (!['ask', 'minimize', 'tray', 'exit'].includes(args.behavior)) {
        throw new Error('不支持的关闭行为选项');
      }
      mockState.runtime.closeBehavior = args.behavior;
      return structuredClone(mockState.runtime);
    }
    case 'close_prompt_shown':
      return true;
    case 'close_choice': {
      const action = args.action;
      if (args.remember && ['minimize', 'tray', 'exit'].includes(action)) {
        mockState.runtime.closeBehavior = action;
      }
      return structuredClone(mockState.runtime);
    }
    case 'test_notification': {
      const provider = String(args.provider || '').trim();
      const url = String(args.url || '').trim();
      const tgChatId = String(args.tgChatId || '').trim();
      if (!provider) {
        throw new Error('请先选择通知服务');
      }
      if (provider === 'Windows') {
        return '[演示模式] Windows 系统通知发送成功';
      }
      if (!url) {
        throw new Error('请先填写有效的通知 URL');
      }
      if (provider === 'Telegram' && !tgChatId) {
        throw new Error('使用 Telegram 通知时必须填写 Chat ID');
      }
      const labels = {
        ServerChan: 'Server酱',
        Qmsg: 'Qmsg酱',
        Bark: 'Bark',
        Telegram: 'Telegram',
      };
      return `[演示模式] ${labels[provider] || provider}通知发送成功`;
    }
    case 'test_llm_connection': {
      const llm = args.llm || {};
      const apiBase = String(llm.apiBase || '').trim();
      const model = String(llm.model || '').trim();
      const apiKey = String(llm.apiKey || '').trim();
      if (!/^https?:\/\//i.test(apiBase)) {
        throw new Error('API Base URL 格式无效，请以 http:// 或 https:// 开头');
      }
      if (!model) {
        throw new Error('请先填写模型名称');
      }
      if (!apiKey && !isLocalLlmEndpoint(llm)) {
        throw new Error('请先填写 API Key（本地 Ollama / LM Studio 可留空）');
      }
      return `[演示模式] 连接成功（128ms），模型 ${model} 回复：OK`;
    }
    case 'test_question_bank': {
      const token = String(args.token || '').trim();
      if (!token) {
        throw new Error('未配置第三方题库 Token');
      }
      return '[演示模式] 题库连接正常, 剩余 100 次';
    }
    case 'export_question_cache':
      return 'C:\\Autovisor\\autovisor-question-bank.json';
    case 'import_question_cache':
      return { ok: true, zhidao_questions: 0, ai_questions: 0 };
    case 'clear_question_cache':
      return { ok: true, zhidao_questions: 0, ai_questions: 0, json_files: 0 };
    case 'fetch_llm_models': {
      const llm = args.llm || {};
      const apiKey = String(llm.apiKey || '').trim();
      if (!apiKey && !isLocalLlmEndpoint(llm)) {
        throw new Error('请先填写 API Key 后再拉取模型列表');
      }
      const preset = getLlmProvider(llm.provider);
      return preset?.models?.length
        ? [...preset.models]
        : ['gpt-4o-mini', 'deepseek-chat', 'claude-sonnet-4-20250514'];
    }
    case 'set_debug_log':
      return Boolean(args.enabled);
    case 'pick_directory':
      return 'C:\\Autovisor\\userdata';
    case 'start_qr_login':
      return {
        ok: true,
        sessionId: 'mock-qr-session',
        // Minimal 1x1 white PNG
        imageBase64:
          'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII=',
        savedPath: '',
      };
    case 'poll_qr_login':
      return { ok: true, status: 'waiting' };
    case 'save_qr_image':
      return {
        ok: true,
        savedPath: `${args.saveDir || 'C:\\temp'}\\zhs-qr-demo.png`,
      };
    case 'cancel_qr_login':
      return null;
    case 'check_for_update':
      return {
        ok: true,
        currentVersion: mockState.runtime.version,
        latestVersion: mockState.runtime.version,
        hasUpdate: false,
        releaseName: `Autovisor GUI v${mockState.runtime.version}`,
        releaseUrl: 'https://github.com/RRRRUDDDD/Autovisor-GUI/releases/latest',
        downloadUrl: '',
        notes: '',
        publishedAt: '',
      };
    case 'get_course_mastery':
      return { version: 1, courses: {} };
    case 'browser_window': {
      const supported = !mockState.runtime.platform || mockState.runtime.platform === 'windows';
      if (!supported) {
        return {
          ok: false,
          available: false,
          supported: false,
          hidden: false,
          foreground: false,
          error: '当前系统不支持播放窗口隐藏控制',
        };
      }
      if (args.action === 'status') {
        return { available: true, supported: true, hidden: false, foreground: true };
      }
      if (args.action === 'hide') {
        return { ok: true, available: true, supported: true, hidden: true, foreground: false };
      }
      if (args.action === 'show') {
        return { ok: true, available: true, supported: true, hidden: false, foreground: true };
      }
      return { ok: true, available: true, supported: true, hidden: false, foreground: true };
    }
    default:
      return null;
  }
}

export const tauriApi = {
  /**
   * @param {{ refreshBrowsers?: boolean }} [opts]
   * @returns {Promise<RuntimeInfo>}
   */
  getRuntimeInfo: (opts) =>
    opts?.refreshBrowsers
      ? call('get_runtime_info', { refreshBrowsers: true })
      : call('get_runtime_info'),
  /** @returns {Promise<RuntimeInfo>} */
  restartBackend: () => call('restart_backend'),
  /**
   * @param {string} [query='']
   * @param {string} [proxy='']
   * @returns {Promise<SchoolItem[]>}
   */
  searchSchools: (query = '', proxy = '') => call('search_schools', { query, proxy: proxy || null }),
  /**
   * @param {ZhsLoginRequest} request
   * @returns {Promise<SessionResult>}
   */
  zhsLogin: (request) => call('zhs_login', { request }),
  /** @returns {Promise<null>} */
  cancelZhsLogin: () => call('cancel_zhs_login'),
  /** @returns {Promise<SessionResult>} */
  refreshCourses: () => call('refresh_courses'),
  /** @returns {Promise<RuntimeInfo>} */
  logoutZhs: () => call('logout_zhs'),
  /**
   * @param {'' | 'phone' | 'student' | string} [mode='']
   * @returns {Promise<RuntimeInfo>}
   */
  clearSavedLogin: (mode = '') => call('clear_saved_login', { mode: mode || null }),
  /** @returns {Promise<string | null>} */
  pickBrowserExe: () => call('pick_browser_exe'),
  /**
   * @param {'status' | 'hide' | 'show'} action
   * @returns {Promise<BrowserWindowState>}
   */
  browserWindow: (action) => call('browser_window', { action }),
  /** @returns {Promise<{ version: number, courses: Record<string, any> }>} */
  getCourseMastery: () => call('get_course_mastery'),
  /** @returns {Promise<string | null>} */
  pickCookieFile: () => call('pick_cookie_file'),
  /** @returns {Promise<string | null>} */
  pickDirectory: () => call('pick_directory'),
  /** @returns {Promise<AutovisorConfig>} */
  loadConfig: () => call('load_config'),
  /**
   * @param {AutovisorConfig} config
   * @returns {Promise<AutovisorConfig>}
   */
  saveConfig: (config) => call('save_config', { config }),
  /** @returns {Promise<RunState>} */
  getRunState: () => call('get_run_state').then(normalizeRunState),
  /** @returns {Promise<RunState>} */
  startAutovisor: () => call('start_autovisor').then(normalizeRunState),
  /** @returns {Promise<RunState>} */
  stopAutovisor: () => call('stop_autovisor').then(normalizeRunState),
  /** @returns {Promise<RunState>} */
  cancelShutdown: () => call('cancel_shutdown').then(normalizeRunState),
  /**
   * @param {'check_browser' | 'check_course' | 'import_cookies' | string} kind
   * @param {string} [target='']
   * @returns {Promise<RunState>}
   */
  runDiagnostic: (kind, target = '') =>
    call('run_diagnostic', { kind, target }).then(normalizeRunState),
  /**
   * @param {{ provider?: string, url?: string, tgChatId?: string, proxy?: string }} payload
   * @returns {Promise<string>}
   */
  testNotification: ({ provider = '', url = '', tgChatId = '', proxy = '' }) =>
    call('test_notification', { provider, url, tgChatId, proxy }),
  /**
   * @param {{ llm: LlmConfig, proxy?: string }} payload
   * @returns {Promise<string>}
   */
  testLlmConnection: ({ llm, proxy = '' }) =>
    call('test_llm_connection', { llm, proxy }),
  /**
   * @param {{ token?: string, url?: string, proxy?: string }} payload
   * @returns {Promise<string>}
   */
  testQuestionBank: ({ token = '', url = '', proxy = '' }) =>
    call('test_question_bank', { token, url, proxy }),
  /**
   * @param {string} [courseId='']
   * @returns {Promise<string | null>}
   */
  exportQuestionCache: (courseId = '') =>
    call('export_question_cache', { courseId: courseId || null }),
  /** @returns {Promise<QuestionCacheImportResult | null>} */
  importQuestionCache: () => call('import_question_cache'),
  /**
   * @param {string} [courseId='']
   * @returns {Promise<QuestionCacheClearResult>}
   */
  clearQuestionCache: (courseId = '') =>
    call('clear_question_cache', { courseId: courseId || null }),
  /**
   * @param {{ llm: LlmConfig, proxy?: string }} payload
   * @returns {Promise<string[]>}
   */
  fetchLlmModels: ({ llm, proxy = '' }) =>
    call('fetch_llm_models', { llm, proxy }),
  /**
   * @param {boolean} enabled
   * @returns {Promise<boolean>}
   */
  setDebugLog: (enabled) => call('set_debug_log', { enabled: Boolean(enabled) }),
  /**
   * @param {string} [proxy='']
   * @param {string} [saveDir='']
   * @returns {Promise<QrStartResult>}
   */
  startQrLogin: (proxy = '', saveDir = '') =>
    call('start_qr_login', { proxy, saveDir: saveDir || null }),
  /**
   * @param {string} sessionId
   * @returns {Promise<QrPollResult>}
   */
  pollQrLogin: (sessionId) => call('poll_qr_login', { sessionId }),
  /**
   * @param {string} sessionId
   * @param {string} saveDir
   * @returns {Promise<QrSaveResult>}
   */
  saveQrImage: (sessionId, saveDir) => call('save_qr_image', { sessionId, saveDir }),
  /**
   * @param {string} sessionId
   * @returns {Promise<null>}
   */
  cancelQrLogin: (sessionId) => call('cancel_qr_login', { sessionId }),
  /**
   * @param {string} [proxy='']
   * @returns {Promise<UpdateInfo>}
   */
  checkForUpdate: (proxy = '') => call('check_for_update', { proxy }),
  /** @returns {Promise<RuntimeInfo>} */
  clearCookies: () => call('clear_cookies'),
  /** @returns {Promise<LogFileEntry[]>} */
  listLogFiles: () => call('list_log_files'),
  /**
   * @param {string} path
   * @returns {Promise<string>}
   */
  readLogFile: (path) => call('read_log_file', { path }),
  /**
   * @param {string} target
   * @returns {Promise<null>}
   */
  openPath: (target) => call('open_path', { target }),
  /**
   * @param {string} url
   * @returns {Promise<null>}
   */
  openUrl: (url) => call('open_url', { url }),
  /**
   * @param {CloseBehavior} behavior
   * @returns {Promise<RuntimeInfo>}
   */
  setCloseBehavior: (behavior) => call('set_close_behavior', { behavior }),
  /**
   * @param {number | string} promptId
   * @returns {Promise<boolean>}
   */
  closePromptShown: (promptId) => call('close_prompt_shown', { promptId }),
  /**
   * @param {CloseAction} action
   * @param {boolean} remember
   * @returns {Promise<RuntimeInfo | null>}
   */
  closeChoice: (action, remember) => call('close_choice', { action, remember }),
  /**
   * @param {(promptId: number | string) => void} handler
   * @returns {Promise<UnlistenFn>}
   */
  listenCloseRequested: async (handler) => {
    if (!isTauriEnv()) return () => {};
    return listen('close-requested', (event) => handler(event.payload));
  },
  /**
   * @param {(payload: RunStatePayload) => void} handler
   * @returns {Promise<UnlistenFn>}
   */
  listenRunState: async (handler) => {
    if (!isTauriEnv()) return () => {};
    return listen('autovisor-state', (event) => handler(normalizeRunState(event.payload)));
  },
  /**
   * @param {(status: BackendStatusEvent) => void} handler
   * @returns {Promise<UnlistenFn>}
   */
  listenBackendStatus: async (handler) => {
    if (!isTauriEnv()) return () => {};
    return listen('autovisor-backend-status', (event) => handler(event.payload));
  },
  /**
   * @param {(status: LoginStatusEvent) => void} handler
   * @returns {Promise<UnlistenFn>}
   */
  listenLoginStatus: async (handler) => {
    if (!isTauriEnv()) return () => {};
    return listen('autovisor-login-status', (event) => handler(event.payload));
  },
};
