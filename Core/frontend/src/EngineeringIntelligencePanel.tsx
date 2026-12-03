import { useCallback, useEffect, useState } from 'react';
import {
  api,
  ApiError,
  type EngineeringFinding,
  type EngineeringImprovement,
  type EngineeringProposal,
  type EngineeringSnapshot,
  type EnvironmentDiagnosisDimension,
  type EnvironmentDiagnosisFinding,
} from './api';
import { Icon } from './Icon';
import { Tabs, type TabItem } from './components/Tabs';

type EngineeringTab =
  | 'overview'
  | 'weaknesses'
  | 'innovations'
  | 'plans'
  | 'learning'
  | 'environment';

const SEVERITY_LABELS: Record<string, string> = {
  critical: 'بحرانی',
  high: 'بالا',
  medium: 'متوسط',
  low: 'کم',
};

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return 'ارتباط با موتور مهندسی خودسازمانده برقرار نشد.';
}

function FindingCard({ finding }: { finding: EngineeringFinding }) {
  return (
    <article className={`diagnosis-card diagnosis-${finding.severity}`}>
      <div className="diagnosis-head">
        <span className="diagnosis-severity">
          {SEVERITY_LABELS[finding.severity] ?? finding.severity}
        </span>
        <strong dir="auto">{finding.what}</strong>
        <span className="diagnosis-confidence">{finding.confidence}</span>
        {typeof finding.active === 'boolean' && (
          <span
            className="diagnosis-confidence"
            title={
              finding.last_seen_at
                ? `آخرین مشاهده: ${finding.last_seen_at.slice(0, 10)}`
                : undefined
            }
          >
            {finding.active ? 'فعال' : 'تاریخی'}
          </span>
        )}
      </div>
      <p className="diagnosis-cause" dir="auto">
        <b>محل شواهد:</b> {finding.where}
      </p>
      <p className="diagnosis-cause" dir="auto">
        <b>علت:</b> {finding.why}
      </p>
      <p className="diagnosis-fix" dir="auto">
        <Icon name="sparkles" size={14} />
        <span><b>اثر:</b> {finding.impact}</span>
      </p>
      <p className="diagnosis-fix" dir="auto">
        <Icon name="cpu" size={14} />
        <span><b>اصلاح:</b> {finding.repair}</span>
      </p>
      <details className="diagnosis-evidence">
        <summary>شواهد · <code dir="ltr">{finding.id}</code></summary>
        <div dir="auto">
          <p>معیار موفقیت: {finding.measurement}</p>
          <p>وابستگی‌ها: {finding.dependencies.join('، ') || '—'}</p>
          {typeof finding.active === 'boolean' && (
            <p>
              وضعیت: {finding.active ? 'فعال' : 'تاریخی'}
              {finding.last_seen_at
                ? ` · آخرین مشاهده: ${finding.last_seen_at.slice(0, 10)}`
                : ''}
              {typeof finding.occurrences_recent === 'number'
                ? ` · تکرار در پنجرهٔ ${finding.recency_window_hours ?? 72} ساعته: ${finding.occurrences_recent}`
                : ''}
              {finding.succeeded_since ? ' · پس از آن موفقیت ثبت شده' : ''}
            </p>
          )}
          <ul>
            {finding.evidence.map((item) => (
              <li key={item} dir="ltr">{item}</li>
            ))}
          </ul>
        </div>
      </details>
    </article>
  );
}

function ProposalCard({ proposal }: { proposal: EngineeringProposal }) {
  return (
    <article className="diagnosis-card diagnosis-info">
      <div className="diagnosis-head">
        <span className="diagnosis-severity">پیشنهاد</span>
        <strong dir="auto">{proposal.title}</strong>
        <span className="diagnosis-confidence">{proposal.status}</span>
      </div>
      <p className="diagnosis-cause" dir="auto">
        <b>ترکیب:</b> {proposal.composition.join(' + ')}
      </p>
      <p className="diagnosis-fix" dir="auto">
        <Icon name="sparkles" size={14} />
        <span><b>سود قابل اندازهگیری:</b> {proposal.measurable_benefit}</span>
      </p>
      <details className="diagnosis-evidence">
        <summary>ارزیابی طراحی · <code dir="ltr">{proposal.id}</code></summary>
        <div dir="auto">
          <p>ارزش کاربر: {proposal.user_value} · امکانپذیری: {proposal.technical_feasibility}</p>
          <p>سازگاری معماری: {proposal.architectural_compatibility} · هزینه: {proposal.implementation_cost}</p>
          <p>امنیت: {proposal.security_implications}</p>
          <p>ریسکها: {proposal.reliability_risks.join('، ') || '—'}</p>
        </div>
      </details>
    </article>
  );
}

function PlanCard({ plan }: { plan: EngineeringImprovement }) {
  return (
    <article className={`upgrade-step upgrade-${plan.severity}`}>
      <div className="upgrade-step-head">
        <strong dir="auto">{plan.id}</strong>
        <span className={`upgrade-chip upgrade-chip-${plan.severity === 'critical' ? 'high' : 'medium'}`}>
          {SEVERITY_LABELS[plan.severity] ?? plan.severity}
        </span>
        <span className="upgrade-chip">{plan.priority}</span>
      </div>
      <p dir="auto"><b>علت ریشهای:</b> {plan.root_cause}</p>
      <p dir="auto"><b>پیادهسازی:</b> {plan.implementation_plan}</p>
      <p dir="auto"><b>آزمون:</b> {plan.test_plan}</p>
      <p dir="auto"><b>بازگشت:</b> {plan.rollback_plan}</p>
      <p dir="auto"><b>تأیید:</b> {plan.approval_requirements}</p>
      <code dir="ltr">{plan.files_likely_change}</code>
    </article>
  );
}

function diagnosisTone(state: string): string {
  const value = state.toUpperCase();
  if (value.includes('VERIFIED') || value === 'HEALTHY') return 'info';
  if (value.includes('ERROR') || value.includes('DENIED') || value.includes('NOT_FOUND')) {
    return 'critical';
  }
  if (value.includes('DEGRADED') || value.includes('NOT_COLLECTED') || value.includes('UNKNOWN')) {
    return 'medium';
  }
  return 'low';
}

function EnvironmentDimensionCard({ item }: { item: EnvironmentDiagnosisDimension }) {
  return (
    <article className={`diagnosis-card diagnosis-${diagnosisTone(item.state)}`}>
      <div className="diagnosis-head">
        <span className="diagnosis-severity" dir="ltr">{item.state}</span>
        <strong dir="auto">{item.title}</strong>
        <span className="diagnosis-confidence">{item.approval_required ? 'نیازمند تأیید' : 'فقطخواندنی'}</span>
      </div>
      <p className="diagnosis-cause" dir="auto">
        <b>منبع:</b> <code dir="ltr">{item.source}</code>
      </p>
      <p className="diagnosis-cause" dir="auto">
        <b>اثبات میکند:</b> {item.can_prove}
      </p>
      <p className="diagnosis-fix" dir="auto">
        <Icon name="shield" size={14} />
        <span><b>اثبات نمیکند:</b> {item.cannot_prove}</span>
      </p>
      <details className="diagnosis-evidence">
        <summary>شواهد زنده · <code dir="ltr">{item.id}</code></summary>
        <ul>
          {item.evidence.map((evidence, index) => (
            <li key={`${item.id}-${index}`} dir="auto">{evidence}</li>
          ))}
        </ul>
      </details>
    </article>
  );
}

function EnvironmentFindingCard({ finding }: { finding: EnvironmentDiagnosisFinding }) {
  return (
    <article className={`diagnosis-card diagnosis-${finding.severity}`}>
      <div className="diagnosis-head">
        <span className="diagnosis-severity">
          {SEVERITY_LABELS[finding.severity] ?? finding.severity}
        </span>
        <strong dir="auto">{finding.title}</strong>
        <span className="diagnosis-confidence">
          {finding.requires_approval ? 'تأیید لازم' : 'خودکار'}
        </span>
      </div>
      <p className="diagnosis-cause" dir="auto">{finding.detail}</p>
      <p className="diagnosis-fix" dir="auto">
        <Icon name="sparkles" size={14} />
        <span><b>اصلاح:</b> {finding.remediation}</span>
      </p>
      <code dir="ltr">{finding.id}</code>
    </article>
  );
}

export function EngineeringIntelligencePanel() {
  const [snapshot, setSnapshot] = useState<EngineeringSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<EngineeringTab>('overview');

  const refresh = useCallback(async (fresh = false) => {
    setLoading(true);
    setError(null);
    try {
      setSnapshot(await api.engineering(fresh));
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  if (loading && !snapshot) {
    return (
      <div className="screen-wrap">
        <div className="feed-loading"><span className="spinner" />در حال اسکن منبع و شواهد…</div>
      </div>
    );
  }

  if (!snapshot) {
    return (
      <div className="screen-wrap">
        <div className="inline-notice inline-notice-danger">{error ?? 'دادهای در دسترس نیست.'}</div>
        <button type="button" className="button button-quiet" onClick={() => void refresh(true)}>
          <Icon name="refresh" size={15} /> تلاش دوباره
        </button>
      </div>
    );
  }

  const graph = snapshot.knowledge_graph;
  const learning = snapshot.mission_learning as {
    sample_size?: number;
    patterns?: Array<{ id: string; pattern: string; count: number }>;
  };
  const environment = snapshot.environment_diagnosis;
  const tabs: TabItem[] = [
    { id: 'overview', label: 'نمای کلی', icon: 'activity', count: graph.counts.claims ?? 0 },
    { id: 'weaknesses', label: 'ضعفها', icon: 'shield', count: snapshot.self_critic.length },
    { id: 'innovations', label: 'قابلیتهای پیشنهادی', icon: 'sparkles', count: snapshot.innovations.length },
    { id: 'plans', label: 'اولویتها', icon: 'tasks', count: snapshot.improvements.length },
    { id: 'learning', label: 'یادگیری', icon: 'memory', count: learning.patterns?.length ?? 0 },
    {
      id: 'environment',
      label: 'تشخیص محیط',
      icon: 'activity',
      count: environment?.dimensions.length ?? 0,
    },
  ];

  return (
    <div className="screen-wrap">
      <header className="section-heading">
        <p className="eyebrow">خودمهندسی</p>
        <h1>هوش مهندسی خودسازمانده</h1>
        <p>
          مدل خودشناسی فقطخواندنی از منبع زنده، قابلیتهای ثبتشده، سلامت ارائهدهنده و رویدادهای واقعی مأموریت.
        </p>
        <button
          type="button"
          className="button button-quiet"
          onClick={() => void refresh(true)}
          disabled={loading}
          aria-busy={loading}
        >
          <Icon name="refresh" size={15} /> {loading ? 'در حال اسکن…' : 'اسکن تازه'}
        </button>
      </header>
      {error && <div className="inline-notice inline-notice-warning">{error}</div>}
      <div className="brain-summary-grid">
        <div className="brain-summary-card"><span>ماژولهای منبع</span><strong>{graph.counts.source_modules ?? 0}</strong></div>
        <div className="brain-summary-card"><span>ادعاهای دارای منبع</span><strong>{graph.counts.claims ?? 0}</strong></div>
        <div className="brain-summary-card"><span>ضعفهای یافتشده</span><strong>{snapshot.self_critic.length}</strong></div>
        <div className="brain-summary-card"><span>پیشنهادهای جدید</span><strong>{snapshot.innovations.length}</strong></div>
      </div>
      <Tabs ariaLabel="بخشهای هوش مهندسی" value={tab} onChange={(next) => setTab(next as EngineeringTab)} items={tabs} />
      <section className={`panel-card${tab !== 'overview' ? ' panel-hidden' : ''}`}>
        <div className="panel-heading"><h2>منبع و اعتبارسنجی</h2><span>{graph.source}</span></div>
        <p dir="auto">هر ادعا دارای منبع، وضعیت اعتبارسنجی، سطح اطمینان و زمان آخرین اعتبارسنجی است.</p>
        <ul className="brain-memory-list">
          {graph.claims.slice(0, 24).map((claim) => (
            <li key={claim.id}>
              <strong dir="auto">{claim.subject}</strong>
              <code dir="ltr">{claim.source}</code>
              <span dir="auto">{claim.verification_status} · {claim.confidence}</span>
            </li>
          ))}
        </ul>
      </section>
      <section className={`diagnosis-list${tab !== 'weaknesses' ? ' panel-hidden' : ''}`}>
        {snapshot.self_critic.length ? (
          snapshot.self_critic.map((finding) => <FindingCard key={finding.id} finding={finding} />)
        ) : (
          <div className="empty-panel">ضعف قابل اثباتی یافت نشد.</div>
        )}
      </section>
      <section className={`diagnosis-list${tab !== 'innovations' ? ' panel-hidden' : ''}`}>
        {snapshot.innovations.map((proposal) => <ProposalCard key={proposal.id} proposal={proposal} />)}
      </section>
      <section className={`upgrade-plan${tab !== 'plans' ? ' panel-hidden' : ''}`}>
        <ol className="upgrade-list">
          {snapshot.improvements.map((plan) => <PlanCard key={plan.id} plan={plan} />)}
        </ol>
      </section>
      <section className={`panel-card${tab !== 'learning' ? ' panel-hidden' : ''}`}>
        <div className="panel-heading"><h2>یادگیری از اجرا</h2><span>{learning.sample_size ?? 0} مأموریت</span></div>
        <p dir="auto">تنها رویدادهای ثبتشدهٔ Core بهعنوان شاهد اجرا پذیرفته میشوند، نه متن مدل.</p>
        <ul className="brain-memory-list">
          {(learning.patterns ?? []).map((pattern) => (
            <li key={pattern.id}>
              <strong dir="auto">{pattern.pattern}</strong>
              <code dir="ltr">{pattern.id}</code>
              <span>{pattern.count}</span>
            </li>
          ))}
        </ul>
      </section>
      <section className={`panel-card${tab !== 'environment' ? ' panel-hidden' : ''}`}>
        <div className="panel-heading">
          <h2>تشخیص حرفهای محیط</h2>
          <span dir="ltr">{environment?.state ?? 'UNKNOWN'}</span>
        </div>
        <p dir="auto">
          {environment?.evidence_rule ??
            'هیچ شاهد محیطی در اسکن جاری موجود نیست.'}
        </p>
        {environment ? (
          <>
            <div className="brain-summary-grid">
              <div className="brain-summary-card">
                <span>ابعاد بررسیشده</span><strong>{environment.dimensions.length}</strong>
              </div>
              <div className="brain-summary-card">
                <span>یافتههای واقعی</span><strong>{environment.findings.length}</strong>
              </div>
              <div className="brain-summary-card">
                <span>فقطخواندنی</span><strong>{environment.read_only ? 'بله' : 'خیر'}</strong>
              </div>
              <div className="brain-summary-card">
                <span>زمان اسکن</span><code dir="ltr">{environment.generated_at}</code>
              </div>
              <div className="brain-summary-card">
                <span>سن snapshot خودآزمایی</span>
                <strong>
                  {typeof environment.audit_age_seconds === 'number'
                    ? `${environment.audit_age_seconds}s`
                    : '—'}
                </strong>
              </div>
            </div>
            <div className="diagnosis-list">
              {environment.dimensions.map((item) => (
                <EnvironmentDimensionCard key={item.id} item={item} />
              ))}
            </div>
            {environment.findings.length > 0 && (
              <>
                <h3>یافتههای SelfAudit</h3>
                <div className="diagnosis-list">
                  {environment.findings.map((finding) => (
                    <EnvironmentFindingCard key={finding.id} finding={finding} />
                  ))}
                </div>
              </>
            )}
            <details className="diagnosis-evidence">
              <summary>مرزهای صداقت تشخیص</summary>
              <ul>
                {environment.limits.map((limit) => (
                  <li key={limit} dir="auto">{limit}</li>
                ))}
              </ul>
            </details>
          </>
        ) : (
          <div className="empty-panel">شاهد محیطی در اسکن جاری یافت نشد.</div>
        )}
      </section>
    </div>
  );
}
