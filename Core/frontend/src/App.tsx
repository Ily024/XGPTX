import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode,
} from 'react';
import {
  api,
  ApiError,
  createMissionEventSource,
  type Capability,
  type Message,
  type Mission,
  type MissionEvent,
  type Provider,
  type RegisteredAction,
  type RuntimeHealth,
  type SuiteStatus,
} from './api';
import { Icon, type IconName } from './Icon';
import {
  capabilityState,
  formatDate,
  missionState,
  providerState,
  shorten,
} from './presentation';

type View =
  | 'assistant'
  | 'missions'
  | 'capabilities'
  | 'project'
  | 'settings';
type Notice = {
  title: string;
  message: string;
  tone: 'success' | 'warning' | 'danger';
};
type SpeechRecognitionLike = {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  onresult:
    | ((
        event: {
          results: ArrayLike<ArrayLike<{ transcript?: string }>>;
        }
      ) => void)
    | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};
type SpeechRecognitionConstructor = new () => SpeechRecognitionLike;

const TERMINAL_MISSION_STATES = new Set([
  'completed',
  'blocked_provider',
  'awaiting_review',
  'failed',
  'cancelled',
  'interrupted',
]);

const NAV_ITEMS: Array<{ id: View; label: string; icon: IconName }> = [
  { id: 'assistant', label: 'دستیار', icon: 'messages' },
  { id: 'missions', label: 'ماموریت‌ها', icon: 'tasks' },
  { id: 'capabilities', label: 'توانایی‌ها', icon: 'shield' },
  { id: 'project', label: 'پروژه', icon: 'project' },
  { id: 'settings', label: 'تنظیمات', icon: 'settings' },
];

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return 'درخواست انجام نشد؛ اتصال Runtime را بررسی کنید.';
}

function StatusBadge({
  label,
  tone,
}: {
  label: string;
  tone: 'success' | 'warning' | 'danger' | 'neutral';
}) {
  return (
    <span
      className={`pill pill-${tone}`}
      aria-label={label}
    >
      <span className="pill-dot" /> {label}
    </span>
  );
}

function BrandMark({ compact = false }: { compact?: boolean }) {
  return (
    <div
      className={`brand-lockup${compact ? ' brand-compact' : ''}`}
      aria-label="XGPT OS"
    >
      <div className="brand-mark" aria-hidden="true">
        <svg viewBox="0 0 48 48" fill="none">
          <circle cx="24" cy="24" r="17" stroke="url(#brand-gradient)" strokeWidth="2.5" />
          <path
            d="m17 17 14 14M31 17 17 31"
            stroke="url(#brand-gradient)"
            strokeWidth="3.5"
            strokeLinecap="round"
          />
          <circle cx="24" cy="24" r="2.5" fill="#f4fbfc" />
          <defs>
            <linearGradient
              id="brand-gradient"
              x1="10"
              y1="8"
              x2="39"
              y2="41"
              gradientUnits="userSpaceOnUse"
            >
              <stop stopColor="#38bdf8" />
              <stop offset="1" stopColor="#2563eb" />
            </linearGradient>
          </defs>
        </svg>
      </div>
      <div className="brand-wordmark">
        <span>XGPT <span className="brand-light">OS</span></span>
        {!compact && <small>دستیار شخصی محلی</small>}
      </div>
    </div>
  );
}

function ConnectionStatus({
  health,
  authenticated,
}: {
  health: RuntimeHealth | null;
  authenticated: boolean;
}) {
  const connected = health?.status === 'ok';
  const label = connected
    ? authenticated
      ? 'Runtime متصل'
      : 'نیازمند ورود'
    : 'Runtime نامشخص';
  return (
    <div
      className={`pill pill-${connected ? 'success' : 'neutral'}`}
      title={health?.service ?? 'وضعیت API'}
    >
      <span className="pill-dot" /> {label}
    </div>
  );
}

function PairingScreen({
  health,
  backendError,
  onPair,
  busy,
  notice,
}: {
  health: RuntimeHealth | null;
  backendError: string | null;
  onPair: (code: string) => Promise<void>;
  busy: boolean;
  notice: Notice | null;
}) {
  const [code, setCode] = useState('');
  const [copied, setCopied] = useState(false);
  const connected = health?.status === 'ok';

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void onPair(code.trim());
  };

  const copyTerminalCommand = () => {
    navigator.clipboard.writeText('Xgpt pairing-code');
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="pairing-page">
      <div className="pairing-glow" />
      <div className="pairing-card">
        <BrandMark />
        <div className="pairing-hero-mark">
          <Icon name="lock" size={26} />
        </div>
        <div className="eyebrow">ورود خصوصی به XGPT</div>
        <h1>فعال‌سازی assistant</h1>
        <p className="pairing-copy">
          XGPT کاملاً lokal اجرا می‌شود. برای اتصال dashboard به runtime،
          کد یک‌بارمصرف زیر را از ترمینال کپی کنید و در اینجا وارد کنید.
        </p>

        <div
          className={`runtime-check${connected ? ' runtime-check-ok' : ''}`}
        >
          <span className="runtime-check-icon">
            <Icon name={connected ? 'server' : 'alert'} size={18} />
          </span>
          <div>
            <strong>
              {connected ? 'API محلی پاسخ می‌دهد' : 'اتصال API تایید نشده'}
            </strong>
            <small>
              {connected
                ? `${health?.service ?? 'XGPT'} · نسخه ${health?.version ?? 'نامشخص'}`
                : backendError ?? 'سرویس محلی را اجرا و دوباره تلاش کنید.'}
            </small>
          </div>
          <span className="runtime-pulse" />
        </div>

        {notice && <NoticeBanner notice={notice} />}

        <div className="terminal-command">
          <div className="terminal-command-header">
            <span className="terminal-step">۱</span>
            <span>کد را از ترمینال بگیرید</span>
          </div>
          <div className="terminal-command-box">
            <code dir="ltr">Xgpt pairing-code</code>
            <button
              className="button button-quiet button-copy"
              onClick={copyTerminalCommand}
              title="کپی کردن دستور"
              aria-label="کپی کردن دستور pairing-code"
            >
              {copied ? 'کپی شد' : 'کپی'}
            </button>
          </div>
          <small className="terminal-hint">
            اجرا کنید در ترمینالی که Xgpt در آن اجرا شده است.
          </small>
        </div>

        <form onSubmit={submit} className="pairing-form">
          <label htmlFor="pairing-code">کد یک‌بارمصرف</label>
          <div className="input-group">
            <input
              id="pairing-code"
              className="text-input pairing-input"
              type="password"
              value={code}
              onChange={(event) => setCode(event.target.value)}
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              maxLength={128}
              dir="ltr"
              placeholder="کد ۱۶ کاراکتری را اینجا بزنید"
              aria-describedby="pairing-help"
            />
            <button
              type="button"
              className="button button-outline"
              onClick={(event) => {
                event.preventDefault();
                submit(event as unknown as React.FormEvent<HTMLFormElement>);
              }}
              disabled={busy || !code.trim() || !connected}
              aria-label="تایید کد"
            >
              تایید
            </button>
          </div>
          <small id="pairing-help" className="field-help">
            کد یک‌بارمصرف است؛ پس از استفاده حذف می‌شود و در مرورگر ذخیره نمی‌شود.
          </small>
          <button
            className="button button-primary button-wide"
            type="submit"
            disabled={!code.trim() || busy || !connected}
          >
            {busy ? (
              <span className="spinner" />
            ) : (
              <>
                <Icon name="lock" size={17} />
                <span>اتصال امن</span>
                <Icon name="arrow" size={17} />
              </>
            )}
          </button>
        </form>

        <div className="pairing-footnote">
          <Icon name="shieldCheck" size={15} />
          <span>
            نشست کوتاه‌عمر · کوکی امن · کنترل CSRF · بدون ذخیرهٔ رمز در مرورگر
          </span>
        </div>
      </div>
      <div className="pairing-bottom-note">
        <span className="brand-dot" /> طراحی محلی؛ کنترل در دست شماست
      </div>
    </div>
  );
}

function NoticeBanner({
  notice,
  onClose,
}: {
  notice: Notice;
  onClose?: () => void;
}) {
  return (
    <div
      className={`notice notice-${notice.tone}`}
      role="status"
      aria-live="polite"
    >
      <Icon
        name={notice.tone === 'success' ? 'check' : 'alert'}
        size={17}
      />
      <div>
        <strong>{notice.title}</strong>
        <span>{notice.message}</span>
      </div>
      {onClose && (
        <button
          className="icon-button notice-close"
          onClick={onClose}
          aria-label="بستن پیام"
        >
          <Icon name="close" size={16} />
        </button>
      )}
    </div>
  );
}

function MissionCard({
  mission,
  selected,
  onSelect,
}: {
  mission: Mission;
  selected: boolean;
  onSelect: (mission: Mission) => void;
}) {
  const presentation = missionState(mission.status);
  return (
    <button
      className={`mission-card${selected ? ' mission-card-selected' : ''}`}
      onClick={() => onSelect(mission)}
    >
      <div className="mission-card-head">
        <span className="mission-card-icon">
          <Icon
            name={mission.mode === 'plan' ? 'tasks' : 'messages'}
            size={17}
          />
        </span>
        <StatusBadge label={presentation.label} tone={presentation.tone} />
      </div>
      <strong className="mission-card-title" dir="auto">
        {shorten(mission.title || mission.intent, 66)}
      </strong>
      <span className="mission-card-sub" dir="auto">
        {shorten(mission.intent, 90)}
      </span>
      <span className="mission-card-meta">
        <Icon name="clock" size={13} /> {formatDate(mission.updated_at)}
      </span>
    </button>
  );
}

function PlanPreview({ plan }: { plan: NonNullable<Mission['plan']> }) {
  return (
    <div className="plan-card">
      <div className="plan-card-head">
        <span className="plan-icon">
          <Icon name="tasks" size={18} />
        </span>
        <div>
          <strong>طرح پیشنهادی</strong>
          <small>فقط برای بازبینی · هیچ مرحله‌ای اجرا نشده</small>
        </div>
        <StatusBadge label="اجرا نشده" tone="warning" />
      </div>
      <p className="plan-goal">{plan.goal}</p>
      <ol className="plan-steps">
        {plan.steps.map((step, index) => (
          <li key={step.id}>
            <span className="plan-step-index">
              {String(index + 1).padStart(2, '0')}
            </span>
            <div>
              <strong>{step.title}</strong>
              <p>{step.description}</p>
              {!!step.required_capabilities.length && (
                <div className="tag-row">
                  {step.required_capabilities.map((item) => (
                    <code key={item} dir="ltr">
                      {item}
                    </code>
                  ))}
                </div>
              )}
              <small>
                {step.requires_approval ? 'نیازمند تأیید انسانی' : 'بدون اجرای خودکار'}
              </small>
            </div>
          </li>
        ))}
      </ol>
      {!!plan.open_questions.length && (
        <div className="plan-questions">
          <strong>پرسش‌های باز</strong>
          {plan.open_questions.map((question, index) => (
            <p key={`${index}-${question}`}>{question}</p>
          ))}
        </div>
      )}
    </div>
  );
}

function AssistantView({
  missions,
  activeMission,
  messages,
  liveText,
  events,
  loadingMessages,
  input,
  setInput,
  mode,
  setMode,
  submitting,
  listening,
  onSend,
  onVoice,
  onStopVoice,
  onSelect,
  onCancel,
  onSpeak,
  onSuggestion,
}: {
  missions: Mission[];
  activeMission: Mission | null;
  messages: Message[];
  liveText: string;
  events: MissionEvent[];
  loadingMessages: boolean;
  input: string;
  setInput: (value: string) => void;
  mode: 'assistant' | 'plan';
  setMode: (mode: 'assistant' | 'plan') => void;
  submitting: boolean;
  listening: boolean;
  onSend: () => void;
  onVoice: () => void;
  onStopVoice: () => void;
  onSelect: (mission: Mission | null) => void;
  onCancel: (mission: Mission) => void;
  onSpeak: (content: string, language: string) => void;
  onSuggestion: (value: string) => void;
}) {
  const feedRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const node = feedRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [messages, liveText]);

  const currentStatus = activeMission ? missionState(activeMission.status) : null;
  const hasActiveTask =
    activeMission && !TERMINAL_MISSION_STATES.has(activeMission.status);

  const keyHandler = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (!submitting && input.trim()) onSend();
    }
  };

  return (
    <div className="assistant-layout">
      <div className="assistant-main-column">
        <div className="assistant-welcome-row">
          <div className="assistant-welcome-mark">
            <Icon name="sparkles" size={21} />
          </div>
          <div>
            <div className="eyebrow">فضای گفت‌وگو</div>
            <h1>سلام، از کجا شروع کنیم؟</h1>
            <p>
              درخواست را بنویسید؛ وضعیت واقعی از Runtime محلی دریافت می‌شود.
            </p>
          </div>
          {activeMission && currentStatus && (
            <div className="assistant-current-status">
              <span>ماموریت جاری</span>
              <StatusBadge
                label={currentStatus.label}
                tone={currentStatus.tone}
              />
            </div>
          )}
        </div>

        <section className="conversation-panel" aria-label="گفت‌وگو">
          <div className="conversation-topline">
            <div className="conversation-label">
              <span className="live-mark" />
              <span>
                {activeMission
                  ? activeMission.mode === 'plan'
                    ? 'طرح'
                    : 'گفت‌وگوی محلی'
                  : 'گفت‌وگوی جدید'}
              </span>
            </div>
            {activeMission && (
              <span className="conversation-id" dir="ltr">
                {activeMission.id.slice(0, 8)}
              </span>
            )}
          </div>
          <div className="conversation-feed" ref={feedRef} aria-live="polite" aria-relevant="additions text">
            {loadingMessages && (
              <div className="feed-loading">
                <span className="spinner" /> در حال دریافت تاریخچه…
              </div>
            )}
            {!loadingMessages && messages.length === 0 && !activeMission && (
              <div className="welcome-state">
                <div className="welcome-orbit">
                  <span />
                  <Icon name="sparkles" size={26} />
                  <span />
                </div>
                <h2>دستیار شما، با اختیار شما</h2>
                <p>
                  متن بفرستید یا یک طرح بازبینی‌پذیر بخواهید. هیچ قابلیت
                  دستگاهی بدون اتصال و اجازهٔ واقعی فرض نمی‌شود.
                </p>
                <div className="suggestion-grid">
                  <button
                    onClick={() =>
                      onSuggestion('یک برنامهٔ ساده برای امروز پیشنهاد بده')
                    }
                  >
                    <Icon name="clock" size={16} />
                    <span>برنامه‌ریزی روز</span>
                  </button>
                  <button
                    onClick={() =>
                      onSuggestion(
                        'این ایده را به چند گام امن و قابل بازبینی تبدیل کن'
                      )
                    }
                  >
                    <Icon name="tasks" size={16} />
                    <span>ساخت طرح امن</span>
                  </button>
                  <button
                    onClick={() =>
                      onSuggestion(
                        'وضعیت اتصال مدل و توانایی‌های دستگاه را خلاصه کن'
                      )
                    }
                  >
                    <Icon name="shield" size={16} />
                    <span>بررسی وضعیت</span>
                  </button>
                </div>
              </div>
            )}
            {!loadingMessages && activeMission && messages.length === 0 && (
              <div className="message-row message-user">
                <div className="message-avatar user-avatar">ش</div>
                <div className="message-bubble">
                  <div className="message-meta">
                    <strong>شما</strong>
                    <span>{formatDate(activeMission.created_at)}</span>
                  </div>
                  <div className="message-text" dir="auto">
                    {activeMission.intent}
                  </div>
                </div>
              </div>
            )}
            {messages.map((message) => (
              <div
                key={message.id}
                className={`message-row ${
                  message.role === 'user' ? 'message-user' : 'message-assistant'
                }`}
              >
                <div className={`message-avatar ${
                  message.role === 'user' ? 'user-avatar' : 'assistant-avatar'
                }`}>
                  {message.role === 'user' ? 'ش' : (
                    <Icon name="sparkles" size={16} />
                  )}
                </div>
                <div className="message-bubble">
                  <div className="message-meta">
                    <strong>{message.role === 'user' ? 'شما' : 'XGPT'}</strong>
                    <span>{formatDate(message.created_at)}</span>
                    {message.role === 'assistant' && (
                      <button
                        className="message-action"
                        aria-label="خواندن پاسخ با صدای دستگاه"
                        onClick={() =>
                          onSpeak(
                            message.content,
                            activeMission?.language ?? 'fa'
                          )
                      }
                      >
                        <Icon name="volume" size={15} />
                      </button>
                    )}
                  </div>
                  <div className="message-text" dir="auto">
                    {message.content}
                  </div>
                </div>
              </div>
            ))}
            {!!liveText && (
              <div className="message-row message-assistant message-streaming">
                <div className="message-avatar assistant-avatar">
                  <Icon name="sparkles" size={16} />
                </div>
                <div className="message-bubble">
                  <div className="message-meta">
                    <strong>XGPT</strong>
                    <span>
                      <span className="streaming-dot" />
                      دریافت واقعی از ارائه‌دهنده
                    </span>
                  </div>
                  <div className="message-text" dir="auto">
                    {liveText}<span className="typing-cursor" />
                  </div>
                </div>
              </div>
            )}
            {activeMission?.plan && <PlanPreview plan={activeMission.plan} />}
            {activeMission?.failure_reason &&
            TERMINAL_MISSION_STATES.has(activeMission.status) &&
            activeMission.status !== 'completed' && (
              <div className="mission-outcome mission-outcome-warning">
                <Icon name="alert" size={18} />
                <div>
                  <strong>{currentStatus?.label}</strong>
                  <p dir="auto">{activeMission.failure_reason}</p>
                </div>
              </div>
            )}
            {!loadingMessages &&
            activeMission?.status === 'completed' &&
            !messages.length &&
            activeMission.result && (
              <div className="message-row message-assistant">
                <div className="message-avatar assistant-avatar">
                  <Icon name="sparkles" size={16} />
                </div>
                <div className="message-bubble">
                  <div className="message-meta">
                    <strong>XGPT</strong>
                    <span>پاسخ آماده</span>
                    <button
                      className="message-action"
                      aria-label="خواندن پاسخ با صدای دستگاه"
                      onClick={() =>
                        onSpeak(activeMission.result ?? '', activeMission.language)
                    }
                    >
                      <Icon name="volume" size={15} />
                    </button>
                  </div>
                  <div className="message-text" dir="auto">
                    {activeMission.result}
                  </div>
                </div>
              </div>
            )}
            {!!events.length &&
            activeMission?.mode === 'plan' &&
            activeMission.status !== 'awaiting_review' && (
              <div className="timeline-note">
                <Icon name="activity" size={15} />
                آخرین رویداد: {events[events.length - 1].message}
              </div>
            )}
          </div>

          <div className="composer-area">
            <div className="composer-mode-row">
              <div className="mode-switch" role="group" aria-label="شیوهٔ درخواست">
                <button
                  className={mode === 'assistant' ? 'mode-active' : ''}
                  onClick={() => setMode('assistant')}
                  type="button"
                >
                  <Icon name="messages" size={15} />
                  چت هوشمند
                </button>
                <button
                  className={mode === 'plan' ? 'mode-active' : ''}
                  onClick={() => setMode('plan')}
                  type="button"
                >
                  <Icon name="tasks" size={15} />
                  طرح مهندسی
                </button>
              </div>
              <button
                className="button button-quiet"
                type="button"
                onClick={() => {
                  onSelect(null);
                  setInput('');
                }}
              >
                <Icon name="plus" size={14} />
                گفت‌وگوی تازه
              </button>
            </div>
            <form
              className="composer-form"
              onSubmit={(event) => {
                event.preventDefault();
                onSend();
              }}
            >
              <textarea
                className="composer-input"
                value={input}
                onChange={(event) => setInput(event.target.value)}
                onKeyDown={keyHandler}
                maxLength={20_000}
                rows={2}
                placeholder={
                  mode === 'plan'
                    ? 'هدف را بنویسید؛ طرح فقط برای بازبینی ساخته می‌شود…'
                    : 'پیامتان را بنویسید…'
                }
                aria-label="متن درخواست"
                dir="auto"
              />
              <div className="composer-controls">
                <div className="composer-left-actions">
                  <button
                    className={`icon-button voice-button${listening ? ' voice-active' : ''}`}
                    type="button"
                    onClick={listening ? onStopVoice : onVoice}
                    aria-label={listening ? 'توقف ورودی صوتی' : 'ورودی صوتی'}
                    title="ورودی گفتار؛ پس از تأیید شما"
                  >
                    <Icon name={listening ? 'stop' : 'mic'} size={18} />
                  </button>
                  <span className="composer-hint">
                    Enter برای ارسال · Shift+Enter برای خط جدید
                  </span>
                </div>
                <div className="composer-right-actions">
                  <span className="char-count" dir="ltr">
                    {input.length}/20k
                  </span>
                  {hasActiveTask && activeMission && (
                    <button
                      className="button button-quiet button-cancel"
                      type="button"
                      onClick={() => onCancel(activeMission)}
                    >
                      <Icon name="stop" size={15} />
                      لغو ماموریت
                    </button>
                  )}
                  <button
                    className="button button-send"
                    type="submit"
                    disabled={!input.trim() || submitting}
                    aria-label="ارسال پیام"
                  >
                    {submitting ? (
                      <span className="spinner spinner-small" />
                    ) : (
                      <>
                        <Icon name="send" size={17} />
                        <span>ارسال</span>
                      </>
                    )}
                  </button>
                </div>
              </div>
            </form>
            <div className="composer-disclaimer">
              پاسخ مدل مستقل از نظر صحت محتوا راستی‌آزمایی نمی‌شود. هیچ فرمانی از چت اجرا نمی‌شود.
            </div>
          </div>
        </section>
      </div>

      <aside className="assistant-side-panel">
        <div className="side-card side-model-card">
          <div className="side-card-kicker">
            <span className="eyebrow">اتصال مدل</span>
            <Icon name="cpu" size={17} />
          </div>
          <strong>{activeMission?.model_id ?? 'انتخاب خودکار'}</strong>
          <p>
            {activeMission?.provider_id
              ? `ارائه‌دهندهٔ ثبت‌شده: ${activeMission.provider_id}`
              : 'ارائه‌دهنده فقط در صورت پیکربندی استفاده می‌شود.'}
          </p>
          <StatusBadge
            label={
              activeMission?.provider_id
                ? 'درخواست ثبت‌شده'
                : 'وضعیت در تنظیمات'
            }
            tone={activeMission?.provider_id ? 'success' : 'neutral'}
          />
          <button
            className="text-link"
            onClick={() =>
              window.dispatchEvent(
                new CustomEvent('xgpt:navigate', { detail: 'settings' })
              )
            }
          >
            مشاهدهٔ مدل‌ها <Icon name="chevron" size={15} />
          </button>
        </div>
        <div className="side-card side-history-card">
          <div className="side-section-head">
            <div>
              <span className="eyebrow">تاریخچه</span>
              <h3>ماموریت‌های اخیر</h3>
            </div>
            <button
              className="icon-button"
              aria-label="رفتن به ماموریت‌ها"
              onClick={() =>
                window.dispatchEvent(
                  new CustomEvent('xgpt:navigate', { detail: 'missions' })
                )
              }
            >
              <Icon name="arrow" size={16} />
            </button>
          </div>
          {missions.length === 0 ? (
            <div className="history-empty">
              <Icon name="clock" size={19} />
              <span>هنوز ماموریتی ندارید</span>
            </div>
          ) : (
            <div className="history-list">
              {missions.slice(0, 5).map((mission) => (
                <button
                  key={mission.id}
                  className={`history-item${
                    mission.id === activeMission?.id
                      ? ' history-item-active'
                      : ''
                  }`}
                  onClick={() => onSelect(mission)}
                >
                  <span className="history-item-icon">
                    <Icon
                      name={mission.mode === 'plan' ? 'tasks' : 'messages'}
                      size={15}
                    />
                  </span>
                  <span className="history-item-main">
                    <strong dir="auto">
                      {shorten(mission.title || mission.intent, 38)}
                    </strong>
                    <small>{formatDate(mission.updated_at)}</small>
                  </span>
                  <span
                    className={`mini-state mini-state-${missionState(mission.status).tone}`}
                  />
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="side-trust-note">
          <span>
            <Icon name="shieldCheck" size={17} />
          </span>
          <p>
            <strong>محافظت از اختیار</strong>
            <br />
            مدل فقط متن تولید می‌کند؛ مجوز عملیات با Core است.
          </p>
        </div>
      </aside>
    </div>
  );
}

function MissionsView({
  missions,
  selected,
  events,
  onSelect,
  onCancel,
  onDelete,
}: {
  missions: Mission[];
  selected: Mission | null;
  events: MissionEvent[];
  onSelect: (mission: Mission) => void;
  onCancel: (mission: Mission) => void;
  onDelete: (mission: Mission) => void;
}) {
  const selectedState = selected ? missionState(selected.status) : null;
  const selectedIsActive =
    selected && !TERMINAL_MISSION_STATES.has(selected.status);
  return (
    <div className="screen-wrap">
      <SectionHeading
        eyebrow="صف کار"
        title="ماموریت‌ها"
        description="وضعیت، رویداد و نتیجه‌ای که Core واقعاً ثبت کرده است."
        trailing={
          <span className="count-chip">
            <Icon name="tasks" size={15} />
            {missions.length} مورد
          </span>
        }
      />
      {missions.length === 0 ? (
        <div className="empty-panel">
          <div className="empty-icon">
            <Icon name="tasks" size={24} />
          </div>
          <h2>هنوز کاری ثبت نشده</h2>
          <p>
            از صفحهٔ دستیار یک درخواست بفرستید یا یک طرح بازبینی‌پذیر بسازید.
          </p>
        </div>
      ) : (
        <div className="mission-board">
          <div className="mission-board-list">
            <div className="list-heading">
              <span>همهٔ ماموریت‌ها</span>
              <span>{missions.length}</span>
            </div>
            {missions.map((mission) => (
              <MissionCard
                key={mission.id}
                mission={mission}
                selected={mission.id === selected?.id}
                onSelect={onSelect}
              />
            ))}
          </div>
          <div className="mission-detail-panel">
            {!selected ? (
              <div className="detail-empty">
                یک ماموریت را برای دیدن جزئیات انتخاب کنید.
              </div>
            ) : (
              <>
                <div className="detail-head">
                  <div>
                    <div className="eyebrow">جزئیات ماموریت</div>
                    <h2 dir="auto">
                      {selected.title || shorten(selected.intent, 70)}
                    </h2>
                  </div>
                  <StatusBadge
                    label={selectedState?.label ?? 'نامشخص'}
                    tone={selectedState?.tone ?? 'neutral'}
                  />
                </div>
                <div className="detail-meta-row">
                  <span>
                    <Icon name="clock" size={14} />
                    ایجاد {formatDate(selected.created_at)}
                  </span>
                  <span>
                    <Icon name="refresh" size={14} />
                    به‌روزرسانی {formatDate(selected.updated_at)}
                  </span>
                </div>
                <div className="detail-section">
                  <div className="detail-label">درخواست</div>
                  <p className="detail-intent" dir="auto">
                    {selected.intent}
                  </p>
                </div>
                {selected.failure_reason && (
                  <div className="mission-outcome mission-outcome-warning">
                    <Icon name="alert" size={18} />
                    <div>
                      <strong>{selectedState?.label}</strong>
                      <p dir="auto">{selected.failure_reason}</p>
                    </div>
                  </div>
                )}
                {selected.result && (
                  <div className="detail-section">
                    <div className="detail-label">پاسخ ثبت‌شده</div>
                    <div className="detail-result" dir="auto">
                      {selected.result}
                    </div>
                  </div>
                )}
                {selected.plan && <PlanPreview plan={selected.plan} />}
                {(selected.provider_id || selected.model_id) && (
                  <div className="detail-technical">
                    <span>ارائه‌دهنده</span>
                    <code dir="ltr">
                      {selected.provider_id ?? '—'}
                    </code>
                    <span>مدل</span>
                    <code dir="ltr">
                      {selected.model_id ?? '—'}
                    </code>
                  </div>
                )}
                {!!events.length && (
                  <div className="detail-section">
                    <div className="detail-label">رویدادهای زنده</div>
                    <div className="event-list">
                      {events.slice(-8).map((event) => (
                        <div
                          className="event-row"
                          key={event.id}
                        >
                          <span className="event-line" />
                          <div>
                            <strong>{event.message}</strong>
                            <small>{formatDate(event.created_at)}</small>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
                <div className="detail-actions">
                  {selectedIsActive && (
                    <button
                      className="button button-quiet"
                      onClick={() => onCancel(selected)}
                    >
                      <Icon name="stop" size={16} />
                      لغو ماموریت
                    </button>
                  )}
                  <button
                    className="button button-danger-quiet"
                    onClick={() => onDelete(selected)}
                  >
                    <Icon name="trash" size={16} />
                    حذف تاریخچه
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function CapabilitiesView({
  capabilities,
  checkingId,
  checkingAll,
  capabilityDetails,
  registeredActions,
  executingAction,
  onCheck,
  onCheckAll,
  onRunAction,
}: {
  capabilities: Capability[];
  checkingId: string | null;
  checkingAll: boolean;
  capabilityDetails: Record<string, Record<string, unknown> | null>;
  registeredActions: RegisteredAction[];
  executingAction: string | null;
  onCheck: (id: string) => void;
  onCheckAll: () => void;
  onRunAction: (action: RegisteredAction) => void;
}) {
  return (
    <div className="screen-wrap">
      <SectionHeading
        eyebrow="وضعیت مبتنی بر شواهد"
        title="توانایی‌های دستگاه و ترموکس"
        description="نصب، اتصال، مجوز و آزمون موفق جداگانه گزارش می‌شوند؛ ناشناخته یعنی هنوز شاهدی نداریم."
        trailing={
          <div className="cap-trailing-actions">
            <span className="subtle-count">
              {capabilities.filter((item) => item.state === 'AVAILABLE').length} تأییدشده
            </span>
            <button
              className="button button-quiet"
              onClick={onCheckAll}
              disabled={checkingAll}
            >
              {checkingAll ? (
                <span className="spinner spinner-small" />
              ) : (
                <>
                  <Icon name="refresh" size={15} />
                  بررسی یکجای Termux
                </>
              )}
            </button>
          </div>
        }
      />
      <div className="capability-warning">
        <Icon name="shield" size={17} />
        <p>
          <strong>قابلیت ناشناخته، فعال نیست.</strong> کاوشگرهای Termux فقط فرمان‌های ثابت داخل{' '}
          <code dir="ltr">$PREFIX/bin</code> را بدون shell عمومی اجرا می‌کنند. Shizuku از طریق{' '}
          <code dir="ltr">rish</code> یا همراه بومی بررسی می‌شود.
        </p>
      </div>
      {registeredActions.length > 0 && (
        <section className="panel-card cap-actions-card">
          <div className="panel-heading">
            <div>
              <span className="eyebrow">درگاه اجرای تایپ‌شدهٔ Core</span>
              <h2>عملیات فعال Termux:API</h2>
            </div>
            <StatusBadge label={`${registeredActions.length} عملیات ثبت‌شده`} tone="success" />
          </div>
          <div className="tag-row cap-actions-tags">
            {registeredActions.map((act) => (
              <button
                key={act.id}
                className="button button-quiet"
                disabled={executingAction === act.id}
                onClick={() => onRunAction(act)}
                title={act.description}
              >
                {executingAction === act.id ? (
                  <span className="spinner spinner-small" />
                ) : (
                  <Icon name={act.requires_approval ? 'lock' : 'sparkles'} size={14} />
                )}
                <code dir="ltr">{act.id}</code>
                {act.requires_approval && <small>(با تأیید)</small>}
              </button>
            ))}
          </div>
        </section>
      )}
      {capabilities.length === 0 ? (
        <div className="empty-panel">
          <span className="spinner" />
          در حال خواندن وضعیت از Core…
        </div>
      ) : (
        <div className="capability-grid">
          {capabilities.map((item) => {
            const state = capabilityState(item.state);
            const detail = capabilityDetails[item.id];
            const battery =
              typeof detail?.percentage === 'number' ? detail.percentage : null;
            return (
              <article className="capability-card" key={item.id}>
                <div className="capability-card-head">
                  <span className="capability-icon">
                    <Icon
                      name={
                        item.id.includes('battery')
                          ? 'battery'
                          : item.id.includes('shizuku') ||
                            item.id.includes('accessibility')
                            ? 'shield'
                            : 'server'
                      }
                      size={19}
                    />
                  </span>
                  <StatusBadge label={state.label} tone={state.tone} />
                </div>
                <h2>{item.name}</h2>
                <p className="capability-description">
                  {item.description}
                </p>
                <div className="capability-fields">
                  <div>
                    <span>آداپتر</span>
                    <code dir="ltr">{item.adapter}</code>
                  </div>
                  <div>
                    <span>بستر لازم</span>
                    <small>{item.required_platform}</small>
                  </div>
                  <div>
                    <span>مجوز</span>
                    <small>
                      {item.permission_state === 'UNKNOWN'
                        ? 'وضعیت مجوز نامشخص'
                        : item.permission_state}
                    </small>
                  </div>
                </div>
                {item.required_permissions.length > 0 && (
                  <div className="permission-list">
                    <span>نیازمندی‌ها</span>
                    {item.required_permissions.map((permission) => (
                      <small key={permission}>
                        <Icon name="lock" size={12} />
                        {permission}
                      </small>
                    ))}
                  </div>
                )}
                {item.supported_operations.length > 0 && (
                  <div className="tag-row">
                    {item.supported_operations.map((operation) => (
                      <span
                        className="operation-tag"
                        key={operation}
                      >
                        {operation}
                      </span>
                    ))}
                  </div>
                )}
                {battery !== null && (
                  <div className="battery-result">
                    <Icon name="battery" size={15} />
                    آزمون موفق خواندن باتری: <strong>{battery}٪</strong>
                    {typeof detail?.temperature_c === 'number' && (
                      <span> · دمای {detail.temperature_c}°C</span>
                    )}
                  </div>
                )}
                {typeof detail?.free_gb === 'number' && typeof detail?.total_gb === 'number' && (
                  <div className="battery-result">
                    <Icon name="server" size={15} />
                    فضای آزاد: <strong>{detail.free_gb} GB</strong> از {detail.total_gb} GB
                  </div>
                )}
                {typeof detail?.supplicant_state === 'string' && (
                  <div className="battery-result">
                    <Icon name="activity" size={15} />
                    وضعیت Wi-Fi: <strong dir="ltr">{detail.supplicant_state}</strong>
                    {typeof detail?.ip === 'string' && <span dir="ltr"> · {detail.ip}</span>}
                  </div>
                )}
                <div className="capability-evidence">
                  <span>
                    <Icon name="clock" size={13} />
                    آخرین بررسی: {formatDate(item.last_checked_at)}
                  </span>
                  <span>
                    <Icon name="check" size={13} />
                    آخرین آزمون موفق:{' '}
                    {formatDate(item.last_successful_test_at)}
                  </span>
                </div>
                {item.failure_reason && (
                  <p className="capability-failure" dir="auto">
                    {item.failure_reason}
                  </p>
                )}
                <div className="capability-footer">
                  <span className={`risk-label risk-${item.risk.toLowerCase()}`}>
                    ریسک{' '}
                    {item.risk === 'LOW'
                      ? 'پایین'
                      : item.risk === 'MEDIUM'
                        ? 'متوسط'
                        : item.risk === 'HIGH'
                          ? 'بالا'
                          : 'محدود'}
                  </span>
                  {(
                    item.id.startsWith('termux') ||
                    item.id === 'android.companion' ||
                    item.id === 'android.shizuku' ||
                    item.id === 'android.accessibility'
                  ) && (
                    <button
                      className="button button-quiet button-check"
                      onClick={() => onCheck(item.id)}
                      disabled={checkingId === item.id}
                    >
                      {checkingId === item.id ? (
                        <span className="spinner spinner-small" />
                      ) : (
                        <>
                          <Icon name="refresh" size={15} />
                          بررسی اکنون
                        </>
                      )}
                    </button>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
      <div className="capability-footnote">
        <Icon name="alert" size={16} />
        <span>
          در این نسخه هیچ فرمان عمومی، کنترل مخفی صفحه یا عملیات Accessibility اجرا نمی‌شود.
        </span>
      </div>
    </div>
  );
}

function ProjectView({
  project,
  system,
}: {
  project: Record<string, unknown> | null;
  system: Record<string, unknown> | null;
}) {
  const architecture = (project?.architecture ?? {}) as Record<string, unknown>;
  const invariants = Array.isArray(project?.security_invariants)
    ? (project.security_invariants as string[])
    : [];
  const runtime = (system?.runtime ?? {}) as Record<string, unknown>;
  const database = (system?.database ?? {}) as Record<string, unknown>;
  const policy = (system?.policy ?? {}) as Record<string, unknown>;
  const gateway = (system?.execution_gateway ?? {}) as Record<string, unknown>;
  const supervisor = (system?.supervisor ?? {}) as Record<string, unknown>;
  const router = (system?.model_router ?? {}) as Record<string, unknown>;
  const architectureItems: Array<[string, unknown]> = [
    ['تجربه', architecture.experience],
    ['API مرجع', architecture.canonical_api],
    ['Core', architecture.core],
    ['ذخیره‌سازی', architecture.persistence],
    ['درگاه اجرا', architecture.execution],
    ['دستگاه', architecture.device],
  ];
  return (
    <div className="screen-wrap">
      <SectionHeading
        eyebrow="DNA پروژه"
        title="XGPT OS"
        description={String(project?.purpose ?? 'دستیار شخصی محلی با رابط فارسی‌محور.')}
        trailing={
          <span className="foundation-chip">
            <span />
            پیاده‌سازی تازه · پایه
          </span>
        }
      />
      <div className="project-health-grid">
        <HealthCard
          icon="server"
          label="Runtime"
          value={String(runtime.state ?? 'نامشخص')}
          detail={`${String(runtime.host ?? '—')}:${String(runtime.port ?? '—')}`}
          tone={runtime.state === 'RUNNING' ? 'success' : 'neutral'}
        />
        <HealthCard
          icon="database"
          label="پایگاه داده"
          value={String(database.state ?? 'نامشخص')}
          detail="SQLite محلی"
          tone={database.state === 'AVAILABLE' ? 'success' : 'neutral'}
        />
        <HealthCard
          icon="cpu"
          label="مسیریاب مدل"
          value={String(router.state ?? 'نامشخص')}
          detail="فقط ارائه‌دهنده‌های پیکربندی‌شده"
          tone={router.state === 'AVAILABLE' ? 'success' : 'neutral'}
        />
        <HealthCard
          icon="shieldCheck"
          label="سیاست Core"
          value={String(policy.state ?? 'نامشخص')}
          detail={`عملیات ناشناخته: ${String(policy.unknown_operations ?? 'نامشخص')}`}
          tone={policy.state === 'RUNNING' ? 'success' : 'neutral'}
        />
      </div>
      <div className="project-columns">
        <section className="panel-card architecture-panel">
          <div className="panel-heading">
            <div>
              <span className="eyebrow">معماری</span>
              <h2>یک مرجع برای هر اختیار</h2>
            </div>
            <Icon name="code" size={18} />
          </div>
          <div className="architecture-list">
            {architectureItems.map(([label, value]) => (
              <div className="architecture-row" key={label}>
                <span>{label}</span>
                <p>{String(value ?? 'در این نسخه ثبت نشده')}</p>
              </div>
            ))}
          </div>
          <div className="gateway-status">
            <span className="gateway-icon">
              <Icon name="lock" size={17} />
            </span>
            <div>
              <strong>درگاه اجرای تایپ‌شده</strong>
              <p>
                {String(gateway.state ?? 'نامشخص')} · هیچ اقدام قابل‌اجرا در این نسخه ثبت نشده
              </p>
            </div>
            <StatusBadge label="بدون shell عمومی" tone="neutral" />
          </div>
        </section>
        <section className="panel-card supervisor-panel">
          <div className="panel-heading">
            <div>
              <span className="eyebrow">ناظر</span>
              <h2>وضعیت پردازه</h2>
            </div>
            <Icon name="activity" size={18} />
          </div>
          <div className="supervisor-state">
            <span className="supervisor-pulse" />
            <div>
              <strong>{String(supervisor.state ?? 'نامشخص')}</strong>
              <p>{String(supervisor.owner ?? 'مالک پردازه در دسترس نیست')}</p>
            </div>
          </div>
          <div className="architecture-row">
            <span>ناظر بیرونی</span>
            <p>{String(supervisor.external_supervisor ?? 'نامشخص')}</p>
          </div>
          <div className="architecture-row">
            <span>مرحلهٔ محصول</span>
            <p>{String(project?.product_stage ?? 'نامشخص')}</p>
          </div>
          <div className="history-warning">
            <Icon name="alert" size={15} />
            <span>
              هیچ کد Phase 09 یا قابلیت تاریخی بازیابی‌شده‌ای ادعا نمی‌شود.
            </span>
          </div>
        </section>
      </div>
      <section className="panel-card invariants-panel">
        <div className="panel-heading">
          <div>
            <span className="eyebrow">ثابت‌های امنیتی</span>
            <h2>قواعدی که نباید دور زده شوند</h2>
          </div>
          <Icon name="shieldCheck" size={18} />
        </div>
        <div className="invariant-grid">
          {invariants.map((item, index) => (
            <div className="invariant-item" key={item}>
              <span>{String(index + 1).padStart(2, '0')}</span>
              <p>{item}</p>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

function HealthCard({
  icon,
  label,
  value,
  detail,
  tone,
}: {
  icon: IconName | 'database';
  label: string;
  value: string;
  detail: string;
  tone: 'success' | 'warning' | 'neutral';
}) {
  const iconName: IconName = icon === 'database' ? 'server' : icon;
  return (
    <div className="health-card">
      <div className="health-card-top">
        <span className="health-card-icon">
          <Icon name={iconName} size={17} />
        </span>
        <StatusBadge label={tone === 'success' ? 'فعال' : value} tone={tone} />
      </div>
      <span className="health-card-label">{label}</span>
      <strong>{value}</strong>
      <small>{detail}</small>
    </div>
  );
}

function SettingsView({
  providers,
  system,
  authExpires,
  verifyingId,
  onVerify,
  onLogout,
  onNotice,
  onProvidersChanged,
}: {
  providers: Provider[];
  system: Record<string, unknown> | null;
  authExpires: string | null;
  verifyingId: string | null;
  onVerify: (provider: Provider) => void;
  onLogout: () => void;
  onNotice: (notice: Notice) => void;
  onProvidersChanged: (models: Provider[]) => void;
}) {
  const modelRouter = (system?.model_router ?? {}) as Record<string, unknown>;
  return (
    <div className="screen-wrap">
      <SectionHeading
        eyebrow="کنترل و حریم خصوصی"
        title="تنظیمات"
        description="وضعیت و اتصال را مدیریت کنید؛ کلید ارائه‌دهنده در مرورگر نمایش داده نمی‌شود."
      />
      <div className="settings-grid">
        <section className="panel-card settings-session">
          <div className="panel-heading">
            <div>
              <span className="eyebrow">نشست</span>
              <h2>ورود امن</h2>
            </div>
            <span className="session-shield">
              <Icon name="lock" size={19} />
            </span>
          </div>
          <div className="settings-row">
            <div>
              <strong>نشست فعال</strong>
              <p>کوکی نشست HttpOnly؛ توکن در Web Storage ذخیره نمی‌شود.</p>
            </div>
            <StatusBadge label="احراز هویت‌شده" tone="success" />
          </div>
          <div className="settings-row">
            <div>
              <strong>پایان نشست</strong>
              <p>{formatDate(authExpires)}</p>
            </div>
            <Icon name="clock" size={16} />
          </div>
          <button
            className="button button-danger-quiet"
            onClick={onLogout}
          >
            <Icon name="logout" size={16} />
            خروج و لغو نشست
          </button>
        </section>
        <section className="panel-card settings-model-summary">
          <div className="panel-heading">
            <div>
              <span className="eyebrow">مسیریابی</span>
              <h2>ارائه‌دهنده‌ها</h2>
            </div>
            <Icon name="cpu" size={18} />
          </div>
          <div className="settings-row">
            <div>
              <strong>وضعیت کلی</strong>
              <p>شاهد واقعی از درخواست و بررسی مدل</p>
            </div>
            <StatusBadge
              label={String(modelRouter.state ?? 'نامشخص')}
              tone={modelRouter.state === 'AVAILABLE' ? 'success' : 'neutral'}
            />
          </div>
          <p className="settings-note">
            هیچ ارائه‌دهنده‌ای پیش‌فرض نیست. سهمیه، رایگان‌بودن و سازگاری فقط با شواهد معتبر اعلام می‌شود.
          </p>
        </section>
      </div>
      <section className="panel-card providers-panel">
        <div className="panel-heading">
          <div>
            <span className="eyebrow">ثبت‌شده در Runtime</span>
            <h2>مدل‌ها و ارائه‌دهنده‌ها</h2>
          </div>
          <span className="count-chip">
            <Icon name="cpu" size={14} />
            {providers.length}
          </span>
        </div>
        {providers.length === 0 ? (
          <div className="provider-empty">
            <div className="empty-icon">
              <Icon name="cpu" size={20} />
            </div>
            <div>
              <strong>ارائه‌دهنده‌ای پیکربندی نشده</strong>
              <p>
                از محیط خصوصی Runtime،{' '}
                <code dir="ltr">XGPT_PROVIDERS_JSON</code> را تنظیم و کلید را فقط در متغیر محیطی تعیین کنید؛ سپس سرویس را راه‌اندازی دوباره کنید.
              </p>
            </div>
          </div>
        ) : (
          <div className="provider-list">
            {providers.map((provider) => {
              const status = providerState(provider.state, provider.catalog_verified);
              return (
                <article className="provider-row" key={provider.id}>
                  <div className="provider-row-main">
                    <span className="provider-orb">
                      <Icon name="cpu" size={19} />
                    </span>
                    <div>
                      <div className="provider-name-row">
                        <strong>{provider.name}</strong>
                        <code dir="ltr">{provider.id}</code>
                      </div>
                      <div className="provider-model" dir="ltr">
                        {provider.model}
                      </div>
                      <div className="provider-pills">
                        <StatusBadge label={status.label} tone={status.tone} />
                        <span className="provider-credential">
                          <Icon
                            name={provider.credential_configured ? 'lock' : 'alert'}
                            size={12}
                          />
                          کلید{' '}
                          {provider.credential_configured
                            ? 'تنظیم شده'
                            : provider.configured
                              ? 'نیاز نیست'
                              : 'تنظیم نشده'}
                        </span>
                        <span className="provider-cost">
                          هزینه: {provider.cost_class === 'free'
                            ? 'ادعای پیکربندی'
                            : provider.cost_class === 'paid'
                              ? 'پیکربندی پرداختی'
                              : 'نامشخص'}
                          · تأیید مستقل نشده
                        </span>
                      </div>
                    </div>
                  </div>
                  <div className="provider-row-actions">
                    <div className="provider-times">
                      <small>آخرین بررسی: {formatDate(provider.last_checked_at)}</small>
                      <small>پاسخ موفق: {formatDate(provider.last_successful_request_at)}</small>
                    </div>
                    <button
                      className="button button-quiet"
                      onClick={() => onVerify(provider)}
                      disabled={verifyingId === provider.id || !provider.configured}
                    >
                      {verifyingId === provider.id ? (
                        <span className="spinner spinner-small" />
                      ) : (
                        <>
                          <Icon name="refresh" size={15} />
                          بررسی کاتالوگ
                        </>
                      )}
                    </button>
                  </div>
                  {provider.failure_reason && (
                    <div className="provider-failure">
                      <Icon name="alert" size={14} />
                      {provider.failure_reason}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
        <div className="provider-hint">
          <Icon name="shieldCheck" size={16} />
          <span>
            عملیات شبکه فقط از Runtime انجام می‌شود. کلیدهای ارائه‌دهنده‌ها در مرورگر افشا نمی‌شوند و بین Termux و لینوکس یکپارچه‌اند.
          </span>
        </div>
      </section>
      <SuiteAndUpgradePanel onNotice={onNotice} onProvidersChanged={onProvidersChanged} />
      <div className="settings-footer">
        XGPT OS · معماری مدرن آبی و مشکی · نسخهٔ{' '}
        {String(system?.version ?? 'نامشخص')}
      </div>
    </div>
  );
}

function SuiteAndUpgradePanel({
  onNotice,
  onProvidersChanged,
}: {
  onNotice: (notice: Notice) => void;
  onProvidersChanged: (models: Provider[]) => void;
}) {
  const [suite, setSuite] = useState<SuiteStatus | null>(null);
  const [preset, setPreset] = useState('freetoken');
  const [apiKey, setApiKey] = useState('');
  const [activating, setActivating] = useState(false);
  const [upgrading, setUpgrading] = useState(false);

  const loadSuite = useCallback(async () => {
    try {
      const data = await api.suiteStatus();
      setSuite(data);
    } catch {
      // Optional telemetry panel
    }
  }, []);

  useEffect(() => {
    void loadSuite();
  }, [loadSuite]);

  const handleActivate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (activating) return;
    setActivating(true);
    try {
      const res = await api.activatePreset(preset, undefined, apiKey.trim() || undefined);
      onProvidersChanged(res.models);
      setApiKey('');
      await loadSuite();
      onNotice({
        title: 'مسیریاب مدل فعال شد',
        message: 'تنظیمات یکپارچه در XGPT OS و OpenCode V2 اعمال شد.',
        tone: 'success',
      });
    } catch (error) {
      onNotice({
        title: 'فعال‌سازی انجام نشد',
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setActivating(false);
    }
  };

  const handleUpgrade = async () => {
    if (upgrading) return;
    setUpgrading(true);
    try {
      const res = await api.upgradeSystem();
      onNotice({
        title: 'به‌روزرسانی انجام شد',
        message: `${res.branch}: ${res.summary}`,
        tone: 'success',
      });
    } catch (error) {
      onNotice({
        title: 'وضعیت ارتقا',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setUpgrading(false);
    }
  };

  return (
    <section className="panel-card suite-panel">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">OpenCode V2 · FreeToken · Upgrade</span>
          <h2>اتصال سریع هوش مصنوعی رایگان و ارتقای XGPT</h2>
        </div>
        <StatusBadge
          label={suite?.freetoken.running ? 'FreeToken فعال' : 'آمادهٔ راه‌اندازی'}
          tone={suite?.freetoken.running ? 'success' : 'neutral'}
        />
      </div>
      <div className="settings-grid suite-grid">
        <form className="memory-form" onSubmit={(event) => void handleActivate(event)}>
          <label htmlFor="preset-select">موتور مسیریاب یکپارچه (Termux + Linux + OpenCode)</label>
          <select
            id="preset-select"
            value={preset}
            onChange={(event) => setPreset(event.target.value)}
          >
            <option value="freetoken">FreeToken Pool ($0 — بدون نیاز به کلید اولیه)</option>
            <option value="groq">Groq Cloud Free (افزودن به استخر FreeToken)</option>
            <option value="gemini">Google Gemini Free (افزودن به استخر FreeToken)</option>
            <option value="openrouter">OpenRouter :free (افزودن به استخر FreeToken)</option>
            <option value="github">GitHub Models Free (افزودن به استخر FreeToken)</option>
            <option value="ollama">Local Ollama (127.0.0.1:11434)</option>
          </select>
          {preset !== 'freetoken' && preset !== 'ollama' && (
            <>
              <label htmlFor="preset-key">کلید رایگان ارائه‌دهنده (اختیاری — ذخیره در مخزن امن)</label>
              <input
                id="preset-key"
                type="password"
                className="text-input"
                dir="ltr"
                value={apiKey}
                onChange={(event) => setApiKey(event.target.value)}
                placeholder="gsk_... / AIza... / sk-or-..."
              />
            </>
          )}
          <button className="button button-primary" type="submit" disabled={activating}>
            {activating ? (
              <span className="spinner spinner-small" />
            ) : (
              <>
                <Icon name="sparkles" size={16} />
                فعال‌سازی یکپارچه در XGPT و OpenCode
              </>
            )}
          </button>
        </form>

        <div className="memory-list-wrap suite-status-stack">
          <div className="settings-row">
            <div>
              <strong>OpenCode V2 (ایجنت کدنویسی ترمینال)</strong>
              <p dir="ltr">{suite?.opencode.binary ?? 'نصب با دستور: Xgpt opencode'}</p>
            </div>
            <StatusBadge
              label={suite?.opencode.installed ? 'نصب‌شده' : 'آمادهٔ نصب'}
              tone={suite?.opencode.installed ? 'success' : 'warning'}
            />
          </div>
          <div className="settings-row">
            <div>
              <strong>FreeToken Local Router</strong>
              <p dir="ltr">
                {suite?.freetoken.endpoint ?? 'http://127.0.0.1:41814/v1'} ·{' '}
                {suite?.freetoken.active_models ?? 3} مدل فعال
              </p>
            </div>
            <StatusBadge
              label={suite?.freetoken.running ? 'آنلاین' : 'آماده'}
              tone={suite?.freetoken.running ? 'success' : 'neutral'}
            />
          </div>
          <div className="settings-row">
            <div>
              <strong>ارتقای مستقیم هستهٔ XGPT</strong>
              <p>دریافت آخرین نسخه از مخزن GitHub بدون از دست رفتن تنظیمات</p>
            </div>
            <button
              className="button button-quiet"
              type="button"
              onClick={() => void handleUpgrade()}
              disabled={upgrading}
            >
              {upgrading ? (
                <span className="spinner spinner-small" />
              ) : (
                <>
                  <Icon name="refresh" size={15} />
                  ارتقای XGPT
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}

function NoticeOutlet({
  notice,
  onClose,
}: {
  notice: Notice | null;
  onClose: () => void;
}) {
  return <GlobalNotice notice={notice} onClose={onClose} />;
}

function GlobalNotice({
  notice,
  onClose,
}: {
  notice: Notice | null;
  onClose: () => void;
}) {
  if (!notice) return null;
  return (
    <div className="global-notice-wrap">
      <NoticeBanner notice={notice} onClose={onClose} />
    </div>
  );
}

function SectionHeading({
  eyebrow,
  title,
  description,
  trailing,
}: {
  eyebrow: string;
  title: string;
  description: string;
  trailing?: ReactNode;
}) {
  return (
    <div className="section-heading">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      {trailing}
    </div>
  );
}

function App() {
  const [section, setSection] = useState<View>('assistant');
  const [health, setHealth] = useState<RuntimeHealth | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [authenticated, setAuthenticated] = useState(false);
  const [authExpires, setAuthExpires] = useState<string | null>(null);
  const [booting, setBooting] = useState(true);
  const [pairingBusy, setPairingBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [system, setSystem] = useState<Record<string, unknown> | null>(null);
  const [project, setProject] = useState<Record<string, unknown> | null>(null);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [capabilities, setCapabilities] = useState<Capability[]>([]);
  const [registeredActions, setRegisteredActions] = useState<RegisteredAction[]>([]);
  const [checkingAll, setCheckingAll] = useState(false);
  const [executingAction, setExecutingAction] = useState<string | null>(null);
  const [missions, setMissions] = useState<Mission[]>([]);
  const [activeMissionId, setActiveMissionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [missionEvents, setMissionEvents] = useState<MissionEvent[]>([]);
  const [liveText, setLiveText] = useState('');
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [input, setInput] = useState('');
  const [mode, setMode] = useState<'assistant' | 'plan'>('assistant');
  const [submitting, setSubmitting] = useState(false);
  const [checkingId, setCheckingId] = useState<string | null>(null);
  const [capabilityDetails, setCapabilityDetails] = useState<
    Record<string, Record<string, unknown> | null>
  >({});
  const [verifyingId, setVerifyingId] = useState<string | null>(null);
  const [listening, setListening] = useState(false);
  const [voiceOutputAccepted, setVoiceOutputAccepted] = useState(false);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);

  const activeMission = useMemo(
    () => missions.find((mission) => mission.id === activeMissionId) ?? null,
    [missions, activeMissionId]
  );

  const refreshHealth = useCallback(async () => {
    try {
      const value = await api.health();
      setHealth(value);
      setBackendError(value.status === 'ok' ? null : 'پایگاه دادهٔ محلی در وضعیت سالم نیست.');
    } catch (error) {
      setHealth(null);
      setBackendError(errorText(error));
    }
  }, []);

  const refreshMissions = useCallback(async () => {
    if (!authenticated) return;
    try {
      const response = await api.missions();
      setMissions(response.missions);
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 401)) {
        setNotice({
          title: 'ماموریت‌ها به‌روز نشدند',
          message: errorText(error),
          tone: 'warning',
        });
      }
    }
  }, [authenticated]);

  const loadCore = useCallback(async () => {
    if (!authenticated) return;
    const [systemResult, projectResult, modelResult, capabilityResult, actionsResult] =
      await Promise.allSettled([
        api.system(),
        api.project(),
        api.models(),
        api.capabilities(),
        api.actions(),
      ]);
    if (systemResult.status === 'fulfilled') setSystem(systemResult.value);
    if (projectResult.status === 'fulfilled') setProject(projectResult.value);
    if (modelResult.status === 'fulfilled')
      setProviders(modelResult.value.models);
    if (capabilityResult.status === 'fulfilled')
      setCapabilities(capabilityResult.value.capabilities);
    if (actionsResult.status === 'fulfilled')
      setRegisteredActions(actionsResult.value.actions);
    const failed = [
      systemResult,
      projectResult,
      modelResult,
      capabilityResult,
    ].find((item) => item.status === 'rejected');
    if (failed?.status === 'rejected' && !(failed.reason instanceof ApiError && failed.reason.status === 401)) {
      setNotice({
        title: 'اطلاعات Runtime کامل نیست',
        message: errorText(failed.reason),
        tone: 'warning',
      });
    }
  }, [authenticated]);

  useEffect(() => {
    let mounted = true;
    const boot = async () => {
      const [healthResult, authResult] = await Promise.allSettled([
        api.health(),
        api.authStatus(),
      ]);
      if (!mounted) return;
      if (healthResult.status === 'fulfilled') {
        setHealth(healthResult.value);
        setBackendError(
          healthResult.value.status === 'ok'
            ? null
            : 'پایگاه دادهٔ محلی در وضعیت سالم نیست.'
        );
      } else {
        setHealth(null);
        setBackendError(errorText(healthResult.reason));
      }
      if (authResult.status === 'fulfilled') {
        setAuthenticated(authResult.value.authenticated);
        setAuthExpires(authResult.value.expires_at);
      } else {
        setAuthenticated(false);
      }
      setBooting(false);
    };
    void boot();
    const timer = window.setInterval(() => {
      void refreshHealth();
    }, 15_000);
    const sessionExpired = () => {
      setAuthenticated(false);
      setAuthExpires(null);
      setMessages([]);
      setNotice({
        title: 'نشست پایان یافت',
        message: 'برای ادامه دوباره با کد یک‌بارمصرف وارد شوید.',
        tone: 'warning',
      });
    };
    window.addEventListener('xgpt:session-expired', sessionExpired);
    const navigate = (event: Event) => {
      const target = (event as CustomEvent<View>).detail;
      if (
        [
          'assistant',
          'missions',
          'capabilities',
          'project',
          'settings',
        ].includes(target)
      ) {
        setSection(target);
      }
    };
    window.addEventListener('xgpt:navigate', navigate);
    return () => {
      mounted = false;
      window.clearInterval(timer);
      window.removeEventListener('xgpt:session-expired', sessionExpired);
      window.removeEventListener('xgpt:navigate', navigate);
    };
  }, [refreshHealth]);

  useEffect(() => {
    if (!authenticated) return;
    void loadCore();
    void refreshMissions();
    const coreTimer = window.setInterval(() => {
      void loadCore();
    }, 25_000);
    const missionTimer = window.setInterval(() => {
      void refreshMissions();
    }, 4_000);
    return () => {
      window.clearInterval(coreTimer);
      window.clearInterval(missionTimer);
    };
  }, [authenticated, loadCore, refreshMissions]);

  useEffect(() => {
    if (missions.length === 0) {
      if (activeMissionId && !missions.some((mission) => mission.id === activeMissionId)) setActiveMissionId(null);
      return;
    }
    if (!activeMissionId || !missions.some((mission) => mission.id === activeMissionId)) {
      setActiveMissionId(missions[0].id);
    }
  }, [missions, activeMissionId]);

  useEffect(() => {
    if (!authenticated || !activeMissionId) {
      setMessages([]);
      setMissionEvents([]);
      setLiveText('');
      return;
    }
    let current = true;
    setLoadingMessages(true);
    setMissionEvents([]);
    setLiveText('');
    void api
      .messages(activeMissionId)
      .then((response) => {
        if (current) setMessages(response.messages);
      })
      .catch((error: unknown) => {
        if (current && !(error instanceof ApiError && error.status === 401)) {
          setNotice({
            title: 'گفت‌وگو بارگذاری نشد',
            message: errorText(error),
            tone: 'warning',
          });
        }
      })
      .finally(() => {
        if (current) setLoadingMessages(false);
      });
    return () => {
      current = false;
    };
  }, [authenticated, activeMissionId]);

  useEffect(() => {
    if (
      !authenticated ||
      !activeMission ||
      TERMINAL_MISSION_STATES.has(activeMission.status)
    )
      return;
    const missionId = activeMission.id;
    const source = createMissionEventSource(missionId);
    const eventNames = [
      'request_received',
      'intent_classified',
      'model_selected',
      'provider_request_started',
      'assistant_delta',
      'provider_failed',
      'provider_unavailable',
      'verification_started',
      'verification_passed',
      'mission_plan_ready',
      'mission_completed',
      'mission_failed',
      'mission_cancelled',
    ];
    const terminalNames = new Set([
      'provider_unavailable',
      'mission_plan_ready',
      'mission_completed',
      'mission_failed',
      'mission_cancelled',
    ]);
    const listeners = eventNames.map((eventName) => {
      const listener = (event: Event) => {
        let payload: MissionEvent;
        try {
          payload = JSON.parse(
            (event as MessageEvent<string>).data
          ) as MissionEvent;
        } catch {
          return;
        }
        setMissionEvents((current) => {
          const next = current.filter((entry) => entry.id !== payload.id);
          return [...next, payload].slice(-40);
        });
        if (eventName === 'assistant_delta' && typeof payload.data?.text === 'string') {
          setLiveText((current) => current + String(payload.data.text));
        }
        if (
          [
            'model_selected',
            'provider_failed',
            'provider_unavailable',
            'mission_plan_ready',
            'mission_completed',
            'mission_failed',
            'mission_cancelled',
          ].includes(eventName)
        ) {
          void api
            .mission(missionId)
            .then(({ mission }) => {
              setMissions((current) =>
                current.some((item) => item.id === missionId)
                  ? current.map((item) =>
                      item.id === missionId ? mission : item
                    )
                  : [mission, ...current]
              );
            })
            .catch(() => undefined);
        }
        if (terminalNames.has(eventName)) {
          source.close();
          setLiveText('');
          void api
            .messages(missionId)
            .then((response) => setMessages(response.messages))
            .catch(() => undefined);
        }
      };
      source.addEventListener(eventName, listener as EventListener);
      return { eventName, listener };
    });
    source.onerror = () => {
      if (source.readyState === EventSource.CLOSED) source.close();
    };
    return () => {
      source.close();
      for (const { eventName, listener } of listeners) {
        source.removeEventListener(
          eventName,
          listener as EventListener
        );
      }
    };
  }, [authenticated, activeMission?.id, activeMission?.status]);

  useEffect(() => {
    return () => {
      recognitionRef.current?.stop();
      if ('speechSynthesis' in window) window.speechSynthesis.cancel();
    };
  }, []);

  const pair = async (code: string) => {
    if (!code || pairingBusy) return;
    setPairingBusy(true);
    try {
      const result = await api.pair(code);
      setAuthenticated(true);
      setAuthExpires(result.expires_at);
      setNotice({
        title: 'نشست امن ایجاد شد',
        message: 'کد یک‌بارمصرف استفاده و از فایل محلی حذف شد.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'ورود انجام نشد',
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setPairingBusy(false);
    }
  };

  const send = async () => {
    const intent = input.trim();
    if (!intent || submitting) return;
    setSubmitting(true);
    try {
      const response = await api.createMission(intent, false, mode);
      setMissions((current) => [
        response.mission,
        ...current.filter((item) => item.id !== response.mission.id),
      ]);
      setActiveMissionId(response.mission.id);
      setInput('');
      setNotice({
        title: mode === 'plan' ? 'درخواست طرح ثبت شد' : 'درخواست ثبت شد',
        message: 'وضعیت بر اساس رویدادهای واقعی Core به‌روزرسانی می‌شود.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'درخواست ثبت نشد',
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setSubmitting(false);
    }
  };

  const selectMission = (mission: Mission | null, destination?: View) => {
    setActiveMissionId(mission ? mission.id : null);
    setMessages([]);
    setMissionEvents([]);
    setLiveText('');
    if (destination) setSection(destination);
  };

  const cancelMission = async (mission: Mission) => {
    try {
      await api.cancelMission(mission.id);
      await refreshMissions();
      setNotice({
        title: 'ماموریت لغو شد',
        message: 'وضعیت لغو از Core دریافت شد.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'لغو انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    }
  };

  const deleteMission = async (mission: Mission) => {
    if (
      !window.confirm(
        'این ماموریت و پیام‌های وابسته از پایگاه دادهٔ محلی حذف شود؟'
      )
    )
      return;
    try {
      await api.deleteMission(mission.id);
      setMissions((current) =>
        current.filter((item) => item.id !== mission.id)
      );
      if (activeMissionId === mission.id) {
        setActiveMissionId(null);
        setMessages([]);
        setMissionEvents([]);
      }
      setNotice({
        title: 'تاریخچه حذف شد',
        message: 'پیام‌ها و رویدادهای مرتبط از SQLite پاک شدند.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'حذف انجام نشد',
        message: errorText(error),
        tone: 'danger',
      });
    }
  };

  const checkCapability = async (id: string) => {
    setCheckingId(id);
    try {
      const result = await api.checkCapability(id);
      setCapabilities((current) =>
        current.map((item) =>
          item.id === id ? result.capability : item
        )
      );
      setCapabilityDetails((current) => ({
        ...current,
        [id]: result.test_detail,
      }));
      const state = capabilityState(result.capability.state);
      setNotice({
        title: `بررسی: ${state.label}`,
        message: result.capability.failure_reason ?? 'نتیجهٔ بررسی زنده ثبت شد.',
        tone:
          result.capability.state === 'AVAILABLE' ? 'success' : 'warning',
      });
    } catch (error) {
      setNotice({
        title: 'بررسی انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setCheckingId(null);
    }
  };

  const checkAllCapabilities = async () => {
    setCheckingAll(true);
    try {
      const response = await api.checkAllCapabilities();
      setCapabilities(response.capabilities);
      const nextDetails: Record<string, Record<string, unknown> | null> = {};
      for (const entry of response.checked) {
        nextDetails[entry.capability.id] = entry.detail;
      }
      setCapabilityDetails((current) => ({ ...current, ...nextDetails }));
      const availableCount = response.checked.filter(
        (item) => item.capability.state === 'AVAILABLE'
      ).length;
      setNotice({
        title: 'بررسی یکجای Termux انجام شد',
        message: `${availableCount} قابلیت از ${response.checked.length} کاوشگر Termux در دسترس است.`,
        tone: availableCount > 0 ? 'success' : 'warning',
      });
    } catch (error) {
      setNotice({
        title: 'بررسی یکجا انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setCheckingAll(false);
    }
  };

  const runRegisteredAction = async (action: RegisteredAction) => {
    let params: Record<string, unknown> = {};
    if (action.id === 'termux.toast') {
      params = { message: 'XGPT OS آماده است', short: true };
    } else if (action.id === 'termux.vibrate') {
      params = { duration_ms: 200, force: false };
    } else if (action.id === 'termux.tts.speak') {
      params = { text: 'سلام، دستیار ایکس جی پی تی فعال است', language: 'fa', rate: 1.0 };
    } else if (action.id === 'termux.notification') {
      params = {
        title: 'XGPT OS',
        content: 'اعلان آزمایشی از درگاه اجرای تایپ‌شدهٔ Core',
        notification_id: 'xgpt-test',
        priority: 'default',
      };
    } else if (action.id === 'termux.torch') {
      const turnOn = window.confirm('چراغ‌قوه روشن شود؟ (Cancel = خاموش کردن)');
      params = { enabled: turnOn };
    } else if (action.id === 'termux.wake_lock') {
      const lockOn = window.confirm('Wake-Lock ترموکس فعال شود؟ (Cancel = آزادسازی)');
      params = { enabled: lockOn };
    } else if (action.id === 'termux.clipboard.set') {
      const text = window.prompt('متن برای کپی در کلیپ‌بورد اندروید:', 'XGPT OS');
      if (!text) return;
      params = { text };
    }

    setExecutingAction(action.id);
    try {
      const initial = await api.executeAction(action.id, params);
      if (initial.status === 'approval_required' && initial.approval_id) {
        const confirmed = window.confirm(
          `عملیات «${action.id}» نیازمند تأیید تک‌مصرف شماست:\n${action.description}\n\nاجرا را تأیید می‌کنید؟`
        );
        if (!confirmed) return;
        await api.approveAction(initial.approval_id, action.id, params);
        const finalRes = await api.executeAction(action.id, params, initial.approval_id);
        setNotice({
          title: `عملیات ${action.id} با تأیید اجرا شد`,
          message: JSON.stringify(finalRes.result ?? {}),
          tone: 'success',
        });
      } else {
        setNotice({
          title: `عملیات ${action.id} اجرا شد`,
          message: JSON.stringify(initial.result ?? {}),
          tone: 'success',
        });
      }
    } catch (error) {
      setNotice({
        title: `اجرای ${action.id} ناموفق بود`,
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setExecutingAction(null);
    }
  };

  const verifyProvider = async (provider: Provider) => {
    setVerifyingId(provider.id);
    try {
      const result = await api.verifyModel(provider.id);
      setProviders((current) =>
        current.map((item) =>
          item.id === provider.id ? result : item
        )
      );
      setNotice({
        title: result.catalog_verified
          ? 'کاتالوگ مدل بررسی شد'
          : 'مدل راستی‌آزمایی نشد',
        message: result.catalog_verified
          ? 'فقط وجود مدل در کاتالوگ تأیید شد؛ پاسخ واقعی هنوز آزمایش نشده است.'
          : result.failure_reason ?? 'شاهد کافی برای تأیید نداریم.',
        tone: result.catalog_verified ? 'success' : 'warning',
      });
    } catch (error) {
      setNotice({
        title: 'بررسی ارائه‌دهنده انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setVerifyingId(null);
    }
  };

  const logout = async () => {
    try {
      await api.logout();
    } catch {
      // Clear the local view even if the backend is unreachable; the server still expires the session.
    }
    setAuthenticated(false);
    setAuthExpires(null);
    setSystem(null);
    setProject(null);
    setProviders([]);
    setCapabilities([]);
    setMissions([]);
    setMessages([]);
    setActiveMissionId(null);
    setNotice(null);
  };

  const startVoice = () => {
    const host = window as unknown as {
      SpeechRecognition?: SpeechRecognitionConstructor;
      webkitSpeechRecognition?: SpeechRecognitionConstructor;
    };
    const Constructor = host.SpeechRecognition ?? host.webkitSpeechRecognition;
    if (!Constructor) {
      setNotice({
        title: 'ورودی گفتار پشتیبانی نمی‌شود',
        message: 'در این مرورگر API تشخیص گفتار موجود نیست؛ متن را دستی وارد کنید.',
        tone: 'warning',
      });
      return;
    }
    const accepted = window.confirm(
      'پردازش گفتار در مرورگر ممکن است به سرویس سازندهٔ مرورگر وابسته باشد و محلی‌بودن آن تضمین‌شده نیست. ادامه می‌دهید؟'
    );
    if (!accepted) return;
    const recognition = new Constructor();
    recognition.lang = 'fa-IR';
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    recognition.onresult = (event) => {
      const transcript = Array.from(event.results)
        .map((result) => result[0]?.transcript ?? '')
        .join(' ')
        .trim();
      if (transcript)
        setInput((current) => [current.trim(), transcript].filter(Boolean).join(' '));
    };
    recognition.onerror = () => {
      setListening(false);
      setNotice({
        title: 'گفتار دریافت نشد',
        message: 'مجوز میکروفن یا دسترس‌پذیری سرویس گفتار را بررسی کنید.',
        tone: 'warning',
      });
    };
    recognition.onend = () => {
      setListening(false);
      recognitionRef.current = null;
    };
    recognitionRef.current = recognition;
    try {
      recognition.start();
      setListening(true);
    } catch {
      setListening(false);
      setNotice({
        title: 'میکروفن آغاز نشد',
        message: 'مرورگر اجازه یا قابلیت لازم را فراهم نکرد.',
        tone: 'warning',
      });
    }
  };

  const stopVoice = () => {
    recognitionRef.current?.stop();
    setListening(false);
  };

  const speak = (text: string, language: string) => {
    if (!('speechSynthesis' in window) || !text.trim()) {
      setNotice({
        title: 'خواندن صوتی در دسترس نیست',
        message: 'مرورگر یا دستگاه قابلیت گفتار ندارد.',
        tone: 'warning',
      });
      return;
    }
    if (!voiceOutputAccepted) {
      const accepted = window.confirm(
        'خواندن صوتی از موتور گفتار مرورگر یا سیستم‌عامل استفاده می‌کند؛ محلی‌بودن آن تضمین نشده است. ادامه می‌دهید؟'
      );
      if (!accepted) return;
      setVoiceOutputAccepted(true);
    }
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = language === 'fa' ? 'fa-IR' : 'en-US';
    utterance.onerror = () =>
      setNotice({
        title: 'خواندن صوتی ناموفق بود',
        message: 'صدای مناسب در دستگاه در دسترس نیست.',
        tone: 'warning',
      });
    window.speechSynthesis.speak(utterance);
  };

  if (booting) {
    return (
      <div className="boot-screen">
        <BrandMark />
        <span className="spinner" />
        <p>در حال بررسی اتصال محلی…</p>
        <ConnectionStatus health={health} authenticated={authenticated} />
      </div>
    );
  }

  if (!authenticated) {
    return (
      <PairingScreen
        health={health}
        backendError={backendError}
        onPair={pair}
        busy={pairingBusy}
        notice={notice}
      />
    );
  }

  const sectionView =
    section === 'assistant' ? (
      <AssistantView
        missions={missions}
        activeMission={activeMission}
        messages={messages}
        liveText={liveText}
        events={missionEvents}
        loadingMessages={loadingMessages}
        input={input}
        setInput={setInput}
        mode={mode}
        setMode={setMode}
        submitting={submitting}
        listening={listening}
        onSend={() => void send()}
        onVoice={startVoice}
        onStopVoice={stopVoice}
        onSelect={(mission) => selectMission(mission)}
        onCancel={(mission) => void cancelMission(mission)}
        onSpeak={speak}
        onSuggestion={setInput}
      />
    ) : section === 'missions' ? (
      <MissionsView
        missions={missions}
        selected={activeMission}
        events={missionEvents}
        onSelect={(mission) => selectMission(mission, 'missions')}
        onCancel={(mission) => void cancelMission(mission)}
        onDelete={(mission) => void deleteMission(mission)}
      />
    ) : section === 'capabilities' ? (
      <CapabilitiesView
        capabilities={capabilities}
        checkingId={checkingId}
        checkingAll={checkingAll}
        capabilityDetails={capabilityDetails}
        registeredActions={registeredActions}
        executingAction={executingAction}
        onCheck={(id) => void checkCapability(id)}
        onCheckAll={() => void checkAllCapabilities()}
        onRunAction={(action) => void runRegisteredAction(action)}
      />
    ) : section === 'project' ? (
      <ProjectView project={project} system={system} />
    ) : (
      <SettingsView
        providers={providers}
        system={system}
        authExpires={authExpires}
        verifyingId={verifyingId}
        onVerify={(provider) => void verifyProvider(provider)}
        onLogout={() => void logout()}
        onNotice={setNotice}
        onProvidersChanged={setProviders}
      />
    );

  return (
    <div className="app-frame">
      <aside className="desktop-sidebar">
        <BrandMark />
        <div className="sidebar-section-label">فضای کار</div>
        <nav className="sidebar-nav" aria-label="بخش‌های برنامه">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              className={`nav-item${section === item.id ? ' nav-active' : ''}`}
              onClick={() => setSection(item.id)}
              aria-current={section === item.id ? 'page' : undefined}
            >
              <span className="nav-icon">
                <Icon name={item.icon} size={18} />
              </span>
              <span>{item.label}</span>
              {item.id === 'missions' && missions.length > 0 && (
                <span className="nav-count">{Math.min(missions.length, 99)}</span>
              )}
              {section === item.id && <span className="nav-active-mark" />}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="sidebar-runtime-card">
            <span className="runtime-card-symbol">
              <Icon name="server" size={17} />
            </span>
            <div>
              <strong>هستهٔ محلی</strong>
              <small>
                {health?.status === 'ok' ? 'API پاسخ می‌دهد' : 'وضعیت نامشخص'}
              </small>
            </div>
            <span
              className={`sidebar-runtime-dot${
                health?.status === 'ok' ? ' dot-good' : ''
              }`}
            />
          </div>
          <div className="sidebar-version">
            XGPT OS <span>·</span>
            {String(system?.version ?? '0.2.0')}
          </div>
        </div>
      </aside>
      <div className="main-shell">
        <header className="topbar">
          <div className="topbar-mobile-brand">
            <BrandMark compact />
          </div>
          <div className="topbar-breadcrumb">
            <span>فضای کار</span>
            <Icon name="chevron" size={14} />
            <strong>
              {NAV_ITEMS.find((item) => item.id === section)?.label ??
                'دستیار'}
            </strong>
          </div>
          <div className="topbar-actions">
            <button
              className="icon-button topbar-refresh"
              aria-label="به‌روزرسانی داده‌ها"
              title="دریافت دوباره از API"
              onClick={() => {
                void refreshHealth();
                void loadCore();
                void refreshMissions();
              }}
            >
              <Icon name="refresh" size={17} />
            </button>
            <ConnectionStatus health={health} authenticated={authenticated} />
            <button className="avatar-button" aria-label="نشست فعال">
              <span>ش</span>
            </button>
          </div>
        </header>
        {backendError && (
          <div className="runtime-error-strip">
            <Icon name="alert" size={15} />
            {backendError}
            <button onClick={() => void refreshHealth()}>تلاش دوباره</button>
          </div>
        )}
        <main className="main-content" key={section}>
          {sectionView}
        </main>
        <nav className="mobile-bottom-nav" aria-label="ناوبری اصلی">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              className={`mobile-nav-item${section === item.id ? ' mobile-nav-active' : ''}`}
              onClick={() => setSection(item.id)}
              aria-current={section === item.id ? 'page' : undefined}
            >
              <Icon name={item.icon} size={19} />
              <span>{item.label}</span>
              {item.id === 'missions' &&
              missions.some(
                (mission) => !TERMINAL_MISSION_STATES.has(mission.status)
              ) && (
                <i />
              )}
            </button>
          ))}
        </nav>
      </div>
      <NoticeOutlet notice={notice} onClose={() => setNotice(null)} />
    </div>
  );
}

export default App;
