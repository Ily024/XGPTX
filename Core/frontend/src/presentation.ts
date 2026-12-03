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

export function shorten(value: string, max = 72): string {
  if (value.length <= max) return value;
  return `${value.slice(0, max - 1).trimEnd()}…`;
}
