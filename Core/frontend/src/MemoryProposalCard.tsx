import type { InChatApproval } from './approval';
import type { MemoryProposal } from './memoryProposal';
import { Icon } from './Icon';

/**
 * Memory-aware approval card. It reuses the existing `.approval-card` shell and
 * approve/deny callbacks, so the typed gateway and approval lifecycle are
 * unchanged; only the preview is richer and action-specific.
 */
export function MemoryProposalCard({
  approval,
  proposal,
  busy,
  onApprove,
  onDeny,
}: {
  approval: InChatApproval;
  proposal: MemoryProposal;
  busy: boolean;
  onApprove: () => void;
  onDeny: () => void;
}) {
  return (
    <div
      className={`approval-card memory-proposal-card memory-proposal-${proposal.kind}`}
      role="group"
      aria-label={`پیشنهاد ${proposal.actionLabel}، نیازمند تأیید`}
    >
      <div className="approval-card-head">
        <Icon name="memory" size={15} />
        <strong>{proposal.actionLabel} · نیازمند تأیید شما</strong>
      </div>
      <p>{proposal.description}</p>
      <dl className="memory-proposal-body">
        {proposal.title && (
          <div>
            <dt>عنوان</dt>
            <dd dir="auto">{proposal.title}</dd>
          </div>
        )}
        {proposal.category && (
          <div>
            <dt>دسته</dt>
            <dd>
              <code dir="ltr">{proposal.category}</code>
            </dd>
          </div>
        )}
        {proposal.memoryId && (
          <div>
            <dt>شناسه</dt>
            <dd>
              <code dir="ltr">{proposal.memoryId.slice(0, 8)}</code>
            </dd>
          </div>
        )}
        {proposal.contentPreview && (
          <div className="memory-proposal-content">
            <dt>{proposal.kind === 'update' ? 'محتوای پیشنهادی' : 'محتوا'}</dt>
            <dd dir="auto">{proposal.contentPreview}</dd>
          </div>
        )}
      </dl>
      {proposal.secretRedacted && (
        <div className="memory-proposal-warning">
          <Icon name="shieldCheck" size={13} />
          بخشی از متن شبیه راز بود و پیش از نمایش پوشانده شد.
        </div>
      )}
      <div className="approval-meta">
        <span>
          عملیات: <code dir="ltr">{approval.actionId}</code>
        </span>
        <span>
          تأیید: <code dir="ltr">{approval.approvalId.slice(0, 12)}</code>
        </span>
        {approval.risk && <span>سطح خطر: {approval.risk}</span>}
      </div>
      <div className="approval-card-actions">
        <button
          type="button"
          className="button button-primary"
          onClick={onApprove}
          disabled={busy}
          aria-label={proposal.approveLabel}
        >
          {busy ? (
            <span className="spinner spinner-small" />
          ) : (
            <Icon name="check" size={14} />
          )}
          <span>{proposal.approveLabel}</span>
        </button>
        <button
          type="button"
          className="button button-quiet"
          onClick={onDeny}
          disabled={busy}
        >
          رد پیشنهاد
        </button>
      </div>
      <p className="memory-proposal-note">
        <Icon name="lock" size={12} />
        هیچ تغییری پیش از تأیید شما اجرا نمی‌شود.
      </p>
    </div>
  );
}
