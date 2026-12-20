import { Globe, Network, RefreshCw } from 'lucide-react';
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
  onSelectBrowser,
  onRedetectBrowsers,
  onPickBrowserExe,
  onToggleProxyInput,
  onChangeProxy,
  onSaveProxy,
}) {
  const hasProxy = Boolean(proxyInput.trim());

  return (
    <div className="rounded-2xl bg-surface-container px-4 py-2.5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <Globe
            className={`h-4 w-4 shrink-0 ${activeBrowser ? 'text-primary' : 'text-warning'}`}
            aria-hidden="true"
          />
          {activeBrowser ? (
            detectedBrowsers.length > 1 ? (
              <select
                aria-label="切换已识别浏览器"
                value={activeBrowser.exePath || ''}
                disabled={loading}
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
            onClick={activeBrowser ? onRedetectBrowsers : onPickBrowserExe}
            disabled={loading}
            className="inline-flex items-center gap-1 rounded-full px-2 py-1 text-[11px] font-medium text-on-surface-variant hover:bg-on-surface/[0.06] hover:text-on-surface disabled:opacity-50"
          >
            <RefreshCw className="h-3 w-3" aria-hidden="true" />
            {activeBrowser ? '重扫' : '选择浏览器'}
          </button>

          <span className="text-outline-variant" aria-hidden="true">
            |
          </span>

          <button
            type="button"
            disabled={loading || importingCookies}
            onClick={onToggleProxyInput}
            aria-expanded={showProxyInput}
            className={`inline-flex items-center gap-1 rounded-full px-2 py-1 text-[11px] font-medium transition-colors disabled:opacity-50 ${
              hasProxy || showProxyInput
                ? 'bg-primary/10 text-primary'
                : 'text-on-surface-variant hover:bg-on-surface/[0.06] hover:text-on-surface'
            }`}
          >
            <Network className="h-3 w-3" aria-hidden="true" />
            {showProxyInput ? '收起代理' : hasProxy ? '代理已启用' : '代理'}
          </button>
        </div>
      </div>

      {showProxyInput && (
        <div className="mt-2.5 space-y-1.5 border-t border-outline-variant/50 pt-2.5 animate-fade-in">
          <Input
            id="login-proxy"
            aria-label="登录代理地址"
            value={proxyInput}
            disabled={loading || importingCookies}
            onChange={(e) => onChangeProxy(e.target.value)}
            onBlur={() => {
              if (proxyValid && proxyInput.trim() !== (configProxy || '').trim()) {
                void onSaveProxy?.(proxyInput.trim());
              }
            }}
            placeholder="http://127.0.0.1:7890 或 socks5://127.0.0.1:1080（留空直连）"
            className="h-9 font-mono text-xs"
          />
          {!proxyValid && (
            <p role="alert" className="text-[11px] text-error">
              代理格式无效，请以 http://、https:// 或 socks5:// 开头
            </p>
          )}
        </div>
      )}
    </div>
  );
}
