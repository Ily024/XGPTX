import { Icon } from './Icon';
import type { PermissionCenterStatus, PermissionGrant } from './api';

/**
 * XGPT Permission Center.
 *
 * Three different authorities are always shown side by side and never merged:
 * the OS answer (`os_status`, produced by a real capability probe), the user's
 * own XGPT grant (`state`), and the per-operation approval which stays in the
 * policy engine and is never downgraded by a grant.
 */

const STATE_LABELS: Record<string, string> = {
  NOT_REQUESTED: 'در انتظار شما',
  GRANTED: 'اجازه داده شد',
  DENIED: 'در XGPT مسدود است',
};

const OS_LABELS: Record<string, string> = {
  AVAILABLE: 'سیستم: در دسترس',
  DEGRADED: 'سیستم: محدود',
  BLOCKED: 'سیستم: مسدود',
  UNAVAILABLE: 'سیستم: در دسترس نیست',
  UNKNOWN: 'سیستم: نامشخص',
};

function Pill({
  label,
  tone,
}: {
  label: string;
  tone: 'success' | 'warning' | 'danger' | 'neutral';
}) {
  return (
    <span className={`pill pill-${tone}`} aria-label={label}>
      <span className="pill-dot" /> {label}
    </span>
  );
}

function grantTone(grant: PermissionGrant): 'success' | 'warning' | 'danger' | 'neutral' {
  if (grant.state === 'DENIED') return 'danger';
  if (grant.state === 'NOT_REQUESTED') return 'neutral';
  if (grant.effective === 'OS_REVOKED') return 'warning';
  if (grant.effective === 'OS_UNVERIFIED') return 'warning';
  if (grant.effective === 'GRANTED_DEGRADED') return 'warning';
  return 'success';
}

function effectiveLabel(grant: PermissionGrant): string {
  if (grant.state === 'DENIED') return 'شما لغو کرده‌اید';
  if (grant.state === 'NOT_REQUESTED') return 'هنوز پاسخی نداده‌اید';
  if (grant.effective === 'OS_REVOKED') return 'مجوز سیستم عامل فعال نیست';
  if (grant.effective === 'OS_UNVERIFIED') return 'فعال؛ بررسی سیستم عامل انجام نشده';
  if (grant.effective === 'GRANTED_DEGRADED') return 'فعال با محدودیت';
  return 'فعال';
}

export function PermissionCenter({
  status,
  busy,
  onGrant,
  onDeny,
  onRevoke,
  onComplete,
  onRecheck,
}: {
  status: PermissionCenterStatus | null;
  busy: string | null;
  onGrant: (id: string) => void;
  onDeny: (id: string) => void;
  onRevoke: (id: string) => void;
  onComplete: () => void;
  onRecheck?: (capabilityId: string) => void;
}) {
  if (!status) {
    return (
      <section className="panel-card" aria-label="مرکز مجوزها XGPT">
        <div className="panel-heading">
          <div>
            <span className="eyebrow">راه‌اندازی یک‌باره و مدیریت دسترسی‌ها</span>
            <h2>مرکز مجوزها XGPT</h2>
          </div>
        </div>
        <div className="empty-panel">
          <span className="spinner" />
          در حال خواندن وضعیت مجوزها از Core…
        </div>
      </section>
    );
  }

  const pending = status.groups
    .flatMap((group) => group.grants)
    .filter((grant) => grant.state === 'NOT_REQUESTED');

  return (
    <section className="panel-card permission-center" aria-label="مرکز مجوزها XGPT">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">راه‌اندازی یک‌باره و مدیریت دسترسی‌ها</span>
          <h2>مرکز مجوزها XGPT</h2>
        </div>
        <span className="permission-progress" dir="ltr">
          {status.answered}/{status.total}
        </span>
      </div>

      {!status.onboarding_completed ? (
        <div className="inline-notice inline-notice-warning" role="status">
          <Icon name="shieldCheck" size={16} />
          <span>
            راه‌اندازی اولیه همین یک‌بار اجرا می‌شود. هر گروه را یک بار انتخاب کنید؛
            پس از پایان، XGPT دوباره هیچ مجوزی را از شما نمی‌پرسد و فقط وضعیت را
            بررسی می‌کند.
          </span>
        </div>
      ) : (
        <div className="inline-notice" role="status">
          <Icon name="check" size={15} />
          <span>
            راه‌اندازی کامل شده است ({status.answered} از {status.total} گروه پاسخ
            داده شده). در اینجا فقط وضعیت را می‌بینید و هر وقت خواستید می‌توانید
            لغو کنید.
          </span>
        </div>
      )}

      {status.groups.map((group) => (
        <div key={group.id} className="permission-group">
          <div className="capability-group-heading">
            <strong>
              {group.id}. {group.title}
            </strong>
            <span>{group.grants.length} مورد</span>
          </div>
          <p className="permission-group-description">{group.description}</p>
          {group.grants.map((grant) => (
            <article key={grant.id} className="capability-card permission-grant">
              <div className="capability-card-head">
                <span className="capability-icon">
                  <Icon name="shieldCheck" size={18} />
                </span>
                <span className="pill-row">
                  <Pill label={STATE_LABELS[grant.state] ?? grant.state} tone={grantTone(grant)} />
                  <Pill
                    label={OS_LABELS[grant.os_status] ?? `سیستم: ${grant.os_status}`}
                    tone={grant.os_status === 'AVAILABLE' ? 'success' : 'warning'}
                  />
                </span>
              </div>
              <h2>{grant.title}</h2>
              <p className="capability-description">{grant.purpose}</p>
              <div className="permission-meta" dir="rtl">
                <span>نتیجهٔ مؤثر: {effectiveLabel(grant)}</span>
                {grant.granted_at && <span>اعطا: {grant.granted_at}</span>}
                {grant.revoked_at && <span>لغو: {grant.revoked_at}</span>}
                <span>حوزه: {grant.requires_os_permission}</span>
              </div>
              <ul className="permission-scope">
                {grant.scope.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
              <div className="permission-actions">
                {grant.state !== 'DENIED' && (
                  <button
                    type="button"
                    className="button button-quiet button-compact"
                    onClick={() => onRevoke(grant.id)}
                    disabled={busy === grant.id || grant.state !== 'GRANTED'}
                    aria-label={`لغو مجوز ${grant.title}`}
                  >
                    <Icon name="close" size={14} /> لغو
                  </button>
                )}
                {grant.state === 'GRANTED' && (
                  <button
                    type="button"
                    className="button button-quiet button-compact"
                    onClick={() => onRecheck?.(grant.capability_ids[0] ?? '')}
                    disabled={busy !== null || !grant.capability_ids.length}
                    aria-label={`بررسی دوباره ${grant.title}`}
                  >
                    <Icon name="refresh" size={14} /> بررسی دوباره
                  </button>
                )}
                {grant.state === 'NOT_REQUESTED' && (
                  <button
                    type="button"
                    className="button button-quiet button-compact"
                    onClick={() => onDeny(grant.id)}
                    disabled={busy === grant.id}
                    aria-label={`فعلاً نه برای ${grant.title}`}
                  >
                    فعلاً نه
                  </button>
                )}
                {grant.state !== 'GRANTED' && (
                  <button
                    type="button"
                    className="button button-primary button-compact"
                    onClick={() => onGrant(grant.id)}
                    disabled={busy === grant.id}
                    aria-label={`اجازه می‌دهم برای ${grant.title}`}
                  >
                    <Icon name="check" size={14} /> اجازه می‌دهم
                  </button>
                )}
              </div>
            </article>
          ))}
        </div>
      ))}

      {!status.onboarding_completed && (
        <div className="permission-finish">
          <button
            type="button"
            className="button button-primary"
            onClick={onComplete}
            disabled={busy !== null || pending.length === status.total}
          >
            <Icon name="check" size={15} /> پایان راه‌اندازی
          </button>
          <small>
            {pending.length === status.total
              ? 'دست‌کم یک گروه را انتخاب کنید تا راه‌اندازی بسته شود.'
              : 'پس از پایان، این بخش فقط وضعیت را نشان می‌دهد.'}
          </small>
        </div>
      )}
    </section>
  );
}
