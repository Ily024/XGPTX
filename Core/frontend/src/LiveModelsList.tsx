import { Icon } from './Icon';
import type {
  LiveModel,
  LiveModelsReport,
  LiveProviderPing,
  ProfessionalModel,
} from './api';
import { formatDate } from './presentation';

type Props = { report: LiveModelsReport };

function latency(value: number | null | undefined): string {
  if (value === null || value === undefined || value <= 0) return '—';
  return value >= 1000 ? `${(value / 1000).toFixed(1)}s` : `${Math.round(value)}ms`;
}

/** Stable Persian labels for backend failure kinds; raw upstream text is never shown. */
const FAILURE_KIND_FA: Record<string, string> = {
  auth: 'احراز هویت',
  rate_limited: 'محدودیت نرخ',
  timeout: 'مهلت',
  empty_content: 'پاسخ خالی',
  catalog: 'کاتالوگ',
  network: 'شبکه',
  not_found: 'یافت نشد',
  provider_error: 'خطای ارائه‌دهنده',
  other: 'سایر',
};

function failureKindLabel(kind: string | null | undefined): string | null {
  if (!kind) return null;
  return FAILURE_KIND_FA[kind] ?? null;
}

/** Coarse categories only: raw upstream error text is never shown to the user. */
function rejectionSummary(rejected: LiveModel[]): string[] {
  const counts = { auth: 0, quota: 0, timeout: 0, other: 0 };
  for (const item of rejected) {
    const kind = item.failure_kind ?? '';
    const text = `${kind} ${item.reason ?? ''} ${item.http_status ?? ''} ${item.ping_http_status ?? ''}`.toLowerCase();
    if (kind === 'auth' || /401|403|unauthor|forbidden|auth|invalid key/.test(text)) counts.auth += 1;
    else if (kind === 'rate_limited' || /429|quota|rate limit/.test(text)) counts.quota += 1;
    else if (kind === 'timeout' || /timeout|timed out/.test(text)) counts.timeout += 1;
    else counts.other += 1;
  }
  const summary: string[] = [];
  if (counts.auth) summary.push(`احراز هویت: ${counts.auth}`);
  if (counts.quota) summary.push(`سهمیه: ${counts.quota}`);
  if (counts.timeout) summary.push(`تایمآوت: ${counts.timeout}`);
  if (counts.other) summary.push(`سایر: ${counts.other}`);
  return summary;
}

function retryNote(seconds: number | null | undefined): string | null {
  if (seconds === null || seconds === undefined || seconds <= 0) return null;
  return `تلاش مجدد پس از ${Math.ceil(seconds)} ثانیه`;
}

/** One shared catalog ping per configured provider (HTTP status + latency). */
function ProviderPings({ providers }: { providers: LiveProviderPing[] }) {
  if (providers.length === 0) return null;
  return (
    <div className="gateway-provider-pings" aria-label="پینگ ارائه‌دهنده‌ها">
      <strong>پینگ ارائه‌دهنده‌ها</strong>
      <ul>
        {providers.map((row) => (
          <li key={row.provider_id} dir="ltr">
            <code>{row.provider_id}</code>
            <span>{row.http_status === null ? '—' : `HTTP ${row.http_status}`}</span>
            <span>{latency(row.latency_ms)}</span>
            {row.ok ? (
              <span className="model-badge model-badge-verified">سالم</span>
            ) : (
              <span className="model-badge">{row.auth_error ? 'رد احراز هویت' : 'خطا'}</span>
            )}
            {retryNote(row.retry_after_seconds) && (
              <span>{retryNote(row.retry_after_seconds)}</span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Professional (paid) models: real catalog ping only, never a billable call. */
function ProfessionalModels({ models }: { models: ProfessionalModel[] }) {
  if (models.length === 0) return null;
  return (
    <div className="gateway-professional" aria-label="مدل‌های حرفه‌ای">
      <strong>
        مدل‌های حرفه‌ای (پینگ کاتالوگ — بدون فراخوانی پولی)
      </strong>
      <ul className="gateway-live-list">
        {models.map((model) => (
          <li className="gateway-live-item" key={model.route_key}>
            <div className="gateway-live-body">
              <div className="gateway-live-head">
                <strong dir="auto">{model.name}</strong>
                <code dir="ltr">{model.route_key}</code>
              </div>
              <div className="gateway-live-meta">
                <span>پینگ HTTP {model.ping_http_status ?? '—'}</span>
                <span>تأخیر {latency(model.ping_latency_ms)}</span>
                {failureKindLabel(model.failure_kind) && (
                  <span>وضعیت: {failureKindLabel(model.failure_kind)}</span>
                )}
              </div>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Routes whose credential upstream rejected: visible, never hidden. */
function AuthBlocked({ models }: { models: LiveModel[] }) {
  if (models.length === 0) return null;
  return (
    <div className="gateway-auth-blocked" aria-label="مسیرهای ردشده با احراز هویت">
      <strong>مسیرهای ردشده با احراز هویت (بدون تلاش مجدد)</strong>
      <ul className="gateway-live-list">
        {models.map((model) => (
          <li className="gateway-live-item" key={model.route_key}>
            <div className="gateway-live-body">
              <div className="gateway-live-head">
                <strong dir="auto">{model.name}</strong>
                <code dir="ltr">{model.route_key}</code>
              </div>
              <div className="gateway-live-meta">
                <span className="model-badge">احراز هویت</span>
                <span>
                  مدارک این مسیر توسط ارائه‌دهنده رد شده است؛ تا اصلاح کلید
                  استفاده نمی‌شود.
                </span>
              </div>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Free routes waiting out a real 429 cooldown: honest countdown, no probe. */
function CoolingDown({ models }: { models: LiveModel[] }) {
  if (models.length === 0) return null;
  return (
    <div className="gateway-auth-blocked" aria-label="مسیرهای در حال خنک‌سازی محدودیت نرخ">
      <strong>در حال خنک‌سازی محدودیت نرخ (بدون درخواست تازه)</strong>
      <ul className="gateway-live-list">
        {models.map((model) => (
          <li className="gateway-live-item" key={model.route_key}>
            <div className="gateway-live-body">
              <div className="gateway-live-head">
                <strong dir="auto">{model.name}</strong>
                <code dir="ltr">{model.route_key}</code>
              </div>
              <div className="gateway-live-meta">
                <span className="model-badge">محدودیت نرخ</span>
                {retryNote(model.retry_after_seconds) && (
                  <span>{retryNote(model.retry_after_seconds)}</span>
                )}
                <span>پس از پایان شمارش معکوس دوباره بررسی می‌شود.</span>
              </div>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Free catalog routes skipped to protect a provider's remaining quota. */
function Deferred({ models }: { models: LiveModel[] }) {
  if (models.length === 0) return null;
  return (
    <div className="gateway-auth-blocked" aria-label="مدل‌های بررسی‌نشده به‌دلیل سهمیه">
      <strong>بررسی‌نشده در این اجرا (سهمیهٔ پینگ)</strong>
      <ul className="gateway-live-list">
        {models.slice(0, 8).map((model) => (
          <li className="gateway-live-item" key={model.route_key}>
            <div className="gateway-live-body">
              <div className="gateway-live-head">
                <strong dir="auto">{model.name}</strong>
                <code dir="ltr">{model.route_key}</code>
              </div>
              <div className="gateway-live-meta">
                <span>آزاد و در کاتالوگ؛ برای دیدن نتیجه، «تشخیص زنده» با حالت عمیق اجرا شود.</span>
              </div>
            </div>
          </li>
        ))}
        {models.length > 8 ? <li className="gateway-live-empty">… و {models.length - 8} مدل دیگر</li> : null}
      </ul>
    </div>
  );
}

/** Compact, RTL-aware cards for the live responsive/free-model report. */
export function LiveModelsList({ report }: Props) {
  const rejections = rejectionSummary(report.rejected ?? []);
  const authBlocked = report.auth_blocked ?? [];
  const coolingDown = report.cooling_down ?? [];
  const deferred = report.deferred ?? [];
  const professional = report.professional ?? [];
  const providerPings = report.providers ?? [];
  return (
    <>
      <div className="gateway-live-summary">
        <span dir="ltr">{formatDate(report.checked_at)}</span>
        <span>بررسی شد: {report.checked}</span>
        <span>پاسخگو: {report.responsive_count}</span>
        <span>حذف شده: {report.excluded.paid_or_unknown_price} پولی/ناشناخته</span>
        <span>حذف شده: {report.excluded.non_responsive} بیپاسخ</span>
        {report.excluded.auth_blocked ? (
          <span>رد احراز هویت: {report.excluded.auth_blocked}</span>
        ) : null}
        {report.excluded.professional_catalog_only ? (
          <span>مدل حرفه‌ای: {report.excluded.professional_catalog_only}</span>
        ) : null}
        {coolingDown.length ? (
          <span>در خنک‌سازی نرخ: {coolingDown.length}</span>
        ) : null}
        {deferred.length ? (
          <span>بررسی‌نشده (سهمیه): {deferred.length}</span>
        ) : null}
        {rejections.map((item) => (
          <span key={item}>ردشده · {item}</span>
        ))}
        {report.cached ? <span>کش‌شده ({Math.round(report.cache_age_seconds ?? 0)}s)</span> : null}
      </div>
      <ProviderPings providers={providerPings} />
      {report.models.length === 0 ? (
        <div className="gateway-live-empty">
          {coolingDown.length
            ? 'همهٔ مسیرهای رایگان در دورهٔ خنک‌سازی محدودیت نرخ (HTTP 429) هستند؛ این خطا نیست و پس از پایان شمارش معکوس دوباره پاسخ می‌دهند.'
            : rejections.length || authBlocked.length
              ? 'هیچ مدل رایگان پاسخگویی یافت نشد؛ دلایل رد در خلاصه نمایش داده شد.'
              : 'هیچ مدل رایگان پاسخگویی یافت نشد. کلید ارائه‌دهنده را بررسی کنید، سپس دوباره «تشخیص زنده» را اجرا کنید.'}
        </div>
      ) : (
        <ol className="gateway-live-list">
          {report.models.map((model: LiveModel) => (
            <li className="gateway-live-item" key={model.route_key}>
              <div className="gateway-live-rank" aria-hidden="true">{model.rank ?? '—'}</div>
              <div className="gateway-live-body">
                <div className="gateway-live-head">
                  <strong dir="auto">{model.name}</strong>
                  <code dir="ltr">{model.route_key}</code>
                </div>
                <div className="gateway-live-meta">
                  <span>پینگ HTTP {model.ping_http_status ?? '—'}</span>
                  <span>پاسخ HTTP {model.http_status ?? '—'}</span>
                  <span>تأخیر {latency(model.latency_ms)}</span>
                  <span>امتیاز {model.score}</span>
                  {failureKindLabel(model.failure_kind) && (
                    <span>دلیل: {failureKindLabel(model.failure_kind)}</span>
                  )}
                  {retryNote(model.retry_after_seconds) && (
                    <span>{retryNote(model.retry_after_seconds)}</span>
                  )}
                </div>
                <div className="gateway-model-badges">
                  {model.is_free && (
                    <span className="model-badge model-badge-free">
                      <Icon name="sparkles" size={11} /> رایگان
                    </span>
                  )}
                  {model.supports_tools && <span className="model-badge">ابزار</span>}
                  {model.supports_json && <span className="model-badge">JSON</span>}
                  {model.supports_reasoning && <span className="model-badge">استدلال</span>}
                  {model.input_modalities.includes('image') && <span className="model-badge">بینایی</span>}
                  {model.verified.persian && <span className="model-badge model-badge-verified">فارسی ✓</span>}
                  {model.verified.code && <span className="model-badge model-badge-verified">کد ✓</span>}
                </div>
              </div>
            </li>
          ))}
        </ol>
      )}
      <CoolingDown models={coolingDown} />
      <Deferred models={deferred} />
      <AuthBlocked models={authBlocked} />
      <ProfessionalModels models={professional} />
    </>
  );
}
