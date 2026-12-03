export type StatusTone = 'success' | 'warning' | 'danger' | 'neutral';
export type StatusPresentation = { label: string; tone: StatusTone };

const CAPABILITY_STATES: Record<string, StatusPresentation> = {
  AVAILABLE: { label: 'در دسترس', tone: 'success' },
  NOT_APPLICABLE: { label: 'خارج از دامنهٔ میزبان', tone: 'neutral' },
  UNAVAILABLE: { label: 'در دسترس نیست', tone: 'warning' },
  NOT_INSTALLED: { label: 'نصب نیست', tone: 'warning' },
  PERMISSION_REQUIRED: { label: 'نیازمند اجازه', tone: 'warning' },
  PERMISSION_DENIED: { label: 'اجازه رد شده', tone: 'danger' },
  DISCONNECTED: { label: 'قطع از Runtime', tone: 'warning' },
  UNSUPPORTED: { label: 'پشتیبانی نمی‌شود', tone: 'neutral' },
  DEGRADED: { label: 'مختل', tone: 'danger' },
  BLOCKED_BY_SYSTEM: { label: 'نیازمند اجازهٔ اندروید', tone: 'warning' },
  SERVER_NOT_RUNNING: { label: 'سرور شیزوکو خاموش است', tone: 'warning' },
  UNKNOWN: { label: 'نامشخص', tone: 'neutral' },
  DISABLED: { label: 'خاموش', tone: 'neutral' },
  ERROR: { label: 'خطا', tone: 'danger' },
  UNVERIFIED: { label: 'راستی‌آزمایی نشده', tone: 'neutral' },
  NOT_CONFIGURED: { label: 'پیکربندی نشده', tone: 'neutral' },
};

const PROVIDER_STATES: Record<string, StatusPresentation> = {
  NOT_CONFIGURED: { label: 'پیکربندی نشده', tone: 'warning' },
  UNVERIFIED: { label: 'راستی‌آزمایی نشده', tone: 'neutral' },
  AVAILABLE: { label: 'درخواست واقعی موفق', tone: 'success' },
  DEGRADED: { label: 'اختلال', tone: 'danger' },
  COOLDOWN: { label: 'دورهٔ خنک‌سازی', tone: 'warning' },
  OPEN: { label: 'قطع‌کنندهٔ باز', tone: 'danger' },
  AUTH_FAILED: { label: 'احراز هویت ناموفق', tone: 'danger' },
};

const MISSION_STATES: Record<string, StatusPresentation> = {
  queued: { label: 'در صف', tone: 'neutral' },
  classifying: { label: 'در حال دسته‌بندی', tone: 'neutral' },
  running: { label: 'در حال پاسخ‌گویی', tone: 'warning' },
  verifying: { label: 'در حال بررسی', tone: 'warning' },
  completed: { label: 'پاسخ آماده است', tone: 'success' },
  blocked_provider: { label: 'مدل تنظیم نشده', tone: 'warning' },
  awaiting_review: { label: 'آمادهٔ بازبینی؛ اجرا نشده', tone: 'warning' },
  failed: { label: 'ناموفق', tone: 'danger' },
  cancelled: { label: 'لغوشده', tone: 'neutral' },
  interrupted: { label: 'متوقف‌شده با بازراه‌اندازی', tone: 'warning' },
};

export function capabilityState(state: string): StatusPresentation {
  return CAPABILITY_STATES[state] ?? { label: state || 'نامشخص', tone: 'neutral' };
}

export function missionState(state: string): StatusPresentation {
  return MISSION_STATES[state] ?? { label: state || 'نامشخص', tone: 'neutral' };
}

export function providerState(state: string, catalogVerified: boolean): StatusPresentation {
  if (state === 'UNVERIFIED' && catalogVerified) {
    return { label: 'کاتالوگ بررسی شد؛ پاسخ هنوز آزمایش نشده', tone: 'neutral' };
  }
  return PROVIDER_STATES[state] ?? { label: state || 'نامشخص', tone: 'neutral' };
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return 'هنوز بررسی نشده';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return 'زمان نامشخص';
  return new Intl.DateTimeFormat('fa-IR', {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(date);
}

/**
 * A truthful relative age for provider evidence.
 *
 * Absolute timestamps hide the thing the owner needs to judge: a route whose
 * last success was 38 hours ago is not "available". `null` is reported as
 * "هرگز" (never) instead of looking fresh, and an unparsable value says so.
 */
export function formatAge(
  value: string | null | undefined,
  now: Date = new Date(),
): string {
  if (!value) return 'هرگز';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return 'نامشخص';
  const seconds = Math.max(0, Math.round((now.getTime() - date.getTime()) / 1000));
  const fa = (n: number, unit: string) => `${n.toLocaleString('fa-IR')} ${unit} پیش`;
  if (seconds < 60) return 'همین حالا';
  if (seconds < 3600) return fa(Math.round(seconds / 60), 'دقیقه');
  // Hours stay precise for two days: "۳۸ ساعت پیش" is the same wording the
  // backend uses in failure_reason, so the two never disagree.
  if (seconds < 48 * 3600) return fa(Math.round(seconds / 3600), 'ساعت');
  if (seconds < 30 * 86400) return fa(Math.round(seconds / 86400), 'روز');
  return fa(Math.round(seconds / (30 * 86400)), 'ماه');
}

export function shorten(value: string, max = 72): string {
  if (value.length <= max) return value;
  return `${value.slice(0, max - 1).trimEnd()}…`;
}

export type ProviderEvidence = {
  state: string;
  last_successful_request_at: string | null;
};

/**
 * One sentence the assistant screen can show when no route can answer.
 *
 * Built only from recorded evidence: the number of registered routes and the
 * age of the newest successful request. When nothing ever succeeded it says so
 * instead of implying a recent failure, and it never invents a cause.
 */
export function providerAvailabilityNotice(
  providers: ProviderEvidence[],
  now: Date = new Date(),
): string | null {
  if (providers.length === 0) return null;
  if (providers.some((provider) => provider.state === 'AVAILABLE')) return null;
  const newest = providers
    .map((provider) => provider.last_successful_request_at)
    .filter((value): value is string => typeof value === 'string' && value.length > 0)
    .sort()
    .slice(-1)[0];
  return (
    `هیچ‌کدام از ${providers.length.toLocaleString('fa-IR')} مسیر ثبت‌شده پاسخ موفق تازه ندارد` +
    (newest ? ` (تازه‌ترین پاسخ موفق: ${formatAge(newest, now)})` : ' (هیچ پاسخی ثبت نشده است)') +
    '. پیام شما ثبت می‌شود، اما پاسخ فقط وقتی تولید می‌شود که یک ارائه‌دهنده واقعاً جواب بدهد؛ ' +
    'علت رایج، پایان سهمیهٔ رایگان (۴۲۹) یا مسدودی شبکه/کشور (۴۰۳) است.'
  );
}
