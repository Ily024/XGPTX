import { useEffect, useMemo, useState } from 'react';
import { api, ApiError, type TerminalAudit, type TerminalProfile } from './api';
import { Icon } from './Icon';
import { Tabs } from './components/Tabs';
import { ShellTerminal } from './ShellTerminal';

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return 'ارتباط با Runtime برقرار نشد.';
}

type TerminalTab = 'overview' | 'profiles' | 'config' | 'shell';
type Notice = { tone: 'success' | 'warning' | 'danger'; text: string } | null;
type Preview = { id: string; title: string; description: string; prompt: string; accent: string; snippet: string } | null;
type Confirmation = { kind: 'apply' | 'rollback'; profile?: string; title: string; description: string } | null;

const TAB_LABELS: Array<{ id: TerminalTab; label: string; icon: 'activity' | 'sparkles' | 'file' | 'code' }> = [
  { id: 'overview', label: 'نمای کلی', icon: 'activity' },
  { id: 'profiles', label: 'پروفایل‌ها', icon: 'sparkles' },
  { id: 'config', label: 'پیکربندی', icon: 'file' },
  { id: 'shell', label: 'پوسته', icon: 'code' },
];

const STATE_LABELS: Record<string, string> = {
  AVAILABLE: 'سالم',
  DEGRADED: 'نیازمند توجه',
  ERROR: 'خطا',
};

function CopyButton({ text, label = 'کپی' }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };
  return (
    <button type="button" className="button button-quiet button-compact" onClick={() => void copy()}>
      <Icon name={copied ? 'check' : 'copy'} size={14} /> {copied ? 'کپی شد' : label}
    </button>
  );
}

function ProfileCard({
  profile,
  busy,
  onPreview,
  onApply,
}: {
  profile: TerminalProfile;
  busy: boolean;
  onPreview: (profile: TerminalProfile) => void;
  onApply: (profile: TerminalProfile) => void;
}) {
  return (
    <article
      className={`terminal-profile${profile.active ? ' terminal-profile-active' : ''}`}
      style={{ ['--profile-accent' as string]: profile.accent }}
    >
      <div className="terminal-profile-head">
        <span className="terminal-swatch" style={{ background: profile.accent }} />
        <div className="terminal-profile-title">
          <strong>{profile.title}</strong>
          <small dir="ltr">{profile.id}</small>
        </div>
        {profile.active && (
          <span className="terminal-active-chip">
            <Icon name="check" size={12} /> فعال
          </span>
        )}
      </div>
      <p className="terminal-profile-desc">{profile.description}</p>
      <code className="terminal-prompt-sample" dir="ltr">{profile.prompt}</code>
      <div className="terminal-profile-actions">
        <button type="button" className="button button-quiet button-compact" onClick={() => onPreview(profile)}>
          <Icon name="eye" size={14} /> پیش‌نمایش
        </button>
        <button
          type="button"
          className={`button button-compact ${profile.active ? 'button-quiet' : 'button-primary'}`}
          disabled={busy || profile.active}
          onClick={() => onApply(profile)}
        >
          <Icon name={profile.active ? 'check' : 'sparkles'} size={14} />
          {profile.active ? 'اعمال‌شده' : 'اعمال با تأیید'}
        </button>
      </div>
    </article>
  );
}

export function TerminalPanel({ shellExecEnabled }: { shellExecEnabled?: boolean | null }) {
  const [audit, setAudit] = useState<TerminalAudit | null>(null);
  const [profiles, setProfiles] = useState<TerminalProfile[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [tab, setTab] = useState<TerminalTab>('overview');
  const [preview, setPreview] = useState<Preview>(null);
  const [confirmation, setConfirmation] = useState<Confirmation>(null);

  const refresh = async () => {
    try {
      const response = await api.terminal();
      setAudit(response.audit);
      setProfiles(response.profiles);
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void refresh();
  }, []);

  const openPreview = async (profile: TerminalProfile) => {
    try {
      const response = await api.terminalProfile(profile.id);
      setPreview({
        id: profile.id,
        title: response.profile.title,
        description: response.profile.description,
        prompt: response.profile.prompt_sample ?? profile.prompt,
        accent: response.profile.accent ?? profile.accent,
        snippet: response.profile.snippet,
      });
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    }
  };

  const runAction = async (id: string, params: Record<string, unknown>) => {
    setBusy(id);
    setNotice(null);
    try {
      const first = await api.executeAction(id, params);
      if (first.status === 'approval_required' && first.approval_id) {
        await api.approveAction(first.approval_id, id, params);
        const result = await api.executeAction(id, params, first.approval_id);
        const payload = (result.result ?? {}) as Record<string, unknown>;
        const verified = payload.verified === true;
        setNotice({
          tone: verified ? 'success' : 'warning',
          text: verified
            ? `تغییر اعمال و راستی‌آزمایی شد؛ زمان راه‌اندازی ${String(payload.startup_ms ?? '—')} میلی‌ثانیه.`
            : 'تغییر اجرا شد اما راستی‌آزمایی موفق نبود؛ گزارش را بررسی کنید.',
        });
      } else {
        setNotice({ tone: 'success', text: 'عملیات اجرا شد.' });
      }
      await refresh();
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setBusy(null);
      setConfirmation(null);
    }
  };

  const activeProfile = audit?.profile?.active ?? null;
  const currentProfile =
    profiles.find((profile) => profile.active) ?? profiles[0] ?? null;
  const terminalAccent = currentProfile?.accent ?? '#34d399';
  const terminalPrompt = currentProfile?.prompt ?? '~/XGPT  main ±  ❯';
  const brokenConfigs = useMemo(
    () => (audit?.configs ?? []).filter((item) => item.syntax_ok === false),
    [audit],
  );
  const installedTools = useMemo(
    () => Object.entries(audit?.tools ?? {}).filter(([, tool]) => tool.installed),
    [audit],
  );
  const state = audit ? (brokenConfigs.length ? 'ERROR' : audit.state) : 'UNKNOWN';

  if (loading) {
    return (
      <div className="screen-wrap">
        <div className="terminal-skeleton">
          <div className="skeleton-block skeleton-hero" />
          <div className="skeleton-grid">
            <div className="skeleton-block" />
            <div className="skeleton-block" />
            <div className="skeleton-block" />
            <div className="skeleton-block" />
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="screen-wrap">
      <div className="section-heading">
        <div>
          <div className="eyebrow">هوش ترمینال</div>
          <h1>محیط ترمینال؛ سنجیده، قابل‌بازبینی و بازگشت‌پذیر</h1>
          <p>
            وضعیت واقعی shell، ابزارهای نصب‌شده، فایل‌های راه‌اندازی و زمان
            راه‌اندازی خوانده می‌شود. هر تغییر با پشتیبان‌گیری، اعتبارسنجی نحوی و
            تأیید تک‌مصرف انجام می‌شود.
          </p>
        </div>
        <button type="button" className="button button-quiet" onClick={() => void refresh()} disabled={busy !== null}>
          <Icon name="refresh" size={16} /> سنجش دوباره
        </button>
      </div>

      {notice && (
        <div className={`inline-notice inline-notice-${notice.tone}`} role="status">{notice.text}</div>
      )}

      {audit && (
        <>
          <section className="terminal-hero">
            <div className="terminal-hero-main">
              <span className={`terminal-state terminal-state-${state.toLowerCase()}`}>
                <span className="terminal-state-dot" /> {STATE_LABELS[state] ?? state}
              </span>
              <strong dir="ltr">{audit.shell.name} {audit.shell.version ?? ''}</strong>
              <small dir="ltr">{audit.shell.path}</small>
            </div>
            <div className="terminal-hero-metrics">
              <div>
                <span>زمان راه‌اندازی</span>
                <strong>{audit.startup_ms !== null ? `${audit.startup_ms} ms` : '—'}</strong>
              </div>
              <div>
                <span>پروفایل فعال</span>
                <strong dir="ltr">{activeProfile ?? 'هیچ'}</strong>
              </div>
              <div>
                <span>ابزار نصب‌شده</span>
                <strong>{installedTools.length}</strong>
              </div>
              <div>
                <span>خطای نحوی</span>
                <strong className={brokenConfigs.length ? 'metric-warn' : ''}>{brokenConfigs.length}</strong>
              </div>
            </div>
            <div
              className="terminal-window"
              dir="ltr"
              style={{ ['--term-accent' as string]: terminalAccent }}
            >
              <div className="terminal-window-bar">
                <span className="terminal-window-dots" aria-hidden="true">
                  <i /><i /><i />
                </span>
                <span>xgpt — {audit.shell.name}</span>
                <span className="terminal-window-badge">AUDIT</span>
              </div>
              <div className="terminal-window-body">
                <div className="terminal-window-line">
                  <span className="term-path">~/XGPT</span>
                  <span className="term-git">main</span>
                  <span className="term-prompt-inline">❯</span>
                  <span className="term-cmd">xgpt status</span>
                </div>
                <div className="terminal-window-line terminal-window-muted">
                  shell {audit.shell.name} {audit.shell.version ?? ''} · startup{' '}
                  {audit.startup_ms !== null ? `${audit.startup_ms} ms` : '—'} · tools{' '}
                  {installedTools.length}
                </div>
                <div className="terminal-window-prompt" dir="auto">
                  <small>پرامپت نمونه:</small> {terminalPrompt}
                </div>
              </div>
            </div>
            {audit.profile?.backup && (
              <div className="terminal-backup-note">
                <Icon name="file" size={14} />
                آخرین پشتیبان: <code dir="ltr">{audit.profile.backup}</code>
              </div>
            )}
          </section>

          <Tabs
            ariaLabel="بخش‌های ترمینال"
            value={tab}
            onChange={(next) => setTab(next as TerminalTab)}
            items={TAB_LABELS.map((item) => ({ id: item.id, label: item.label, icon: item.icon }))}
          />

          {tab === 'overview' && (
            <div className="terminal-columns">
              <section className="panel-card">
                <div className="panel-heading">
                  <div>
                    <span className="eyebrow">ابزارها</span>
                    <h2>نصب واقعی روی دستگاه</h2>
                  </div>
                  <Icon name="code" size={18} />
                </div>
                <div className="terminal-tool-grid">
                  {Object.entries(audit.tools).map(([name, tool]) => (
                    <div className={`terminal-tool${tool.installed ? ' terminal-tool-on' : ''}`} key={name}>
                      <span>{name}</span>
                      <strong>{tool.installed ? 'نصب است' : 'نصب نیست'}</strong>
                      {tool.version && <small dir="ltr">{tool.version}</small>}
                    </div>
                  ))}
                </div>
              </section>

              <section className="panel-card">
                <div className="panel-heading">
                  <div>
                    <span className="eyebrow">پیکربندی</span>
                    <h2>اعتبار نحوی فایل‌ها</h2>
                  </div>
                  <Icon name="file" size={18} />
                </div>
                <div className="terminal-config-list">
                  {audit.configs.map((config) => (
                    <div className="terminal-config-row" key={config.path}>
                      <div className="terminal-config-info">
                        <code dir="ltr">{config.path}</code>
                        <small>
                          {config.exists
                            ? `${config.bytes} بایت · ${config.syntax_ok === null ? 'بررسی نشد' : config.syntax_ok ? 'سالم' : 'خطا'}`
                            : 'وجود ندارد'}
                        </small>
                      </div>
                      <div className="terminal-config-badges">
                        {config.has_xgpt_profile && <span className="terminal-active-chip">XGPT</span>}
                        <span className={`config-syntax config-syntax-${config.syntax_ok === false ? 'error' : config.syntax_ok ? 'ok' : 'unknown'}`}>
                          {config.syntax_ok === false ? 'خطا' : config.syntax_ok ? 'سالم' : '—'}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
                {audit.recommendations.length > 0 && (
                  <div className="terminal-recommendations">
                    <strong>یافته‌ها</strong>
                    <ul>
                      {audit.recommendations.map((item) => <li key={item}>{item}</li>)}
                    </ul>
                  </div>
                )}
              </section>
            </div>
          )}

          {tab === 'profiles' && (
            <section className="panel-card terminal-profiles-panel">
              <div className="panel-heading">
                <div>
                  <span className="eyebrow">طراحی</span>
                  <h2>چهار پروفایل سازگار با Termux</h2>
                </div>
                <button
                  type="button"
                  className="button button-quiet button-compact"
                  disabled={busy !== null}
                  onClick={() => setConfirmation({
                    kind: 'rollback',
                    title: 'بازگرداندن نسخهٔ پشتیبان',
                    description: 'آخرین نسخهٔ پشتیبان فایل rc بازگردانده و بلوک XGPT حذف می‌شود. این تغییر هم نیازمند تأیید است.',
                  })}
                >
                  <Icon name="refresh" size={15} /> بازگردانی
                </button>
              </div>
              <div className="terminal-profile-grid">
                {profiles.map((profile) => (
                  <ProfileCard
                    key={profile.id}
                    profile={profile}
                    busy={busy !== null}
                    onPreview={(item) => void openPreview(item)}
                    onApply={(item) => setConfirmation({
                      kind: 'apply',
                      profile: item.id,
                      title: `اعمال پروفایل ${item.title}`,
                      description: 'فایل rc با پشتیبان‌گیری تغییر می‌کند، سپس با zsh -n و یک راه‌اندازی واقعی آزمون می‌شود و در صورت شکست خودکار بازگردانده می‌شود.',
                    })}
                  />
                ))}
              </div>
              <div className="terminal-compare">
                <div className="terminal-compare-head">
                  <strong>مقایسهٔ سریع</strong>
                  <span>رنگ، پرامپت و وضعیت هر پروفایل</span>
                </div>
                {profiles.map((profile) => (
                  <div
                    className={`terminal-compare-row${profile.active ? ' is-active' : ''}`}
                    key={`compare-${profile.id}`}
                  >
                    <span className="terminal-swatch" style={{ background: profile.accent }} />
                    <strong>{profile.title}</strong>
                    <code dir="ltr">{profile.prompt}</code>
                    <span className="terminal-compare-state">
                      {profile.active ? 'فعال' : 'آماده'}
                    </span>
                  </div>
                ))}
              </div>
              <p className="terminal-hint">
                پیشنهاد فعلی بر اساس زمان راه‌اندازی و ابزارهای نصب‌شده محاسبه می‌شود؛ هیچ پروفایلی بدون تأیید شما نوشته نمی‌شود.
              </p>
            </section>
          )}

          {tab === 'config' && (
            <div className="terminal-columns">
              <section className="panel-card">
                <div className="panel-heading">
                  <div>
                    <span className="eyebrow">محیط</span>
                    <h2>متغیرهای مؤثر</h2>
                  </div>
                  <Icon name="server" size={18} />
                </div>
                <div className="terminal-env-list">
                  {Object.entries(audit.environment).map(([key, value]) => (
                    <div className="terminal-env-row" key={key}>
                      <code dir="ltr">{key}</code>
                      <span dir="ltr">{value || '—'}</span>
                    </div>
                  ))}
                </div>
              </section>
              <section className="panel-card">
                <div className="panel-heading">
                  <div>
                    <span className="eyebrow">Termux</span>
                    <h2>پیکربندی اپ</h2>
                  </div>
                  <Icon name="settings" size={18} />
                </div>
                <div className="terminal-env-list">
                  <div className="terminal-env-row">
                    <code dir="ltr">termux.properties</code>
                    <span>{audit.termux.properties_exists ? 'موجود' : 'پیش‌فرض'}</span>
                  </div>
                  <div className="terminal-env-row">
                    <code dir="ltr">font</code>
                    <span>{audit.termux.font_exists ? `${audit.termux.font_bytes} بایت` : 'فونت پیش‌فرض'}</span>
                  </div>
                  <div className="terminal-env-row">
                    <code dir="ltr">zsh</code>
                    <span>{audit.shell.zsh_available ? 'در دسترس' : 'نصب نیست'}</span>
                  </div>
                </div>
              </section>
            </div>
          )}

          {tab === 'shell' && (
            <div className="terminal-columns">
              <section className="panel-card">
                <div className="panel-heading">
                  <div>
                    <span className="eyebrow">پوستهٔ مستقیم</span>
                    <h2>اجرای دستور با تأیید شما</h2>
                  </div>
                  <Icon name="code" size={18} />
                </div>
                <ShellTerminal enabled={shellExecEnabled} />
              </section>
            </div>
          )}
        </>
      )}

      {preview && (
        <div className="terminal-modal-wrap" role="dialog" aria-modal="true" aria-label={`پیش‌نمایش ${preview.title}`}>
          <button type="button" className="terminal-modal-backdrop" aria-label="بستن" onClick={() => setPreview(null)} />
          <div className="terminal-modal">
            <div className="terminal-modal-head">
              <div>
                <span className="eyebrow">پیش‌نمایش بدون تغییر</span>
                <h2>{preview.title}</h2>
              </div>
              <button type="button" className="icon-button" aria-label="بستن" onClick={() => setPreview(null)}>
                <Icon name="close" size={18} />
              </button>
            </div>
            <p>{preview.description}</p>
            <div className="terminal-modal-prompt" style={{ borderColor: preview.accent }}>
              <span>پرامپت</span>
              <code dir="ltr">{preview.prompt}</code>
            </div>
            <div className="terminal-modal-snippet-head">
              <strong>محتوای پروفایل</strong>
              <CopyButton text={preview.snippet} label="کپی پروفایل" />
            </div>
            <pre className="terminal-snippet" dir="ltr">{preview.snippet}</pre>
            <div className="terminal-modal-actions">
              <button type="button" className="button button-quiet" onClick={() => setPreview(null)}>بستن</button>
              <button
                type="button"
                className="button button-primary"
                onClick={() => {
                  const profile = profiles.find((item) => item.id === preview.id);
                  setPreview(null);
                  if (profile) {
                    setConfirmation({
                      kind: 'apply',
                      profile: profile.id,
                      title: `اعمال پروفایل ${profile.title}`,
                      description: 'فایل rc با پشتیبان‌گیری تغییر می‌کند، سپس با zsh -n و یک راه‌اندازی واقعی آزمون می‌شود و در صورت شکست خودکار بازگردانده می‌شود.',
                    });
                  }
                }}
              >
                <Icon name="check" size={15} /> ادامهٔ اعمال
              </button>
            </div>
          </div>
        </div>
      )}

      {confirmation && (
        <div className="terminal-modal-wrap" role="dialog" aria-modal="true" aria-label={confirmation.title}>
          <button type="button" className="terminal-modal-backdrop" aria-label="انصراف" onClick={() => setConfirmation(null)} />
          <div className="terminal-modal terminal-confirm">
            <div className="terminal-modal-head">
              <div>
                <span className="eyebrow">تأیید تک‌مصرف</span>
                <h2>{confirmation.title}</h2>
              </div>
              <Icon name="lock" size={20} />
            </div>
            <p>{confirmation.description}</p>
            {confirmation.kind === 'apply' && (
              <ol className="terminal-steps">
                <li><span>۰۱</span> پشتیبان زمان‌دار از فایل rc</li>
                <li><span>۰۲</span> اعتبارسنجی پروفایل با <code dir="ltr">zsh -n</code></li>
                <li><span>۰۳</span> جایگزینی یک بلوک علامت‌دار، بدون دست‌زدن به بقیهٔ فایل</li>
                <li><span>۰۴</span> آزمون راه‌اندازی واقعی و اندازه‌گیری زمان</li>
                <li><span>۰۵</span> بازگردانی خودکار در صورت هر خطا</li>
              </ol>
            )}
            <div className="terminal-confirm-actions">
              <button type="button" className="button button-quiet" onClick={() => setConfirmation(null)} disabled={busy !== null}>
                انصراف
              </button>
              <button
                type="button"
                className="button button-primary"
                disabled={busy !== null}
                onClick={() => {
                  if (confirmation.kind === 'apply' && confirmation.profile) {
                    void runAction('terminal.profile.apply', { profile: confirmation.profile });
                  } else {
                    void runAction('terminal.profile.rollback', {});
                  }
                }}
              >
                {busy ? <span className="spinner spinner-small" /> : <Icon name="check" size={15} />}
                {busy ? 'در حال اجرا…' : 'تأیید و اجرا'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
