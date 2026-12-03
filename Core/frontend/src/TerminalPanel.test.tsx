// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { api } from './api';
import { TerminalPanel } from './TerminalPanel';

vi.mock('./api', () => ({
  ApiError: class ApiError extends Error {},
  api: {
    terminal: vi.fn(),
    terminalProfile: vi.fn(),
    executeAction: vi.fn(),
    approveAction: vi.fn(),
    shellWorkspace: vi.fn(async () => ({
      workspace: '/data/data/com.termux/files/home',
    })),
    shellHistory: vi.fn(async () => ({ items: [] })),
    executeShell: vi.fn(),
  },
}));

const audit = {
  state: 'AVAILABLE',
  generated_at: '2026-12-01T00:00:00Z',
  shell: {
    path: '/data/data/com.termux/files/usr/bin/zsh',
    name: 'zsh',
    version: '5.9',
    zsh_available: true,
  },
  environment: {},
  tools: {},
  configs: [],
  startup_ms: 12,
  termux: { properties_exists: true, font_exists: true, font_bytes: 128 },
  profile: {},
  recommendations: [],
  profiles: [],
};

beforeEach(() => {
  vi.mocked(api.terminal).mockResolvedValue({ audit, profiles: [] });
});

afterEach(cleanup);

describe('TerminalPanel — shell tab (relocated from the assistant view)', () => {
  it('renders the shell tab alongside the existing terminal tabs', async () => {
    render(<TerminalPanel />);
    const tabs = await screen.findAllByRole('tab');
    const labels = tabs.map((tab) => tab.textContent);
    expect(labels).toContain('پوسته');
    // the three pre-existing tabs are still there (nothing lost by the move)
    expect(labels).toContain('نمای کلی');
    expect(labels).toContain('پروفایل‌ها');
    expect(labels).toContain('پیکربندی');
  });

  it('loads the live shell workspace and history when the shell tab opens', async () => {
    render(<TerminalPanel />);
    fireEvent.click(await screen.findByRole('tab', { name: 'پوسته' }));

    expect(await screen.findByText('پوستهٔ مستقیم')).toBeTruthy();
    expect(screen.getByText('اجرای دستور با تأیید شما')).toBeTruthy();
    expect(api.shellWorkspace).toHaveBeenCalledTimes(1);
    expect(api.shellHistory).toHaveBeenCalledTimes(1);
    // workspace comes from the Core (full path in the tooltip, tail in the label)
    expect(screen.getByTitle('/data/data/com.termux/files/home')).toBeTruthy();
    expect(screen.getByText('home')).toBeTruthy();
  });

  it('keeps the shell execution gate visible until Core reports the state', async () => {
    render(<TerminalPanel shellExecEnabled={null} />);
    fireEvent.click(await screen.findByRole('tab', { name: 'پوسته' }));
    // never claims the shell is ready while the state is unknown
    expect(await screen.findByText(/تا مشخص شدن وضعیت، اجرای دستور متوقف است/)).toBeTruthy();
  });
});
