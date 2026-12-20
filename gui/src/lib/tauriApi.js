import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';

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

let mockModulePromise = null;

async function call(cmd, args = {}) {
  if (isTauriEnv()) {
    return invoke(cmd, args);
  }
  if (!mockModulePromise) {
    mockModulePromise = import('./tauriMock');
  }
  const { callMock } = await mockModulePromise;
  return callMock(cmd, args);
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
    return listen('autovisor-state', (event) => handler(event.payload));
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
