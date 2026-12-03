import { useEffect, useMemo, useState } from 'react';
import { api, ApiError, type ToolInfo } from './api';
import { Icon } from './Icon';
import { Sheet } from './components/Sheet';
import { Tabs } from './components/Tabs';
import { parseToolParams, toolSchemaDefaults } from './toolSchema';

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return 'ارتباط با Runtime برقرار نشد.';
}

const RISK_LABELS: Record<string, string> = {
  LOW: 'کم‌خطر',
  MEDIUM: 'نیازمند تأیید',
  HIGH: 'حساس',
  RESTRICTED: 'مسدود',
};

const CATEGORY_LABELS: Record<string, string> = {
  file: 'فایل',
  search: 'جستجو',
  git: 'گیت',
  test: 'تست',
  device: 'دستگاه',
  terminal: 'ترمینال',
  shell: 'Shell',
};

type Filter = 'all' | 'low' | 'approval' | 'model';

const FILTERS: Array<{ id: Filter; label: string }> = [
  { id: 'all', label: 'همه' },
  { id: 'low', label: 'کم‌خطر' },
  { id: 'approval', label: 'نیازمند تأیید' },
  { id: 'model', label: 'قابل فراخوانی مدل' },
];

export function ToolsPanel() {
  const [tools, setTools] = useState<ToolInfo[]>([]);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<Filter>('all');
  const [busy, setBusy] = useState<string | null>(null);
  const [result, setResult] = useState<{ id: string; text: string; tone: 'success' | 'danger' } | null>(null);
  const [copied, setCopied] = useState(false);
  const [runner, setRunner] = useState<{ tool: ToolInfo; text: string } | null>(null);
  const [runnerError, setRunnerError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<{
    id: string;
    params: Record<string, unknown>;
    approvalId: string;
  } | null>(null);

  const [loading, setLoading] = useState(true);

  const refresh = async () => {
    setLoading(true);
    try {
      const response = await api.tools();
      setTools(response.tools);
    } catch (error) {
      setResult({ id: 'load', text: errorText(error), tone: 'danger' });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void refresh();
  }, []);

  const counts = useMemo(
    () => ({
      all: tools.length,
      low: tools.filter((tool) => tool.risk === 'LOW').length,
      approval: tools.filter((tool) => tool.requires_approval).length,
      model: tools.filter((tool) => tool.model_callable).length,
    }),
    [tools],
  );

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return tools.filter((tool) => {
      if (filter === 'low' && tool.risk !== 'LOW') return false;
      if (filter === 'approval' && !tool.requires_approval) return false;
      if (filter === 'model' && !tool.model_callable) return false;
      if (!needle) return true;
      return (
        tool.id.toLowerCase().includes(needle) ||
        tool.description.toLowerCase().includes(needle) ||
        tool.category.toLowerCase().includes(needle)
      );
    });
  }, [tools, query, filter]);

  const finish = (id: string, payload: Record<string, unknown> | undefined, tone: 'success' | 'danger' = 'success') => {
    setResult({ id, text: JSON.stringify(payload ?? {}, null, 2), tone });
  };

  const run = async (id: string, params: Record<string, unknown>) => {
    setBusy(id);
    setCopied(false);
    try {
      const first = await api.executeAction(id, params);
      if (first.status === 'approval_required' && first.approval_id) {
        setConfirm({ id, params, approvalId: first.approval_id });
        return;
      }
      finish(id, (first.result ?? {}) as Record<string, unknown>);
    } catch (error) {
      finish(id, { error: errorText(error) }, 'danger');
    } finally {
      setBusy(null);
    }
  };

  const executeApproved = async () => {
    if (!confirm) return;
    const current = confirm;
    setConfirm(null);
    setBusy(current.id);
    try {
      await api.approveAction(current.approvalId, current.id, current.params);
      const final = await api.executeAction(current.id, current.params, current.approvalId);
      finish(current.id, (final.result ?? {}) as Record<string, unknown>);
    } catch (error) {
      finish(current.id, { error: errorText(error) }, 'danger');
    } finally {
      setBusy(null);
    }
  };

  const openRunner = (tool: ToolInfo) => {
    setRunner({ tool, text: JSON.stringify(toolSchemaDefaults(tool), null, 2) });
    setRunnerError(null);
  };

  const submitRunner = () => {
    if (!runner) return;
    const parsed = parseToolParams(runner.text);
    if (!parsed.ok) {
      setRunnerError(parsed.error);
      return;
    }
    setRunner(null);
    void run(runner.tool.id, parsed.params);
  };

  const copyResult = async () => {
    if (!result) return;
    try {
      await navigator.clipboard.writeText(result.text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="screen-wrap">
      <div className="section-heading">
        <div>
          <div className="eyebrow">رجیستری ابزار</div>
          <h1>ابزارهای واقعی، با یک سیاست واحد</h1>
          <p>
            هر ابزار یک عملیات تایپ‌شده در درگاه اجرای Core است: طرح ورودی، سطح
            ریسک، نیاز به تأیید و زمان‌سنجی مشخص. ورودی را قبل از اجرا می‌بینید و
            هر تغییر حساس با تأیید تک‌مصرف اجرا می‌شود.
          </p>
        </div>
        <button
          type="button"
          className="button button-quiet"
          onClick={() => void refresh()}
          disabled={loading}
          aria-busy={loading}
        >
          <Icon name="refresh" size={16} /> {loading ? 'در حال خواندن…' : 'تازه‌سازی'}
        </button>
      </div>

      {loading && tools.length === 0 && (
        <div className="feed-loading">
          <span className="spinner" /> در حال خواندن فهرست ابزارها…
        </div>
      )}

      <div className="tools-toolbar">
        <label className="tools-search">
          <Icon name="search" size={16} />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="جستجو در نام، توضیح یا دستهٔ ابزار…"
            aria-label="جستجوی ابزار"
          />
        </label>
        <span className="tools-count">{filtered.length} از {tools.length} ابزار</span>
      </div>

      <Tabs
        ariaLabel="فیلتر ابزارها"
        value={filter}
        onChange={(next) => setFilter(next as Filter)}
        inline
        items={FILTERS.map((item) => ({ ...item, count: counts[item.id] }))}
      />

      {result && (
        <section className={`tool-result-card tool-result-${result.tone}`}>
          <div className="tool-result-head">
            <div>
              <span className="eyebrow">نتیجهٔ واقعی اجرا</span>
              <code dir="ltr">{result.id}</code>
            </div>
            <div className="tool-result-actions">
              <button type="button" className="button button-quiet button-compact" onClick={() => void copyResult()}>
                <Icon name={copied ? 'check' : 'copy'} size={14} /> {copied ? 'کپی شد' : 'کپی'}
              </button>
              <button type="button" className="icon-button" aria-label="بستن نتیجه" onClick={() => setResult(null)}>
                <Icon name="close" size={16} />
              </button>
            </div>
          </div>
          <pre className="tool-result" dir="ltr">{result.text}</pre>
        </section>
      )}

      {filtered.length === 0 ? (
        <div className="empty-panel">
          <Icon name="search" size={26} />
          <strong>ابزاری با این فیلتر پیدا نشد</strong>
          <p>عبارت جستجو را کوتاه‌تر کنید یا فیلتر را به «همه» برگردانید.</p>
        </div>
      ) : (
        <div className="tools-grid">
          {filtered.map((tool) => (
            <article className="tool-card" key={tool.id}>
              <div className="tool-card-head">
                <code dir="ltr">{tool.id}</code>
                <span className={`tool-risk tool-risk-${tool.risk.toLowerCase()}`}>
                  {RISK_LABELS[tool.risk] ?? tool.risk}
                </span>
              </div>
              <p>{tool.description}</p>
              <div className="tool-meta">
                <span className="tool-meta-chip">{CATEGORY_LABELS[tool.category] ?? tool.category}</span>
                <span>{tool.model_callable ? 'مدل می‌تواند فراخوانی کند' : 'فقط کاربر'}</span>
                {tool.timeout_ms && <span dir="ltr">{tool.timeout_ms} ms</span>}
              </div>
              {tool.permissions.length > 0 && (
                <div className="tool-permissions">
                  {tool.permissions.map((permission) => (
                    <span key={permission}>{permission}</span>
                  ))}
                </div>
              )}
              <div className="tool-card-actions">
                <button
                  type="button"
                  className="button button-quiet button-compact"
                  disabled={busy !== null}
                  onClick={() => openRunner(tool)}
                >
                  <Icon name="activity" size={15} />
                  {busy === tool.id ? 'در حال اجرا…' : 'اجرا با ورودی'}
                </button>
                <button
                  type="button"
                  className="button button-quiet button-compact"
                  onClick={() => {
                    if (navigator.clipboard?.writeText) {
                      void navigator.clipboard.writeText(tool.id).catch(() => undefined);
                    }
                  }}
                  aria-label={`کپی شناسهٔ ${tool.id}`}
                >
                  <Icon name="copy" size={14} />
                </button>
              </div>
            </article>
          ))}
        </div>
      )}

      <Sheet
        open={runner !== null}
        onClose={() => setRunner(null)}
        eyebrow="اجرای تایپ‌شده"
        title={runner?.tool.id ?? ''}
        description={runner?.tool.description}
        wide
        footer={
          <>
            <button type="button" className="button button-quiet" onClick={() => setRunner(null)}>
              انصراف
            </button>
            <button type="button" className="button button-primary" onClick={submitRunner} disabled={busy !== null}>
              {busy ? <span className="spinner spinner-small" /> : <Icon name="send" size={15} />}
              {busy ? 'در حال اجرا…' : 'اجرا'}
            </button>
          </>
        }
      >
        <div className="tool-param-head">
          <strong>ورودی JSON</strong>
          <span className={`tool-risk tool-risk-${runner?.tool.risk.toLowerCase() ?? 'low'}`}>
            {RISK_LABELS[runner?.tool.risk ?? 'LOW'] ?? runner?.tool.risk}
          </span>
        </div>
        <textarea
          className="tool-param-editor"
          dir="ltr"
          rows={10}
          value={runner?.text ?? ''}
          onChange={(event) => {
            if (!runner) return;
            setRunner({ ...runner, text: event.target.value });
            setRunnerError(null);
          }}
          aria-label="ورودی JSON ابزار"
        />
        {runnerError && (
          <div className="inline-notice inline-notice-danger" role="alert">{runnerError}</div>
        )}
        <details className="tool-schema">
          <summary>طرح ورودی ثبت‌شده در Core</summary>
          <pre dir="ltr">{JSON.stringify(runner?.tool.parameters ?? {}, null, 2)}</pre>
        </details>
      </Sheet>

      <Sheet
        open={confirm !== null}
        onClose={() => setConfirm(null)}
        eyebrow="تأیید تک‌مصرف"
        title="اجرای این ابزار تأیید می‌خواهد"
        description="تأیید فقط برای همین ابزار و همین پارامترها معتبر است و پس از اجرا مصرف می‌شود."
        tone="warning"
        footer={
          <>
            <button type="button" className="button button-quiet" onClick={() => setConfirm(null)}>
              انصراف
            </button>
            <button type="button" className="button button-primary" onClick={() => void executeApproved()} disabled={busy !== null}>
              {busy ? <span className="spinner spinner-small" /> : <Icon name="lock" size={15} />}
              {busy ? 'در حال اجرا…' : 'تأیید و اجرا'}
            </button>
          </>
        }
      >
        <div className="tool-confirm-block">
          <code dir="ltr">{confirm?.id}</code>
          <pre dir="ltr">{JSON.stringify(confirm?.params ?? {}, null, 2)}</pre>
        </div>
      </Sheet>
    </div>
  );
}
