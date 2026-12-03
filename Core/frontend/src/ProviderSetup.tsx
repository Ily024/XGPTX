// @vitest-environment jsdom
import { useEffect, useRef, useState } from 'react';

import { api, type CatalogEvidence, type Provider, type ProviderCheckResponse, type ProviderTemplate } from './api';
import { Icon, type IconName } from './Icon';
import { providerState } from './presentation';

type Props = {
  providers: Provider[];
  onUpdated: (providers: Provider[]) => void;
  onCatalogReload: () => void;
  onTemplatesLoaded?: (templates: ProviderTemplate[]) => void;
};

export function providerIcon(id: string): IconName {
  const value = id.toLowerCase();
  if (value.includes('openrouter')) return 'sparkles';
  if (value.includes('opencode')) return 'code';
  if (value.includes('github')) return 'project';
  if (value.includes('groq')) return 'activity';
  if (value.includes('kilo')) return 'cpu';
  if (value.includes('unorouter')) return 'globe';
  return 'server';
}

function safeMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'خطای ناشناخته رخ داد.';
}

/** Upstream rejection text is never rendered; only a coarse failure category is shown. */
function catalogFailureLabel(evidence: CatalogEvidence | undefined): string | null {
  const text = String(evidence?.error ?? '').toLowerCase();
  if (!text) return null;
  if (/401|403|unauthor|forbidden|auth|invalid key|invalid token|invalid credential/.test(text)) return 'کاتالوگ: احراز هویت ناموفق';
  if (/429|quota|rate limit/.test(text)) return 'کاتالوگ: محدودیت نرخ';
  if (/timeout|timed out|unreachable/.test(text)) return 'کاتالوگ: تایمآوت یا عدم دسترسی';
  if (/json|catalog/.test(text)) return 'کاتالوگ: داده معتبر نیافت';
  return 'کاتالوگ: بررسی ناموفق';
}

function checkFailureLabel(check: ProviderCheckResponse['check']): string {
  const text = `${check.reason ?? ''} ${check.http_status ?? ''}`.toLowerCase();
  if (/401|403|unauthor|forbidden|auth|invalid key/.test(text)) return 'احراز هویت ناموفق';
  if (/429|quota|rate limit/.test(text)) return 'سهمیه یا محدودیت نرخ';
  if (/timeout|timed out/.test(text)) return 'تایمآوت';
  if (/5\d\d|server|network|connect/.test(text)) return 'خطای شبکه یا سرویس';
  if (/400|bad request/.test(text)) return 'درخواست رد شد';
  return 'پینگ ناموفق · دلیل نامشخص';
}

/** One-tap, curated provider setup. Only preset ids are sent to the backend. */
export function ProviderSetup({
  providers,
  onUpdated,
  onCatalogReload,
  onTemplatesLoaded,
}: Props) {
  const callbacks = useRef({ onUpdated, onCatalogReload, onTemplatesLoaded });
  const [templates, setTemplates] = useState<ProviderTemplate[]>([]);
  const [checks, setChecks] = useState<Record<string, ProviderCheckResponse['check']>>({});
  const [loading, setLoading] = useState(true);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [apiKey, setApiKey] = useState('');
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    callbacks.current = { onUpdated, onCatalogReload, onTemplatesLoaded };
  }, [onUpdated, onCatalogReload, onTemplatesLoaded]);

  useEffect(() => {
    let alive = true;
    api
      .modelTemplates()
      .then(async (result) => {
        if (!alive) return;
        setTemplates(result.templates);
        callbacks.current.onTemplatesLoaded?.(result.templates);
        let refreshedProviders: Provider[] | null = null;
        for (const item of result.templates) {
          if (!item.key_optional && !item.key_configured) continue;
          try {
            const checked = await api.checkProvider(item.id);
            if (!alive) return;
            setChecks((current) => ({ ...current, [item.id]: checked.check }));
            setTemplates(checked.templates);
            refreshedProviders = checked.providers;
          } catch {
            // The explicit test button remains available for manual retry.
          }
        }
        if (alive && refreshedProviders) {
          callbacks.current.onUpdated(refreshedProviders);
          callbacks.current.onCatalogReload();
        }
      })
      .catch((cause: unknown) => {
        if (alive) setError(safeMessage(cause));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  const reset = () => {
    setApiKey('');
    setVisible(false);
    setActiveId(null);
  };

  const runCheck = async (
    template: ProviderTemplate,
  ): Promise<ProviderCheckResponse['check']> => {
    const result = await api.checkProvider(template.id);
    setChecks((current) => ({ ...current, [template.id]: result.check }));
    setTemplates(result.templates);
    callbacks.current.onUpdated(result.providers);
    callbacks.current.onCatalogReload();
    return result.check;
  };

  const save = async (template: ProviderTemplate) => {
    if (busy || !apiKey.trim()) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const result = await api.setupProvider(template.id, apiKey);
      setTemplates(result.templates);
      reset();
      const check = await runCheck(template);
      setNotice(
        check.valid
          ? `اتصال ${template.name} تأیید شد · HTTP ${check.http_status ?? '—'} · ${check.latency_ms ?? '—'}ms · ${check.free_models ?? 0} مدل رایگان`
          : `کلید ${template.name} ذخیره شد، ولی پینگ ناموفق بود: ${checkFailureLabel(check)}`,
      );
    } catch (cause) {
      setError(safeMessage(cause));
    } finally {
      setBusy(false);
    }
  };

  const clear = async (template: ProviderTemplate) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const result = await api.removeProvider(template.id);
      setTemplates(result.templates);
      setChecks((current) => {
        const next = { ...current };
        delete next[template.id];
        return next;
      });
      callbacks.current.onUpdated(result.providers);
      setNotice(`کلید ${template.name} حذف شد.`);
      reset();
    } catch (cause) {
      setError(safeMessage(cause));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel-card provider-setup-panel" aria-labelledby="provider-setup-title">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">اتصال سریع</span>
          <h2 id="provider-setup-title">ارائهدهندگان XGPT — راهاندازی سریع</h2>
          <p>
            OpenRouter، Unorouter، GitHub Models، Groq، OpenAI و Kilo الگوهای رسمیاند.
            رایگان بودن فقط از شواهد زندهٔ کاتالوگ پذیرفته میشود، نه از نام مدل.
            کلید ذخیرهشده در فایل خصوصی ۰۶۰۰ میماند و در رابط نمایش داده نمیشود؛
            درخواستها فقط با هدر استاندارد <code dir="ltr">Authorization: Bearer</code> و تنها در صورت وجود کلید ارسال میشوند؛
            کلید تازهتایپشده تا زمان ذخیره قابل نمایش/پنهان است.
          </p>
        </div>
      </div>

      {notice && <div className="inline-notice inline-notice-success">{notice}</div>}
      {error && <div className="inline-notice inline-notice-warning" role="alert">{error}</div>}
      {loading && <div className="credential-empty">در حال خواندن فهرست ارائهدهندهها…</div>}
      {!loading && templates.length === 0 && (
        <div className="credential-empty">هیچ ارائهدهندهای در این Runtime ثبت نشده است.</div>
      )}

      <div className="provider-setup-grid">
        {templates.map((template) => {
          const editing = activeId === template.id;
          const configured = template.key_configured;
          const check = checks[template.id];
          const ready = check?.valid === true;
          const stateLabel = check
            ? check.valid
              ? `پینگ موفق${check.latency_ms !== null ? ` · ${check.latency_ms}ms` : ''}`
              : 'پینگ ناموفق'
            : configured
              ? 'کلید ذخیره شد'
              : template.key_optional
                ? 'آزاد · بدون کلید'
                : 'نیازمند کلید';
          const inUse = providers.some(
            (provider) =>
              provider.credential_configured && provider.api_key_env === template.env_var,
          );
          const runtime = providers.find(
            (provider) =>
              provider.id === template.id || provider.api_key_env === template.env_var,
          );
          const runtimeState = runtime
            ? providerState(runtime.state, runtime.catalog_verified)
            : null;
          const catalog = runtime?.catalog_evidence;
          const catalogFailure = catalogFailureLabel(catalog);
          return (
            <article
              className="provider-setup-card"
              data-xgpt-provider={template.id}
              key={template.id}
            >
              <div className="credential-head">
                <div className="credential-identity">
                  <span className="provider-mark" aria-hidden="true">
                    <Icon name={providerIcon(template.id)} size={17} />
                  </span>
                  <strong dir="auto">{template.name}</strong>
                  <code dir="ltr">{template.id}</code>
                </div>
                <span
                  className={`credential-state${ready ? ' credential-state-ready' : ''}`}
                >
                  {stateLabel}
                </span>
              </div>
              <p className="credential-model" dir="ltr">{template.model}</p>
              {runtime && runtimeState && (
                <p className="provider-runtime-line">
                  {runtime.model_count} مسیر · {runtime.free_model_count} رایگان · {runtimeState.label}
                </p>
              )}
              {catalog && (catalog.models > 0 || Boolean(catalog.error)) && (
                <p className="provider-catalog-line">
                  کاتالوگ زنده: {catalog.models} مدل · {catalog.free} رایگان · {catalog.added} مسیر اضافه
                </p>
              )}
              {catalogFailure && (
                <div className="provider-check-failure" role="status">
                  {catalogFailure}
                </div>
              )}
              <p className="provider-env-line" dir="ltr">
                {template.base_url} · {template.env_var}
              </p>
              {check && !check.valid && (
                <div className="provider-check-failure" role="status">
                  {checkFailureLabel(check)}
                </div>
              )}
              {check?.valid && (
                <div className="provider-check-success">
                  HTTP {check.http_status ?? '—'} · {check.model_count} مدل · {check.free_models ?? 0} رایگان
                </div>
              )}
              {template.user_setup && <span className="model-badge model-badge-free">تنظیم شده توسط شما</span>}
              {inUse && !configured && <span className="model-badge">در حال استفاده</span>}

              {editing ? (
                <form
                  className="credential-form"
                  onSubmit={(event) => {
                    event.preventDefault();
                    void save(template);
                  }}
                >
                  <label htmlFor={`setup-${template.id}`}>API key</label>
                  <div className="credential-input-row">
                    <input
                      id={`setup-${template.id}`}
                      type={visible ? 'text' : 'password'}
                      value={apiKey}
                      onChange={(event) => setApiKey(event.target.value)}
                      autoComplete="off"
                      autoCapitalize="off"
                      spellCheck={false}
                      dir="ltr"
                      maxLength={4096}
                      placeholder="کلید ارائهدهنده را بچسبانید"
                      aria-label={`کلید ${template.name}`}
                    />
                    <button
                      type="button"
                      className="button button-quiet credential-reveal"
                      onClick={() => setVisible((current) => !current)}
                      aria-label={visible ? 'پنهان کردن کلید' : 'نمایش کلید'}
                    >
                      {visible ? 'پنهان' : 'نمایش'}
                    </button>
                  </div>
                  <div className="credential-actions">
                    <button
                      type="submit"
                      className="button button-primary"
                      disabled={busy || !apiKey.trim()}
                    >
                      {busy ? <span className="spinner spinner-small" /> : 'ذخیره و اتصال'}
                    </button>
                    <button type="button" className="button button-quiet" onClick={reset} disabled={busy}>
                      انصراف
                    </button>
                  </div>
                </form>
              ) : (
                <div className="credential-actions">
                  <button
                    type="button"
                    className="button button-quiet"
                    onClick={() => {
                      setActiveId(template.id);
                      setApiKey('');
                      setVisible(false);
                      setError(null);
                      setNotice(null);
                    }}
                    disabled={busy}
                  >
                    {configured ? 'جایگزینی کلید' : 'وارد کردن کلید'}
                  </button>
                  {(configured || inUse || template.key_optional) && (
                    <button
                      type="button"
                      className="button button-outline"
                      onClick={() => {
                        void runCheck(template).catch((cause: unknown) => setError(safeMessage(cause)));
                      }}
                      disabled={busy}
                    >
                      {configured ? 'تست کلید' : 'تست اتصال'}
                    </button>
                  )}
                  {configured && (
                    <button
                      type="button"
                      className="button button-danger-quiet"
                      onClick={() => void clear(template)}
                      disabled={busy}
                    >
                      حذف کلید
                    </button>
                  )}
                </div>
              )}
            </article>
          );
        })}
      </div>
    </section>
  );
}
