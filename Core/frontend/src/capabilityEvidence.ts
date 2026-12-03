import type { AssistantCapability, Capability } from './api';

/**
 * Evidence helpers for the assistant/device tabs.
 *
 * The dashboard never guesses a runtime from its own path: every label below is
 * derived from a probe's own `environment` / `uid` fields. Native Termux and
 * Ubuntu/PRoot stay distinct, and an unchecked capability is reported as
 * unchecked rather than as a broken Shizuku bridge.
 */

const RUNTIME_LABELS: Record<string, string> = {
  NATIVE_TERMUX: 'Termux بومی',
  UBUNTU_PROOT: 'Ubuntu / PRoot',
  OTHER: 'محیط دیگر',
  UNKNOWN: 'نامشخص',
  // Historic lowercase values, kept so older saved evidence stays readable.
  termux: 'Termux بومی',
  proot: 'Ubuntu / PRoot',
};

export function runtimeEnvironmentLabel(value: unknown): string {
  const key = String(value ?? '').trim().toUpperCase();
  if (key === 'TERMUX') return RUNTIME_LABELS.NATIVE_TERMUX;
  if (key === 'PROOT') return RUNTIME_LABELS.UBUNTU_PROOT;
  return RUNTIME_LABELS[key] ?? RUNTIME_LABELS.UNKNOWN;
}

export type BridgeEvidence = {
  environment: string;
  label: string;
  uid: string | null;
  available: boolean;
  availability: string;
};

export function bridgeEvidence(
  capabilities: AssistantCapability[],
): BridgeEvidence | null {
  const bridge = capabilities.find((item) => item.capability_id === 'termux.shizuku');
  if (!bridge) return null;
  const evidence = bridge.evidence ?? {};
  const rawEnvironment = evidence.environment ?? bridge.runtime_environment;
  const uid = typeof evidence.uid === 'string' && evidence.uid.startsWith('uid=')
    ? evidence.uid
    : null;
  return {
    environment: String(rawEnvironment ?? 'UNKNOWN'),
    label: runtimeEnvironmentLabel(rawEnvironment),
    uid,
    available: bridge.availability === 'AVAILABLE',
    availability: bridge.availability,
  };
}

const AVAILABILITY_LABELS: Record<string, string> = {
  AVAILABLE: 'در دسترس',
  DEGRADED: 'مختل',
  BLOCKED: 'مسدود',
  UNAVAILABLE: 'در دسترس نیست',
  UNKNOWN: 'نامشخص',
};

export function availabilityLabel(value: string): string {
  return AVAILABILITY_LABELS[value] ?? value;
}

/**
 * The terminal panel is visible even when Core has not registered the shell
 * action. Say so explicitly instead of letting every command fail with 403.
 */
export function shellExecNotice(enabled: boolean | null | undefined): string | null {
  if (enabled === true) return null;
  if (enabled === false) {
    return 'درگاه shell در این Runtime غیرفعال است. هیچ دستوری اجرا نمیشود. '
      + 'برای فعالسازی آگاهانه، متغیر XGPT_ENABLE_SHELL_EXEC=1 تنظیم و Runtime را '
      + 'راهاندازی دوباره کنید؛ XGPT آن را خودکار تغییر نمیدهد.';
  }
  return 'وضعیت درگاه shell هنوز از Core خوانده نشده است؛ تا مشخص شدن وضعیت، اجرای دستور متوقف است.';
}

export type ShizukuGuidance = {
  tone: 'info' | 'warning';
  text: string;
};

function shortReason(reason: string | null | undefined): string {
  const text = String(reason ?? '').replace(/\s+/g, ' ').trim();
  return text ? ` ${text.slice(0, 160)}` : '';
}

/**
 * Professional, evidence-aware guidance. It never claims a missing bridge when
 * the capability has not been probed yet, and it explains the PRoot DEX false
 * positive instead of asking the user to restart a working Shizuku service.
 */
export function shizukuGuidance(
  capability: Pick<Capability, 'state'> | null | undefined,
  reason: string | null | undefined,
  detail: Record<string, unknown> | null | undefined,
): ShizukuGuidance | null {
  const state = String(capability?.state ?? 'UNKNOWN');
  if (state === 'AVAILABLE') return null;

  const environment = String(detail?.environment ?? '').toUpperCase();
  const message = shortReason(reason);

  if (state === 'UNKNOWN') {
    return {
      tone: 'info',
      text:
        'هنوز بررسی زندهای برای پل شیزوکو ثبت نشده است. با دکمهٔ «بررسی زندهٔ گوشی» '
        + 'یا «بررسی اکنون» شواهد را جمعآوری کنید؛ تا آن زمان وضعیت نامشخص است، نه قطع.',
    };
  }

  if (
    environment === 'UBUNTU_PROOT'
    && /writable|dex|app_process|rish/i.test(`${reason ?? ''}`)
  ) {
    return {
      tone: 'info',
      text:
        'در Ubuntu/PRoot لانچر رسمی rish مجوز فایل DEX را نادرست تشخیص میدهد. '
        + 'XGPT از همان ShizukuShellLoader با /system/bin/app_process استفاده میکند '
        + 'و نیازی به راهاندازی دوبارهٔ سرویس نیست.' + message,
    };
  }

  if (
    state === 'BLOCKED_BY_SYSTEM'
    || state === 'DISCONNECTED'
    || state === 'NOT_CONFIGURED'
    || state === 'PERMISSION_REQUIRED'
    || state === 'NOT_INSTALLED'
  ) {
    return {
      tone: 'warning',
      text:
        'اپ Shizuku را باز کنید و Start را بزنید، سپس مجوز دسترسی به Termux را تأیید '
        + 'کنید. در MIUI اگر لازم است محدودیت باتری Termux/Shizuku را بردارید و دوباره '
        + 'بررسی کنید. XGPT هیچ تنظیمی را خودکار تغییر نمیدهد.' + message,
    };
  }

  return { tone: 'warning', text: `پل شیزوکو پاسخ نداد.${message}` };
}
