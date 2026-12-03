import {
  Fragment,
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
  type AssistantCapability,
  type AssistantInspection,
  type Capability,
  type MemoryItem,
  type Message,
  type Mission,
  type GatewayUsage,
  type MissionEvent,
  type ModelRoute,
  type OpenCodeStatus,
  type Provider,
  type ProviderTemplate,
  type RegisteredAction,
  type PermissionCenterStatus,
  type RuntimeHealth,
  type IntentResult,
  type LiveModelsReport,
} from './api';
import { Icon, type IconName } from './Icon';
import {
  availabilityLabel,
  bridgeEvidence,
  runtimeEnvironmentLabel,
  shizukuGuidance,
} from './capabilityEvidence';
import { CommandPalette, type PaletteEntry } from './components/CommandPalette';
import { ConversationManager } from './ConversationManager';
import { Sheet } from './components/Sheet';
import { Tabs } from './components/Tabs';
import { DiagnosticsPanel } from './DiagnosticsPanel';
import { PermissionCenter } from './PermissionCenter';
import { BrainPanel } from './BrainPanel';
import { EngineeringIntelligencePanel } from './EngineeringIntelligencePanel';
import { TerminalPanel } from './TerminalPanel';
import { ToolsPanel } from './ToolsPanel';
import { SystemPanel } from './SystemPanel';
import {
  collectDiagnostics,
  type Diagnostic,
  type DiagnosticSection,
} from './diagnostics';
import {
  capabilityState,
  formatAge,
  formatDate,
  providerAvailabilityNotice,
  missionState,
  providerState,
  shorten,
} from './presentation';
import { approvalReply, deriveInChatApproval, type InChatApproval } from './approval';
import { parseToolParams, toolSchemaDefaults } from './toolSchema';
import { MemoryProposalCard } from './MemoryProposalCard';
import { ModelCredentials } from './ModelCredentials';
import { ProviderSetup } from './ProviderSetup';
import { LiveModelsList } from './LiveModelsList';
import {
  deriveMemoryProposal,
  memoryApprovalNotice,
  memoryProposalKind,
} from './memoryProposal';
import { announceMemoryChanged, onMemoryChanged } from './memoryEvents';

type View =
  | 'assistant'
  | 'missions'
  | 'gateway'
  | 'capabilities'
  | 'brain'
  | 'engineering'
  | 'terminal'
  | 'tools'
  | 'system'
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
type ActionPrompt =
  | { action: RegisteredAction; kind: 'torch' | 'wake_lock' }
  | { action: RegisteredAction; kind: 'clipboard'; text: string }
  | { action: RegisteredAction; kind: 'params'; text: string };
type ApprovalPrompt = {
  action: RegisteredAction;
  params: Record<string, unknown>;
  approvalId: string;
};

const ACTIVE_MISSION_STATES = new Set([
  'queued',
  'classifying',
  'running',
  'verifying',
  'awaiting_review',
]);

const TERMINAL_MISSION_STATES = new Set([
  'completed',
  'blocked_provider',
  'awaiting_review',
  'failed',
  'cancelled',
  'interrupted',
]);

/** Milestone events worth surfacing as live "progress" while a mission runs. */
const STREAM_ACTIVITY_EVENTS = new Set([
  'intent_classified',
  'intent_recognized',
  'memory_retrieved',
  'autopilot_started',
  'mission_needs_tool_execution',
  'mission_plan_ready',
  'model_selected',
  'fallback_selected',
  'route_skipped',
  'provider_request_started',
  'provider_retry',
  'tool_call',
  'tool_result',
  'tool_execution_failed',
  'approval_applied',
  'verification_started',
  'verification_passed',
  'verification_failed',
  'mission_finalized_from_tool_evidence',
  'model_probe_started',
  'model_probe_failed',
  'model_probe_completed',
]);

const NAV_ITEMS: Array<{ id: View; label: string; icon: IconName }> = [
  { id: 'assistant', label: 'دستیار', icon: 'messages' },
  { id: 'missions', label: 'وظایف', icon: 'tasks' },
  { id: 'capabilities', label: 'دستگاه', icon: 'shield' },
  { id: 'project', label: 'پروژه', icon: 'project' },
  { id: 'gateway', label: 'مدل و اتصال', icon: 'activity' },
  { id: 'brain', label: 'دانش پروژه', icon: 'memory' },
  { id: 'engineering', label: 'مهندسی خودسازمانده', icon: 'cpu' },
  { id: 'terminal', label: 'ترمینال پیشرفته', icon: 'code' },
  { id: 'tools', label: 'ابزارها', icon: 'cpu' },
  { id: 'system', label: 'سلامت سیستم', icon: 'server' },
  { id: 'settings', label: 'تنظیمات', icon: 'settings' },
];

const NAV_GROUPS: Array<{ label: string; ids: View[] }> = [
  { label: 'کار روزمره', ids: ['assistant', 'missions'] },
  { label: 'دستگاه و پروژه', ids: ['capabilities', 'project'] },
  { label: 'پیشرفته', ids: ['gateway', 'brain', 'engineering', 'terminal', 'tools', 'system'] },
  { label: 'تنظیمات', ids: ['settings'] },
];

// the mobile bar keeps the four daily destinations; «بیشتر» opens the full drawer
const MOBILE_NAV_IDS: View[] = ['assistant', 'missions', 'capabilities', 'project'];
const MOBILE_NAV_ITEMS = NAV_ITEMS.filter((item) => MOBILE_NAV_IDS.includes(item.id));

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

/* Redesigned BrandMark with animated gradient */
function BrandMark({ compact = false }: { compact?: boolean }) {
  return (
    <div
      className={`brand-lockup${compact ? ' brand-compact' : ''}`}
      aria-label="XGPT OS"
    >
      <div className="brand-mark" aria-hidden="true">
        <svg viewBox="0 0 48 48" fill="none">
          <circle cx="24" cy="24" r="17" stroke="var(--brand-primary)" strokeWidth="2.5" />
          <path
            d="m17 17 14 14M31 17 17 31"
            stroke="var(--brand-primary)"
            strokeWidth="3.5"
            strokeLinecap="round"
          />
          <circle cx="24" cy="24" r="2.5" fill="#0f172a" />
          <defs>
            <linearGradient
              id="brand-gradient"
              x1="10"
              y1="8"
              x2="39"
              y2="41"
              gradientUnits="userSpaceOnUse"
            >
              <stop stopColor="#79e7f0" offset="0%" />
              <stop stopColor="#83e4ae" offset="100%" />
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
              placeholder="کد یک‌بارمصرف را اینجا بزنید"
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

function UnderstandingCard({ understanding }: { understanding: IntentResult }) {
  const [open, setOpen] = useState(false);
  const percent = Math.round(understanding.confidence * 100);
  return (
    <div className={`understanding-card${understanding.autonomous ? ' understanding-autonomous' : ''}`}>
      <button
        type="button"
        className="understanding-head"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
      >
        <Icon name="sparkles" size={15} />
        <strong>{understanding.label}</strong>
        <span className="understanding-confidence">اطمینان {percent}%</span>
        {understanding.context_used && <span className="understanding-chip">از زمینهٔ گفت‌وگو</span>}
        {understanding.autonomous && <span className="understanding-chip understanding-chip-auto">اجرای خودکار</span>}
        <Icon name={open ? 'chevron' : 'arrow'} size={14} />
      </button>
      {open && (
        <div className="understanding-body">
          {understanding.rationale.length > 0 && (
            <div>
              <strong>چرا این‌طور فهمیدم</strong>
              <ul>
                {understanding.rationale.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </div>
          )}
          {understanding.plan.length > 0 && (
            <div>
              <strong>برنامهٔ اجرا</strong>
              <ol>
                {understanding.plan.map((step) => (
                  <li key={step.id}>
                    {step.title}
                    {step.capabilities.length > 0 && (
                      <small dir="ltr"> · {step.capabilities.join(', ')}</small>
                    )}
                  </li>
                ))}
              </ol>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function AssistantChatHead({
  activeMission,
  onNewMission,
}: {
  activeMission: Mission | null;
  onNewMission: () => void;
}) {
  const currentStatus = activeMission ? missionState(activeMission.status) : null;
  const label = activeMission
    ? activeMission.mode === 'plan'
      ? 'طرح'
      : 'گفت‌وگوی محلی'
    : 'گفت‌وگوی جدید';

  // Pulse animation for status when mission is active
  const statusPulse = activeMission ? 'pulse-slow' : '';

  return (
    <div className="assistant-chat-head">
      <div className="assistant-chat-head-main">
        <span className="assistant-chat-head-status">
          <Icon
            name={
              activeMission
                ? activeMission.mode === 'plan'
                  ? 'tasks'
                  : 'messages'
                : 'messages'
            }
            size={16}
            className={activeMission ? statusPulse : ''}
          />
          <span className="assistant-chat-label">{label}</span>
          {currentStatus && (
            <StatusBadge label={currentStatus.label} tone={currentStatus.tone} />
          )}
        </span>
        <strong>
          {activeMission
            ? shorten(activeMission.title || activeMission.intent, 46)
            : 'گفت‌وگوی شما'}
        </strong>
      </div>
      <button
        type="button"
        className="button button-quiet button-new"
        onClick={onNewMission}
        aria-label="مهمه جدید"
      >
        <Icon name="plus" size={14} />
        <span>جدید</span>
      </button>
    </div>
  );
}

function parseToolMessage(content: string): {
  actionId: string;
  command: string;
  exitCode: number | null;
  stdout: string;
  stderr: string;
  backgrounded: boolean;
  raw: string | null;
} {
  try {
    const parsed = JSON.parse(content) as {
      status?: string;
      action_id?: string;
      result?: {
        command?: string;
        exit_code?: number;
        stdout?: string;
        stderr?: string;
        backgrounded?: boolean;
      };
    };
    if (parsed && parsed.status === 'executed' && parsed.result) {
      return {
        actionId: parsed.action_id ?? 'shell.exec',
        command: parsed.result.command ?? '',
        exitCode:
          typeof parsed.result.exit_code === 'number'
            ? parsed.result.exit_code
            : null,
        stdout: parsed.result.stdout ?? '',
        stderr: parsed.result.stderr ?? '',
        backgrounded: parsed.result.backgrounded === true,
        raw: null,
      };
    }
  } catch {
    // Fall through: display the raw text.
  }
  return {
    actionId: 'tool',
    command: '',
    exitCode: null,
    stdout: '',
    stderr: '',
    backgrounded: false,
    raw: content,
  };
}

function ToolResultMessage({ message }: { message: Message }) {
  const parsed = parseToolMessage(message.content);
  return (
    <div className="tool-message" aria-label="نتیجهٔ ابزار">
      <div className="tool-message-head">
        <span className="tool-message-icon">
          <Icon name="cpu" size={15} />
        </span>
        <strong>{parsed.command || parsed.actionId}</strong>
        {parsed.exitCode !== null && (
          <StatusBadge
            label={`exit ${parsed.exitCode}`}
            tone={parsed.exitCode === 0 ? 'success' : 'danger'}
          />
        )}
        {parsed.backgrounded && <span className="tool-message-detached">در پس‌زمینه ادامه یافت</span>}
      </div>
      {parsed.stdout ? (
        <pre className="tool-message-output"><code>{parsed.stdout}</code></pre>
      ) : null}
      {parsed.stderr ? (
        <pre className="tool-message-output tool-message-output-error"><code>{parsed.stderr}</code></pre>
      ) : null}
      {parsed.raw ? (
        <pre className="tool-message-output tool-message-raw-output"><code>{parsed.raw}</code></pre>
      ) : null}
    </div>
  );
}

function AssistantView({
  activeMission,
  messages,
  liveText,
  events,
  loadingMessages,
  input,
  setInput,
  mode,
  setMode,
  useMemory,
  setUseMemory,
  submitting,
  listening,
  onSend,
  onVoice,
  onStopVoice,
  onCancel,
  onRetry,
  onSpeak,
  onSuggestion,
  newChatKey,
  onNewMission,
  approval,
  approvalBusy,
  onApproveApproval,
  onDenyApproval,
  providerNotice,
  onRecheckProviders,
  recheckingProviders,
}: {
  activeMission: Mission | null;
  messages: Message[];
  liveText: string;
  events: MissionEvent[];
  loadingMessages: boolean;
  input: string;
  setInput: (value: string) => void;
  mode: 'assistant' | 'plan';
  setMode: (mode: 'assistant' | 'plan') => void;
  useMemory: boolean;
  setUseMemory: (enabled: boolean) => void;
  submitting: boolean;
  listening: boolean;
  onSend: () => void;
  onVoice: () => void;
  onStopVoice: () => void;
  onCancel: (mission: Mission) => void;
  onRetry: (mission: Mission) => void;
  onSpeak: (content: string, language: string) => void;
  onSuggestion: (value: string) => void;
  newChatKey: number;
  onNewMission: () => void;
  approval: InChatApproval | null;
  approvalBusy: boolean;
  onApproveApproval: () => void;
  onDenyApproval: () => void;
  providerNotice: string | null;
  onRecheckProviders: () => void;
  recheckingProviders: boolean;
}) {
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const feedRef = useRef<HTMLDivElement | null>(null);
  // Reader is at the bottom by default; streaming follows only while pinned.
  const pinnedRef = useRef(true);
  const [copiedMessageId, setCopiedMessageId] = useState<string | number | null>(null);
  const [showJump, setShowJump] = useState(false);
  useEffect(() => {
    const node = feedRef.current;
    if (!node) return;
    // Auto-follow only while the reader is already near the bottom: during
    // streaming, a forced scroll would fight anyone reading older text.
    if (pinnedRef.current) node.scrollTop = node.scrollHeight;
  }, [messages, liveText]);

  const jumpToLatest = () => {
    const node = feedRef.current;
    if (!node) return;
    node.scrollTo({ top: node.scrollHeight, behavior: 'smooth' });
    pinnedRef.current = true;
    setShowJump(false);
  };

  const copyMessage = async (content: string, id: string | number) => {
    if (!navigator.clipboard?.writeText) return;
    try {
      await navigator.clipboard.writeText(content);
      setCopiedMessageId(id);
      window.setTimeout(() => setCopiedMessageId(null), 1800);
    } catch {
      // Clipboard access is unavailable; nothing to do.
    }
  };

  useEffect(() => {
    if (newChatKey <= 0) return;
    setInput('');
    composerRef.current?.focus();
  }, [newChatKey, setInput]);

  const currentStatus = activeMission ? missionState(activeMission.status) : null;
  const hasActiveTask =
    activeMission && !TERMINAL_MISSION_STATES.has(activeMission.status);
  const memoryProposal = approval ? deriveMemoryProposal(approval) : null;
  // Newest human-readable milestone (tool, provider, verification…) for the
  // live progress line; deltas and request bookkeeping are not milestones.
  const lastActivity = (() => {
    for (let index = events.length - 1; index >= 0; index -= 1) {
      const event = events[index];
      if (event.event_type === 'assistant_delta') continue;
      if (event.event_type === 'request_received') continue;
      return STREAM_ACTIVITY_EVENTS.has(event.event_type) ? event : null;
    }
    return null;
  })();

  const keyHandler = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (!submitting && input.trim()) onSend();
    }
  };

  return (
    <div className="assistant-layout">
      <div className="assistant-main-column">
        <AssistantChatHead
          activeMission={activeMission}
          onNewMission={onNewMission}
        />
        {activeMission?.understanding && (
          <UnderstandingCard understanding={activeMission.understanding} />
        )}
      <section className="conversation-panel" aria-label="گفت‌وگو">
          <div
            className="conversation-feed"
            ref={feedRef}
            aria-live="polite"
            aria-relevant="additions text"
            onScroll={(event) => {
              const node = event.currentTarget;
              const distance = node.scrollHeight - node.scrollTop - node.clientHeight;
              const nearBottom = distance <= 80;
              pinnedRef.current = nearBottom;
              setShowJump(distance > 180);
            }}
          >
            {loadingMessages && (
              <div className="feed-loading">
                <span className="spinner" /> در حال دریافت تاریخچه…
              </div>
            )}
            {providerNotice && (
              <div className="inline-notice inline-notice-warning" role="status">
                <strong>مسیر مدل پاسخ واقعی نمی‌دهد</strong>
                <p>{providerNotice}</p>
                <button
                  type="button"
                  className="button button-quiet"
                  disabled={recheckingProviders}
                  onClick={onRecheckProviders}
                >
                  <Icon name="refresh" size={14} />
                  {recheckingProviders ? 'در حال بررسی…' : 'بررسی دوبارهٔ مسیرها'}
                </button>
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
                  <button onClick={() => onSuggestion('گوشیم رو بررسی کن')}>
                    <Icon name="activity" size={16} />
                    <span>بررسی گوشی</span>
                  </button>
                  <button onClick={() => onSuggestion('/model')}>
                    <Icon name="cpu" size={16} />
                    <span>مدلهای پاسخگو</span>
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
            {messages.map((message) => {
              if (message.role === 'tool') {
                return <ToolResultMessage key={message.id} message={message} />;
              }
              return (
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
                      <>
                        <button
                          className="message-action"
                          aria-label={
                            copiedMessageId === message.id
                              ? 'پاسخ کپی شد'
                              : 'کپی پاسخ در کلیپ‌بورد'
                          }
                          onClick={() => void copyMessage(message.content, message.id)}
                        >
                          <Icon
                            name={
                              copiedMessageId === message.id ? 'check' : 'copy'
                            }
                            size={15}
                          />
                        </button>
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
                      </>
                    )}
                  </div>
                  <div className="message-text" dir="auto">
                    {message.content}
                  </div>
                </div>
              </div>
              );
            })}
            {approval &&
              (memoryProposal ? (
                <MemoryProposalCard
                  approval={approval}
                  proposal={memoryProposal}
                  busy={approvalBusy}
                  onApprove={onApproveApproval}
                  onDeny={onDenyApproval}
                />
              ) : (
                <div className="approval-card">
                  <div className="approval-card-head">
                    <Icon name="alert" size={15} />
                    <strong>اجرای دستور نیازمند تأیید شماست</strong>
                  </div>
                  <p>
                    <code dir="ltr">{approval.command || approval.actionId}</code>
                  </p>
                  <div className="approval-meta">
                    <span>عملیات: <code dir="ltr">{approval.actionId}</code></span>
                    <span>تأیید: <code dir="ltr">{shorten(approval.approvalId, 24)}</code></span>
                    {approval.risk && <span>سطح خطر: {approval.risk}</span>}
                    {approval.paramsSummary && <span>{approval.paramsSummary}</span>}
                  </div>
                  <div className="approval-card-actions">
                    <button
                      className="button button-primary"
                      onClick={onApproveApproval}
                      disabled={approvalBusy}
                    >
                      {approvalBusy ? (
                        <span className="spinner spinner-small" />
                      ) : (
                        <Icon name="check" size={14} />
                      )}
                      <span>بله، اجرا شود</span>
                    </button>
                    <button
                      className="button button-quiet"
                      onClick={onDenyApproval}
                      disabled={approvalBusy}
                    >
                      رد کردن
                    </button>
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
                  <button
                    type="button"
                    className="button button-quiet button-compact"
                    onClick={() => onRetry(activeMission)}
                    disabled={submitting}
                  >
                    <Icon name="refresh" size={14} />
                    {submitting ? 'در حال ارسال…' : 'تلاش دوباره با همان متن'}
                  </button>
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
                      aria-label="کپی پاسخ در کلیپ‌بورد"
                      onClick={() =>
                        void copyMessage(activeMission.result ?? '', activeMission.id)
                    }
                    >
                      <Icon
                        name={copiedMessageId === activeMission.id ? 'check' : 'copy'}
                        size={15}
                      />
                    </button>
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
            {activeMission?.mode !== 'plan' &&
            hasActiveTask &&
            lastActivity && (
              <div className="timeline-note" role="status">
                <Icon name="activity" size={15} />
                {lastActivity.message}
              </div>
            )}
            {activeMission?.mode !== 'plan' &&
            activeMission?.status === 'running' &&
            !liveText && (
              <div className="timeline-note" role="status">
                <span className="streaming-dot" />
                در انتظار اولین بخش پاسخ…
              </div>
            )}
          </div>

          {showJump && (
            <button type="button" className="jump-latest" onClick={jumpToLatest}>
              <Icon name="arrow" size={15} /> آخرین پیام‌ها
            </button>
          )}

          {/* Animated divider */}
          <div style={{
            height: 1,
            margin: "8px 0",
            background: "linear-gradient(90deg, transparent, var(--brand-primary), transparent)",
            opacity: 0.5
          }} />

          <div className="composer-area">
            <div className="composer-mode-row">
              <div className="mode-switch" role="group" aria-label="شیوهٔ درخواست">
                <button
                  className={mode === 'assistant' ? 'mode-active' : ''}
                  onClick={() => setMode('assistant')}
                  type="button"
                >
                  <Icon name="messages" size={15} />
                  پاسخ
                </button>
                <button
                  className={mode === 'plan' ? 'mode-active' : ''}
                  onClick={() => setMode('plan')}
                  type="button"
                >
                  <Icon name="tasks" size={15} />
                  طرح امن
                </button>
              </div>
              <label className="memory-toggle">
                <input
                  type="checkbox"
                  checked={useMemory}
                  onChange={(event) =>
                    setUseMemory(event.target.checked)
                  }
                />
                <span className="toggle-track" />
                <span>استفاده از حافظه</span>
              </label>
            </div>
            {useMemory && (
              <div className="memory-consent-note">
                <Icon name="memory" size={13} />
                موارد ذخیره‌شده ممکن است همراه درخواست به ارائه‌دهندهٔ تنظیم‌شده ارسال شوند.
              </div>
            )}
            <form
              className="composer-form"
              onSubmit={(event) => {
                event.preventDefault();
                onSend();
              }}
            >
              <textarea
                ref={composerRef}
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
                </div>
                <div className="composer-right-actions">
                  {input.length >= 18_000 && (
                    <span className="char-count" dir="ltr">
                      {input.length}/20k
                    </span>
                  )}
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
  onApprove,
  onResume,
  approving,
}: {
  missions: Mission[];
  selected: Mission | null;
  events: MissionEvent[];
  onSelect: (mission: Mission) => void;
  onCancel: (mission: Mission) => void;
  onDelete: (mission: Mission) => void;
  onApprove: (mission: Mission) => void;
  onResume: (mission: Mission) => void;
  approving: boolean;
}) {
  const [filter, setFilter] = useState<'all' | 'active' | 'done'>('all');
  const [query, setQuery] = useState('');
  const [detailOpen, setDetailOpen] = useState(false);
  const selectedState = selected ? missionState(selected.status) : null;
  const selectedIsActive =
    selected && !TERMINAL_MISSION_STATES.has(selected.status);
  const activeCount = missions.filter((mission) => ACTIVE_MISSION_STATES.has(mission.status)).length;
  const doneCount = missions.length - activeCount;
  const visibleMissions = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return missions.filter((mission) => {
      if (filter === 'active' && !ACTIVE_MISSION_STATES.has(mission.status)) return false;
      if (filter === 'done' && ACTIVE_MISSION_STATES.has(mission.status)) return false;
      if (!needle) return true;
      return `${mission.title} ${mission.intent} ${mission.result ?? ''} ${mission.failure_reason ?? ''}`
        .toLowerCase()
        .includes(needle);
    });
  }, [missions, filter, query]);
  const openMission = (mission: Mission) => {
    onSelect(mission);
    setDetailOpen(true);
  };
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
      <div className="mission-toolbar">
        <Tabs
          ariaLabel="فیلتر ماموریت‌ها"
          value={filter}
          onChange={(next) => setFilter(next as typeof filter)}
          items={[
            { id: 'all', label: 'همه', count: missions.length },
            { id: 'active', label: 'در جریان', count: activeCount, tone: activeCount ? 'warning' : undefined },
            { id: 'done', label: 'پایان‌یافته', count: doneCount },
          ]}
        />
        <label className="mission-search">
          <Icon name="search" size={16} />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="جستجو در درخواست، نتیجه یا خطا…"
            aria-label="جستجوی ماموریت"
          />
        </label>
      </div>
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
              <span>
                {filter === 'active'
                  ? 'ماموریت‌های در جریان'
                  : filter === 'done'
                    ? 'ماموریت‌های پایان‌یافته'
                    : 'همهٔ ماموریت‌ها'}
              </span>
              <span>{visibleMissions.length}</span>
            </div>
            {visibleMissions.length === 0 ? (
              <div className="mission-empty-inline">
                <Icon name="search" size={20} />
                <strong>ماموریتی با این فیلتر پیدا نشد</strong>
                <p>عبارت جستجو را کوتاه‌تر کنید یا فیلتر را به «همه» برگردانید.</p>
              </div>
            ) : (
              visibleMissions.map((mission) => (
                <MissionCard
                  key={mission.id}
                  mission={mission}
                  selected={mission.id === selected?.id}
                  onSelect={openMission}
                />
              ))
            )}
          </div>
          {detailOpen && (
            <button
              type="button"
              className="mission-detail-backdrop"
              aria-label="بستن جزئیات"
              onClick={() => setDetailOpen(false)}
            />
          )}
          <div className={`mission-detail-panel${detailOpen ? ' mission-detail-open' : ''}`}>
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
                  <div className="detail-head-actions">
                    <StatusBadge
                      label={selectedState?.label ?? 'نامشخص'}
                      tone={selectedState?.tone ?? 'neutral'}
                    />
                    <button
                      type="button"
                      className="icon-button mission-detail-close"
                      aria-label="بستن جزئیات"
                      onClick={() => setDetailOpen(false)}
                    >
                      <Icon name="close" size={17} />
                    </button>
                  </div>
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
                {selected.status === 'awaiting_review' && (
                  <div className="mission-approval-inline">
                    <span className="mission-approval-icon">
                      <Icon name="lock" size={18} />
                    </span>
                    <div>
                      <strong>این ماموریت منتظر تأیید شماست</strong>
                      <p>
                        تغییر پیشنهادی تا تأیید تک‌مصرف اجرا نمی‌شود. تأیید فقط برای
                        همین ماموریت و همین پارامترها معتبر است.
                      </p>
                    </div>
                    <button
                      type="button"
                      className="button button-primary"
                      disabled={approving}
                      onClick={() => onApprove(selected)}
                    >
                      {approving ? (
                        <span className="spinner spinner-small" />
                      ) : (
                        <Icon name="check" size={15} />
                      )}
                      {approving ? 'در حال اجرا…' : 'تأیید و اجرا'}
                    </button>
                  </div>
                )}
                {selected.status === 'interrupted' && (
                  <div className="mission-approval-inline">
                    <span className="mission-approval-icon">
                      <Icon name="refresh" size={18} />
                    </span>
                    <div>
                      <strong>این ماموریت توسط توقف Runtime قطع شد</strong>
                      <p>
                        هیچ نتیجهای خودکار دوباره اجرا نمیشود. با «ادامهٔ صریح»،
                        ماموریت تازهای با همان درخواست آغاز میشود و ماموریت قطعشده
                        برای بایگانی باقی میماند.
                      </p>
                    </div>
                    <button
                      type="button"
                      className="button button-primary"
                      onClick={() => onResume(selected)}
                    >
                      <Icon name="refresh" size={15} />
                      ادامهٔ صریح
                    </button>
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

function friendlyCapabilityReason(item: Capability): string | null {
  // The Permission Center vetoed this probe: show the real refusal instead
  // of a state-derived hint for a probe that never ran.
  if (item.probe_refused) return item.probe_refused;
  if (item.id.startsWith('shizuku.')) {
    if (item.state === 'AVAILABLE') return null;
    if (item.state === 'PERMISSION_REQUIRED') {
      return (
        item.failure_reason ??
        'برای این قابلیت باید بسته‌های Termux از بهینه‌سازی باتری معاف شوند.'
      );
    }
    if (item.state === 'BLOCKED_BY_SYSTEM') {
      return 'پل شیزوکو فعال نیست یا اندروید آن را در پس‌زمینه متوقف کرده است. اپ Shizuku را باز کنید و Start را بزنید؛ سپس «بررسی اکنون» را بزنید.';
    }
    if (item.state === 'NOT_INSTALLED') {
      return 'فایل‌های rish و rish_shizuku.dex نصب نیستند. آن‌ها را از اپ Shizuku داخل $PREFIX/bin کپی کنید.';
    }
    if (item.state === 'DISCONNECTED') {
      return 'پل شیزوکو پاسخ نمی‌دهد. وضعیت سرور Shizuku و اتصال آن به Termux را بررسی کنید.';
    }
    return item.failure_reason;
  }
  if (item.state === 'BLOCKED_BY_SYSTEM') {
    if (item.id === 'termux.shizuku') {
      return 'شیزوکو نصب است، اما سرور آن در دسترس نیست یا اندروید اتصال را در پس‌زمینه متوقف کرده است. «رفع خودکار» ابتدا اتصال را دوباره آزمایش می‌کند و در صورت دسترسی، برنامه‌ها را از محدودیت باتری معاف می‌کند.';
    }
    return 'پل سوکت Termux:API پاسخ نمی‌دهد. علت رایج: توقف اپ توسط اندروید یا تفاوت برچسب SELinux بین ترمینال و اپ (نسخه‌های ناسازگار). XGPT داده‌های فقط‌خواندنی را خودکار از مسیر شیزوکو می‌خواند؛ «رفع خودکار» دوباره تلاش می‌کند و در صورت دسترسی، مجوزها را اعمال می‌کند.';
  }
  if (item.state === 'DISCONNECTED' && item.id === 'termux.shizuku') {
    return 'پل شیزوکو در دسترس نیست. اگر سرور شیزوکو را روشن کنید، Core به‌صورت خودکار اتصال را برقرار و مجوزها را اعمال می‌کند.';
  }
  if (item.state === 'NOT_INSTALLED') {
    return 'ابزار لازم نصب نیست. با نصب بستهٔ مربوطه، بررسی خودکار بعدی آن را فعال می‌کند.';
  }
  if (item.state === 'DEGRADED') {
    return 'پاسخ دستگاه دریافت شد اما ساختار آن با انتظار XGPT همخوانی نداشت؛ این وضعیت به‌عنوان موفقیت ثبت نمی‌شود.';
  }
  return item.failure_reason;
}

function capabilityGroup(item: Capability): string {
  if (item.id.startsWith('shizuku.') || item.id === 'termux.shizuku') return 'شیزوکو و کنترل سیستم';
  if (item.id.startsWith('termux_api.')) return 'Termux:API';
  if (item.id === 'termux.runtime' || item.id === 'termux.storage') return 'هستهٔ Termux';
  return 'سایر';
}

function AssistantDeviceCard({
  capabilities,
  inspection,
  inspecting,
  onInspect,
}: {
  capabilities: AssistantCapability[];
  inspection: AssistantInspection | null;
  inspecting: boolean;
  onInspect: () => void;
}) {
  const counts = capabilities.reduce<Record<string, number>>((current, item) => {
    current[item.availability] = (current[item.availability] ?? 0) + 1;
    return current;
  }, {});
  const tone = inspection
    ? inspection.verified
      ? 'success'
      : 'warning'
    : capabilities.length
      ? 'neutral'
      : 'warning';
  const bridge = bridgeEvidence(capabilities);
  const runtimeEnvironments = Array.from(
    new Set(
      capabilities
        .filter((item) => item.runtime_environment && item.runtime_environment !== 'UNKNOWN')
        .map((item) => runtimeEnvironmentLabel(item.runtime_environment)),
    ),
  );
  return (
    <section className="panel-card" style={{ marginBottom: '16px' }}>
      <div className="panel-heading">
        <div>
          <span className="eyebrow">لایهٔ دستیار — مدل یکپارچهٔ قابلیت‌ها</span>
          <h2>دستگاه از نگاه XGPT</h2>
        </div>
        <StatusBadge
          label={
            inspection
              ? inspection.verified
                ? 'گزارش تأییدشده'
                : 'گزارش ناقص'
              : `${capabilities.length} قابلیت ثبتشده`
          }
          tone={tone}
        />
      </div>
      <p className="capability-description">
        XGPT وضعیت واقعی هر درگاه را از Core میخواند: محیط اجرا، مجوز، آخرین
        آزمون و شواهد آن. بررسی زنده فقط از کاوشگرهای کمخطر و فقطخواندنی استفاده
        میکند و وارد مکان، کلیپبورد یا محتوای اعلانها نمیشود.
      </p>
      <div className="tag-row" style={{ marginTop: '8px' }}>
        {(['AVAILABLE', 'DEGRADED', 'BLOCKED', 'UNAVAILABLE', 'UNKNOWN'] as const).map(
          (availability) => (
            <span key={availability} className="pill pill-neutral">
              {availability}: {counts[availability] ?? 0}
            </span>
          ),
        )}
      </div>
      <div className="capability-warning" style={{ marginTop: '12px' }}>
        <Icon name="shield" size={16} />
        <p dir="auto">
          <strong>محیط براساس شواهد:</strong>{' '}
          {runtimeEnvironments.length ? runtimeEnvironments.join(' · ') : 'نامشخص'}
          {bridge && (
            <>
              {' · '}پل شیزوکو: {availabilityLabel(bridge.availability)} ({bridge.label}
              {bridge.uid ? `، ${bridge.uid}` : ''})
            </>
          )}
        </p>
      </div>
      <div style={{ marginTop: '12px' }}>
        <button
          className="button button-primary"
          onClick={onInspect}
          disabled={inspecting}
        >
          {inspecting ? (
            <span className="spinner spinner-small" />
          ) : (
            <Icon name="activity" size={14} />
          )}
          بررسی زندهٔ گوشی
        </button>
      </div>
      {inspection && (
        <div className="capability-warning" style={{ marginTop: '12px' }}>
          <Icon name="sparkles" size={17} />
          <div style={{ minWidth: 0, flex: 1 }}>
            <p><strong>گزارش فارسی بر اساس شواهد واقعی:</strong></p>
            <pre className="tool-message-output" style={{ whiteSpace: 'pre-wrap' }}>
              {inspection.report}
            </pre>
          </div>
        </div>
      )}
    </section>
  );
}

function CapabilitiesView({
  capabilities,
  assistantCapabilities,
  assistantInspection,
  assistantInspecting,
  onAssistantInspect,
  checkingId,
  checkingAll,
  remediatingId,
  capabilityDetails,
  registeredActions,
  executingAction,
  onCheck,
  onCheckAll,
  onRemediate,
  onRunAction,
  permissionStatus,
  permissionBusy,
  onGrantPermission,
  onDenyPermission,
  onRevokePermission,
  onCompleteOnboarding,
}: {
  capabilities: Capability[];
  assistantCapabilities: AssistantCapability[];
  assistantInspection: AssistantInspection | null;
  assistantInspecting: boolean;
  onAssistantInspect: () => void;
  checkingId: string | null;
  checkingAll: boolean;
  remediatingId: string | null;
  capabilityDetails: Record<string, Record<string, unknown> | null>;
  registeredActions: RegisteredAction[];
  executingAction: string | null;
  onCheck: (id: string) => void;
  onCheckAll: () => void;
  onRemediate: (id: string) => void;
  onRunAction: (action: RegisteredAction) => void;
  permissionStatus: PermissionCenterStatus | null;
  permissionBusy: string | null;
  onGrantPermission: (id: string) => void;
  onDenyPermission: (id: string) => void;
  onRevokePermission: (id: string) => void;
  onCompleteOnboarding: () => void;
}) {
  const shizukuBridge = capabilities.find((item) => item.id === 'termux.shizuku');
  const bridge = bridgeEvidence(assistantCapabilities);
  const [filter, setFilter] = useState<'all' | 'available' | 'attention'>('all');
  const [query, setQuery] = useState('');
  const availableCount = capabilities.filter((item) => item.state === 'AVAILABLE').length;
  const attentionCount = capabilities.length - availableCount;
  const visibleCapabilities = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return capabilities
      .filter((item) => {
        if (filter === 'available' && item.state !== 'AVAILABLE') return false;
        if (filter === 'attention' && item.state === 'AVAILABLE') return false;
        if (!needle) return true;
        return `${item.name} ${item.id} ${item.description} ${item.adapter}`
          .toLowerCase()
          .includes(needle);
      })
      .sort((left, right) => {
        const rank = (value: Capability) => {
          if (value.id.startsWith('shizuku.') || value.id === 'termux.shizuku') return 0;
          if (value.id.startsWith('termux_api.')) return 1;
          return 2;
        };
        return rank(left) - rank(right) || left.name.localeCompare(right.name, 'fa');
      });
  }, [capabilities, filter, query]);
  return (
    <div className="screen-wrap">
      <SectionHeading
        eyebrow="وضعیت مبتنی بر شواهد"
        title="توانایی‌های دستگاه، Termux و شیزوکو"
        description="هر کارت یک کاوشگر واقعی دارد؛ نصب، اتصال، مجوز و آزمون موفق جداگانه گزارش می‌شوند. اگر شیزوکو خاموش باشد، دلیل و راه‌حل همان‌جا نوشته می‌شود."
        trailing={
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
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
                  بررسی یکجای دستگاه
                </>
              )}
            </button>
          </div>
        }
      />
      <AssistantDeviceCard
        capabilities={assistantCapabilities}
        inspection={assistantInspection}
        inspecting={assistantInspecting}
        onInspect={onAssistantInspect}
      />
      <div className="capability-warning">
        <Icon name="shield" size={17} />
        <p>
          <strong>هیچ کارت نمایشی وجود ندارد.</strong> کاوشگرهای Termux فقط فرمان‌های ثابت
          داخل <code dir="ltr">$PREFIX/bin</code> را بدون shell عمومی اجرا می‌کنند.
          قابلیت‌های شیزوکو هم فقط از پل رسمی <code dir="ltr">rish</code> و با مجوز خود شما
          کار می‌کنند.
        </p>
      </div>
      {(() => {
        const guidance = shizukuGuidance(
          shizukuBridge ?? null,
          shizukuBridge?.failure_reason,
          capabilityDetails['termux.shizuku'] ?? shizukuBridge?.test_detail ?? null,
        );
        if (!guidance) return null;
        return (
          <div
            className="capability-warning"
            style={
              guidance.tone === 'warning'
                ? { borderColor: 'rgba(245, 158, 11, 0.4)' }
                : undefined
            }
          >
            <Icon name="shield" size={17} />
            <div>
              <p dir="auto">
                <strong>شیزوکو — راهنمای مبتنی بر شواهد:</strong> {guidance.text}
              </p>
              <button
                type="button"
                className="button button-quiet button-check"
                style={{ marginTop: '8px' }}
                onClick={() => onCheck('termux.shizuku')}
                disabled={checkingId === 'termux.shizuku'}
              >
                {checkingId === 'termux.shizuku' ? (
                  <span className="spinner spinner-small" />
                ) : (
                  <>
                    <Icon name="refresh" size={15} />
                    بررسی دوبارهٔ شیزوکو
                  </>
                )}
              </button>
            </div>
          </div>
        );
      })()}
      <div className="capability-toolbar">
        <Tabs
          ariaLabel="فیلتر توانایی‌ها"
          value={filter}
          onChange={(next) => setFilter(next as typeof filter)}
          items={[
            { id: 'all', label: 'همه', count: capabilities.length },
            { id: 'available', label: 'در دسترس', count: availableCount },
            { id: 'attention', label: 'نیازمند توجه', count: attentionCount, tone: attentionCount ? 'warning' : undefined },
          ]}
        />
        <label className="capability-search">
          <Icon name="search" size={16} />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="جستجو در نام، شناسه یا آداپتر…"
            aria-label="جستجوی توانایی"
          />
        </label>
      </div>
      <PermissionCenter
        status={permissionStatus}
        busy={permissionBusy}
        onGrant={(id) => void onGrantPermission(id)}
        onDeny={(id) => void onDenyPermission(id)}
        onRevoke={(id) => void onRevokePermission(id)}
        onComplete={() => void onCompleteOnboarding()}
        onRecheck={(capabilityId) => {
          if (capabilityId) onCheck(capabilityId);
        }}
      />
      {registeredActions.length > 0 && (
        <section className="panel-card" style={{ marginBottom: '16px' }}>
          <div className="panel-heading">
            <div>
              <span className="eyebrow">درگاه اجرای تایپ‌شدهٔ Core (Termux:API + Shizuku)</span>
              <h2>عملیات فعال دستگاه</h2>
            </div>
            <StatusBadge label={`${registeredActions.length} عملیات ثبت‌شده`} tone="success" />
          </div>
          {[
            {
              key: 'device',
              label: 'عملیات دستگاه — Termux:API، شیزوکو، ترمینال و شل',
              items: registeredActions.filter((act) => !act.id.startsWith('memory.')
                && !act.id.startsWith('workspace.')),
            },
            {
              key: 'core',
              label: 'سایر عملیات Core — حافظه و فضای پروژه',
              items: registeredActions.filter(
                (act) => act.id.startsWith('memory.') || act.id.startsWith('workspace.'),
              ),
            },
          ].map((group) =>
            group.items.length === 0 ? null : (
              <div key={group.key} className="action-group">
                <span className="action-group-label">{group.label}</span>
                <div className="tag-row" style={{ gap: '8px', marginTop: '8px' }}>
                  {group.items.map((act) => (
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
              </div>
            ),
          )}
        </section>
      )}
      {capabilities.length === 0 ? (
        <div className="empty-panel">
          <span className="spinner" />
          در حال خواندن وضعیت از Core…
        </div>
      ) : visibleCapabilities.length === 0 ? (
        <div className="empty-panel">
          <Icon name="search" size={24} />
          <strong>توانایی‌ای با این فیلتر پیدا نشد</strong>
          <p>عبارت جستجو را کوتاه‌تر کنید یا فیلتر را به «همه» برگردانید.</p>
        </div>
      ) : (
        <div className="capability-grid">
          {visibleCapabilities.map((item, index) => {
            const group = capabilityGroup(item);
            const previous =
              index > 0 ? capabilityGroup(visibleCapabilities[index - 1]) : null;
            const state = capabilityState(item.state);
            const detail = capabilityDetails[item.id] ?? item.test_detail;
            const evidenceTransport =
              item.transport !== 'none'
                ? item.transport
                : typeof detail?.transport === 'string'
                  ? detail.transport
                  : null;
            const reason = friendlyCapabilityReason(item);
            const needsFix =
              item.state === 'BLOCKED_BY_SYSTEM' ||
              item.state === 'PERMISSION_REQUIRED' ||
              (item.state === 'DISCONNECTED' &&
                (item.id === 'termux.shizuku' || item.id.startsWith('shizuku.')));
            const battery =
              typeof detail?.percentage === 'number' ? detail.percentage : null;
            return (
              <Fragment key={item.id}>
                {group !== previous && (
                  <div className="capability-group-heading">
                    <strong>{group}</strong>
                    <span>
                      {visibleCapabilities.filter((entry) => capabilityGroup(entry) === group).length} مورد
                    </span>
                  </div>
                )}
                <article className="capability-card">
                <div className="capability-card-head">
                  <span className="capability-icon">
                    <Icon
                      name={
                        item.id.includes('battery')
                          ? 'battery'
                          : item.id.includes('shizuku')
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
                {typeof detail?.model === 'string' && (
                  <div className="battery-result">
                    <Icon name="server" size={15} />
                    {String(detail.manufacturer ?? '')} {detail.model} · اندروید{' '}
                    {String(detail.android_version ?? '?')} (API {String(detail.sdk ?? '?')})
                  </div>
                )}
                {detail?.packages !== null &&
                  typeof detail?.packages === 'object' &&
                  !Array.isArray(detail?.packages) && (
                    <div className="battery-result">
                      <Icon name="shield" size={15} />
                      معاف از Doze:{' '}
                      <strong>
                        {
                          Object.values(detail.packages as Record<string, unknown>).filter(
                            Boolean
                          ).length
                        }
                      </strong>{' '}
                      از{' '}
                      {Object.keys(detail.packages as Record<string, unknown>).length} بستهٔ
                      حیاتی
                    </div>
                  )}
                {typeof detail?.wakefulness === 'string' && (
                  <div className="battery-result">
                    <Icon name="activity" size={15} />
                    وضعیت صفحه:{' '}
                    <strong>{detail.wakefulness === 'Awake' ? 'روشن' : 'خاموش'}</strong>
                    {typeof detail?.interactive === 'boolean' && (
                      <span> · تعاملی: {detail.interactive ? 'بله' : 'خیر'}</span>
                    )}
                  </div>
                )}
                {evidenceTransport && evidenceTransport !== 'none' && (
                  <div className="battery-result">
                    <Icon name="shield" size={15} />
                    مسیر بررسی: {evidenceTransport} · نوع: {item.probe_kind}
                  </div>
                )}
                {(item.id === 'termux.shizuku' || item.id.startsWith('shizuku.')) && bridge && (
                  <div className="battery-result">
                    <Icon name="shield" size={15} />
                    محیط پل: {bridge.label}
                    {bridge.uid && (
                      <> · هویت تأییدشده: <code dir="ltr">{bridge.uid}</code></>
                    )}
                  </div>
                )}
                <div className="capability-evidence">
                  <span>
                    <Icon name="clock" size={13} />
                    آخرین بررسی: {formatAge(item.last_checked_at)}
                  </span>
                  <span>
                    <Icon name="check" size={13} />
                    آخرین آزمون موفق:{' '}
                    {formatDate(item.last_successful_test_at)}
                  </span>
                </div>
                {reason && (
                  <p className="capability-failure" dir="auto">
                    {reason}
                  </p>
                )}
                {needsFix && (
                  <button
                    type="button"
                    className="button button-quiet button-check"
                    onClick={() => onRemediate(item.id)}
                    disabled={remediatingId === item.id}
                  >
                    {remediatingId === item.id ? (
                      <span className="spinner spinner-small" />
                    ) : (
                      <>
                        <Icon name="sparkles" size={15} />
                        رفع خودکار
                      </>
                    )}
                  </button>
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
                  {(item.id.startsWith('termux') || item.id.startsWith('shizuku')) && (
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
              </Fragment>
            );
          })}
        </div>
      )}
      <div className="capability-footnote">
        <Icon name="alert" size={16} />
        <span>
        فرمانها فقط از طریق درگاه تایپشده Core و با تأیید تکمصرف اجرا میشوند؛ کنترل مخفی صفحه و Accessibility وجود ندارد.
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
  const runtimePid = typeof runtime.pid === 'number' ? runtime.pid : null;
  const runtimeUptime =
    typeof runtime.uptime_seconds === 'number' ? runtime.uptime_seconds : null;
  const runtimeWarningCount = Array.isArray(runtime.warnings) ? runtime.warnings.length : 0;
  const runtimeDetail = [
    `${String(runtime.host ?? '—')}:${String(runtime.port ?? '—')}`,
    runtimePid ? `PID ${runtimePid}` : '',
    runtimeUptime !== null ? formatUptime(runtimeUptime) : '',
    runtimeWarningCount ? `${runtimeWarningCount} هشدار` : '',
  ]
    .filter(Boolean)
    .join(' · ');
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
          detail={runtimeDetail}
          tone={
            runtime.state === 'RUNNING' && runtimeWarningCount === 0
              ? 'success'
              : runtimeWarningCount > 0 || runtime.state === 'DEGRADED' || runtime.state === 'STALE'
                ? 'warning'
                : 'neutral'
          }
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
                  {String(gateway.state ?? 'نامشخص')} · اقدامها فقط از طریق درگاه تایپشده و با تأیید اجرا میشوند
              </p>
            </div>
                <StatusBadge label="shell تایپشده" tone="neutral" />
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
            <StatusBadge
              label={supervisor.state === 'RUNNING' ? 'تأیید شده' : 'در انتظار'}
              tone={supervisor.state === 'RUNNING' ? 'success' : 'warning'}
            />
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


type GatewayFilter =
  | 'all'
  | 'free'
  | 'tools'
  | 'json'
  | 'vision'
  | 'verified'
  | 'long_context';

const GATEWAY_FILTERS: Array<{ id: GatewayFilter; label: string }> = [
  { id: 'all', label: 'همه' },
  { id: 'verified', label: 'راستی‌آزمایی‌شده' },
  { id: 'free', label: 'رایگان' },
  { id: 'tools', label: 'ابزار' },
  { id: 'json', label: 'JSON' },
  { id: 'vision', label: 'بینایی' },
  { id: 'long_context', label: 'زمینهٔ بلند' },
];

function formatCompact(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return '۰';
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(value >= 10_000 ? 0 : 1)}K`;
  return String(Math.round(value));
}

function formatLatency(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return '—';
  return value >= 1000 ? `${(value / 1000).toFixed(1)}s` : `${Math.round(value)}ms`;
}

function formatUptime(seconds: number | null | undefined): string {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return '—';
  const total = Math.floor(seconds);
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  if (minutes > 0) return `${minutes}m ${secs}s`;
  return `${secs}s`;
}

function runtimeModeLabel(mode: string): string {
  if (mode === 'service') return 'سرویس';
  if (mode === 'daemon') return 'پس‌زمینه';
  if (mode === 'foreground') return 'پیش‌زمینه';
  if (mode === 'external') return 'بیرونی';
  return 'نامشخص';
}

function OpenCodeBoundaryCard() {
  const [status, setStatus] = useState<OpenCodeStatus | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    api
      .opencode()
      .then((result) => {
        if (alive) setStatus(result);
      })
      .catch(() => {
        if (alive) setFailed(true);
      });
    return () => {
      alive = false;
    };
  }, []);

  return (
    <section className="panel-card opencode-boundary" aria-labelledby="opencode-boundary-title">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">مرز هوشمند OpenCode Zen</span>
          <h2 id="opencode-boundary-title">وضعیت واقعی، نه کلید جعلی</h2>
        </div>
        <StatusBadge label="فقط وضعیت و probe" tone="neutral" />
      </div>
      <div className="opencode-boundary-facts">
        <div>
          <span>نصبشده</span>
          <strong>{status ? (status.installed ? 'بله' : 'خیر') : 'نامشخص'}</strong>
        </div>
        <div>
          <span>وضعیت سرویس</span>
          <strong dir="ltr">{status?.state ?? (failed ? 'probe ناموفق' : '—')}</strong>
        </div>
        <div>
          <span>مدلهای کشفشده</span>
          <strong>{status?.backend.models_count ?? '—'}</strong>
        </div>
      </div>
      <p>
        مدلهای رایگان Zen به داخل OpenCode نیاز دارند و یک harness خارجی حتی با کلید
        Console برای آنها HTTP 403 میگیرد. بنابراین XGPT در اینجا فقط وضعیت سرویس را
        نشان میدهد؛ نه کلید OpenCode Zen ذخیره میکند و نه مدلهای رایگان آن را تبلیغ مینماید.
      </p>
    </section>
  );
}

function gatewayTone(state: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (state === 'AVAILABLE') return 'success';
  if (state === 'DEGRADED' || state === 'AUTH_FAILED') return 'danger';
  if (state === 'UNVERIFIED' || state === 'COOLDOWN' || state === 'OPEN') return 'warning';
  return 'neutral';
}

function gatewayHeroTitle(state: string): string {
  const titles: Record<string, string> = {
    AVAILABLE: 'مسیرها آمادهاند',
    NOT_CONFIGURED: 'کلید یا مسیر فعالی ثبت نشده',
    AUTH_FAILED: 'احراز هویت ارائهدهنده ناموفق است',
    DEGRADED: 'برخی مسیرها دچار اختلالاند',
    COOLDOWN: 'مسیرها در دورهٔ خنک سازیاند',
    OPEN: 'قطعکنندهٔ مسیر باز است',
    UNVERIFIED: 'مسیرها کشف شدهاند؛ پاسخ واقعی آزمایش نشده',
  };
  return titles[state] ?? 'وضعیت مسیرها نامشخص است';
}

function GatewayView({
  providers,
  catalog,
  usage,
  gatewayState,
  autoRoute,
  refreshing,
  verifyingRoute,
  diagnostics,
  onRefresh,
  onVerify,
  onProvidersUpdated,
  onCatalogReload,
}: {
  providers: Provider[];
  catalog: ModelRoute[];
  usage: GatewayUsage;
  gatewayState: string;
  autoRoute: import('./api').AutoRouteSnapshot | null;
  refreshing: boolean;
  verifyingRoute: string | null;
  diagnostics: Diagnostic[];
  onRefresh: () => void;
  onVerify: (routeKey: string) => void;
  onProvidersUpdated: (providers: Provider[]) => void;
  onCatalogReload: () => void;
}) {
  const [filter, setFilter] = useState<GatewayFilter>('all');
  const [query, setQuery] = useState('');
  const [live, setLive] = useState<LiveModelsReport | null>(null);
  const [liveBusy, setLiveBusy] = useState(false);
  const [liveError, setLiveError] = useState<string | null>(null);
  const [curatedEnvVars, setCuratedEnvVars] = useState<string[]>([]);
  // 109 discovered routes rendered as 109 full cards made the Models tab feel
  // frozen on a phone. Show the most useful ones first and let the owner ask
  // for more; the filter still searches the whole catalog.
  const [visibleRoutes, setVisibleRoutes] = useState(24);

  const handleTemplatesLoaded = useCallback((templates: ProviderTemplate[]) => {
    setCuratedEnvVars(templates.map((item) => item.env_var));
  }, []);

  const runLive = async () => {
    if (liveBusy) return;
    setLiveBusy(true);
    setLiveError(null);
    try {
      // The button is an explicit user request, so it must not return a cached
      // point-in-time report.
      setLive(await api.liveModels(false, true));
    } catch (error) {
      setLive(null);
      setLiveError(errorText(error));
    } finally {
      setLiveBusy(false);
    }
  };

  const verifiedCount = catalog.filter((route) => route.verified.inference).length;
  const freeCount = catalog.filter((route) => route.is_free).length;
  const responsiveProviders = providers.filter(
    (provider) => provider.state === 'AVAILABLE',
  ).length;
  const stateView = providerState(gatewayState, false);

  const rows = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return catalog.filter((route) => {
      if (needle) {
        const haystack = `${route.name} ${route.model_id} ${route.provider_id}`.toLowerCase();
        if (!haystack.includes(needle)) return false;
      }
      if (filter === 'free') return route.is_free;
      if (filter === 'tools') return route.supports_tools;
      if (filter === 'json') return route.supports_json;
      if (filter === 'vision') return route.input_modalities.includes('image');
      if (filter === 'verified') return route.verified.inference === true;
      if (filter === 'long_context') return route.context_length >= 100_000;
      return true;
    });
  }, [catalog, filter, query]);

  const orderedRows = useMemo(() => {
    const score = (route: ModelRoute) =>
      (route.verified.inference ? 8 : 0) +
      ((route.usage?.successes ?? 0) > 0 ? 4 : 0) +
      (route.state === 'AVAILABLE' ? 2 : 0) +
      (route.is_free ? 1 : 0);
    return [...rows].sort((a, b) => {
      const delta = score(b) - score(a);
      if (delta !== 0) return delta;
      const traffic = (b.usage?.requests ?? 0) - (a.usage?.requests ?? 0);
      if (traffic !== 0) return traffic;
      return a.name.localeCompare(b.name);
    });
  }, [rows]);

  useEffect(() => {
    setVisibleRoutes(24);
  }, [filter, query]);

  const shownRows = orderedRows.slice(0, visibleRoutes);
  const noneVerified = orderedRows.length > 0 && !orderedRows.some((route) => route.verified.inference);

  return (
    <div className="screen-wrap gateway-screen">
      <SectionHeading
        eyebrow="دروازهٔ مدل مرکزی"
        title="مدلها و ارائهدهندگان XGPT"
        description="کشف زندهٔ کاتالوگ، مسیریابی بر پایهٔ قابلیت راستی‌آزمایی‌شده، قطع‌کنندهٔ خطا و جایگزینی خودکار."
        trailing={
          <button
            className="button button-quiet"
            onClick={onRefresh}
            disabled={refreshing}
          >
            {refreshing ? <span className="spinner spinner-small" /> : <Icon name="refresh" size={15} />}
            به‌روزرسانی کاتالوگ
          </button>
        }
      />
      <DiagnosticsPanel issues={diagnostics} />

      <section className={`gateway-hero gateway-${gatewayTone(gatewayState)}`}>
        <div className="gateway-orbit" aria-hidden="true">
          <span className="orbit-ring orbit-ring-a" />
          <span className="orbit-ring orbit-ring-b" />
          <span className="orbit-core">
            <Icon name="activity" size={22} />
          </span>
        </div>
        <div className="gateway-hero-copy">
          <span className="eyebrow">XSMART AutoRoute · وضعیت لحظه‌ای</span>
          <div className="gateway-hero-title">
            <h2>{gatewayHeroTitle(gatewayState)}</h2>
            <StatusBadge label={stateView.label} tone={stateView.tone} />
          </div>
          <p>
            مسیریابی فقط بر اساس شاهد واقعی است: کلید معتبر، پینگ/کاتالوگ موفق، نبود ۴۰۳ احراز هویت، نبود خنک‌سازی، و اولویت با استنتاج واقعی تأییدشدهٔ تازه. هیچ مدل پولی/نامشخص بدون شاهد انتخاب نمی‌شود.
          </p>
          {autoRoute && (
            <div className="gateway-autoroute-note">
              <strong>{autoRoute.ready_count.toLocaleString('fa-IR')}</strong> مسیر آمادهٔ AutoRoute
              {autoRoute.blocked_auth_providers.length > 0 && (
                <span> · مسدودِ احراز هویت: <span dir="ltr">{autoRoute.blocked_auth_providers.join(', ')}</span></span>
              )}
              {autoRoute.cooling_providers.length > 0 && (
                <span> · در خنک‌سازی: <span dir="ltr">{autoRoute.cooling_providers.join(', ')}</span></span>
              )}
            </div>
          )}
        </div>
        <div className="gateway-hero-stats">
          <div><strong>{catalog.length}</strong><span>مسیر کشف‌شده</span></div>
          <div><strong>{freeCount}</strong><span>مدل رایگان</span></div>
          <div><strong>{verifiedCount}</strong><span>راستی‌آزمایی‌شده</span></div>
          <div><strong>{autoRoute?.ready_count ?? responsiveProviders}</strong><span>آمادهٔ AutoRoute</span></div>
        </div>
      </section>

      <nav className="gateway-section-menu" aria-label="منوی بخش مدلها">
        {[
          { id: 'gateway-connect', label: 'اتصالها', meta: `${providers.length} ارائهدهنده` },
          {
            id: 'gateway-live',
            label: 'پینگ زنده',
            meta: live ? `${live.responsive_count} پاسخگو` : 'اجرا نشده',
          },
          { id: 'gateway-catalog', label: 'کاتالوگ', meta: `${catalog.length} مسیر` },
        ].map((item) => (
          <button
            key={item.id}
            type="button"
            className="gateway-section-chip"
            onClick={() =>
              document.getElementById(item.id)?.scrollIntoView({
                behavior: 'smooth',
                block: 'start',
              })
            }
          >
            <strong>{item.label}</strong>
            <span>{item.meta}</span>
          </button>
        ))}
      </nav>

      <div id="gateway-connect" className="gateway-anchor">
        <ProviderSetup
          providers={providers}
          onUpdated={onProvidersUpdated}
          onCatalogReload={onCatalogReload}
          onTemplatesLoaded={handleTemplatesLoaded}
        />
        <ModelCredentials
          providers={providers}
          hiddenEnvVars={curatedEnvVars}
          onUpdated={onProvidersUpdated}
        />
        <OpenCodeBoundaryCard />
      </div>

      <div className="gateway-metrics">
        <div className="metric-card">
          <span className="metric-icon"><Icon name="send" size={16} /></span>
          <div>
            <small>درخواست‌ها</small>
            <strong>{formatCompact(usage.totals.requests)}</strong>
          </div>
        </div>
        <div className="metric-card">
          <span className="metric-icon"><Icon name="check" size={16} /></span>
          <div>
            <small>پاسخ موفق</small>
            <strong>{formatCompact(usage.totals.successes)}</strong>
          </div>
        </div>
        <div className="metric-card">
          <span className="metric-icon metric-icon-warn"><Icon name="alert" size={16} /></span>
          <div>
            <small>خطا و جایگزینی</small>
            <strong>{formatCompact(usage.totals.failures)}</strong>
          </div>
        </div>
        <div className="metric-card">
          <span className="metric-icon"><Icon name="cpu" size={16} /></span>
          <div>
            <small>توکن مصرف‌شده</small>
            <strong>{formatCompact(usage.totals.total_tokens)}</strong>
          </div>
        </div>
      </div>

      <section id="gateway-live" className="panel-card gateway-live">
        <div className="panel-heading">
          <div>
            <span className="eyebrow">دستور /model · تشخیص زنده</span>
            <h2>بهترین مدلهای پاسخگو</h2>
            <p className="gateway-live-note">
              پینگ ۲۰۰ و پاسخ واقعی هر مدل در همان لحظه سنجیده میشود؛ مدلهای پولی و
              بیپاسخ نمایش داده نمیشوند.
            </p>
          </div>
          <button
            className="button button-outline"
            onClick={() => void runLive()}
            disabled={liveBusy}
          >
            {liveBusy ? <span className="spinner spinner-small" /> : <Icon name="activity" size={15} />}
            تشخیص زنده
          </button>
        </div>
        {liveError && <div className="gateway-live-empty">خطا: {liveError}</div>}
        {live && (
          <>
            <LiveModelsList report={live} />
          </>
        )}
      </section>

      <section id="gateway-catalog" className="panel-card gateway-catalog">
        <div className="panel-heading">
          <div>
            <span className="eyebrow">شاهد کاتالوگ و قابلیت</span>
            <h2>مسیرهای مدل</h2>
          </div>
          <div className="gateway-search">
            <Icon name="search" size={14} />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="جست‌وجوی مدل یا ارائه‌دهنده…"
              aria-label="جست‌وجوی مدل"
            />
          </div>
        </div>
        <div className="gateway-filters" role="tablist" aria-label="فیلتر مسیرها">
          {GATEWAY_FILTERS.map((item) => (
            <button
              key={item.id}
              role="tab"
              aria-selected={filter === item.id}
              className={`gateway-filter${filter === item.id ? ' gateway-filter-active' : ''}`}
              onClick={() => setFilter(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
        {noneVerified && (
          <p className="gateway-catalog-note">
            <Icon name="alert" size={13} />
            این {orderedRows.length.toLocaleString('fa-IR')} مسیر فقط از کاتالوگ کشف شده‌اند و هنوز
            پاسخ واقعی نداده‌اند؛ با «تشخیص زنده» یا راستی‌آزمایی هر مسیر تأیید می‌شوند. تا آن
            زمان، هیچ‌کدام «در دسترس» شمرده نمی‌شوند.
          </p>
        )}
        {rows.length === 0 ? (
          <div className="provider-empty">
            <div className="empty-icon"><Icon name="cpu" size={20} /></div>
            <div>
              <strong>مسیری با این فیلتر پیدا نشد</strong>
              <p>کاتالوگ را به‌روزرسانی کنید یا فیلتر را تغییر دهید.</p>
            </div>
          </div>
        ) : (
          <div className="gateway-model-grid">
            {shownRows.map((route) => {
              const status = providerState(route.state, route.catalog_verified);
              const busy = verifyingRoute === route.route_key;
              return (
                <article
                  className={`gateway-model-card${route.is_free ? ' is-free' : ''}${route.verified.inference ? ' is-verified' : ''}`}
                  key={route.route_key}
                >
                  <div className="gateway-model-head">
                    <div>
                      <strong>{route.name}</strong>
                      <code dir="ltr">{route.model_id}</code>
                    </div>
                    <StatusBadge label={status.label} tone={status.tone} />
                  </div>
                  <div className="gateway-model-badges">
                    {route.is_free && (
                      <span className="model-badge model-badge-free">
                        <Icon name="sparkles" size={11} /> رایگان
                      </span>
                    )}
                    {route.verified.inference && (
                      <span className="model-badge model-badge-verified">
                        <Icon name="check" size={11} /> تأیید استنتاج
                      </span>
                    )}
                    {route.supports_tools && <span className="model-badge">ابزار</span>}
                    {route.supports_json && <span className="model-badge">JSON</span>}
                    {route.input_modalities.includes('image') && <span className="model-badge">بینایی</span>}
                    {route.supports_reasoning && <span className="model-badge">استدلال</span>}
                    {route.context_length >= 100_000 && (
                      <span className="model-badge">
                        زمینهٔ {formatCompact(route.context_length)}
                      </span>
                    )}
                  </div>
                  <dl className="gateway-model-meta">
                    <div>
                      <dt>ارائه‌دهنده</dt>
                      <dd dir="ltr">{route.provider_id}</dd>
                    </div>
                    <div>
                      <dt>میانگین تأخیر</dt>
                      <dd>{formatLatency(route.usage?.average_latency_ms ?? 0)}</dd>
                    </div>
                    <div>
                      <dt>درخواست</dt>
                      <dd>{formatCompact(route.usage?.requests ?? 0)}</dd>
                    </div>
                    <div>
                      <dt>آخرین بررسی</dt>
                      <dd title={formatDate(route.last_checked_at)}>
                        {formatAge(route.last_checked_at)}
                      </dd>
                    </div>
                  </dl>
                  {route.circuit.state !== 'CLOSED' && (
                    <div className={`gateway-circuit gateway-circuit-${route.circuit.state.toLowerCase()}`}>
                      <Icon name="alert" size={13} />
                      قطع‌کننده: {route.circuit.state}
                      {route.circuit.cooldown_remaining_seconds > 0
                        ? ` · ${Math.ceil(route.circuit.cooldown_remaining_seconds)}s`
                        : ''}
                    </div>
                  )}
                  {route.may_train_on_prompts && (
                    <div className="gateway-privacy-flag">
                      <Icon name="shield" size={13} />
                      ممکن است اعلان‌ها برای بهبود سرویس بالادستی ثبت شوند؛ دادهٔ حساس ارسال نکنید.
                    </div>
                  )}
                  {route.failure_reason && (
                    <div className="provider-failure">
                      <Icon name="alert" size={13} />
                      {shorten(route.failure_reason, 180)}
                    </div>
                  )}
                  <button
                    className="button button-quiet gateway-verify"
                    onClick={() => onVerify(route.route_key)}
                    disabled={busy}
                  >
                    {busy ? (
                      <span className="spinner spinner-small" />
                    ) : (
                      <Icon name="shieldCheck" size={14} />
                    )}
                    {route.verified.inference ? 'راستی‌آزمایی دوباره' : 'راستی‌آزمایی استنتاج'}
                  </button>
                </article>
              );
            })}
          </div>
        )}
        {shownRows.length < orderedRows.length && (
          <div className="gateway-catalog-more">
            <span>
              نمایش {shownRows.length.toLocaleString('fa-IR')} از{' '}
              {orderedRows.length.toLocaleString('fa-IR')} مسیر — مرتب‌شده بر اساس شاهد واقعی
            </span>
            <button
              className="button button-quiet"
              onClick={() => setVisibleRoutes((current) => current + 36)}
            >
              <Icon name="chevron" size={14} />
              نمایش مسیرهای بیشتر
            </button>
          </div>
        )}
        <div className="provider-hint">
          <Icon name="lock" size={16} />
          <span>
            کلیدها فقط در محیط Runtime می‌مانند. متن ارسالی به مدل‌های آزاد پیش از خروج،
            از نظر رازهای محیطی پاک‌سازی می‌شود.
          </span>
        </div>
      </section>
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
}: {
  providers: Provider[];
  system: Record<string, unknown> | null;
  authExpires: string | null;
  verifyingId: string | null;
  onVerify: (provider: Provider) => void;
  onLogout: () => void;
  onNotice: (notice: Notice) => void;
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
              <p>
                {providers.filter((provider) => provider.state === 'AVAILABLE').length} از{' '}
                {providers.length} مسیر با پاسخ واقعی تأیید شده است
              </p>
            </div>
            <StatusBadge
              label={providerState(String(modelRouter.state ?? ''), false).label}
              tone={providerState(String(modelRouter.state ?? ''), false).tone}
            />
          </div>
          {providers.length > 0 &&
            providers.every((provider) => provider.state !== 'AVAILABLE') && (
              <p className="settings-note settings-note-alert">
                هیچ مسیری پاسخ واقعی نداده است؛ وضعیت «در دسترس» فقط با یک درخواست موفق
                تازه تأیید می‌شود. اگر همهٔ مسیرها خطای ۴۰۳ یا ۴۲۹ می‌دهند، مشکل شبکه یا
                سهمیهٔ حساب است، نه پیکربندی XGPT.
              </p>
            )}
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
                      <small title={formatDate(provider.last_checked_at)}>
                        آخرین بررسی: {formatAge(provider.last_checked_at)}
                      </small>
                      <small title={formatDate(provider.last_successful_request_at)}>
                        پاسخ موفق: {formatAge(provider.last_successful_request_at)}
                      </small>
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
            عملیات شبکه فقط از Runtime انجام می‌شود. رازهای API در UI، گزارش رویداد یا پاسخ API برگردانده نمی‌شوند.
          </span>
        </div>
      </section>
      <MemoryPanel onNotice={onNotice} />
      <section className="panel-card privacy-panel">
        <div className="panel-heading">
          <div>
            <span className="eyebrow">حریم خصوصی</span>
            <h2>داده و نگهداری</h2>
          </div>
          <Icon name="shield" size={18} />
        </div>
        <div className="privacy-grid">
          <div>
            <strong>
              <Icon name="memory" size={15} />
              گفت‌وگوها
            </strong>
            <p>در SQLite محلی ذخیره می‌شوند؛ از دکمهٔ حذف ماموریت می‌توانید تاریخچه را پاک کنید.</p>
          </div>
          <div>
            <strong>
              <Icon name="eye" size={15} />
              حافظه
            </strong>
            <p>فقط با ذخیرهٔ صریح شما ثبت می‌شود و برای هر درخواست جداگانه می‌توانید استفاده از آن را خاموش کنید.</p>
          </div>
          <div>
            <strong>
              <Icon name="lock" size={15} />
              آفلاین
            </strong>
            <p>Service Worker فقط پوسته و دارایی عمومی را نگه می‌دارد؛ API و پاسخ خصوصی cache نمی‌شوند.</p>
          </div>
        </div>
      </section>
      <div className="settings-footer">
        XGPT OS · پیاده‌سازی تازه بر پایهٔ قرارداد محصول · نسخهٔ{' '}
        {String(system?.version ?? 'نامشخص')}
      </div>
    </div>
  );
}

function MemoryPanel({ onNotice }: { onNotice: (notice: Notice) => void }) {
  const [items, setItems] = useState<MemoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [category, setCategory] = useState<MemoryItem['category']>('note');
  const [pendingDelete, setPendingDelete] = useState<MemoryItem | null>(null);

  const refresh = useCallback(async () => {
    try {
      const response = await api.memories();
      setItems(response.items);
    } catch (error) {
      onNotice({
        title: 'حافظه بارگذاری نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setLoading(false);
    }
  }, [onNotice]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => onMemoryChanged(() => void refresh()), [refresh]);

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!title.trim() || !content.trim() || saving) return;
    setSaving(true);
    try {
      const response = await api.saveMemory({
        category,
        title: title.trim(),
        content: content.trim(),
        tags: [],
      });
      setItems((current) => [response.item, ...current]);
      setTitle('');
      setContent('');
      onNotice({
        title: 'حافظه ذخیره شد',
        message: 'فقط برای درخواست‌هایی استفاده می‌شود که گزینهٔ حافظه را روشن کنید.',
        tone: 'success',
      });
    } catch (error) {
      onNotice({
        title: 'ذخیره انجام نشد',
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setSaving(false);
    }
  };

  const remove = async (item: MemoryItem) => {
    setPendingDelete(null);
    try {
      await api.deleteMemory(item.id);
      setItems((current) =>
        current.filter((entry) => entry.id !== item.id)
      );
      onNotice({
        title: 'حافظه حذف شد',
        message: 'مورد از پایگاه دادهٔ محلی پاک شد.',
        tone: 'success',
      });
    } catch (error) {
      onNotice({
        title: 'حذف انجام نشد',
        message: errorText(error),
        tone: 'danger',
      });
    }
  };

  return (
    <section className="panel-card memory-panel">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">حافظهٔ پایدار</span>
          <h2>مواردی که خودتان ذخیره کرده‌اید</h2>
        </div>
        <span className="count-chip">
          <Icon name="memory" size={14} />
          {items.length}
        </span>
      </div>
      <div className="memory-panel-layout">
        <form className="memory-form" onSubmit={(event) => void save(event)}>
          <label htmlFor="memory-category">دسته</label>
          <select
            id="memory-category"
            value={category}
            onChange={(event) =>
              setCategory(event.target.value as MemoryItem['category'])
            }
          >
            <option value="note">یادداشت</option>
            <option value="preference">ترجیح</option>
            <option value="project">پروژه</option>
            <option value="workflow">روال‌کار</option>
            <option value="failure">تجربهٔ ناموفق</option>
          </select>
          <label htmlFor="memory-title">عنوان</label>
          <input
            id="memory-title"
            className="text-input"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            maxLength={160}
            placeholder="مثلاً پاسخ کوتاه"
          />
          <label htmlFor="memory-content">محتوا</label>
          <textarea
            id="memory-content"
            className="memory-textarea"
            value={content}
            onChange={(event) => setContent(event.target.value)}
            maxLength={12_000}
            rows={3}
            placeholder="اطلاعاتی که می‌خواهید در درخواست‌های منتخب استفاده شود…"
          />
          <button
            className="button button-primary"
            type="submit"
            disabled={!title.trim() || !content.trim() || saving}
          >
            {saving ? (
              <span className="spinner spinner-small" />
            ) : (
              <>
                <Icon name="plus" size={16} />
                ذخیرهٔ صریح
              </>
            )}
          </button>
          <p>ذخیره‌شده در SQLite محلی؛ هیچ موردی بدون این فرم افزوده نمی‌شود.</p>
        </form>
        <div className="memory-list-wrap">
          <div className="memory-list-heading">
            <strong>ذخیره‌شده‌ها</strong>
            {!loading && <span>{items.length} مورد</span>}
          </div>
          {loading ? (
            <div className="memory-loading">
              <span className="spinner spinner-small" />
              در حال بارگذاری
            </div>
          ) : items.length === 0 ? (
            <div className="memory-empty">
              <Icon name="memory" size={21} />
              <span>حافظه خالی است</span>
            </div>
          ) : (
            <div className="memory-list">
              {items.map((item) => (
                <article className="memory-item" key={item.id}>
                  <div className="memory-item-top">
                    <span className="memory-category">
                      {item.category}
                    </span>
                    <button
                      className="icon-button delete-memory"
                      onClick={() => setPendingDelete(item)}
                      aria-label={`حذف حافظه ${item.title}`}
                    >
                      <Icon name="trash" size={15} />
                    </button>
                  </div>
                  <strong>{item.title}</strong>
                  <p dir="auto">{item.content}</p>
                  <small>{formatDate(item.updated_at)}</small>
                </article>
              ))}
            </div>
          )}
        </div>
      </div>

      <Sheet
        open={pendingDelete !== null}
        onClose={() => setPendingDelete(null)}
        eyebrow="حذف حافظه"
        title="این مورد حذف شود؟"
        description="این حافظه از پایگاه دادهٔ محلی پاک می‌شود و دیگر در درخواست‌ها استفاده نخواهد شد."
        tone="danger"
        footer={
          <>
            <button type="button" className="button button-quiet" onClick={() => setPendingDelete(null)}>
              انصراف
            </button>
            <button
              type="button"
              className="button button-danger-quiet"
              onClick={() => {
                if (pendingDelete) void remove(pendingDelete);
              }}
            >
              <Icon name="trash" size={15} /> حذف قطعی
            </button>
          </>
        }
      >
        {pendingDelete && (
          <div className="tool-confirm-block">
            <strong>{pendingDelete.title}</strong>
            <p dir="auto">{shorten(pendingDelete.content, 160)}</p>
          </div>
        )}
      </Sheet>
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

function SidebarMissions({
  missions,
  activeMissionId,
  onSelect,
  onNewMission,
  onViewAll,
}: {
  missions: Mission[];
  activeMissionId: string | null;
  onSelect: (mission: Mission) => void;
  onNewMission: () => void;
  onViewAll: () => void;
}) {
  const recent = missions.slice(0, 6);
  return (
    <div className="sidebar-sessions">
      <div className="sidebar-sessions-head">
        <span className="sidebar-sessions-label">ماموریت‌ها</span>
        {missions.length > 0 && (
          <span className="sidebar-sessions-head-right">
            <span className="nav-count">{Math.min(missions.length, 99)}</span>
          </span>
        )}
      </div>
      <div className="sidebar-sessions-list">
        {recent.length === 0 ? (
          <div className="sidebar-sessions-empty">
            <Icon name="clock" size={15} />
            <span>هنوز ماموریتی ندارید</span>
          </div>
        ) : (
          recent.map((mission) => {
            const status = missionState(mission.status);
            return (
              <button
                key={mission.id}
                type="button"
                className={`sidebar-mission-item${
                  mission.id === activeMissionId
                    ? ' sidebar-mission-active'
                    : ''
                }`}
                onClick={() => onSelect(mission)}
                title={mission.title || mission.intent}
              >
                <span className={`mini-state mini-state-${status.tone}`} />
                <span className="sidebar-mission-body">
                  <strong>
                    {shorten(mission.title || mission.intent, 34)}
                  </strong>
                  <small>{formatDate(mission.updated_at)}</small>
                </span>
              </button>
            );
          })
        )}
      </div>
      <div className="sidebar-sessions-foot">
        <button
          type="button"
          className="sidebar-new-mission"
          onClick={onNewMission}
        >
          <Icon name="plus" size={14} />
          <span>جدید</span>
        </button>
        {missions.length > recent.length && (
          <button
            type="button"
            className="sidebar-view-all"
            onClick={onViewAll}
          >
            <span>مشاهدهٔ همه</span>
            <Icon name="chevron" size={14} />
          </button>
        )}
      </div>
    </div>
  );
}

function MobileSidebarDrawer({
  open,
  onClose,
  section,
  onNavigate,
  missions,
  activeMissionId,
  onSelectMission,
  onNewMission,
  health,
  version,
  runtimeMeta,
}: {
  open: boolean;
  onClose: () => void;
  section: View;
  onNavigate: (section: View) => void;
  missions: Mission[];
  activeMissionId: string | null;
  onSelectMission: (mission: Mission) => void;
  onNewMission: () => void;
  health: RuntimeHealth | null;
  version: string;
  runtimeMeta?: string;
}) {
  const [query, setQuery] = useState('');
  if (!open) return null;
  const needle = query.trim();
  return (
    <div
      className="mobile-drawer-wrap"
      role="dialog"
      aria-modal="true"
      aria-label="منوی ناوبری"
    >
      <button
        type="button"
        className="mobile-drawer-backdrop"
        onClick={onClose}
        aria-label="بستن منو"
      />
      <div className="mobile-drawer">
        <div className="mobile-drawer-head">
          <BrandMark />
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label="بستن منو"
          >
            <Icon name="close" size={18} />
          </button>
        </div>
        <label className="drawer-search">
          <Icon name="search" size={16} />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="جستجوی بخش…"
            aria-label="جستجوی بخش"
          />
        </label>
        <nav className="mobile-drawer-nav">
          {NAV_GROUPS.map((group) => {
            const items = group.ids
              .map((id) => NAV_ITEMS.find((entry) => entry.id === id))
              .filter((entry): entry is NonNullable<typeof entry> => Boolean(entry))
              .filter((entry) => !needle || entry.label.includes(needle));
            if (items.length === 0) return null;
            return (
              <div className="drawer-nav-group" key={group.label}>
                <div className="sidebar-section-label">{group.label}</div>
                {items.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className={`mobile-drawer-nav-item${
                      section === item.id ? ' mobile-drawer-nav-active' : ''
                    }`}
                    onClick={() => {
                      onNavigate(item.id);
                      onClose();
                    }}
                    aria-current={section === item.id ? 'page' : undefined}
                  >
                    <span className="nav-icon">
                      <Icon name={item.icon} size={19} />
                    </span>
                    <span>{item.label}</span>
                    {item.id === 'missions' && missions.length > 0 && (
                      <span className="nav-count">{Math.min(missions.length, 99)}</span>
                    )}
                  </button>
                ))}
              </div>
            );
          })}
        </nav>
        <SidebarMissions
          missions={missions}
          activeMissionId={activeMissionId}
          onSelect={(mission) => {
            onSelectMission(mission);
            onClose();
          }}
          onNewMission={() => {
            onNewMission();
            onClose();
          }}
          onViewAll={() => {
            onNavigate('missions');
            onClose();
          }}
        />
        <div className="sidebar-bottom mobile-drawer-bottom">
          <div className="sidebar-runtime-card">
            <span className="runtime-card-symbol">
              <Icon name="server" size={17} />
            </span>
            <div>
              <strong>هستهٔ محلی</strong>
              <small>
                {health?.status === 'ok'
                  ? runtimeMeta
                    ? `API پاسخ می‌دهد · ${runtimeMeta}`
                    : 'API پاسخ می‌دهد'
                  : 'وضعیت نامشخص'}
              </small>
            </div>
            <span
              className={`sidebar-runtime-dot${
                health?.status === 'ok' ? ' dot-good' : ''
              }`}
            />
          </div>
          <div className="sidebar-version">XGPT OS · {version}</div>
        </div>
      </div>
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

function takeHandoffToken(): string | null {
  if (!window.location.hash) return null;
  const params = new URLSearchParams(window.location.hash.slice(1));
  const token = params.get('handoff');
  if (!token) return null;
  // Remove the single-use secret from the address bar & history immediately.
  window.history.replaceState(null, '', window.location.pathname + window.location.search);
  return token;
}

export default function App() {
  const [section, setSection] = useState<View>('assistant');
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [approvingMission, setApprovingMission] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<Mission | null>(null);
  const [actionPrompt, setActionPrompt] = useState<ActionPrompt | null>(null);
  const [approvalPrompt, setApprovalPrompt] = useState<ApprovalPrompt | null>(null);
  const [clipboardText, setClipboardText] = useState('XGPT OS');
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
  const [catalog, setCatalog] = useState<ModelRoute[]>([]);
  const [gatewayUsage, setGatewayUsage] = useState<GatewayUsage>({
    totals: { requests: 0, successes: 0, failures: 0, total_tokens: 0 },
    routes: [],
  });
  const [gatewayState, setGatewayState] = useState('NOT_CONFIGURED');
  const [autoRoute, setAutoRoute] = useState<import('./api').AutoRouteSnapshot | null>(null);
  const [refreshingGateway, setRefreshingGateway] = useState(false);
  const [verifyingRoute, setVerifyingRoute] = useState<string | null>(null);
  const [capabilities, setCapabilities] = useState<Capability[]>([]);
  const [assistantCapabilities, setAssistantCapabilities] = useState<AssistantCapability[]>([]);
  const [assistantInspection, setAssistantInspection] = useState<AssistantInspection | null>(null);
  const [assistantInspecting, setAssistantInspecting] = useState(false);
  const [registeredActions, setRegisteredActions] = useState<RegisteredAction[]>([]);
  const [permissionStatus, setPermissionStatus] = useState<PermissionCenterStatus | null>(null);
  const [permissionBusy, setPermissionBusy] = useState<string | null>(null);
  const [checkingAll, setCheckingAll] = useState(false);
  const [executingAction, setExecutingAction] = useState<string | null>(null);
  const [missions, setMissions] = useState<Mission[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [conversationManagerOpen, setConversationManagerOpen] = useState(false);
  const [activeMissionId, setActiveMissionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [missionEvents, setMissionEvents] = useState<MissionEvent[]>([]);
  const [liveText, setLiveText] = useState('');
  const liveBufferRef = useRef('');
  const liveTimerRef = useRef<number | null>(null);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [input, setInput] = useState('');
  const [mode, setMode] = useState<'assistant' | 'plan'>('assistant');
  const [useMemory, setUseMemory] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [checkingId, setCheckingId] = useState<string | null>(null);
  const [remediatingId, setRemediatingId] = useState<string | null>(null);
  const autoCapabilityChecked = useRef(false);
  const [capabilityDetails, setCapabilityDetails] = useState<
    Record<string, Record<string, unknown> | null>
  >({});
  const [verifyingId, setVerifyingId] = useState<string | null>(null);
  const [listening, setListening] = useState(false);
  const [voiceOutputAccepted, setVoiceOutputAccepted] = useState(false);
  const [voicePrompt, setVoicePrompt] = useState<
    | { kind: 'input' }
    | { kind: 'output'; text: string; language: string }
    | null
  >(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [newChatKey, setNewChatKey] = useState(0);
  const [keyboardOpen, setKeyboardOpen] = useState(false);
  const [approvalDismissed, setApprovalDismissed] = useState(false);
  const [approvingTool, setApprovingTool] = useState(false);
  const approvalBusyRef = useRef(false);
  const [streamRetry, setStreamRetry] = useState(0);
  const streamErrorsRef = useRef(0);
  const streamRetryTimerRef = useRef<number | null>(null);
  const streamMissionRef = useRef<string | null>(null);
  const eventCursorRef = useRef(0);
  const eventCursorMissionRef = useRef<string | null>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);

  const activeMission = useMemo(
    () => missions.find((mission) => mission.id === activeMissionId) ?? null,
    [missions, activeMissionId]
  );

  const refreshConversationMessages = useCallback(
    async (targetId?: string | null) => {
      const target = targetId ?? conversationId;
      if (!target) return;
      try {
        const response = await api.conversationMessages(target);
        setMessages(response.messages);
      } catch {
        // Missing or expired sessions are handled centrally by the API layer.
      }
    },
    [conversationId]
  );

  const hydrateMissionEvents = useCallback(async (missionId: string) => {
    try {
      const { events } = await api.missionEventHistory(missionId);
      eventCursorRef.current = events.reduce(
        (max, event) => Math.max(max, Number(event.id) || 0),
        0,
      );
      eventCursorMissionRef.current = missionId;
      setMissionEvents((current) => {
        const merged = new Map<number, MissionEvent>();
        for (const event of current) {
          if (event.mission_id === missionId) merged.set(event.id, event);
        }
        for (const event of events) {
          // Deltas are streaming text, not milestones: replaying them would
          // flood the event list with repeated "دریافت پاسخ" rows.
          if (event.event_type === 'assistant_delta') continue;
          merged.set(event.id, event);
        }
        return [...merged.values()].sort((a, b) => a.id - b.id).slice(-40);
      });
    } catch {
      // Keep whatever the live stream already delivered.
    }
  }, []);

  const syncMission = useCallback(async (missionId: string) => {
    try {
      const { mission } = await api.mission(missionId);
      setMissions((current) =>
        current.some((item) => item.id === missionId)
          ? current.map((item) => (item.id === missionId ? mission : item))
          : [mission, ...current],
      );
      return mission;
    } catch {
      return null;
    }
  }, []);

  const circuitState = useMemo(() => {
    const open = providers.find(
      (provider) => provider.circuit?.state === 'OPEN'
    );
    return open?.circuit?.state ?? null;
  }, [providers]);

  const unreadActiveCount = useMemo(
    () =>
      missions.filter(
        (mission) => !TERMINAL_MISSION_STATES.has(mission.status)
      ).length,
    [missions]
  );

  const runtimeMeta = useMemo(() => {
    const runtime = (system?.runtime ?? {}) as Record<string, unknown>;
    const mode = String(runtime.mode ?? '');
    const pid = typeof runtime.pid === 'number' ? runtime.pid : null;
    const uptime =
      typeof runtime.uptime_seconds === 'number' ? runtime.uptime_seconds : null;
    const parts = [
      mode ? runtimeModeLabel(mode) : '',
      pid ? `PID ${pid}` : '',
      uptime !== null ? formatUptime(uptime) : '',
    ].filter(Boolean);
    return parts.join(' · ');
  }, [system]);

  const startNewMission = useCallback(async () => {
    setSection('assistant');
    setNewChatKey((key) => key + 1);
    if (!authenticated) return;
    try {
      const { conversation } = await api.createConversation();
      setConversationId(conversation.id);
      setActiveMissionId(null);
      setMessages([]);
      setMissionEvents([]);
      setLiveText('');
      setNotice({
        title: 'گفتگوی تازه',
        message: 'تاریخچهٔ گفتگوی قبل حفظ شد و گفتگوی جدید در Core ایجاد گردید.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'گفتگوی تازه ایجاد نشد',
        message: errorText(error),
        tone: 'warning',
      });
    }
  }, [authenticated]);

  const shellEnabled = useMemo(() => {
    if (!system) return null;
    const gateway = (system.execution_gateway ?? {}) as {
      shell_exec?: { enabled?: boolean };
    };
    return gateway.shell_exec?.enabled ?? false;
  }, [system]);

  const pendingApproval = useMemo<InChatApproval | null>(
    () => deriveInChatApproval(activeMission, missionEvents, registeredActions),
    [activeMission, missionEvents, registeredActions],
  );

  const displayedApproval =
    pendingApproval && !approvalDismissed ? pendingApproval : null;

  useEffect(() => {
    setApprovalDismissed(false);
  }, [activeMission?.id]);

  useEffect(() => {
    if (!activeMissionId || activeMission?.status !== 'awaiting_review') return;
    void hydrateMissionEvents(activeMissionId);
  }, [activeMissionId, activeMission?.status, hydrateMissionEvents]);

  const approvalErrorText = (error: unknown): string => {
    if (error instanceof ApiError && error.code) {
      return `${error.code}: ${error.message}`;
    }
    return errorText(error);
  };

  const approvePendingTool = async () => {
    if (!activeMission || approvalBusyRef.current) return;
    const approvalId = displayedApproval?.approvalId ?? null;
    const memoryKind = displayedApproval
      ? memoryProposalKind(displayedApproval.actionId)
      : null;
    approvalBusyRef.current = true;
    setApprovingTool(true);
    try {
      const result = await api.approveToolMission(activeMission.id, approvalId);
      setApprovalDismissed(true);
      setMissions((current) =>
        current.map((item) => (item.id === result.mission.id ? result.mission : item)),
      );
      void hydrateMissionEvents(result.mission.id);
      if (memoryKind) {
        announceMemoryChanged();
        const notice = memoryApprovalNotice(memoryKind);
        setNotice(
          result.already_applied
            ? {
                title: 'قبلاً تأیید شده است',
                message: 'این تأیید پیشتر اجرا شده بود؛ حافظه دوباره تغییر نکرد.',
                tone: 'success',
              }
            : { ...notice, tone: 'success' },
        );
      } else {
        setNotice({
          title: result.already_applied ? 'قبلاً تأیید شده است' : 'دستور اجرا شد',
          message: result.already_applied
            ? 'این تأیید پیشتر اجرا شده بود؛ اقدام دوباره‌ای نشد.'
            : 'ماموریت پس از تأیید ادامه می‌یابد.',
          tone: 'success',
        });
      }
      void refreshConversationMessages();
    } catch (error) {
      void syncMission(activeMission.id);
      void hydrateMissionEvents(activeMission.id);
      setNotice({
        title: 'تأیید انجام نشد',
        message: approvalErrorText(error),
        tone: 'warning',
      });
    } finally {
      approvalBusyRef.current = false;
      setApprovingTool(false);
    }
  };

  const denyPendingTool = async () => {
    if (!activeMission || approvalBusyRef.current) return;
    const approvalId = displayedApproval?.approvalId ?? null;
    const memoryKind = displayedApproval
      ? memoryProposalKind(displayedApproval.actionId)
      : null;
    approvalBusyRef.current = true;
    setApprovingTool(true);
    try {
      const result = await api.denyToolMission(activeMission.id, approvalId);
      setApprovalDismissed(true);
      setMissions((current) =>
        current.map((item) => (item.id === result.mission.id ? result.mission : item)),
      );
      void hydrateMissionEvents(result.mission.id);
      if (memoryKind) {
        setNotice({
          title: result.already_denied ? 'قبلاً رد شده است' : 'پیشنهاد حافظه رد شد',
          message: result.already_denied
            ? 'این پیشنهاد پیشتر رد شده بود.'
            : 'هیچ تغییری در حافظه اعمال نشد.',
          tone: 'success',
        });
      } else {
        setNotice({
          title: result.already_denied ? 'قبلاً رد شده است' : 'درخواست رد شد',
          message: 'دستوری اجرا نشد و ماموریت متوقف گردید.',
          tone: 'success',
        });
      }
      void refreshMissions();
    } catch (error) {
      void syncMission(activeMission.id);
      void hydrateMissionEvents(activeMission.id);
      setNotice({
        title: 'رد کردن انجام نشد',
        message: approvalErrorText(error),
        tone: 'warning',
      });
    } finally {
      approvalBusyRef.current = false;
      setApprovingTool(false);
    }
  };

  useEffect(() => {
    const refreshOnReturn = () => {
      if (document.visibilityState !== 'visible' || !activeMissionId) return;
      void syncMission(activeMissionId);
      void hydrateMissionEvents(activeMissionId);
    };
    document.addEventListener('visibilitychange', refreshOnReturn);
    return () => document.removeEventListener('visibilitychange', refreshOnReturn);
  }, [activeMissionId, hydrateMissionEvents, syncMission]);

  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport || typeof viewport.addEventListener !== 'function') return;
    const update = () =>
      setKeyboardOpen(viewport.height < window.innerHeight - 40);
    update();
    viewport.addEventListener('resize', update);
    return () => viewport.removeEventListener('resize', update);
  }, []);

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

  const diagnostics = useMemo(
    () =>
      collectDiagnostics({
        section: section as DiagnosticSection,
        healthStatus: health?.status ?? 'unknown',
        authenticated,
        missionsCount: missions.length,
        unreadActiveCount,
        providerCount: providers.length,
        catalogCount: catalog.length,
        circuitState,
        shellEnabled,
        refreshHealth,
      }),
    [
      section,
      health?.status,
      authenticated,
      missions.length,
      unreadActiveCount,
      providers.length,
      catalog.length,
      circuitState,
      shellEnabled,
      refreshHealth,
    ]
  );

  const refreshMissions = useCallback(async () => {
    if (!authenticated) return;
    try {
      const response = await api.missions();
      setMissions((current) => {
        const next = response.missions;
        const unchanged =
          current.length === next.length &&
          current.every(
            (mission, index) =>
              mission.id === next[index].id &&
              mission.status === next[index].status &&
              mission.updated_at === next[index].updated_at &&
              mission.failure_reason === next[index].failure_reason
          );
        return unchanged ? current : next;
      });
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
    const [
      systemResult,
      projectResult,
      modelResult,
      capabilityResult,
      assistantCapabilityResult,
      actionsResult,
      permissionsResult,
    ] = await Promise.allSettled([
      api.system(),
      api.project(),
      api.models(),
      api.capabilities(),
      api.assistantCapabilityModel(),
      api.actions(),
      api.permissions(),
    ]);
    if (systemResult.status === 'fulfilled') setSystem(systemResult.value);
    if (projectResult.status === 'fulfilled') setProject(projectResult.value);
    if (modelResult.status === 'fulfilled') {
      setProviders(modelResult.value.models);
      setCatalog(modelResult.value.catalog ?? []);
      setGatewayUsage(
        modelResult.value.usage ?? {
          totals: { requests: 0, successes: 0, failures: 0, total_tokens: 0 },
          routes: [],
        }
      );
      setGatewayState(modelResult.value.state);
      setAutoRoute(modelResult.value.autoroute ?? null);
    }
    if (capabilityResult.status === 'fulfilled')
      setCapabilities(capabilityResult.value.capabilities);
    if (assistantCapabilityResult.status === 'fulfilled')
      setAssistantCapabilities(assistantCapabilityResult.value.capabilities);
    if (actionsResult.status === 'fulfilled')
      setRegisteredActions(actionsResult.value.actions);
    if (permissionsResult.status === 'fulfilled')
      setPermissionStatus(permissionsResult.value);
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

  const inspectWithAssistant = useCallback(async () => {
    if (assistantInspecting) return;
    setAssistantInspecting(true);
    try {
      const result = await api.assistantInspect();
      setAssistantInspection(result);
      setNotice({
        title: result.verified ? 'بررسی دستگاه تأیید شد' : 'بررسی دستگاه ناقص بود',
        message: result.verified
          ? `${result.checked.length} کاوشگر فقطخواندنی پاسخ دادند و گزارش بر اساس شواهد Core تهیه شد.`
          : 'برخی کاوشگرها شواهد کافی ندادند؛ جزئیات در گزارش آمده است.',
        tone: result.verified ? 'success' : 'warning',
      });
    } catch (error) {
      setNotice({
        title: 'بررسی دستگاه انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setAssistantInspecting(false);
    }
  }, [assistantInspecting]);

  useEffect(() => {
    let mounted = true;
    const boot = async () => {
      const handoffToken = takeHandoffToken();
      let handoffResult: { authenticated: boolean; expires_at: string } | null = null;
      let handoffError: unknown = null;
      if (handoffToken) {
        try {
          handoffResult = await api.handoff(handoffToken);
        } catch (error) {
          handoffError = error;
        }
      }
      const [healthResult, authResult] = await Promise.allSettled([
        api.health(),
        handoffResult ? Promise.resolve(handoffResult) : api.authStatus(),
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
      if (handoffResult) {
        setNotice({
          title: 'ورود خودکار انجام شد',
          message: 'داشبورد بدون کد و بدون ورود دستی باز شد.',
          tone: 'success',
        });
      } else if (handoffError) {
        setNotice({
          title: 'ورود خودکار انجام نشد',
          message: errorText(handoffError),
          tone: 'warning',
        });
      }
      setBooting(false);
    };
    void boot();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      void refreshHealth();
    }, 30_000);
    const sessionExpired = () => {
      setAuthenticated(false);
      setAuthExpires(null);
      setConversationId(null);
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
          'brain',
          'engineering',
          'terminal',
          'tools',
          'system',
          'project',
          'gateway',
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
      if (document.visibilityState === 'hidden') return;
      void loadCore();
    }, 60_000);
    const missionTimer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      void refreshMissions();
    }, 8_000);
    return () => {
      window.clearInterval(coreTimer);
      window.clearInterval(missionTimer);
    };
  }, [authenticated, loadCore, refreshMissions]);

  useEffect(() => {
    if (!authenticated) {
      setConversationId(null);
      return;
    }
    let current = true;
    void api
      .currentConversation()
      .then(({ conversation, messages: history }) => {
        if (!current) return;
        setConversationId(conversation.id);
        setMessages(history);
        setActiveMissionId(null);
      })
      .catch((error: unknown) => {
        if (current && !(error instanceof ApiError && error.status === 401)) {
          setNotice({
            title: 'گفتگو بارگذاری نشد',
            message: errorText(error),
            tone: 'warning',
          });
        }
      });
    return () => {
      current = false;
    };
  }, [authenticated]);

  useEffect(() => {
    if (activeMissionId && !missions.some((mission) => mission.id === activeMissionId)) {
      setActiveMissionId(null);
    }
  }, [missions, activeMissionId]);

  useEffect(() => {
    if (!authenticated || !conversationId) {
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
      .conversationMessages(conversationId)
      .then((response) => {
        if (current) setMessages(response.messages);
      })
      .catch((error: unknown) => {
        if (current && !(error instanceof ApiError && error.status === 401)) {
          setNotice({
            title: 'گفتگو بارگذاری نشد',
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
  }, [authenticated, conversationId]);

  const missionStreamId = activeMission?.id;
  const missionStreamStatus = activeMission?.status;

  useEffect(() => {
    if (
      !authenticated ||
      !missionStreamId ||
      !missionStreamStatus ||
      TERMINAL_MISSION_STATES.has(missionStreamStatus)
    )
      return;
    const missionId = missionStreamId;
    if (streamMissionRef.current !== missionId) {
      streamMissionRef.current = missionId;
      streamErrorsRef.current = 0;
    }
    if (eventCursorMissionRef.current !== missionId) {
      eventCursorMissionRef.current = missionId;
      eventCursorRef.current = 0;
    }
    const source = createMissionEventSource(missionId, eventCursorRef.current);
    const flushLive = () => {
      if (liveTimerRef.current !== null) {
        window.clearTimeout(liveTimerRef.current);
        liveTimerRef.current = null;
      }
      const chunk = liveBufferRef.current;
      if (!chunk) return;
      liveBufferRef.current = '';
      setLiveText((current) => current + chunk);
    };
    const queueLive = (text: string) => {
      liveBufferRef.current += text;
      if (liveTimerRef.current !== null) return;
      liveTimerRef.current = window.setTimeout(() => {
        liveTimerRef.current = null;
        flushLive();
      }, 80);
    };
    const refreshMission = () => {
      void api
        .mission(missionId)
        .then(({ mission }) => {
          setMissions((current) =>
            current.some((item) => item.id === missionId)
              ? current.map((item) => (item.id === missionId ? mission : item))
              : [mission, ...current]
          );
        })
        .catch(() => undefined);
    };
    const eventNames = [
      'request_received',
      'intent_classified',
      'intent_recognized',
      'memory_retrieved',
      'assistant_delta',
      'autopilot_started',
      'autopilot_awaiting_approval',
      'mission_awaiting_approval',
      'mission_denied',
      'mission_needs_tool_execution',
      'mission_finalized_from_tool_evidence',
      'tool_call',
      'tool_result',
      'tool_execution_failed',
      'approval_applied',
      'model_selected',
      'route_skipped',
      'fallback_selected',
      'provider_request_started',
      'provider_succeeded',
      'provider_failed',
      'provider_retry',
      'provider_auth_failed',
      'provider_unavailable',
      'model_probe_started',
      'model_probe_failed',
      'model_probe_completed',
      'verification_started',
      'verification_passed',
      'verification_failed',
      'mission_plan_ready',
      'mission_completed',
      'mission_failed',
      'mission_cancelled',
    ];
    const refreshNames = new Set([
      'intent_recognized',
      'autopilot_started',
      'model_selected',
      'provider_failed',
      'provider_auth_failed',
      'provider_unavailable',
      'mission_plan_ready',
      'mission_completed',
      'mission_failed',
      'mission_cancelled',
      'mission_denied',
      'mission_awaiting_approval',
      'autopilot_awaiting_approval',
    ]);
    const approvalNames = new Set([
      'mission_awaiting_approval',
      'autopilot_awaiting_approval',
    ]);
    const terminalNames = new Set([
      'provider_unavailable',
      'mission_plan_ready',
      'mission_completed',
      'mission_failed',
      'mission_cancelled',
      'mission_denied',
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
        eventCursorRef.current = Math.max(
          eventCursorRef.current,
          Number(payload.id) || 0,
        );
        if (eventName !== 'assistant_delta') {
          setMissionEvents((current) => {
            const next = current.filter((entry) => entry.id !== payload.id);
            return [...next, payload].slice(-40);
          });
        }
        if (eventName === 'assistant_delta' && typeof payload.data?.text === 'string') {
          queueLive(String(payload.data.text));
        }
        if (approvalNames.has(eventName)) {
          void hydrateMissionEvents(missionId);
        }
        if (refreshNames.has(eventName)) refreshMission();
        if (terminalNames.has(eventName)) {
          source.close();
          flushLive();
          // Refetch first, then drop the live copy in the same batch so the
          // final answer is never wiped before it lands (no blank flash).
          void refreshConversationMessages().then(() => setLiveText(''));
        }
      };
      source.addEventListener(eventName, listener as EventListener);
      return { eventName, listener };
    });
    source.onerror = () => {
      source.close();
      if (streamErrorsRef.current >= 5) {
        setNotice({
          title: 'جریان رویداد قطع شد',
          message: 'ارتباط با Core قطع شد؛ دوباره تلاش کنید.',
          tone: 'warning',
        });
        return;
      }
      streamErrorsRef.current += 1;
      // Exponential backoff instead of hammering a dying connection.
      const delay = Math.min(8000, 400 * 2 ** streamErrorsRef.current);
      if (streamRetryTimerRef.current !== null) {
        window.clearTimeout(streamRetryTimerRef.current);
      }
      streamRetryTimerRef.current = window.setTimeout(() => {
        streamRetryTimerRef.current = null;
        setStreamRetry((key) => key + 1);
      }, delay);
    };
    return () => {
      flushLive();
      source.close();
      if (streamRetryTimerRef.current !== null) {
        window.clearTimeout(streamRetryTimerRef.current);
        streamRetryTimerRef.current = null;
      }
      for (const { eventName, listener } of listeners) {
        source.removeEventListener(
          eventName,
          listener as EventListener
        );
      }
    };
  }, [
    authenticated,
    missionStreamId,
    missionStreamStatus,
    hydrateMissionEvents,
    refreshConversationMessages,
    streamRetry,
  ]);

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
    if (displayedApproval) {
      const reply = approvalReply(intent);
      if (reply === 'approve') {
        setInput('');
        await approvePendingTool();
        return;
      }
      if (reply === 'deny') {
        setInput('');
        await denyPendingTool();
        return;
      }
    }
    setSubmitting(true);
    try {
      const response = await api.createMission(intent, useMemory, mode, conversationId);
      setConversationId(response.mission.conversation_id);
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

  const retryMission = async (mission: Mission) => {
    if (submitting) return;
    setSubmitting(true);
    try {
      const response = await api.createMission(
        mission.intent,
        useMemory,
        mission.mode,
        mission.conversation_id || conversationId
      );
      setConversationId(response.mission.conversation_id);
      setMissions((current) => [
        response.mission,
        ...current.filter((item) => item.id !== response.mission.id),
      ]);
      setActiveMissionId(response.mission.id);
      setNotice({
        title: 'درخواست دوباره ثبت شد',
        message: 'همان متن با یک مسیر تازه به Core فرستاده شد.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'ارسال دوباره نشد',
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setSubmitting(false);
    }
  };

  const selectMission = (mission: Mission, destination?: View) => {
    setActiveMissionId(mission.id);
    setConversationId(mission.conversation_id || conversationId);
    setMissionEvents([]);
    setLiveText('');
    if (mission.conversation_id && mission.conversation_id !== conversationId) {
      void api
        .activateConversation(mission.conversation_id)
        .catch(() => undefined);
    }
    void hydrateMissionEvents(mission.id);
    void refreshConversationMessages(mission.conversation_id || conversationId);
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
    try {
      await api.deleteMission(mission.id);
      setMissions((current) =>
        current.filter((item) => item.id !== mission.id)
      );
      if (activeMissionId === mission.id) {
        setActiveMissionId(null);
        setMissionEvents([]);
      }
      if (conversationId === mission.conversation_id) {
        void refreshConversationMessages();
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

  const confirmDeleteMission = async () => {
    const mission = deleteTarget;
    setDeleteTarget(null);
    if (mission) await deleteMission(mission);
  };

  const approveMission = async (mission: Mission) => {
    setApprovingMission(true);
    try {
      await api.approveToolMission(mission.id);
      setApprovalDismissed(true);
      setNotice({
        title: 'تأیید ثبت شد',
        message: 'عملیات با تأیید تک‌مصرف اجرا شد؛ وضعیت از Core دوباره خوانده می‌شود.',
        tone: 'success',
      });
      await refreshMissions();
      if (conversationId === mission.conversation_id) {
        void refreshConversationMessages();
      }
    } catch (error) {
      setNotice({
        title: 'تأیید انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setApprovingMission(false);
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
        message:
          friendlyCapabilityReason(result.capability) ?? 'نتیجهٔ بررسی زنده ثبت شد.',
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
        title: 'بررسی یکجای دستگاه انجام شد',
        message: `${availableCount} قابلیت از ${response.checked.length} کاوشگر دستگاه در دسترس است.`,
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

  const remediateCapability = async (id: string) => {
    setRemediatingId(id);
    try {
      const result = await api.remediateCapability(id);
      setCapabilities((current) =>
        current.map((item) => (item.id === id ? result.capability : item))
      );
      if (result.test_detail) {
        setCapabilityDetails((current) => ({ ...current, [id]: result.test_detail }));
      }
      const state = capabilityState(result.capability.state);
      setNotice({
        title: `رفع خودکار: ${state.label}`,
        message:
          result.capability.state === 'AVAILABLE'
            ? 'قابلیت با موفقیت فعال و ثبت شد.'
            : (friendlyCapabilityReason(result.capability) ??
              'نتیجهٔ تلاش خودکار ثبت شد.'),
        tone: result.capability.state === 'AVAILABLE' ? 'success' : 'warning',
      });
    } catch (error) {
      setNotice({
        title: 'رفع خودکار انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setRemediatingId(null);
    }
  };

  useEffect(() => {
    if (section !== 'capabilities' || autoCapabilityChecked.current) return;
    autoCapabilityChecked.current = true;
    // The backend already runs a bounded auto-check at startup; this covers
    // the first visit after an upgrade or a runtime restart.
    if (capabilities.some((item) => !item.last_checked_at)) {
      void checkAllCapabilities();
    }
  }, [section, capabilities]);

  useEffect(() => {
    if (section !== 'capabilities') return;
    // The backend self-heals blocked capabilities (startup check + periodic
    // watcher + remediation). Refresh the persisted evidence so an open tab
    // reflects recovery without a manual reload.
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      void api
        .capabilities()
        .then((response) => setCapabilities(response.capabilities))
        .catch(() => undefined);
    }, 30_000);
    return () => window.clearInterval(timer);
  }, [section]);

  const mutatePermission = async (
    kind: 'grant' | 'deny' | 'revoke' | 'complete',
    grantId?: string,
    acknowledge = true,
  ) => {
    const busyKey = kind === 'complete' ? 'onboarding' : (grantId ?? kind);
    setPermissionBusy(busyKey);
    try {
      let next: PermissionCenterStatus;
      if (kind === 'grant') next = (await api.grantPermission(grantId!, acknowledge)).permissions;
      else if (kind === 'deny') next = (await api.denyPermission(grantId!)).permissions;
      else if (kind === 'revoke') next = (await api.revokePermission(grantId!)).permissions;
      else next = await api.completePermissionOnboarding();
      setPermissionStatus(next);
      const label =
        kind === 'grant'
          ? 'اجازه ثبت شد'
          : kind === 'complete'
            ? 'راه‌اندازی بسته شد'
            : 'مجوز لغو شد';
      setNotice({
        title: label,
        message:
          kind === 'grant'
            ? 'XGPT این پاسخ را یک بار ذخیره کرد و دیگر همین مجوز را نمی‌پرسد. تأیید عملیات حساس همچنان سر جای خود است.'
            : kind === 'complete'
              ? 'در ورودهای بعدی فقط وضعیت بررسی می‌شود، نه درخواست دوباره.'
              : 'عملیات مربوط به این گروه اکنون در Core با دلیل صریح متوقف می‌شود.',
        tone: kind === 'revoke' || kind === 'deny' ? 'warning' : 'success',
      });
    } catch (error) {
      setNotice({
        title: 'ثبت مجوز انجام نشد',
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setPermissionBusy(null);
    }
  };

  const finishRegisteredAction = async (
    action: RegisteredAction,
    result: Record<string, unknown> | undefined,
  ) => {
    setNotice({
      title: `عملیات ${action.id} اجرا شد`,
      message: JSON.stringify(result ?? {}),
      tone: 'success',
    });
    if (action.id === 'shizuku.doze.whitelist') {
      try {
        const refreshed = await api.checkCapability('shizuku.doze.whitelist');
        setCapabilities((current) =>
          current.map((item) =>
            item.id === refreshed.capability.id ? refreshed.capability : item
          )
        );
        if (refreshed.test_detail) {
          setCapabilityDetails((current) => ({
            ...current,
            [refreshed.capability.id]: refreshed.test_detail,
          }));
        }
      } catch {
        // The allowlist action succeeded; the next capability check will persist it.
      }
    }
  };

  const executeRegisteredAction = async (
    action: RegisteredAction,
    params: Record<string, unknown>,
  ) => {
    setExecutingAction(action.id);
    try {
      const initial = await api.executeAction(action.id, params);
      if (initial.status === 'approval_required' && initial.approval_id) {
        setApprovalPrompt({ action, params, approvalId: initial.approval_id });
        return;
      }
      await finishRegisteredAction(
        action,
        initial.result as Record<string, unknown> | undefined,
      );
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

  const declineRegisteredApproval = async () => {
    const current = approvalPrompt;
    if (!current) return;
    setApprovalPrompt(null);
    try {
      await api.denyAction(current.approvalId, current.action.id);
      setNotice({
        title: 'تأیید رد شد',
        message: 'عملیات بدون اجرا متوقف گردید.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'رد کردن تأیید ناموفق بود',
        message: errorText(error),
        tone: 'warning',
      });
    }
  };

  const confirmRegisteredApproval = async () => {
    const current = approvalPrompt;
    if (!current) return;
    setApprovalPrompt(null);
    setExecutingAction(current.action.id);
    try {
      await api.approveAction(current.approvalId, current.action.id, current.params);
      const final = await api.executeAction(
        current.action.id,
        current.params,
        current.approvalId,
      );
      await finishRegisteredAction(
        current.action,
        final.result as Record<string, unknown> | undefined,
      );
    } catch (error) {
      setNotice({
        title: `اجرای ${current.action.id} ناموفق بود`,
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setExecutingAction(null);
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
      setActionPrompt({ action, kind: 'torch' });
      return;
    } else if (action.id === 'termux.wake_lock') {
      setActionPrompt({ action, kind: 'wake_lock' });
      return;
    } else if (action.id === 'termux.clipboard.set') {
      setActionPrompt({ action, kind: 'clipboard', text: clipboardText });
      return;
    }
    const hasProperties = Object.keys(action.parameters?.properties ?? {}).length > 0;
    if (hasProperties && Object.keys(params).length === 0) {
      // Core declares a real parameter schema for this action. Never fire an
      // empty payload that can only fail validation: ask for the input first.
      setActionPrompt({
        action,
        kind: 'params',
        text: JSON.stringify(
          toolSchemaDefaults({ id: action.id, parameters: action.parameters ?? {} }),
          null,
          2,
        ),
      });
      return;
    }
    await executeRegisteredAction(action, params);
  };

  const submitActionPrompt = async (enabled?: boolean) => {
    const current = actionPrompt;
    if (!current) return;
    setActionPrompt(null);
    if (current.kind === 'params') {
      const parsed = parseToolParams(current.text);
      if (!parsed.ok) {
        setNotice({
          title: 'ورودی معتبر نیست',
          message: parsed.error,
          tone: 'danger',
        });
        return;
      }
      await executeRegisteredAction(current.action, parsed.params);
      return;
    }
    if (current.kind === 'clipboard') {
      const text = current.text.trim();
      if (!text) {
        setNotice({
          title: 'متنی وارد نشد',
          message: 'برای کپی، یک متن غیرخالی لازم است.',
          tone: 'warning',
        });
        return;
      }
      await executeRegisteredAction(current.action, { text });
      return;
    }
    await executeRegisteredAction(current.action, { enabled: Boolean(enabled) });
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

  const reloadGatewayView = useCallback(async () => {
    const snapshot = await api.models();
    setProviders(snapshot.models ?? []);
    setCatalog(snapshot.catalog ?? []);
    setGatewayUsage(
      snapshot.usage ?? {
        totals: { requests: 0, successes: 0, failures: 0, total_tokens: 0 },
        routes: [],
      },
    );
    setGatewayState(snapshot.state);
    setAutoRoute(snapshot.autoroute ?? null);
  }, []);

  const refreshGatewayCatalog = async () => {
    setRefreshingGateway(true);
    try {
      const snapshot = await api.refreshCatalog();
      setProviders(snapshot.providers ?? []);
      setCatalog(snapshot.catalog ?? []);
      setGatewayUsage(
        snapshot.usage ?? {
          totals: { requests: 0, successes: 0, failures: 0, total_tokens: 0 },
          routes: [],
        }
      );
      setGatewayState(snapshot.state);
      setAutoRoute(snapshot.autoroute ?? null);
      const failures = Object.entries(snapshot.refreshed ?? {}).filter(
        ([, value]) =>
          typeof value === 'object' &&
          value !== null &&
          Boolean((value as Record<string, unknown>).error)
      );
      setNotice({
        title: failures.length ? 'کاتالوگ با هشدار به‌روز شد' : 'کاتالوگ به‌روز شد',
        message: failures.length
          ? 'برخی ارائه‌دهنده‌ها پاسخ معتبر ندادند؛ مسیرهای سالم حفظ شدند.'
          : 'فهرست مدل‌ها و مدل‌های رایگان از منبع زنده بازخوانی شد.',
        tone: failures.length ? 'warning' : 'success',
      });
    } catch (error) {
      setNotice({
        title: 'به‌روزرسانی کاتالوگ انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setRefreshingGateway(false);
    }
  };

  const verifyGatewayRoute = async (routeKey: string) => {
    setVerifyingRoute(routeKey);
    try {
      const result = await api.verifyRoute(routeKey, true, false);
      setCatalog((current) =>
        current.map((route) => (route.route_key === routeKey ? result : route))
      );
      const passed = Boolean(result.verified?.inference);
      setNotice({
        title: passed ? 'استنتاج واقعی تأیید شد' : 'استنتاج تأیید نشد',
        message: passed
          ? 'مدل یک پاسخ واقعی برگرداند و اکنون در مسیریابی این نشست شاهد دارد.'
          : result.failure_reason ?? 'شاهد کافی برای تأیید پاسخ مدل وجود ندارد.',
        tone: passed ? 'success' : 'warning',
      });
    } catch (error) {
      setNotice({
        title: 'راستی‌آزمایی مسیر انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setVerifyingRoute(null);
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
    setAssistantCapabilities([]);
    setAssistantInspection(null);
    setMissions([]);
    setConversationId(null);
    setMessages([]);
    setActiveMissionId(null);
    setNotice(null);
  };

  const startVoice = () => {
    const host = window as unknown as {
      SpeechRecognition?: SpeechRecognitionConstructor;
      webkitSpeechRecognition?: SpeechRecognitionConstructor;
    };
    if (!(host.SpeechRecognition ?? host.webkitSpeechRecognition)) {
      setNotice({
        title: 'ورودی گفتار پشتیبانی نمی‌شود',
        message: 'در این مرورگر API تشخیص گفتار موجود نیست؛ متن را دستی وارد کنید.',
        tone: 'warning',
      });
      return;
    }
    setVoicePrompt({ kind: 'input' });
  };

  const beginVoice = () => {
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
      setVoicePrompt({ kind: 'output', text, language });
      return;
    }
    speakNow(text, language);
  };

  const speakNow = (text: string, language: string) => {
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

  useEffect(() => {
    const handler = (event: globalThis.KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setPaletteOpen((current) => !current);
      } else if (event.key === 'Escape') {
        setPaletteOpen(false);
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, []);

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

  const activeMissionCount = missions.filter((mission) =>
    ['queued', 'classifying', 'running', 'verifying', 'awaiting_review'].includes(mission.status),
  ).length;

  const paletteEntries: PaletteEntry[] = [
    ...NAV_ITEMS.map((item) => ({
      id: `view-${item.id}`,
      label: item.label,
      hint: 'رفتن به این بخش',
      group: 'ناوبری',
      icon: item.icon,
      run: () => setSection(item.id),
    })),
    {
      id: 'new-chat',
      label: 'گفتگوی تازه',
      hint: 'شروع یک ماموریت خالی',
      group: 'اقدام‌ها',
      icon: 'plus',
      run: startNewMission,
    },
    {
      id: 'conversation-history',
      label: 'تاریخچهٔ گفتگوها',
      hint: 'جستجو، ادامه، آرشیو و بازیابی',
      group: 'اقدام‌ها',
      icon: 'messages',
      run: () => setConversationManagerOpen(true),
    },
    {
      id: 'refresh-all',
      label: 'تازه‌سازی همهٔ داده‌ها',
      hint: 'سلامت، هسته و ماموریت‌ها',
      group: 'اقدام‌ها',
      icon: 'refresh',
      run: () => {
        void refreshHealth();
        void loadCore();
        void refreshMissions();
      },
    },
  ];

  // The assistant cannot answer when no route has a fresh successful request.
  // Say that in the chat itself (with the age of the newest success) instead of
  // letting every message fail silently, and offer the same recheck the models
  // tab uses. Only evidence-backed wording: no invented reason.
  const providerNotice = providerAvailabilityNotice(providers);

  const gatewayConfig = system?.execution_gateway as Record<string, unknown> | undefined;
  const shellConfig = gatewayConfig?.shell_exec as Record<string, unknown> | undefined;
  const shellExecEnabled = typeof shellConfig?.enabled === 'boolean'
    ? shellConfig.enabled
    : null;

  const sectionView =
    section === 'assistant' ? (
      <AssistantView
        activeMission={activeMission}
        messages={messages}
        liveText={liveText}
        events={missionEvents}
        loadingMessages={loadingMessages}
        input={input}
        setInput={setInput}
        mode={mode}
        setMode={setMode}
        useMemory={useMemory}
        setUseMemory={setUseMemory}
        submitting={submitting}
        listening={listening}
        onSend={() => void send()}
        onVoice={startVoice}
        onStopVoice={stopVoice}
        onCancel={(mission) => void cancelMission(mission)}
        onRetry={(mission) => void retryMission(mission)}
        onSpeak={speak}
        onSuggestion={setInput}
        newChatKey={newChatKey}
        onNewMission={startNewMission}
        approval={displayedApproval}
        approvalBusy={approvingTool}
        onApproveApproval={() => void approvePendingTool()}
        onDenyApproval={() => void denyPendingTool()}
        providerNotice={providerNotice}
        onRecheckProviders={() => void refreshGatewayCatalog()}
        recheckingProviders={refreshingGateway}
      />
    ) : section === 'missions' ? (
      <MissionsView
        missions={missions}
        selected={activeMission}
        events={missionEvents}
        onSelect={(mission) => selectMission(mission, 'missions')}
        onCancel={(mission) => void cancelMission(mission)}
        onDelete={(mission) => setDeleteTarget(mission)}
        onApprove={(mission) => void approveMission(mission)}
        onResume={(mission) => void retryMission(mission)}
        approving={approvingMission}
      />
    ) : section === 'gateway' ? (
      <GatewayView
        providers={providers}
        catalog={catalog}
        usage={gatewayUsage}
        gatewayState={gatewayState}
        autoRoute={autoRoute}
        refreshing={refreshingGateway}
        verifyingRoute={verifyingRoute}
        diagnostics={diagnostics}
        onRefresh={() => void refreshGatewayCatalog()}
        onVerify={(routeKey) => void verifyGatewayRoute(routeKey)}
        onProvidersUpdated={setProviders}
        onCatalogReload={reloadGatewayView}
      />
    ) : section === 'capabilities' ? (
      <CapabilitiesView
        capabilities={capabilities}
        assistantCapabilities={assistantCapabilities}
        assistantInspection={assistantInspection}
        assistantInspecting={assistantInspecting}
        onAssistantInspect={() => void inspectWithAssistant()}
        checkingId={checkingId}
        checkingAll={checkingAll}
        remediatingId={remediatingId}
        capabilityDetails={capabilityDetails}
        registeredActions={registeredActions}
        executingAction={executingAction}
        onCheck={(id) => void checkCapability(id)}
        onCheckAll={() => void checkAllCapabilities()}
        onRemediate={(id) => void remediateCapability(id)}
        onRunAction={(action) => void runRegisteredAction(action)}
        permissionStatus={permissionStatus}
        permissionBusy={permissionBusy}
        onGrantPermission={(id) => void mutatePermission('grant', id, true)}
        onDenyPermission={(id) => void mutatePermission('deny', id)}
        onRevokePermission={(id) => void mutatePermission('revoke', id)}
        onCompleteOnboarding={() => void mutatePermission('complete')}
      />
    ) : section === 'brain' ? (
      <BrainPanel />
    ) : section === 'engineering' ? (
      <EngineeringIntelligencePanel />
    ) : section === 'terminal' ? (
      <TerminalPanel shellExecEnabled={shellExecEnabled} />
    ) : section === 'tools' ? (
      <ToolsPanel />
    ) : section === 'system' ? (
      <SystemPanel />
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
      />
    );

  return (
    <div className="app-frame">
      <aside className="desktop-sidebar">
        <BrandMark />
        <nav className="sidebar-nav" aria-label="بخش‌های برنامه">
          {NAV_GROUPS.map((group) => (
            <div className="nav-group" key={group.label}>
              <div className="sidebar-section-label">{group.label}</div>
              {group.ids.map((id) => {
                const item = NAV_ITEMS.find((entry) => entry.id === id);
                if (!item) return null;
                return (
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
                    {item.id === 'missions' && activeMissionCount > 0 && (
                      <span className="nav-count">{Math.min(activeMissionCount, 99)}</span>
                    )}
                    {section === item.id && <span className="nav-active-mark" />}
                  </button>
                );
              })}
            </div>
          ))}
        </nav>
        <SidebarMissions
          missions={missions}
          activeMissionId={activeMissionId}
          onSelect={(mission) => selectMission(mission)}
          onNewMission={startNewMission}
          onViewAll={() => setSection('missions')}
        />
        <div className="sidebar-bottom">
          <div className="sidebar-runtime-card">
            <span className="runtime-card-symbol">
              <Icon name="server" size={17} />
            </span>
            <div>
              <strong>هستهٔ محلی</strong>
              <small>
                {health?.status === 'ok'
                  ? runtimeMeta
                    ? `API پاسخ می‌دهد · ${runtimeMeta}`
                    : 'API پاسخ می‌دهد'
                  : 'وضعیت نامشخص'}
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
            {String(system?.version ?? '0.3.0')}
          </div>
        </div>
      </aside>
      <div className="main-shell">
        <header className="topbar">
          <div className="topbar-mobile-brand">
            <BrandMark compact />
            <span className="topbar-page-title">
              {NAV_ITEMS.find((item) => item.id === section)?.label ?? 'دستیار'}
            </span>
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
              type="button"
              className="topbar-search"
              onClick={() => setPaletteOpen(true)}
              aria-label="جستجوی سریع"
              title="جستجوی سریع (Ctrl+K)"
            >
              <Icon name="search" size={16} />
              <span>جستجوی سریع…</span>
              <kbd>⌘K</kbd>
            </button>
            <button
              className="icon-button topbar-conversations"
              aria-label="تاریخچهٔ گفتگوها"
              title="تاریخچهٔ گفتگوها"
              onClick={() => setConversationManagerOpen(true)}
            >
              <Icon name="messages" size={17} />
            </button>
            <button
              className="icon-button topbar-menu"
              aria-label="منوی ناوبری"
              title="منوی ناوبری"
              onClick={() => setMenuOpen(true)}
            >
              <Icon name="menu" size={17} />
            </button>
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
        <main
          className={
            keyboardOpen
              ? 'main-content main-content--keyboard'
              : 'main-content'
          }
          key={section}
        >
          {sectionView}
        </main>
        <nav className="mobile-bottom-nav" aria-label="ناوبری اصلی">
          {MOBILE_NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              className={`mobile-nav-item${section === item.id ? ' mobile-nav-active' : ''}`}
              onClick={() => setSection(item.id)}
              aria-current={section === item.id ? 'page' : undefined}
            >
              <Icon name={item.icon} size={19} />
              <span>{item.label}</span>
            </button>
          ))}
          <button
            key="more"
            className={`mobile-nav-item${menuOpen ? ' mobile-nav-active' : ''}`}
            onClick={() => setMenuOpen(true)}
            aria-label="همهٔ بخش‌ها"
          >
            <Icon name="menu" size={19} />
            <span>بیشتر</span>
          </button>
        </nav>
        <MobileSidebarDrawer
          open={menuOpen}
          onClose={() => setMenuOpen(false)}
          section={section}
          onNavigate={(next) => setSection(next)}
          missions={missions}
          activeMissionId={activeMissionId}
          onSelectMission={(mission) => selectMission(mission)}
          onNewMission={startNewMission}
          health={health}
          version={String(system?.version ?? '0.3.0')}
          runtimeMeta={runtimeMeta}
        />
      </div>
      <Sheet
        open={voicePrompt !== null}
        onClose={() => setVoicePrompt(null)}
        eyebrow="حریم خصوصی صدا"
        title={
          voicePrompt?.kind === 'input'
            ? 'ورودی گفتار از سرویس مرورگر استفاده می‌کند'
            : 'خواندن صوتی از موتور سیستم استفاده می‌کند'
        }
        description={
          voicePrompt?.kind === 'input'
            ? 'تشخیص گفتار در برخی مرورگرها به سرویس سازنده ارسال می‌شود و محلی‌بودن آن تضمین نشده است. اگر نمی‌خواهید صدا خارج شود، متن را دستی وارد کنید.'
            : 'موتور گفتار مرورگر یا سیستم‌عامل ممکن است متن را خارج از دستگاه پردازش کند. XGPT هیچ صدایی را ذخیره یا ارسال نمی‌کند.'
        }
        tone="warning"
        footer={
          <>
            <button type="button" className="button button-quiet" onClick={() => setVoicePrompt(null)}>
              انصراف
            </button>
            <button
              type="button"
              className="button button-primary"
              onClick={() => {
                const current = voicePrompt;
                setVoicePrompt(null);
                if (!current) return;
                if (current.kind === 'input') {
                  beginVoice();
                } else {
                  setVoiceOutputAccepted(true);
                  speakNow(current.text, current.language);
                }
              }}
            >
              <Icon name={voicePrompt?.kind === 'input' ? 'mic' : 'volume'} size={15} />
              {voicePrompt?.kind === 'input' ? 'شروع شنیدن' : 'خواندن صوتی'}
            </button>
          </>
        }
      >
        <div className="voice-consent-note">
          <Icon name="shieldCheck" size={16} />
          <span>این اجازه فقط در همین نشست نگه داشته می‌شود و با بازخوانی صفحه از شما دوباره پرسیده خواهد شد.</span>
        </div>
      </Sheet>

      <Sheet
        open={actionPrompt !== null}
        onClose={() => setActionPrompt(null)}
        eyebrow="عملیات دستگاه"
        title={actionPrompt?.action.id ?? ''}
        description={actionPrompt?.action.description}
        footer={
          actionPrompt?.kind === 'clipboard' ? (
            <>
              <button type="button" className="button button-quiet" onClick={() => setActionPrompt(null)}>
                انصراف
              </button>
              <button type="button" className="button button-primary" onClick={() => void submitActionPrompt()}>
                <Icon name="copy" size={15} /> کپی در کلیپ‌بورد
              </button>
            </>
          ) : actionPrompt?.kind === 'params' ? (
            <>
              <button type="button" className="button button-quiet" onClick={() => setActionPrompt(null)}>
                انصراف
              </button>
              <button
                type="button"
                className="button button-primary"
                onClick={() => void submitActionPrompt()}
                disabled={executingAction !== null}
              >
                {executingAction !== null ? (
                  <span className="spinner spinner-small" />
                ) : (
                  <Icon name="send" size={15} />
                )}{' '}
                اجرای این عملیات
              </button>
            </>
          ) : (
            <button type="button" className="button button-quiet" onClick={() => setActionPrompt(null)}>
              انصراف
            </button>
          )
        }
      >
        {actionPrompt?.kind === 'clipboard' ? (
          <textarea
            className="tool-param-editor"
            rows={4}
            value={clipboardText}
            onChange={(event) => {
              setClipboardText(event.target.value);
              setActionPrompt({ ...actionPrompt, text: event.target.value });
            }}
            aria-label="متن برای کلیپ‌بورد"
          />
        ) : actionPrompt?.kind === 'params' ? (
          <>
            <div className="tool-param-head">
              <strong>ورودی این عملیات</strong>
              <span className={`tool-risk tool-risk-${actionPrompt.action.risk.toLowerCase()}`}>
                {actionPrompt.action.risk}
              </span>
            </div>
            <textarea
              className="tool-param-editor"
              dir="ltr"
              rows={9}
              value={actionPrompt.text}
              onChange={(event) =>
                setActionPrompt({ ...actionPrompt, text: event.target.value })
              }
              aria-label="ورودی JSON عملیات"
            />
            <details className="tool-schema">
              <summary>طرح ورودی ثبت‌شده در Core</summary>
              <pre dir="ltr">{JSON.stringify(actionPrompt.action.parameters ?? {}, null, 2)}</pre>
            </details>
          </>
        ) : (
          <div className="action-choice-row">
            <button type="button" className="button button-primary" onClick={() => void submitActionPrompt(true)}>
              <Icon name="check" size={15} /> روشن کردن
            </button>
            <button type="button" className="button button-quiet" onClick={() => void submitActionPrompt(false)}>
              <Icon name="close" size={15} /> خاموش کردن
            </button>
          </div>
        )}
      </Sheet>

      <Sheet
        open={approvalPrompt !== null}
        onClose={() => setApprovalPrompt(null)}
        eyebrow="تأیید تک‌مصرف"
        title="این عملیات تأیید می‌خواهد"
        description="تأیید فقط برای همین عملیات و همین پارامترها معتبر است."
        tone="warning"
        footer={
          <>
            <button type="button" className="button button-quiet" onClick={() => void declineRegisteredApproval()}>
              رد کردن
            </button>
            <button type="button" className="button button-primary" onClick={() => void confirmRegisteredApproval()}>
              <Icon name="lock" size={15} /> تأیید و اجرا
            </button>
          </>
        }
      >
        {approvalPrompt && (
          <div className="tool-confirm-block">
            <code dir="ltr">{approvalPrompt.action.id}</code>
            <p>{approvalPrompt.action.description}</p>
            <pre dir="ltr">{JSON.stringify(approvalPrompt.params, null, 2)}</pre>
          </div>
        )}
      </Sheet>

      <ConversationManager
        open={conversationManagerOpen}
        activeId={conversationId}
        onClose={() => setConversationManagerOpen(false)}
        onActivate={(id) => {
          setConversationId(id || null);
          setActiveMissionId(null);
          setLiveText('');
          if (id) void refreshConversationMessages(id);
          else setMessages([]);
        }}
        onChanged={() => void refreshMissions()}
      />
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} entries={paletteEntries} />
      <Sheet
        open={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        eyebrow="حذف تاریخچه"
        title="این ماموریت حذف شود؟"
        description="پیام‌ها و رویدادهای وابسته از پایگاه دادهٔ محلی پاک می‌شوند. این کار قابل بازگشت نیست."
        tone="danger"
        footer={
          <>
            <button type="button" className="button button-quiet" onClick={() => setDeleteTarget(null)}>
              انصراف
            </button>
            <button type="button" className="button button-danger-quiet" onClick={() => void confirmDeleteMission()}>
              <Icon name="trash" size={15} /> حذف قطعی
            </button>
          </>
        }
      >
        {deleteTarget && (
          <div className="tool-confirm-block">
            <code dir="ltr">{deleteTarget.id}</code>
            <p dir="auto">{shorten(deleteTarget.title || deleteTarget.intent, 140)}</p>
          </div>
        )}
      </Sheet>
      <NoticeOutlet notice={notice} onClose={() => setNotice(null)} />
    </div>
  );
}

// Default export is declared with the component above (single App shell).
