// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Tabs } from './Tabs';
import { Sheet } from './Sheet';
import { CommandPalette, type PaletteEntry } from './CommandPalette';

afterEach(() => {
  cleanup();
  document.body.style.overflow = '';
});

describe('Tabs', () => {
  const items = [
    { id: 'all', label: 'همه', count: 3 },
    { id: 'available', label: 'در دسترس', count: 2 },
    { id: 'attention', label: 'نیازمند توجه', count: 1, tone: 'warning' as const },
  ];

  it('marks the active tab and exposes counts', () => {
    render(<Tabs ariaLabel="فیلتر" value="available" onChange={() => undefined} items={items} />);
    const tabs = screen.getAllByRole('tab');
    expect(tabs).toHaveLength(3);
    expect(tabs[1].getAttribute('aria-selected')).toBe('true');
    expect(tabs[0].getAttribute('aria-selected')).toBe('false');
    expect(tabs[2].textContent).toContain('1');
    expect(tabs[2].querySelector('.segmented-tab-count-warning')).not.toBeNull();
  });

  it('renders five long engineering tabs without hiding any label', () => {
    const engineering = [
      { id: 'overview', label: 'نمای کلی', count: 108 },
      { id: 'weaknesses', label: 'ضعفها', count: 12 },
      { id: 'innovations', label: 'قابلیتهای پیشنهادی', count: 4 },
      { id: 'plans', label: 'اولویتها', count: 7 },
      { id: 'environment', label: 'تشخیص محیط', count: 14 },
    ];
    render(<Tabs ariaLabel="بخشهای هوش مهندسی" value="environment" onChange={() => undefined} items={engineering} />);
    const tabs = screen.getAllByRole('tab');
    expect(tabs).toHaveLength(5);
    expect(tabs.filter((item) => item.getAttribute('aria-selected') === 'true')).toHaveLength(1);
    for (const item of engineering) {
      expect(screen.getByRole('tab', { name: new RegExp(item.label) })).toBeTruthy();
    }
    for (const tab of tabs) {
      expect(tab.hasAttribute('hidden')).toBe(false);
      expect(tab.style.display).not.toBe('none');
    }
  });

  it('selects on click', () => {
    const onChange = vi.fn();
    render(<Tabs ariaLabel="فیلتر" value="all" onChange={onChange} items={items} />);
    fireEvent.click(screen.getByRole('tab', { name: /در دسترس/ }));
    expect(onChange).toHaveBeenCalledWith('available');
  });

  it('moves with arrow keys and wraps', () => {
    const onChange = vi.fn();
    render(<Tabs ariaLabel="فیلتر" value="all" onChange={onChange} items={items} />);
    fireEvent.keyDown(screen.getByRole('tablist'), { key: 'ArrowLeft' });
    expect(onChange).toHaveBeenLastCalledWith('attention');
    fireEvent.keyDown(screen.getByRole('tablist'), { key: 'ArrowRight' });
    expect(onChange).toHaveBeenLastCalledWith('available');
  });

  it('jumps to the first and last tab with Home and End', () => {
    const onChange = vi.fn();
    render(<Tabs ariaLabel="فیلتر" value="available" onChange={onChange} items={items} />);
    fireEvent.keyDown(screen.getByRole('tablist'), { key: 'Home' });
    expect(onChange).toHaveBeenLastCalledWith('all');
    fireEvent.keyDown(screen.getByRole('tablist'), { key: 'End' });
    expect(onChange).toHaveBeenLastCalledWith('attention');
  });
});

describe('Sheet', () => {
  it('renders nothing while closed', () => {
    const { container } = render(<Sheet open={false} title="بسته" onClose={() => undefined} />);
    expect(container.innerHTML).toBe('');
  });

  it('renders a labelled dialog and closes on Escape', () => {
    const onClose = vi.fn();
    render(
      <Sheet open title="تأیید اجرا" eyebrow="تک‌مصرف" onClose={onClose}>
        <p>پارامترها</p>
      </Sheet>,
    );
    expect(screen.getByRole('dialog').getAttribute('aria-label')).toBe('تأیید اجرا');
    expect(screen.getByText('پارامترها')).toBeTruthy();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('closes from the backdrop and locks page scroll while open', () => {
    const onClose = vi.fn();
    const { rerender } = render(<Sheet open title="تأیید" onClose={onClose} />);
    expect(document.body.style.overflow).toBe('hidden');
    const closers = screen.getAllByRole('button', { name: 'بستن' });
    expect(closers).toHaveLength(2);
    fireEvent.click(closers[1]);
    expect(onClose).toHaveBeenCalled();
    rerender(<Sheet open={false} title="تأیید" onClose={onClose} />);
    expect(document.body.style.overflow).toBe('');
  });
});

describe('CommandPalette', () => {
  const entries: PaletteEntry[] = [
    { id: 'assistant', label: 'دستیار', hint: 'گفتگو', group: 'ناوبری', icon: 'sparkles', run: vi.fn() },
    { id: 'terminal', label: 'ترمینال', hint: 'پروفایل‌ها', group: 'ناوبری', icon: 'code', run: vi.fn() },
    { id: 'refresh', label: 'تازه‌سازی', hint: 'همه داده‌ها', group: 'اقدام‌ها', icon: 'refresh', run: vi.fn() },
  ];

  it('filters entries and shows a Persian empty state', async () => {
    const user = userEvent.setup();
    render(<CommandPalette open onClose={() => undefined} entries={entries} />);
    const input = screen.getByRole('textbox', { name: 'جستجوی سریع' });
    await user.type(input, 'ترمینال');
    expect(screen.getByText('ترمینال')).toBeTruthy();
    expect(screen.queryByText('دستیار')).toBeNull();
    await user.clear(input);
    await user.type(input, 'چیزی که نیست');
    expect(screen.getByText('چیزی با این عبارت پیدا نشد.')).toBeTruthy();
  });

  it('runs the highlighted entry with Enter', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const first = vi.fn();
    const second = vi.fn();
    render(
      <CommandPalette
        open
        onClose={onClose}
        entries={[
          { ...entries[0], run: first },
          { ...entries[1], run: second },
        ]}
      />,
    );
    const input = screen.getByRole('textbox', { name: 'جستجوی سریع' });
    await user.type(input, '{ArrowDown}{Enter}');
    expect(onClose).toHaveBeenCalled();
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
  });

  it('closes on Escape from anywhere and restores scroll', async () => {
    const onClose = vi.fn();
    const { unmount } = render(<CommandPalette open onClose={onClose} entries={entries} />);
    expect(document.body.style.overflow).toBe('hidden');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
    unmount();
    expect(document.body.style.overflow).toBe('');
  });

  it('focuses the search field when opened', async () => {
    render(<CommandPalette open onClose={() => undefined} entries={entries} />);
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole('textbox', { name: 'جستجوی سریع' })),
    );
  });
});
