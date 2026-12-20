import { useState } from 'react';
import { AlertCircle, FolderOpen, Globe, Network, RefreshCw, X } from 'lucide-react';
import Input from '../ui/Input';

export default function LoginEnvBar({
  detectedBrowsers,
  activeBrowser,
  loading,
  importingCookies,
  proxyInput,
  proxyValid,
  showProxyInput,
  configProxy,
  proxyInputRef,
  onSelectBrowser,
  onRedetectBrowsers,
  onPickBrowserExe,
  onToggleProxyInput,
  onChangeProxy,
  onSaveProxy,
}) {
  const [redetecting, setRedetecting] = useState(false);
  const hasProxy = Boolean(proxyInput.trim());

  const handleRedetect = async () => {
    if (redetecting || loading || !onRedetectBrowsers) return;
    setRedetecting(true);
    try {
      await onRedetectBrowsers();
    } finally {
      setRedetecting(false);
    }
  };

  return (
    <div className="rounded-2xl bg-surface-container px-4 py-2.5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <Globe
            className={`h-4 w-4 shrink-0 ${activeBrowser ? 'text-primary' : 'text-warning'}`}
            aria-hidden="true"
          />
          {activeBrowser ? (
            detectedBrowsers.length > 1 && !activeBrowser.custom ? (
              <select
                aria-label="切换已识别浏览器"
                value={activeBrowser.exePath || ''}
                disabled={loading || redetecting}
                onChange={(e) => {
                  const picked = detectedBrowsers.find((b) => b.exePath === e.target.value);
                  if (picked) onSelectBrowser?.(picked);
                }}
                className="h-7 max-w-[11rem] rounded-full border border-outline/50 bg-surface-container-lowest px-2.5 text-[11px] font-medium text-on-surface focus:border-primary focus:outline-none"
              >
                {detectedBrowsers.map((b) => (
                  <option key={b.exePath} value={b.exePath}>
                    {b.name}
                  </option>
                ))}
              </select>
            ) : (
              <span className="truncate font-medium text-on-surface" title={activeBrowser.exePath}>
                {activeBrowser.name}
              </span>
            )
          ) : (
            <span className="truncate font-medium text-warning">未检测到 Edge / Chrome</span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            onClick={() => void handleRedetect()}
            disabled={loading || redetecting}
            className="inline-flex items-center gap-1 rounded-full px-2 py-1 text-[11px] font-medium text-on-surface-variant hover:bg-on-surface/[0.06] hover:text-on-surface disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3 w-3 ${redetecting ? 'animate-spin' : ''}`}
              aria-hidden="true"
            />
            {redetecting ? '检测中...' : '重扫'}
          </button>

          {!activeBrowser && (
            <button
              type="button"
              onClick={onPickBrowserExe}
              disabled={loading || redetecting}
              className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2 py-1 text-[11px] font-medium text-primary hover:bg-primary/15 disabled:opacity-50"
            >
              <FolderOpen className="h-3 w-3" aria-hidden="true" />
              选择浏览器
            </button>
          )}

          <span className="text-outline-variant" aria-hidden="true">
            |
          </span>

          <button
            type="button"
            disabled={loading || importingCookies}
            onClick={onToggleProxyInput}
            aria-expanded={showProxyInput}
            aria-controls="login-proxy-section"
            className={`inline-flex items-center gap-1 rounded-full px-2 py-1 text-[11px] font-medium transition-colors disabled:opacity-50 ${
              !proxyValid
                ? 'bg-error-container text-on-error-container'
                : hasProxy || showProxyInput
                  ? 'bg-primary/10 text-primary'
                  : 'text-on-surface-variant hover:bg-on-surface/[0.06] hover:text-on-surface'
            }`}
          >
            <Network className="h-3 w-3" aria-hidden="true" />
            {!proxyValid
              ? '代理格式有误'
              : showProxyInput
                ? '收起代理'
                : hasProxy
                  ? '代理已启用'
                  : '代理'}
          </button>
        </div>
      </div>

      {!activeBrowser && (
        <p className="mt-2 flex items-center gap-1.5 border-t border-outline-variant/50 pt-2 text-[11px] text-warning">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>请先安装 Edge / Chrome，或点击上方「选择浏览器」手动指定路径后再登录</span>
        </p>
      )}

      {showProxyInput && (
        <div
          id="login-proxy-section"
          className="mt-2.5 space-y-1.5 border-t border-outline-variant/50 pt-2.5 animate-fade-in"
        >
          <div className="relative">
            <Input
              ref={proxyInputRef}
              id="login-proxy"
              name="proxy"
              type="url"
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              aria-label="登录代理地址"
              aria-invalid={!proxyValid}
              aria-describedby={!proxyValid ? 'login-proxy-error' : undefined}
              value={proxyInput}
              disabled={loading || importingCookies}
              onChange={(e) => onChangeProxy(e.target.value)}
              onBlur={() => {
                if (proxyValid && proxyInput.trim() !== (configProxy || '').trim()) {
                  void onSaveProxy?.(proxyInput.trim());
                }
              }}
              placeholder="http://127.0.0.1:7890 或 socks5://127.0.0.1:1080（留空直连）"
              className={`h-9 font-mono text-xs ${proxyInput && !loading ? 'pr-8' : ''} ${
                !proxyValid ? 'border-error focus:border-error focus:ring-error/25' : ''
              }`}
            />
            {proxyInput && !loading && !importingCookies && (
              <button
                type="button"
                tabIndex={-1}
                onClick={() => {
                  onChangeProxy('');
                  if ((configProxy || '').trim()) {
                    void onSaveProxy?.('');
                  }
                  proxyInputRef?.current?.focus();
                }}
                aria-label="清空代理"
                className="absolute inset-y-0 right-0 flex w-8 items-center justify-center rounded-r-xl text-on-surface-variant hover:text-on-surface"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
          </div>
          {!proxyValid && (
            <p
              id="login-proxy-error"
              role="alert"
              className="flex items-center gap-1 text-[11px] text-error"
            >
              <AlertCircle className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span>代理格式无效，请以 http://、https:// 或 socks5:// 开头并包含有效端口</span>
            </p>
          )}
        </div>
      )}
    </div>
  );
}
