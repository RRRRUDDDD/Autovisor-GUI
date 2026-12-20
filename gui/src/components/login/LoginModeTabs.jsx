import { Check, QrCode, School, Smartphone } from 'lucide-react';

const LOGIN_TABS = [
  { id: 'phone', label: '手机号登录', icon: Smartphone },
  { id: 'student', label: '学号登录', icon: School },
  { id: 'qrcode', label: '扫码登录', icon: QrCode },
];

export default function LoginModeTabs({
  mode,
  loading,
  tabButtonRefs,
  onSwitchMode,
  onTabKeyDown,
}) {
  return (
    <div
      role="tablist"
      aria-label="登录方式"
      className="mb-6 grid grid-cols-3 overflow-hidden rounded-full border border-outline/70"
    >
      {LOGIN_TABS.map((tab, idx) => {
        const Icon = tab.icon;
        const active = mode === tab.id;
        return (
          <button
            key={tab.id}
            ref={(el) => {
              tabButtonRefs.current[tab.id] = el;
            }}
            id={`login-tab-${tab.id}`}
            type="button"
            role="tab"
            aria-selected={active}
            aria-controls={`login-panel-${tab.id}`}
            tabIndex={active ? 0 : -1}
            disabled={loading}
            onKeyDown={(e) => onTabKeyDown(e, idx)}
            onClick={() => onSwitchMode(tab.id)}
            className={`flex h-10 items-center justify-center gap-1.5 text-[13px] font-medium transition-colors duration-150 ease-m3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary ${
              idx > 0 ? 'border-l border-outline/70' : ''
            } ${
              active
                ? 'bg-secondary-container text-on-secondary-container'
                : 'bg-transparent text-on-surface-variant hover:bg-on-surface/[0.05] hover:text-on-surface'
            } disabled:opacity-50`}
          >
            {active ? (
              <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            ) : (
              <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            )}
            <span>{tab.label}</span>
          </button>
        );
      })}
    </div>
  );
}
