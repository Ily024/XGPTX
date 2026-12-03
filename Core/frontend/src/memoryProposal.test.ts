import { describe, expect, it } from 'vitest';
import type { InChatApproval } from './approval';
import {
  deriveMemoryProposal,
  memoryApprovalNotice,
  memoryProposalKind,
  redactSecrets,
} from './memoryProposal';

function approval(actionId: string, params: Record<string, unknown>): InChatApproval {
  return {
    approvalId: 'apr_1234567890abcdef',
    actionId,
    command: '',
    params,
    paramsSummary: '',
    risk: 'MEDIUM',
    source: 'autopilot',
  };
}

describe('memoryProposalKind', () => {
  it('recognizes only typed memory actions', () => {
    expect(memoryProposalKind('memory.save')).toBe('save');
    expect(memoryProposalKind('memory.update')).toBe('update');
    expect(memoryProposalKind('memory.delete')).toBe('delete');
    expect(memoryProposalKind('memory.restore')).toBe('restore');
    expect(memoryProposalKind('terminal.profile.apply')).toBeNull();
    expect(memoryProposalKind('memory.save.extra')).toBeNull();
  });
});

describe('deriveMemoryProposal', () => {
  it('projects a save proposal with title, category and content', () => {
    const proposal = deriveMemoryProposal(
      approval('memory.save', {
        category: 'preference',
        title: 'پاسخ کوتاه',
        content: 'کاربر پاسخ‌های کوتاه را ترجیح می‌دهد.',
        tags: [],
        confidence: 0.8,
        kind: 'user',
      }),
    );

    expect(proposal).not.toBeNull();
    expect(proposal?.kind).toBe('save');
    expect(proposal?.actionLabel).toBe('ذخیرهٔ حافظه');
    expect(proposal?.approveLabel).toBe('بله، ذخیره کن');
    expect(proposal?.title).toBe('پاسخ کوتاه');
    expect(proposal?.category).toBe('preference');
    expect(proposal?.contentPreview).toBe('کاربر پاسخ‌های کوتاه را ترجیح می‌دهد.');
    expect(proposal?.memoryId).toBe('');
  });

  it('projects an update proposal from the patch and target id', () => {
    const proposal = deriveMemoryProposal(
      approval('memory.update', {
        memory_id: 'mem_abcdef123456',
        patch: { title: 'پاسخ خیلی کوتاه', content: 'محتوای تازه' },
      }),
    );

    expect(proposal?.kind).toBe('update');
    expect(proposal?.approveLabel).toBe('بله، به‌روزرسانی کن');
    expect(proposal?.title).toBe('پاسخ خیلی کوتاه');
    expect(proposal?.contentPreview).toBe('محتوای تازه');
    expect(proposal?.memoryId).toBe('mem_abcdef123456');
  });

  it('describes a soft delete as reversible and a hard delete as final', () => {
    const soft = deriveMemoryProposal(
      approval('memory.delete', { memory_id: 'mem_1', hard: false }),
    );
    const hard = deriveMemoryProposal(
      approval('memory.delete', { memory_id: 'mem_1', hard: true }),
    );

    expect(soft?.description).toContain('قابل بازگردانی');
    expect(soft?.approveLabel).toBe('بله، حذف کن');
    expect(soft?.hard).toBe(false);
    expect(hard?.description).toContain('قابل بازگردانی نیست');
    expect(hard?.approveLabel).toBe('بله، حذف قطعی');
    expect(hard?.hard).toBe(true);
  });

  it('projects a restore proposal', () => {
    const proposal = deriveMemoryProposal(
      approval('memory.restore', { memory_id: 'mem_2' }),
    );
    expect(proposal?.kind).toBe('restore');
    expect(proposal?.approveLabel).toBe('بله، بازگردان');
    expect(proposal?.memoryId).toBe('mem_2');
  });

  it('returns null for non-memory approvals', () => {
    expect(deriveMemoryProposal(approval('terminal.profile.apply', {}))).toBeNull();
  });

  it('masks secret-like content and flags it', () => {
    const proposal = deriveMemoryProposal(
      approval('memory.save', {
        title: 'کلید',
        content: 'کلید من sk-abcdefgh12345678 و password: hunter2 است',
      }),
    );

    expect(proposal?.secretRedacted).toBe(true);
    expect(proposal?.contentPreview).not.toContain('sk-abcdefgh12345678');
    expect(proposal?.contentPreview).not.toContain('hunter2');
    expect(proposal?.contentPreview).toContain('[محرمانه]');
  });

  it('bounds long content previews', () => {
    const proposal = deriveMemoryProposal(
      approval('memory.save', { title: 'بلند', content: 'x'.repeat(500) }),
    );
    expect(proposal?.contentPreview.length).toBeLessThanOrEqual(241);
    expect(proposal?.contentPreview.endsWith('…')).toBe(true);
  });
});

describe('redactSecrets', () => {
  it('reports whether it changed the text', () => {
    expect(redactSecrets('متن معمولی')).toEqual({ text: 'متن معمولی', redacted: false });
    const masked = redactSecrets('token=abcdef123456');
    expect(masked.redacted).toBe(true);
    expect(masked.text).not.toContain('abcdef123456');
  });
});

describe('memoryApprovalNotice', () => {
  it('returns a distinct notice for each action', () => {
    const titles = (['save', 'update', 'delete', 'restore'] as const).map(
      (kind) => memoryApprovalNotice(kind).title,
    );
    expect(new Set(titles).size).toBe(4);
    for (const kind of ['save', 'update', 'delete', 'restore'] as const) {
      const notice = memoryApprovalNotice(kind);
      expect(notice.title.length).toBeGreaterThan(0);
      expect(notice.message.length).toBeGreaterThan(0);
    }
  });
});
