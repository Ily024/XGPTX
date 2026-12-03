// @vitest-environment jsdom
import { useState } from 'react';

import { api, type Provider } from './api';
import { Icon } from './Icon';
import { providerIcon } from './ProviderSetup';

type Props = {
  providers: Provider[];
  onUpdated: (providers: Provider[]) => void;
  hiddenEnvVars?: string[];
};

function safeMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'خطای ناشناخته رخ داد.';
}

/** Mobile-first, secret-safe provider key entry inside the canonical Models tab. */
export function ModelCredentials({ providers, onUpdated, hiddenEnvVars = [] }: Props) {
  const visibleProviders = providers.filter(
    (provider) => !hiddenEnvVars.includes(provider.api_key_env),
  );
  const [activeId, setActiveId] = useState<string | null>(null);
  const [apiKey, setApiKey] = useState('');
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const reset = () => {
    setApiKey('');
    setVisible(false);
    setActiveId(null);
  };

  const save = async (provider: Provider) => {
    if (busy || !apiKey.trim()) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const result = await api.saveModelCredential(provider.id, apiKey);
      onUpdated(result.providers);
      setNotice(`کلید ${provider.name} ذخیره شد؛ وضعیت واقعی تنها پس از پینگ مشخص میشود.`);
      reset();
    } catch (cause) {
      setError(safeMessage(cause));
    } finally {
      setBusy(false);
    }
  };

  const clear = async (provider: Provider) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const result = await api.deleteModelCredential(provider.id);
      onUpdated(result.providers);
      setNotice(`کلید ${provider.name} حذف شد.`);
      reset();
    } catch (cause) {
      setError(safeMessage(cause));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel-card credential-panel" aria-labelledby="credential-title">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">کلیدهای شما</span>
          <h2 id="credential-title">اتصال ارائهدهنده واقعی</h2>
          <p>
            کلید ذخیرهشده هرگز در رابط نمایش داده نمیشود و در رویدادها ثبت نمیشود؛
            کلید تازهتایپشده تا زمان ذخیره قابل نمایش/پنهان است.
          </p>
        </div>
      </div>

      {notice && <div className="inline-notice inline-notice-success">{notice}</div>}
      {error && <div className="inline-notice inline-notice-warning" role="alert">{error}</div>}

      {visibleProviders.length === 0 ? (
        <div className="credential-empty">
          {providers.length === 0
            ? 'هیچ ارائهدهندهای برای ورود کلید پیکربندی نشده است.'
            : 'کلیدهای این ارائهدهندگان در کارت اتصال سریع مدیریت میشوند.'}
        </div>
      ) : (
        <div className="credential-list">
          {visibleProviders.map((provider) => {
            const editing = activeId === provider.id;
            const configured = provider.credential_configured;
            return (
              <article
                className="credential-card"
                data-xgpt-provider={provider.id}
                key={provider.id}
              >
                <div className="credential-head">
                  <div className="credential-identity">
                    <span className="provider-mark" aria-hidden="true">
                      <Icon name={providerIcon(provider.id)} size={17} />
                    </span>
                    <strong dir="auto">{provider.name}</strong>
                    <code dir="ltr">{provider.id}</code>
                  </div>
                  <span
                    className={`credential-state${configured ? ' credential-state-ready' : ''}`}
                  >
                    {configured ? 'کلید تنظیم شده' : provider.key_optional ? 'کلید اختیاری' : 'کلید لازم است'}
                  </span>
                </div>
                <p className="credential-model" dir="ltr">{provider.model}</p>
                <p className="provider-env-line" dir="ltr">
                  {provider.api_key_env} · {provider.model_count} مسیر · {provider.free_model_count} رایگان
                </p>

                {editing ? (
                  <form
                    className="credential-form"
                    onSubmit={(event) => {
                      event.preventDefault();
                      void save(provider);
                    }}
                  >
                    <label htmlFor={`credential-${provider.id}`}>API key</label>
                    <div className="credential-input-row">
                      <input
                        id={`credential-${provider.id}`}
                        type={visible ? 'text' : 'password'}
                        value={apiKey}
                        onChange={(event) => setApiKey(event.target.value)}
                        autoComplete="off"
                        autoCapitalize="off"
                        spellCheck={false}
                        dir="ltr"
                        maxLength={4096}
                        placeholder="درج کلید ارائهدهنده"
                        aria-label={`کلید دسترسی ${provider.name}`}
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
                        {busy ? <span className="spinner spinner-small" /> : 'ذخیره کلید'}
                      </button>
                      <button
                        type="button"
                        className="button button-quiet"
                        onClick={reset}
                        disabled={busy}
                      >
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
                        setActiveId(provider.id);
                        setApiKey('');
                        setVisible(false);
                        setError(null);
                        setNotice(null);
                      }}
                      disabled={busy}
                    >
                      {configured ? 'جایگزینی کلید' : 'وارد کردن کلید'}
                    </button>
                    {configured && (
                      <button
                        type="button"
                        className="button button-danger-quiet"
                        onClick={() => void clear(provider)}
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
      )}
    </section>
  );
}
