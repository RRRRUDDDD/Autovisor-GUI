import { memo } from 'react';
import {
  GraduationCap,
  Github,
  Loader2,
  AlertCircle,
  MonitorPlay,
  BookOpen,
  RefreshCw,
  LogOut,
  UserCheck,
  Settings2,
  Sun,
  Moon,
  Download,
  X,
} from 'lucide-react';
import Button from './ui/Button';
import { ScheduledShutdownBanner } from './ShutdownBanner';
import { tauriApi } from '../lib/tauriApi';

export const APP_NAV_ITEMS = [
  { id: 'study', label: '自动学习', heading: '选择课程并配置刷课参数', icon: BookOpen },
  { id: 'progress', label: '运行监控', heading: '实时学习进度与执行日志', icon: MonitorPlay },
  { id: 'settings', label: '系统设置', heading: 'AI 答题、浏览器、推送通知与凭证日志', icon: Settings2 },
];

export const AppNavRail = memo(function AppNavRail({
  activeTab,
  onSelectTab,
  taskRunning,
  showSettingsAttention,
  isDark,
  onToggleTheme,
  loggingOut,
  onLogout,
}) {
  return (
    <aside
      aria-label="主导航"
      className="fixed inset-x-0 bottom-0 z-30 flex h-16 shrink-0 flex-row items-center justify-around bg-surface-container px-2 shadow-elevation-2 md:static md:h-auto md:w-[88px] md:flex-col md:justify-between md:bg-surface md:px-0 md:py-4 md:shadow-none"
    >
      <div className="hidden flex-col items-center md:flex">
        <div
          className="flex h-11 w-11 items-center justify-center rounded-2xl bg-primary-container text-on-primary-container"
          title="知到 · 智慧树自动化学习助手"
        >
          <GraduationCap className="h-6 w-6" aria-hidden="true" />
        </div>
      </div>

      <nav
        className="flex w-full flex-row items-center justify-around md:flex-col md:gap-2"
        aria-label="功能视图"
      >
        {APP_NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeTab === item.id;
          const showRunningDot = item.id === 'progress' && taskRunning;
          const showSettingsAttentionDot = item.id === 'settings' && showSettingsAttention;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onSelectTab(item.id)}
              aria-current={active ? 'page' : undefined}
              className="group flex flex-1 flex-col items-center gap-1 py-1 focus-visible:outline-none md:w-full md:flex-none"
            >
              <span
                className={`relative flex h-8 w-14 items-center justify-center rounded-full transition-all duration-200 ease-m3 group-focus-visible:ring-2 group-focus-visible:ring-primary ${
                  active
                    ? 'bg-secondary-container text-on-secondary-container'
                    : 'text-on-surface-variant group-hover:bg-on-surface/[0.07] group-hover:text-on-surface'
                }`}
              >
                <Icon className="h-4.5 w-4.5" aria-hidden="true" />
                {showRunningDot && (
                  <span
                    aria-hidden="true"
                    className="absolute right-3 top-1.5 h-2 w-2 rounded-full bg-primary ring-2 ring-surface"
                  />
                )}
                {showSettingsAttentionDot && (
                  <span
                    aria-hidden="true"
                    className="absolute right-3 top-1.5 h-2 w-2 rounded-full bg-warning ring-2 ring-surface"
                  />
                )}
              </span>
              <span
                className={`text-[11px] leading-tight transition-colors ${
                  active ? 'font-semibold text-on-surface' : 'font-medium text-on-surface-variant'
                }`}
              >
                {item.label}
              </span>
            </button>
          );
        })}
      </nav>

      <div className="hidden flex-col items-center gap-1.5 md:flex">
        <button
          type="button"
          onClick={onToggleTheme}
          aria-label={isDark ? '切换到浅色模式' : '切换到深色模式'}
          title={isDark ? '切换到浅色模式' : '切换到深色模式'}
          className="flex h-10 w-10 items-center justify-center rounded-full text-on-surface-variant transition-colors hover:bg-on-surface/[0.08] hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          {isDark ? <Sun className="h-4.5 w-4.5" /> : <Moon className="h-4.5 w-4.5" />}
        </button>

        <button
          type="button"
          onClick={() => tauriApi.openUrl('https://github.com/RRRRUDDDD/Autovisor-GUI')}
          aria-label="项目主页"
          title="打开 Autovisor GUI GitHub 仓库"
          className="flex h-10 w-10 items-center justify-center rounded-full text-on-surface-variant transition-colors hover:bg-on-surface/[0.08] hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          <Github className="h-4.5 w-4.5" aria-hidden="true" />
        </button>

        <button
          type="button"
          onClick={onLogout}
          disabled={loggingOut}
          aria-label="退出登录"
          title="退出当前账号并切换登录"
          className="flex h-10 w-10 items-center justify-center rounded-full text-on-surface-variant transition-colors hover:bg-error-container hover:text-on-error-container focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:opacity-45"
        >
          {loggingOut ? (
            <Loader2 className="h-4.5 w-4.5 animate-spin" aria-hidden="true" />
          ) : (
            <LogOut className="h-4.5 w-4.5" aria-hidden="true" />
          )}
        </button>
      </div>
    </aside>
  );
});

export const AppTopHeader = memo(function AppTopHeader({
  heading,
  taskRunning,
  activeTab,
  onOpenProgress,
  userLabel,
  userSub,
  isDark,
  onToggleTheme,
}) {
  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-3 px-4 md:pr-6 md:pl-2">
      <div className="flex min-w-0 items-center gap-2.5">
        <h1 className="truncate text-lg font-semibold tracking-tight text-on-surface sm:text-xl">
          {heading}
        </h1>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        {taskRunning && activeTab !== 'progress' && (
          <Button variant="primary-tonal" size="sm" onClick={onOpenProgress}>
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            学习中 · 查看进度
          </Button>
        )}

        <div
          className="hidden items-center gap-1.5 rounded-full bg-surface-container-high px-3 py-1.5 text-xs text-on-surface sm:flex"
          title={userSub ? `${userLabel} · ${userSub}` : userLabel}
        >
          <UserCheck className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
          <span className="max-w-[9rem] truncate font-medium">{userLabel}</span>
          {userSub && (
            <span className="max-w-[7rem] truncate text-on-surface-variant">· {userSub}</span>
          )}
        </div>

        <button
          type="button"
          onClick={onToggleTheme}
          aria-label="切换主题"
          className="flex h-9 w-9 items-center justify-center rounded-full text-on-surface-variant hover:bg-on-surface/[0.08] md:hidden"
        >
          {isDark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </button>
      </div>
    </header>
  );
});

export const AppStatusBanners = memo(function AppStatusBanners({
  loadError,
  onReload,
  runtime,
  restartingBackend,
  onRestartBackend,
  shutdownScheduled,
  activeTab,
  shutdownInfo,
  cancellingShutdown,
  cancelShutdownError,
  onCancelShutdown,
  updateInfo,
  updateDismissed,
  onDismissUpdate,
  onOpenUrl,
}) {
  return (
    <>
      {loadError && (
        <div
          role="alert"
          className="mb-4 flex shrink-0 flex-wrap items-center justify-between gap-3 rounded-2xl bg-error-container px-5 py-3.5 text-sm text-on-error-container"
        >
          <span className="flex items-center gap-2 font-medium">
            <AlertCircle className="h-4 w-4 shrink-0" />
            {loadError}
          </span>
          <Button size="sm" variant="tonal" onClick={onReload}>
            重新加载
          </Button>
        </div>
      )}

      {runtime?.backendPhase === 'failed' && (
        <div
          role="alert"
          className="mb-4 flex shrink-0 flex-wrap items-center justify-between gap-3 rounded-2xl bg-warning-container px-5 py-3.5 text-sm text-on-warning-container"
        >
          <span className="flex items-center gap-2 font-medium">
            <AlertCircle className="h-4 w-4 shrink-0" />
            {runtime.backendError || '内置学习引擎异常，点击右侧可重新拉起服务。'}
          </span>
          <Button size="sm" onClick={onRestartBackend} disabled={restartingBackend}>
            {restartingBackend ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5" />
            )}
            {restartingBackend ? '重启中...' : '重试启动引擎'}
          </Button>
        </div>
      )}

      {shutdownScheduled && activeTab !== 'progress' && (
        <ScheduledShutdownBanner
          shutdownInfo={shutdownInfo}
          cancelling={cancellingShutdown}
          cancelError={cancelShutdownError}
          onCancel={onCancelShutdown}
        />
      )}

      {updateInfo?.hasUpdate && !updateDismissed && (
        <div
          role="status"
          className="mb-4 flex shrink-0 flex-wrap items-center justify-between gap-3 rounded-2xl bg-primary-container/75 px-5 py-3 text-sm text-on-primary-container animate-fade-in"
        >
          <span className="flex items-center gap-2 font-medium">
            <Download className="h-4 w-4 shrink-0" aria-hidden="true" />
            发现新版本 v{updateInfo.latestVersion}（当前 v{updateInfo.currentVersion}）
          </span>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              onClick={() => onOpenUrl(updateInfo.downloadUrl || updateInfo.releaseUrl)}
            >
              前往下载
            </Button>
            <Button size="sm" variant="ghost" onClick={onDismissUpdate}>
              <X className="h-3.5 w-3.5" aria-hidden="true" />
              稍后提醒
            </Button>
          </div>
        </div>
      )}
    </>
  );
});
