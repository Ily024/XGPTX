import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { ApiError, api, type ShellExecution } from './api';
import { Icon } from './Icon';
import { formatDate } from './presentation';
import { shellExecNotice } from './capabilityEvidence';

type PendingApproval = {
  approvalId: string;
  command: string;
};

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return 'دستور اجرا نشد؛ اتصال Runtime را بررسی کنید.';
}

/**
 * Professional terminal panel for the assistant tab.
 *
 * Commands run through the policy-gated execution gateway
 * (`termux.shell.exec`); read-only commands execute automatically, and writes
 * surface as an approval card the user can confirm.
 */
export function ShellTerminal({ enabled }: { enabled?: boolean | null }) {
  const disabledNotice = shellExecNotice(enabled);
  const [workspace, setWorkspace] = useState<string | null>(null);
  const [command, setCommand] = useState('');
  const [output, setOutput] = useState<ShellExecution | null>(null);
  const [history, setHistory] = useState<ShellExecution[]>([]);
  const [approval, setApproval] = useState<PendingApproval | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [approving, setApproving] = useState(false);

  const loadWorkspace = useCallback(async () => {
    try {
      setWorkspace((await api.shellWorkspace()).workspace);
    } catch {
      setWorkspace(null);
    }
  }, []);

  const loadHistory = useCallback(async () => {
    try {
      setHistory((await api.shellHistory()).items);
    } catch {
      setHistory([]);
    }
  }, []);

  useEffect(() => {
    void loadWorkspace();
    void loadHistory();
  }, [loadWorkspace, loadHistory]);

  const run = async () => {
    const text = command.trim();
    if (!text || running || disabledNotice) return;
    setRunning(true);
    setError(null);
    setOutput(null);
    setApproval(null);
    try {
      const response = await api.executeShell({ command: text });
      if (response.status === 'approval_required') {
        setApproval({ approvalId: response.approval_id, command: text });
      } else {
        setOutput(response.result);
      }
    } catch (error) {
      setError(errorText(error));
    } finally {
      setRunning(false);
    }
  };

  const approve = async () => {
    if (!approval) return;
    setApproving(true);
    setError(null);
    try {
      await api.approveAction(
        approval.approvalId,
        'termux.shell.exec',
        { command: approval.command }
      );
      const executed = await api.executeShell(
        { command: approval.command },
        approval.approvalId
      );
      if (executed.status === 'executed') {
        setOutput(executed.result);
      } else {
        setError('پس از تأیید اجرا نشد؛ کمی دیگر تلاش کنید.');
      }
      setApproval(null);
      void loadHistory();
    } catch (error) {
      setError(errorText(error));
      setApproval(null);
    } finally {
      setApproving(false);
    }
  };

  return (
    <section className="shell-card" aria-label="محیط شل">
      <div className="shell-card-head">
        <span className="shell-card-title">
          <Icon name="cpu" size={15} />
          <span>محیط شل</span>
        </span>
        {workspace && (
          <code className="shell-workspace" dir="ltr" title={workspace}>
            {workspace.split('/').pop() ?? workspace}
          </code>
        )}
      </div>

      {disabledNotice && (
        <div className="shell-error" role="status">
          <Icon name="alert" size={15} />
          <span dir="auto">{disabledNotice}</span>
        </div>
      )}

      {approval && (
        <div className="shell-approval">
          <div className="shell-approval-head">
            <Icon name="alert" size={15} />
            <strong>دستور نیازمند تأیید است</strong>
          </div>
          <code dir="ltr">{approval.command}</code>
          <div className="shell-approval-actions">
            <button
              type="button"
              className="button button-primary shell-approve-btn"
              onClick={() => void approve()}
              disabled={approving}
            >
              {approving ? (
                <span className="spinner spinner-small" />
              ) : (
                <Icon name="check" size={14} />
              )}
              <span>اجرا شود</span>
            </button>
            <button
              type="button"
              className="button button-quiet"
              onClick={() => setApproval(null)}
              disabled={approving}
            >
              بستن
            </button>
          </div>
        </div>
      )}

      <form
        className="shell-run-form"
        onSubmit={(event: FormEvent<HTMLFormElement>) => {
          event.preventDefault();
          void run();
        }}
      >
        <textarea
          className="shell-command-textarea"
          value={command}
          onChange={(event) => setCommand(event.target.value)}
          placeholder="مثلاً: ls -la"
          aria-label="دستور شل"
          dir="ltr"
          rows={2}
          spellCheck={false}
          autoCapitalize="none"
          maxLength={8192}
          disabled={running || !!disabledNotice}
          onKeyDown={(event) => {
            if (
              event.key === 'Enter' &&
              !event.shiftKey &&
              !event.nativeEvent.isComposing
            ) {
              event.preventDefault();
              void run();
            }
          }}
        />
        <div className="shell-actions">
          <button
            type="submit"
            className="button button-primary shell-run-button"
            disabled={running || !command.trim() || !!disabledNotice}
          >
            {running ? (
              <span className="spinner spinner-small" />
            ) : (
              <Icon name="send" size={14} />
            )}
            <span>{running ? 'در حال اجرا' : 'اجرا'}</span>
          </button>
          <button
            type="button"
            className="button button-quiet"
            onClick={() => {
              setCommand('');
              setOutput(null);
              setError(null);
            }}
            disabled={running}
          >
            <Icon name="close" size={14} />
            <span>پاک کردن</span>
          </button>
          <button
            type="button"
            className="button button-quiet"
            onClick={() => void loadHistory()}
          >
            <Icon name="refresh" size={14} />
            <span>تاریخچه</span>
          </button>
        </div>
      </form>

      {error && (
        <div className="shell-error">
          <Icon name="alert" size={15} />
          <span>{error}</span>
        </div>
      )}

      {output && (
        <div className="shell-output" dir="ltr">
          <div className="shell-output-meta">
            <span
              className={`shell-exit-code${
                output.exit_code === 0 ? '' : ' shell-exit-code-error'
              }`}
            >
              exit {output.exit_code}
            </span>
            <span className="shell-output-time">{formatDate(output.created_at)}</span>
            {output.duration_ms > 0 && (
              <span className="shell-output-time">{output.duration_ms} ms</span>
            )}
            {output.truncated && (
              <span className="shell-truncated">خروجی کوتاه‌شده</span>
            )}
          </div>
          {output.stdout.trim() ? (
            <pre className="shell-output-block"><code>{output.stdout}</code></pre>
          ) : null}
          {output.stderr.trim() ? (
            <pre className="shell-output-block shell-output-block-error"><code>{output.stderr}</code></pre>
          ) : null}
          {!output.stdout.trim() && !output.stderr.trim() && (
            <p className="shell-output-empty">خروجی خالی است.</p>
          )}
        </div>
      )}

      {history.length > 0 && (
        <ul className="shell-history">
          {history.slice(0, 6).map((item) => (
            <li key={item.id} className="shell-history-item" dir="ltr">
              <span
                className={`shell-exit-chip${
                  item.exit_code === 0 ? '' : ' shell-exit-chip-error'
                }`}
              >
                {item.exit_code}
              </span>
              <code>{item.command}</code>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
