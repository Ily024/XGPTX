// Professional client-side diagnostics for the dashboard.
// Detects environment, browser capability and application-state problems so the
// UI can explain them and offer a fix. Detection runs everywhere; severity
// tells the dashboard how urgent each finding is.

export type DiagnosticSeverity = 'critical' | 'warning' | 'info';

export type DiagnosticSection =
  | 'assistant'
  | 'gateway'
  | 'capabilities'
  | 'project'
  | 'settings'
  | 'missions';

export type Diagnostic = {
  id: string;
  section: DiagnosticSection;
  severity: DiagnosticSeverity;
  title: string;
  message: string;
  detected: boolean;
  autoFix?: () => void;
};

export type DiagnosticContext = {
  section: DiagnosticSection;
  healthStatus: string; // 'ok' | 'degraded' | 'unknown'
  authenticated: boolean;
  missionsCount: number;
  unreadActiveCount: number;
  providerCount: number;
  catalogCount: number;
  circuitState: string | null;
  shellEnabled: boolean | null;
  refreshHealth?: () => void;
};

const MOBILE_BREAKPOINT = 740;

type Environment = {
  mobile: boolean;
  width: number;
  height: number;
  reducedMotion: boolean;
  focusVisible: boolean;
  online: boolean;
  storage: boolean;
  historyApi: boolean;
  fetch: boolean;
  serviceWorker: boolean;
  speechSynthesis: boolean;
  speechRecognition: boolean;
};

function detectEnvironment(): Environment {
  const win = window;
  let storage = true;
  try {
    const key = '_xgpt_probe';
    win.localStorage.setItem(key, '1');
    win.localStorage.removeItem(key);
  } catch {
    storage = false;
  }
  let focusVisible = true;
  try {
    if (typeof win.CSS?.supports === 'function') {
      focusVisible = win.CSS.supports('selector(:focus-visible)');
    }
  } catch {
    focusVisible = true;
  }
  const serviceWorker = 'serviceWorker' in win.navigator;
  return {
    mobile: win.innerWidth < MOBILE_BREAKPOINT,
    width: win.innerWidth,
    height: win.innerHeight,
    reducedMotion: win.matchMedia('(prefers-reduced-motion: reduce)').matches,
    focusVisible,
    online: win.navigator.onLine,
    storage,
    historyApi: typeof win.history?.replaceState === 'function',
    fetch: typeof win.fetch === 'function',
    serviceWorker,
    speechSynthesis: typeof win.speechSynthesis !== 'undefined',
    speechRecognition:
      typeof (win as Window & { SpeechRecognition?: unknown }).SpeechRecognition !== 'undefined' ||
      typeof (win as Window & { webkitSpeechRecognition?: unknown }).webkitSpeechRecognition !== 'undefined',
  };
}

export function collectDiagnostics(context: DiagnosticContext): Diagnostic[] {
  const env = detectEnvironment();
  const { section } = context;
  const found: Diagnostic[] = [];
  const add = (
    id: string,
    severity: DiagnosticSeverity,
    title: string,
    message: string,
    detected: boolean,
    autoFix?: () => void,
  ) => {
    if (detected) found.push({ id, section, severity, title, message, detected, autoFix });
  };

  // ----- Shared findings for every section -----
  add(
    'viewport-mobile',
    'info',
    'محیط موبایل فعال است',
    `این پنجره با عرض ${env.width}px باز است؛ منوی ناوبری روی دسکتاپ پنهان می‌شود و محیط برای ماموریت‌ها پر از خط‌پیشانی است.`,
    env.mobile,
  );
  add(
    'reduced-motion',
    'info',
    'حرکت کم‌است',
    'پیشخیزی «حرکت کم» فعال شده؛ انیمیشن‌های بصری غیرفعال می‌شوند.',
    env.reducedMotion,
  );
  add(
    'focus-visible',
    'info',
    'پشتیبانی از :focus-visible گزارش نشد',
    'روی این مرورگر گزینهٔ «گزارش‌دهی خط تمرکز» در دسترس نیست؛ نوار تمرکز برای صفحه‌کلید از دست می‌رود.',
    !env.focusVisible,
  );
  add(
    'viewport-too-small',
    'warning',
    'صفحهٔ نمایش بسیار کوچک است',
    `ارتفاع دید ${env.height}px ثبت شده است؛ فضای راحت برای دکمه‌های بزرگ و خط‌پیشانی نصب شده نیست.`,
    env.height > 0 && env.height < 420,
  );
  add(
    'network-offline',
    'warning',
    'اتصال شبکهٔ قطع است',
    'استفادهٔ آفلاین فعال است؛ از آنجا درخواست‌های مرورگر ممکن است به تاخیر بیفتند.',
    !env.online,
  );
  add(
    'local-storage-unavailable',
    'warning',
    'پاسخگویی localStorage نشد',
    'پیشگیرانه‌های داشبورد (مانند ذخیرهٔ تنظیمات یا تجربهٔ ناموفق) نمی‌توانند ذخیره شوند.',
    !env.storage,
  );
  add(
    'history-api-missing',
    'warning',
    'بروز‌رسانی تاریخچه غیرممکن است',
    'دکمه‌های لغو نشست و گزینه‌های پیمایش می‌توانند آدرس نمایش داده‌شده را خالی نکنند.',
    !env.historyApi,
  );
  add(
    'api-unavailable',
    'critical',
    'API محلی پاسخ نمی‌دهد',
    'typeof fetch یافت نشد یا مرورگر HTTP از دسترسی برای API حذف شده است.',
    !env.fetch,
  );
  add(
    'session-expired',
    'critical',
    'نشست نیازمند ورود است',
    'احراز هویت بارگذاری نشده؛ برای استفاده از داشبورد و ماموریت‌ها باید یک بار جفت‌کردن (pairing) انجام دهید.',
    !context.authenticated,
  );
  add(
    'service-worker-missing',
    'info',
    'ثبت‌نام سرویس‌ورکر ناموفق بود',
    'در حال حاضر اپلیکیشن حالت نصب شدهٔ موقتی است و بارگذاری بار مجدد ممکن است نیاز داشته باشد.',
    env.serviceWorker === false && document.readyState === 'complete',
  );

  // ----- Section specific -----
  if (section === 'assistant') {
    add(
      'assistant-provider-missing',
      'warning',
      'ارائه‌دهندهٔ درخواست پیکربندی نشده',
      'هنوز هیچ ارائه‌دهنده‌ای در Runtime ثبت نشده؛ ماموریت‌ها بلافاصله «مدل تنظیم نشده» می‌شوند.',
      context.providerCount === 0,
      () => window.dispatchEvent(new CustomEvent('xgpt:navigate', { detail: 'settings' })),
    );
    add(
      'assistant-unread-mission',
      'info',
      'ماموریت در حال اجراست',
      `${context.unreadActiveCount} ماموریت در وضعیت غیرپایانی درخواست شده‌اند؛ دکمهٔ جدید روی داشبورد آن‌ها را پایان می‌دهد.`,
      context.unreadActiveCount > 0,
    );
    add(
      'assistant-speech-synthesis-missing',
      'warning',
      'خواندن صوتی پشتیبانی نمی‌شود',
      'API موتور گفتار مرورگر پیدا نشد؛ دکمهٔ صدای ماموریت بی‌اثر می‌ماند.',
      !env.speechSynthesis,
    );
    add(
      'assistant-speech-recognition-missing',
      'warning',
      'تشخیص گفتار (STT) پشتیبانی نمی‌شود',
      'دکمهٔ میکروفن نیازمند API تشخیص گفتار مرورگر است؛ در این دستگاه همزمان فقط متن قابل ورود است.',
      !env.speechRecognition,
    );
  } else {
    add(
      'gateway-health-unknown',
      'warning',
      'Runtime محلی پاسخ نداد',
      'وضعیت API محلی هنوز ثبت نشده است؛ اگر Runtime در حال اجرا نیست، داشبورد از اطلاعات قدیمی است.',
      context.healthStatus === 'unknown' || context.healthStatus === 'degraded',
      context.refreshHealth,
    );
    add(
      'gateway-no-providers',
      'warning',
      'هیچ ارائه‌دهنده‌ای در Runtime ثبت نشده',
      'کاتالوگ مدل بدون ارائه‌دهندهٔ پیکربندی‌شده به‌روز نمی‌شود.',
      context.providerCount === 0,
      () => window.dispatchEvent(new CustomEvent('xgpt:navigate', { detail: 'settings' })),
    );
    add(
      'gateway-catalog-empty',
      'warning',
      'کاتالوگ مدل خالی است',
      'فهرست مدل‌های موجود هنوز کشف نشده؛ از دکمهٔ «به‌روزرسانی کاتالوگ» استفاده کنید.',
      context.catalogCount === 0,
    );
    add(
      'gateway-circuit-open',
      'warning',
      'قطع‌کنندهٔ دروازهٔ مدل باز است',
      'یک ارائه‌دهنده دچار خطای متوالی شده و درخواست‌ها روی آن دوار می‌زنند.',
      context.circuitState === 'OPEN',
    );
  }

  add(
    'shell-disabled',
    'warning',
    'اجرای شل در این Runtime خاموش است',
    'محیط Runtime با XGPT_ENABLE_SHELL_EXEC در حال اجرا است و قابلیت اجرای دستورات شل غیرفعال است. برای استفاده از محیط شل در داشبورد، گزینه را روی 1 تنظیم کنید و `xgpt` را دوباره اجرا کنید.',
    context.shellEnabled === false,
  );

  return found;
}
