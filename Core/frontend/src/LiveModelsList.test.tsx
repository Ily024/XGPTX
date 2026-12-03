// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';

import type { LiveModelsReport } from './api';
import { LiveModelsList } from './LiveModelsList';

const report: LiveModelsReport = {
  checked_at: '2026-11-26T00:00:00Z',
  checked: 3,
  responsive_count: 1,
  excluded: { paid_or_unknown_price: 1, non_responsive: 1 },
  models: [
    {
      id: 'r1',
      route_key: 'openrouter-free::llama',
      name: 'Llama Free',
      description: '',
      context_length: 8000,
      max_output_tokens: 1000,
      input_modalities: ['text'],
      output_modalities: ['text'],
      supports_tools: false,
      supports_json: true,
      supports_reasoning: false,
      is_free: true,
      may_train_on_prompts: false,
      pricing: {},
      tasks: ['chat'],
      verified: {},
      priority: 10,
      state: 'UNVERIFIED',
      last_checked_at: null,
      last_successful_request_at: null,
      last_successful_check_at: null,
      catalog_verified: true,
      failure_reason: null,
      circuit: {
        state: 'CLOSED',
        failures: 0,
        cooldown_remaining_seconds: 0,
        opened_at: null,
        last_failure_at: null,
      },
      usage: {
        requests: 0,
        successes: 0,
        failures: 0,
        total_tokens: 0,
        average_latency_ms: 0,
        last_used_at: null,
      },
      ping_http_status: 200,
      ping_ok: true,
      http_status: 200,
      latency_ms: 345,
      speed: 'fast',
      responsive: true,
      score: 90,
      rank: 1,
      reason: null,
    },
  ],
  rejected: [],
} as unknown as LiveModelsReport;

describe('LiveModelsList', () => {
  it('renders only responsive free models with LTR route keys and RTL text', () => {
    const { container } = render(<LiveModelsList report={report} />);
    expect(screen.getByText('Llama Free')).toBeTruthy();
    expect(screen.getByText('openrouter-free::llama').getAttribute('dir')).toBe('ltr');
    expect(screen.getByText(/پاسخگو: 1/)).toBeTruthy();
    expect(screen.getByText(/پولی\/ناشناخته/)).toBeTruthy();
    expect(container.querySelectorAll('.gateway-live-item')).toHaveLength(1);
  });

  it('shows a recovery hint when no model responds', () => {
    render(<LiveModelsList report={{ ...report, models: [], responsive_count: 0 }} />);
    expect(screen.getByText(/تشخیص زنده/)).toBeTruthy();
  });

  it('summarises rejection reasons as categories without echoing raw upstream text', () => {
    const rejected = {
      ...report.models[0],
      route_key: 'openrouter-free::rejected',
      name: 'Rejected Route',
      reason: '401 unauthorized sk-LEAK-DO-NOT-SHOW',
      http_status: 401,
      ping_http_status: 200,
    };
    render(<LiveModelsList report={{ ...report, rejected: [rejected] }} />);
    expect(screen.getByText(/احراز هویت: 1/)).toBeTruthy();
    expect(document.body.textContent).not.toContain('sk-LEAK-DO-NOT-SHOW');
  });

  it('formats the check timestamp instead of printing raw UTC', () => {
    const { container } = render(<LiveModelsList report={report} />);
    expect(container.textContent).not.toContain('2026-11-26 00:00:00');
    expect(container.textContent).toMatch(/۱۴۰۵/);
  });

  it('renders cooling-down and deferred routes without inventing responsiveness', () => {
    const base = report.models[0];
    const cooling = {
      ...base,
      route_key: 'unorouter-auto::claude-sonnet-4:free',
      name: 'Claude Sonnet 4 (free)',
      responsive: false,
      ping_kind: 'skipped',
      failure_kind: 'rate_limited',
      retry_after_seconds: 9,
      reason: 'در دورهٔ خنک‌سازی پس از محدودیت نرخ است',
    };
    const deferred = {
      ...base,
      route_key: 'unorouter-auto::gemini-2.5-flash:free',
      name: 'Gemini 2.5 Flash (free)',
      responsive: false,
      ping_kind: 'skipped',
      failure_kind: 'probe_budget',
      reason: 'برای جلوگیری از اتمام سهمیه در این اجرا بررسی نشد',
    };
    const { container } = render(
      <LiveModelsList
        report={{
          ...report,
          models: [],
          responsive_count: 0,
          cooling_down: [cooling],
          deferred: [deferred],
          excluded: { ...report.excluded, cooling_down: 1, deferred_probe_budget: 1 },
        } as unknown as LiveModelsReport}
      />,
    );

    expect(screen.getByText(/در خنک‌سازی نرخ: 1/)).toBeTruthy();
    expect(screen.getByText(/بررسی‌نشده \(سهمیه\): 1/)).toBeTruthy();
    expect(screen.getByText('Claude Sonnet 4 (free)')).toBeTruthy();
    expect(screen.getByText('unorouter-auto::claude-sonnet-4:free').getAttribute('dir')).toBe(
      'ltr',
    );
    expect(screen.getByText('Gemini 2.5 Flash (free)')).toBeTruthy();
    expect(container.textContent).toContain('محدودیت نرخ');
    // Exactly the two skipped routes are rendered; neither is a responsive card.
    expect(container.querySelectorAll('.gateway-live-item')).toHaveLength(2);
  });

});
