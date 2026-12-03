// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { InChatApproval } from './approval';
import { deriveMemoryProposal } from './memoryProposal';
import { MemoryProposalCard } from './MemoryProposalCard';

afterEach(cleanup);

function makeApproval(
  actionId: string,
  params: Record<string, unknown>,
): InChatApproval {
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

function renderCard(approval: InChatApproval, busy = false) {
  const proposal = deriveMemoryProposal(approval);
  if (!proposal) throw new Error('expected a memory proposal');
  const onApprove = vi.fn();
  const onDeny = vi.fn();
  const view = render(
    <MemoryProposalCard
      approval={approval}
      proposal={proposal}
      busy={busy}
      onApprove={onApprove}
      onDeny={onDeny}
    />,
  );
  return { ...view, onApprove, onDeny, proposal };
}

describe('MemoryProposalCard', () => {
  it('shows the proposed save clearly and never claims it executed', () => {
    const { onApprove } = renderCard(
      makeApproval('memory.save', {
        category: 'preference',
        title: 'پاسخ کوتاه',
        content: 'کاربر پاسخ‌های کوتاه را ترجیح می‌دهد.',
      }),
    );

    expect(screen.getByText('ذخیرهٔ حافظه · نیازمند تأیید شما')).toBeTruthy();
    expect(screen.getByText('پاسخ کوتاه')).toBeTruthy();
    expect(screen.getByText('کاربر پاسخ‌های کوتاه را ترجیح می‌دهد.')).toBeTruthy();
    expect(screen.getByText('هیچ تغییری پیش از تأیید شما اجرا نمی‌شود.')).toBeTruthy();
    expect(onApprove).not.toHaveBeenCalled();
  });

  it('calls approve and deny handlers on explicit clicks', async () => {
    const user = userEvent.setup();
    const { onApprove, onDeny } = renderCard(
      makeApproval('memory.delete', { memory_id: 'mem_abcdef12', hard: false }),
    );

    await user.click(screen.getByRole('button', { name: 'بله، حذف کن' }));
    expect(onApprove).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('button', { name: 'رد پیشنهاد' }));
    expect(onDeny).toHaveBeenCalledTimes(1);
  });

  it('disables both actions while a decision is in flight', () => {
    renderCard(
      makeApproval('memory.update', {
        memory_id: 'mem_1',
        patch: { title: 'عنوان تازه', content: 'محتوای تازه' },
      }),
      true,
    );

    const approve = screen.getByRole('button', { name: 'بله، به‌روزرسانی کن' });
    const deny = screen.getByRole('button', { name: 'رد پیشنهاد' });
    expect((approve as HTMLButtonElement).disabled).toBe(true);
    expect((deny as HTMLButtonElement).disabled).toBe(true);
  });

  it('renders the target id and new content for updates', () => {
    renderCard(
      makeApproval('memory.update', {
        memory_id: 'mem_abcdef123456',
        patch: { title: 'عنوان تازه', content: 'محتوای تازه' },
      }),
    );

    expect(screen.getByText('mem_abcd')).toBeTruthy();
    expect(screen.getByText('محتوای پیشنهادی')).toBeTruthy();
    expect(screen.getByText('محتوای تازه')).toBeTruthy();
  });

  it('warns when secret-like text was masked', () => {
    renderCard(
      makeApproval('memory.save', {
        title: 'کلید',
        content: 'sk-abcdefgh12345678',
      }),
    );

    expect(
      screen.getByText('بخشی از متن شبیه راز بود و پیش از نمایش پوشانده شد.'),
    ).toBeTruthy();
    expect(screen.queryByText(/sk-abcdefgh12345678/)).toBeNull();
  });

  it('keeps Persian content direction-agnostic with dir="auto"', () => {
    const { container } = renderCard(
      makeApproval('memory.save', {
        title: 'ترجیح',
        content: 'کاربر پاسخ کوتاه را ترجیح می‌دهد.',
      }),
    );
    const content = container.querySelector('.memory-proposal-content dd');
    expect(content?.getAttribute('dir')).toBe('auto');
  });
});
