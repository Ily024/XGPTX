import type { InChatApproval } from './approval';

/**
 * Frontend-only projection of a typed memory action awaiting approval.
 *
 * The backend ExecutionGateway remains the only mutation path. This module
 * never calls the API; it only turns the approval payload into a safe,
 * human-readable preview for the existing chat approval card.
 */
export type MemoryProposalKind = 'save' | 'update' | 'delete' | 'restore';

export type MemoryProposal = {
  kind: MemoryProposalKind;
  actionLabel: string;
  approveLabel: string;
  description: string;
  title: string;
  category: string;
  contentPreview: string;
  memoryId: string;
  hard: boolean;
  secretRedacted: boolean;
};

const MEMORY_ACTION = /^memory\.(save|update|delete|restore)$/;

// Conservative masking so a proposal preview never renders obvious secrets.
// The backend already rejects secret-like memory content; this is defence in
// depth for the UI only and does not replace that check.
const SECRET_PATTERNS: RegExp[] = [
  /\bsk-[A-Za-z0-9_-]{8,}\b/g,
  /\bgh[pousr]_[A-Za-z0-9]{8,}\b/g,
  /\bAKIA[0-9A-Z]{12,}\b/g,
  /\bBearer\s+[A-Za-z0-9._~+/-]{8,}=*/gi,
  /(?:password|passwd|secret|token|api[_-]?key)\s*[:=]\s*["']?[^\s"']{4,}/gi,
];

export function memoryProposalKind(actionId: string): MemoryProposalKind | null {
  const match = MEMORY_ACTION.exec(actionId);
  return match ? (match[1] as MemoryProposalKind) : null;
}

export function redactSecrets(text: string): { text: string; redacted: boolean } {
  let redacted = false;
  let output = text;
  for (const pattern of SECRET_PATTERNS) {
    output = output.replace(pattern, () => {
      redacted = true;
      return '[محرمانه]';
    });
  }
  return { text: output, redacted };
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : {};
}

function preview(value: unknown, limit = 240): { text: string; redacted: boolean } {
  const text = asString(value).replace(/\s+/g, ' ');
  const masked = redactSecrets(text);
  return {
    text: masked.text.length > limit ? `${masked.text.slice(0, limit)}…` : masked.text,
    redacted: masked.redacted,
  };
}

const LABELS: Record<MemoryProposalKind, { action: string; approve: string; description: string }> = {
  save: {
    action: 'ذخیرهٔ حافظه',
    approve: 'بله، ذخیره کن',
    description: 'این مورد به‌عنوان حافظهٔ پایدار ذخیره شود؟ فقط با تأیید شما ثبت می‌شود.',
  },
  update: {
    action: 'به‌روزرسانی حافظه',
    approve: 'بله، به‌روزرسانی کن',
    description: 'محتوای این حافظه با پیشنهاد زیر جایگزین شود؟ نسخهٔ قبلی در تاریخچه می‌ماند.',
  },
  delete: {
    action: 'حذف حافظه',
    approve: 'بله، حذف کن',
    description: 'این حافظه از حافظهٔ فعال خارج شود؟ حذف نرم قابل بازگردانی است.',
  },
  restore: {
    action: 'بازگردانی حافظه',
    approve: 'بله، بازگردان',
    description: 'این حافظهٔ حذف‌شده دوباره فعال شود؟',
  },
};

export function deriveMemoryProposal(approval: InChatApproval): MemoryProposal | null {
  const kind = memoryProposalKind(approval.actionId);
  if (!kind) return null;

  const params = asRecord(approval.params);
  const patch = asRecord(params.patch);
  const isUpdate = kind === 'update';
  const content = preview(isUpdate ? patch.content : params.content);
  const hard = params.hard === true;

  const labels = LABELS[kind];
  const approveLabel =
    kind === 'delete' && hard ? 'بله، حذف قطعی' : labels.approve;
  const description =
    kind === 'delete' && hard
      ? 'این حافظه برای همیشه حذف شود؟ این کار قابل بازگردانی نیست.'
      : labels.description;

  return {
    kind,
    actionLabel: labels.action,
    approveLabel,
    description,
    title: asString(isUpdate ? patch.title : params.title),
    category: asString(isUpdate ? patch.category : params.category),
    contentPreview: content.text,
    memoryId: asString(params.memory_id),
    hard,
    secretRedacted: content.redacted,
  };
}

export function memoryApprovalNotice(kind: MemoryProposalKind): {
  title: string;
  message: string;
} {
  switch (kind) {
    case 'save':
      return {
        title: 'حافظه ذخیره شد',
        message: 'مورد جدید در حافظهٔ پایدار ثبت شد.',
      };
    case 'update':
      return {
        title: 'حافظه به‌روزرسانی شد',
        message: 'نسخهٔ قبلی در تاریخچهٔ حافظه باقی ماند.',
      };
    case 'delete':
      return {
        title: 'حافظه حذف شد',
        message: 'این مورد دیگر در بازیابی استفاده نمی‌شود.',
      };
    case 'restore':
      return {
        title: 'حافظه بازگردانی شد',
        message: 'این مورد دوباره فعال شد.',
      };
  }
}
