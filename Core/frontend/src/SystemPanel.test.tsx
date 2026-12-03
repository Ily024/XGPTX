// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { api } from './api';
import { SystemPanel } from './SystemPanel';

vi.mock('./api', () => ({
  ApiError: class ApiError extends Error {},
  api: {
    diagnostics: vi.fn(async () => ({})),
    audit: vi.fn(async () => ({ items: [] })),
    selfcheck: vi.fn(async () => ({})),
    healSelfcheck: vi.fn(async () => ({})),
    dashboardHealth: vi.fn(async () => ({})),
    dashboardHealthHeal: vi.fn(async () => ({})),
  },
}));

const snapshot = {
  state: 'HEALTHY',
  checked_at: '2026-11-25T00:00:00Z',
  duration_ms: 12,
  counts: { total: 12, ok: 12, warning: 0, error: 0 },
  checks: [],
  repairs: [],
};

const report = {
  state: 'DEGRADED',
  checked_at: '2026-11-25T00:00:00Z',
  duration_ms: 34,
  health_score: 90,
  counts: { critical: 0, warning: 1, info: 0, diagnoses: 1 },
  diagnoses: [
    {
      id: 'missions:recent-failures',
      severity: 'warning',
      title: '8 مأموریت historical ناموفق',
      cause: 'شکستهای ۲۴ ساعت اخیر',
      remediation: 'وضعیت فعلی ارائهدهنده را ببینید',
      evidence: {
        total: 8,
        window: { hours: 24, basis: 'updated_at' },
        last_completed_at: '2026-11-25T00:00:00Z',
      },
      repair: null,
      auto_fixable: false,
      confidence: 'medium',
    },
  ],
  upgrade_plan: [],
  coverage: {
    capabilities: 12,
    available: 12,
    never_checked: [],
    actions: 23,
    tools: 23,
    with_actions: [],
    probe_only: [],
  },
  evidence: {},
  auto_repairs: [],
  health_dimensions: {
    current_runtime: {
      diagnostics_state: 'HEALTHY',
      supervisor_state: 'running',
      database_state: 'ok',
    },
    provider: {
      check_status: 'ok',
      aggregate_state: 'AVAILABLE',
      available_routes: ['kilo-gateway'],
      auth_failed_routes: [],
    },
    recent_missions: {
      window: { hours: 24, basis: 'updated_at' },
      recent_failure_count: 8,
      recent_completed_count: 1,
      last_completed_at: '2026-11-25T00:00:00Z',
      newest_outcome: { status: 'completed' },
      failures_after_last_success: false,
      success_after_last_failure: true,
    },
    tests: { collected: false, reason: 'suites run separately' },
  },
};

// Mirrors Core/xgpt_os/core/dashboard_health.py SECTION_SOURCES (NAV order).
const NAV_SECTIONS: Array<[string, string]> = [
  ['assistant', 'دستیار'],
  ['missions', 'وظایف'],
  ['capabilities', 'دستگاه'],
  ['project', 'پروژه'],
  ['gateway', 'مدل و اتصال'],
  ['brain', 'دانش پروژه'],
  ['engineering', 'مهندسی خودسازمانده'],
  ['terminal', 'ترمینال پیشرفته'],
  ['tools', 'ابزارها'],
  ['system', 'سلامت سیستم'],
  ['settings', 'تنظیمات'],
];

const sectionHealth = {
  checked_at: '2026-11-25T00:00:00Z',
  status: 'PASS' as const,
  score: 100,
  cache: 'fresh' as const,
  sections: NAV_SECTIONS.map(([id, label]) => ({
    id,
    label,
    status: 'PASS' as const,
    repair: null as string | null,
    sources: [{ id, status: 'PASS' as const, detail: 'شواهد زندهٔ سوند', repair: null as string | null }],
  })),
  repairs: [{ id: 'catalog.refresh', label: 'تازه‌سازی کاتالوگ مدل‌ها' }],
};

beforeEach(() => {
  vi.mocked(api.diagnostics).mockResolvedValue(snapshot as never);
  vi.mocked(api.audit).mockResolvedValue({ items: [] } as never);
  vi.mocked(api.selfcheck).mockResolvedValue(report as never);
  vi.mocked(api.dashboardHealth).mockResolvedValue(sectionHealth as never);
  vi.mocked(api.dashboardHealthHeal).mockResolvedValue({
    attempted: [{ id: 'catalog.refresh', section: 'gateway', ok: true }],
    audit: null,
    health: { ...sectionHealth, status: 'WARN', score: 70, cache: 'fresh' },
  } as never);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('SystemPanel selfcheck intelligence', () => {
  it('keeps the warning score but labels every evidence dimension', async () => {
    render(<SystemPanel />);

    fireEvent.click(await screen.findByRole('tab', { name: /خودآزمایی/ }));
    expect((await screen.findAllByText('90')).length).toBeGreaterThan(0);
    expect(screen.getByText('نیازمند توجه')).toBeTruthy();
    expect(screen.getByText(/امتیاز = ۱۰۰/)).toBeTruthy();
    expect(screen.getByText(/رانتایم اکنون/)).toBeTruthy();
    expect(screen.getAllByText(/ارائهدهنده/).length).toBeGreaterThan(0);
    expect(screen.getByText(/مأموریتها \(۲۴ ساعت\)/)).toBeTruthy();
    expect(screen.getByText(/وارد امتیاز نشدهاند/)).toBeTruthy();
    expect(screen.getByText(/پوشش توانایی\/ابزار/)).toBeTruthy();
    expect(screen.getByText(/هرگز کاوش‌نشده/)).toBeTruthy();
    expect(screen.queryByText(/هرگز آزمون‌نشده/)).toBeNull();
  });
});

describe('SystemPanel section health agent', () => {
  it('renders every navigation section with live status by default', async () => {
    render(<SystemPanel />);

    // The sections tab is the default view of the panel.
    expect(await screen.findByText('امتیاز سلامت بخش‌ها')).toBeTruthy();
    for (const [, label] of NAV_SECTIONS) {
      expect(screen.getAllByText(label).length).toBeGreaterThan(0);
    }
    expect(screen.getByText(/11 بخش سالم از 11/)).toBeTruthy();
    expect(api.dashboardHealth).toHaveBeenCalled();
  });

  it('detects and auto-repairs broken sections through the allowlisted heal', async () => {
    render(<SystemPanel />);

    const healButton = await screen.findByRole('button', {
      name: /تشخیص و اصلاح خودکار/,
    });
    fireEvent.click(healButton);
    expect(await screen.findByText(/اصلاح مجاز روی بخش‌های ناسالم/)).toBeTruthy();
    expect(api.dashboardHealthHeal).toHaveBeenCalledTimes(1);
    // the notice carries the healed payload (score comes from the heal result)
    expect(screen.getByText(/امتیاز جدید 70/)).toBeTruthy();
  });

  it('shows the allowlisted repair key on unhealthy sections', async () => {
    vi.mocked(api.dashboardHealth).mockResolvedValue({
      ...sectionHealth,
      status: 'FAIL',
      score: 40,
      sections: sectionHealth.sections.map((section) =>
        section.id === 'gateway'
          ? {
              ...section,
              status: 'FAIL' as const,
              repair: 'catalog.refresh',
              sources: [
                { id: 'providers', status: 'FAIL' as const, detail: 'پاسخی از مدل نمی‌آید', repair: 'catalog.refresh' },
              ],
            }
          : section,
      ),
    } as never);

    render(<SystemPanel />);

    expect(await screen.findByText('خراب', { selector: 'span' })).toBeTruthy();
    expect(screen.getByText(/catalog\.refresh/)).toBeTruthy();
  });
});
