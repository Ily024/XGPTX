// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render } from '@testing-library/react';
import axe from 'axe-core';
import { Tabs } from './Tabs';
import { Sheet } from './Sheet';
import { CommandPalette, type PaletteEntry } from './CommandPalette';

afterEach(() => {
  cleanup();
  document.body.style.overflow = '';
});

async function violations(container: HTMLElement): Promise<string[]> {
  const results = await axe.run(container, {
    // jsdom does not compute layout colours, so contrast is verified visually.
    rules: { 'color-contrast': { enabled: false } },
  });
  return results.violations.map(
    (violation) => `${violation.id} (${violation.nodes.length}): ${violation.help}`,
  );
}

describe('shared components accessibility', () => {
  it('Tabs exposes a named tablist with selectable tabs', async () => {
    const { container } = render(
      <Tabs
        ariaLabel="فیلتر توانایی‌ها"
        value="all"
        onChange={() => undefined}
        items={[
          { id: 'all', label: 'همه', count: 3 },
          { id: 'attention', label: 'نیازمند توجه', count: 1, tone: 'warning' },
        ]}
      />,
    );
    expect(await violations(container)).toEqual([]);
  });

  it('Sheet is a labelled modal with reachable actions', async () => {
    const { container } = render(
      <Sheet
        open
        eyebrow="تأیید تک‌مصرف"
        title="اجرای این ابزار تأیید می‌خواهد"
        description="تأیید فقط برای همین پارامترها معتبر است."
        tone="warning"
        onClose={() => undefined}
        footer={
          <>
            <button type="button" className="button button-quiet">انصراف</button>
            <button type="button" className="button button-primary">تأیید و اجرا</button>
          </>
        }
      >
        <code dir="ltr">workspace.file.write</code>
      </Sheet>,
    );
    expect(await violations(container)).toEqual([]);
  });

  it('CommandPalette is a labelled dialog with a named search field', async () => {
    const entries: PaletteEntry[] = [
      { id: 'assistant', label: 'دستیار', hint: 'گفتگو', group: 'ناوبری', icon: 'sparkles', run: () => undefined },
      { id: 'terminal', label: 'ترمینال', hint: 'پروفایل‌ها', group: 'ناوبری', icon: 'code', run: () => undefined },
    ];
    const { container } = render(
      <CommandPalette open onClose={() => undefined} entries={entries} />,
    );
    expect(await violations(container)).toEqual([]);
  });
});
