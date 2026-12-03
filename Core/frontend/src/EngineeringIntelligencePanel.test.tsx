// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { api } from './api';
import { EngineeringIntelligencePanel } from './EngineeringIntelligencePanel';

vi.mock('./api', () => ({
  ApiError: class ApiError extends Error {},
  api: {
    engineering: vi.fn(async () => ({})),
    engineeringAnswer: vi.fn(async () => ({})),
  },
}));

const snapshot = {
  generated_at: '2026-11-27T13:00:00Z',
  cache: 'miss',
  read_only: true,
  engine: 'SelfEngineeringEngine',
  knowledge_graph: {
    generated_at: '2026-11-27T13:00:00Z',
    source: 'live AST scan + canonical registries + database evidence',
    counts: { claims: 2, source_modules: 42, test_files: 20 },
    claims: [
      {
        id: 'component:missions',
        category: 'component',
        subject: 'Core/xgpt_os/core/missions.py',
        statement: 'classes=1',
        source: 'Core/xgpt_os/core/missions.py (AST source scan)',
        verification_status: 'SOURCE_VERIFIED',
        confidence: 'high',
        runtime_state: null,
        last_validated_at: '2026-11-27T13:00:00Z',
      },
    ],
    components: [],
    imports: {},
    tests: {},
    derived_knowledge: {},
  },
  self_critic: [
    {
      id: 'critic:evidence-gap',
      severity: 'critical',
      what: '1 مأموریت عملیاتی بدون شاهد اجرا',
      where: 'missions + mission_events',
      why: 'متن مدل شماره شاهد نیست',
      impact: 'گزارش موفقیت بدون شاهد اجرا',
      repair: 'الزام tool_result',
      dependencies: ['MissionManager'],
      measurement: 'تست رگرسیون',
      evidence: ['mission_events:tool_result'],
      confidence: 'high',
    },
  ],
  innovations: [
    {
      id: 'innovation:evidence-reliability-score',
      title: 'شاخص اعتماد مبتنی بر شاهد اجرا',
      composition: ['MissionLearningEngine'],
      user_value: 'high',
      technical_feasibility: 'high',
      architectural_compatibility: 'high',
      required_components: [],
      required_permissions: [],
      implementation_cost: 'medium',
      reliability_risks: [],
      security_implications: 'read-only',
      measurable_benefit: 'کاهش موفقیت بدون شاهد',
      status: 'PROPOSED',
      evidence: [],
    },
  ],
  improvements: [],
  mission_learning: { sample_size: 3, patterns: [] },
  development: null,
  healing: [],
  safety: { model_prose_is_not_evidence: true },
  environment_diagnosis: {
    generated_at: '2026-11-28T00:00:00Z',
    read_only: true,
    state: 'DEGRADED',
    engine: 'SelfEngineeringEngine + SelfAudit + PermissionCenter',
    dimensions: [
      {
        id: 'process_dashboard',
        title: 'پردازش و داشبورد',
        state: 'VERIFIED',
        source: 'SelfAccessDiagnostic + SelfAudit/diagnostics.port',
        evidence: ['bind=127.0.0.1:41813'],
        can_prove: 'پورت تک داشبورد را نشان میدهد.',
        cannot_prove: 'نمایش فیزیکی صفحه را اثبات نمیکند.',
        approval_required: false,
      },
      {
        id: 'tests',
        title: 'وضعیت آزمونها',
        state: 'NOT_COLLECTED',
        source: 'SelfAudit health_dimensions.tests',
        evidence: ['collected=false'],
        can_prove: 'فقدان شاهد آزمون را نشان میدهد.',
        cannot_prove: 'سبز بودن آزمونها را اثبات نمیکند.',
        approval_required: false,
      },
    ],
    findings: [
      {
        id: 'diagnosis:provider-state',
        severity: 'warning',
        title: 'دروازه مدل DEGRADED است',
        detail: 'برخی مسیرها نامعتبراند.',
        remediation: 'کلیدها را بررسی کن.',
        auto_fixable: false,
        requires_approval: true,
      },
    ],
    limits: ['اجرای شل در این اسکن انجام نمیشود.'],
    evidence_rule: 'States come from cached live evidence only.',
  },
};

beforeEach(() => {
  vi.mocked(api.engineering).mockResolvedValue(snapshot as never);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('EngineeringIntelligencePanel', () => {
  it('shows source-bound claims and evidence-bound weaknesses', async () => {
    render(<EngineeringIntelligencePanel />);

    expect(await screen.findByText('هوش مهندسی خودسازمانده')).toBeTruthy();
    expect(screen.getByText('live AST scan + canonical registries + database evidence')).toBeTruthy();
    expect(screen.getByText(/SOURCE_VERIFIED/)).toBeTruthy();

    fireEvent.click(screen.getByRole('tab', { name: /ضعفها/ }));
    expect(await screen.findByText(/مأموریت عملیاتی بدون شاهد اجرا/)).toBeTruthy();
    expect(screen.getByText(/mission_events:tool_result/)).toBeTruthy();
    expect(api.engineering).toHaveBeenCalledWith(false);
  });

  it('marks a resolved historical finding instead of showing it as current', async () => {
    const historical = JSON.parse(JSON.stringify(snapshot));
    historical.self_critic = [
      {
        ...snapshot.self_critic[0],
        id: 'critic:repeated-failure:general.chat',
        severity: 'low',
        what: 'intent=general.chat failed 3 times (تاریخی)',
        active: false,
        last_seen_at: '2026-11-25T00:00:00Z',
        occurrences_recent: 0,
        succeeded_since: true,
        recency_window_hours: 72,
      },
    ];
    vi.mocked(api.engineering).mockResolvedValue(historical as never);
    render(<EngineeringIntelligencePanel />);

    expect(await screen.findByText('هوش مهندسی خودسازمانده')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('tab')[1]);
    expect(await screen.findByText('تاریخی')).toBeTruthy();
    expect(screen.getByText(/پس از آن موفقیت ثبت شده/)).toBeTruthy();
  });

  it('explains the live environment without offering a repair action', async () => {
    render(<EngineeringIntelligencePanel />);

    expect(await screen.findByText('هوش مهندسی خودسازمانده')).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: /تشخیص محیط/ }));
    expect(await screen.findByText(/پردازش و داشبورد/)).toBeTruthy();
    expect(screen.getByText(/127.0.0.1:41813/)).toBeTruthy();
    expect(screen.getByText(/نمایش فیزیکی صفحه را اثبات نمیکند/)).toBeTruthy();
    expect(screen.getByText(/دروازه مدل DEGRADED است/)).toBeTruthy();
    expect(screen.getByText(/مرزهای صداقت تشخیص/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /اعمال|اجرا|repair|heal/ })).toBeNull();
    expect(api.engineering).toHaveBeenCalledWith(false);
  });
});
