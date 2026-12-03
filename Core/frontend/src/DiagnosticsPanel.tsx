import { useState } from 'react';
import { Icon } from './Icon';
import type { Diagnostic } from './diagnostics';

function severityIcon(severity: Diagnostic['severity']) {
  return severity === 'info' ? 'check' : 'alert';
}

type PanelTone = 'critical' | 'warning' | 'info';

export function DiagnosticsPanel({
  issues,
  onFix,
  defaultOpen = false,
}: {
  issues: Diagnostic[];
  onFix?: (issue: Diagnostic) => void;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(() => defaultOpen);
  const critical = issues.some((issue) => issue.severity === 'critical');
  const hasWarning = issues.some((issue) => issue.severity === 'warning');
  const hasIssues = issues.length > 0;
  const tone: PanelTone = critical
    ? 'critical'
    : hasWarning
      ? 'warning'
      : 'info';
  const headLabel = !hasIssues
    ? 'همهٔ بررسی‌ها پاسخی گرفته‌اند'
    : critical
      ? 'نکات فنی نیاز به توجه دارید'
      : 'نکات فنی تشخیص داد';
  return (
    <section className="diagnostics-panel" aria-label="بررسی‌های سیستم">
      <button
        type="button"
        className="diagnostics-head"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
      >
        <span className="diagnostics-head-left">
          <Icon name={hasIssues ? severityIcon(tone) : 'check'} size={15} />
          <span>{headLabel}</span>
          {hasIssues && (
            <span className={`diagnostics-badge diagnostics-badge-${tone}`}>
              {issues.length}
            </span>
          )}
        </span>
        <Icon name="chevron" size={15} className={`diagnostics-chevron${open ? ' diagnostics-chevron-open' : ''}`} />
      </button>
      {open && (
        <div className="diagnostics-list">
          {!hasIssues ? (
            <div className="diagnostics-empty">
              <Icon name="check" size={19} />
              <p>
                بررسی‌های فعال: عرض نمایش، لامسه، فونت، اتصال آفلاین، API محلی، اجرای سرویس‌ورکر
                و بستر مرورگر. هیچ مشکلی ثبت نشده است.
              </p>
            </div>
          ) : (
            issues.map((issue) => (
              <div
                key={issue.id}
                className={`diagnostics-issue diagnostics-${issue.severity}`}
              >
                <Icon
                  name={issue.severity === 'info' ? 'check' : 'alert'}
                  size={16}
                />
                <div className="diagnostics-issue-body">
                  <strong>{issue.title}</strong>
                  <p>{issue.message}</p>
                  {issue.autoFix && onFix && (
                    <div className="diagnostics-issue-actions">
                      <button type="button" onClick={() => onFix(issue)}>
                        <Icon name="refresh" size={12} />
                        اصلاح
                      </button>
                    </div>
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      )}
    </section>
  );
}
