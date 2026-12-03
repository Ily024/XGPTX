import { useEffect, useState } from 'react';
import {
  api,
  ApiError,
  type DashboardHealth,
  type DiagnosticsSnapshot,
  type SelfAuditDiagnosis,
  type SelfAuditReport,
  type UpgradeStep,
} from './api';
import { Icon } from './Icon';
import { Tabs } from './components/Tabs';

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return 'ارتباط با Runtime برقرار نشد.';
}

const STATE_LABELS: Record<string, string> = {
  HEALTHY: 'سالم',
  DEGRADED: 'نیازمند توجه',
  ERROR: 'خطا',
};

const CHECK_LABELS: Record<string, string> = {
  ok: 'سالم',
  warning: 'هشدار',
  error: 'خطا',
  info: 'اطلاع',
};

const RISK_LABELS: Record<string, string> = {
  low: 'ریسک کم',
  medium: 'ریسک متوسط',
  high: 'ریسک بالا',
};

const SEVERITY_LABELS: Record<string, string> = {
  critical: 'بحرانی',
  warning: 'هشدار',
  info: 'اطلاع',
};

const SECTION_STATUS_LABELS: Record<string, string> = {
  PASS: 'سالم',
  WARN: 'هشدار',
  FAIL: 'خراب',
  UNKNOWN: 'نامشخص',
};

type SystemTab = 'sections' | 'audit' | 'checks' | 'history' | 'logs';

function DiagnosisCard({
  diagnosis,
  busy,
  onRepair,
}: {
  diagnosis: SelfAuditDiagnosis;
  busy: string | null;
  onRepair: (id: string, label: string) => void;
}) {
  return (
    <article className={`diagnosis-card diagnosis-${diagnosis.severity}`}>
      <div className="diagnosis-head">
        <span className="diagnosis-severity">
          {SEVERITY_LABELS[diagnosis.severity] ?? diagnosis.severity}
        </span>
        <strong>{diagnosis.title}</strong>
        <span className="diagnosis-confidence">
          اطمینان {diagnosis.confidence === 'high' ? 'بالا' : 'متوسط'}
        </span>
      </div>
      <p className="diagnosis-cause">
        <b>علت:</b> {diagnosis.cause}
      </p>
      <p className="diagnosis-fix">
        <Icon name="sparkles" size={14} />
        <span><b>راه‌حل:</b> {diagnosis.remediation}</span>
      </p>
      <details className="diagnosis-evidence">
        <summary>شواهد واقعی · <code dir="ltr">{diagnosis.id}</code></summary>
        <pre dir="ltr">{JSON.stringify(diagnosis.evidence, null, 2)}</pre>
      </details>
      {diagnosis.repair && (
        <button
          type="button"
          className="button button-quiet button-compact"
          disabled={busy !== null}
          onClick={() => onRepair(diagnosis.repair as string, diagnosis.title)}
        >
          <Icon name="refresh" size={15} />
          {busy === diagnosis.repair ? 'در حال اصلاح…' : 'اصلاح خودکار مجاز'}
        </button>
      )}
    </article>
  );
}

function UpgradeStepRow({ step }: { step: UpgradeStep }) {
  return (
    <li className={`upgrade-step upgrade-${step.severity}`}>
      <div className="upgrade-step-head">
        <strong>{step.title}</strong>
        <span className={`upgrade-chip upgrade-chip-${step.risk}`}>{RISK_LABELS[step.risk]}</span>
        <span className={`upgrade-chip ${step.automatic ? 'upgrade-chip-auto' : ''}`}>
          {step.automatic ? 'خودکار مجاز' : 'نیازمند تأیید'}
        </span>
      </div>
      <p>{step.detail}</p>
      {step.command && <code dir="ltr">{step.command}</code>}
    </li>
  );
}

export function SystemPanel() {
  const [snapshot, setSnapshot] = useState<DiagnosticsSnapshot | null>(null);
  const [selfcheck, setSelfcheck] = useState<SelfAuditReport | null>(null);
  const [sectionHealth, setSectionHealth] = useState<DashboardHealth | null>(null);
  const [audit, setAudit] = useState<Array<Record<string, unknown>>>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [healing, setHealing] = useState(false);
  const [tab, setTab] = useState<SystemTab>('sections');
  const [notice, setNotice] = useState<{ tone: 'success' | 'danger'; text: string } | null>(null);

  const refresh = async () => {
    // allSettled: one failing endpoint must never blank the whole panel
    // (e.g. a runtime still serving an older build without /dashboard/health).
    const results = await Promise.allSettled([
      api.diagnostics(),
      api.audit(),
      api.selfcheck(),
      api.dashboardHealth(),
    ]);
    const [diagnostics, auditResponse, auditReport, healthReport] = results;
    try {
      if (diagnostics.status === 'fulfilled') setSnapshot(diagnostics.value);
      if (auditReport.status === 'fulfilled') setSelfcheck(auditReport.value);
      if (healthReport.status === 'fulfilled') setSectionHealth(healthReport.value);
      if (auditResponse.status === 'fulfilled') {
        setAudit(
          auditResponse.value.items.filter((item) => {
            const action = String(item.action ?? '');
            return (
              action.startsWith('diagnostics.repair') ||
              action === 'selfcheck.heal' ||
              action === 'mission.autopilot'
            );
          })
        );
      }
      const firstFailure = results.find((item) => item.status === 'rejected');
      if (firstFailure && firstFailure.status === 'rejected') {
        setNotice({ tone: 'danger', text: errorText(firstFailure.reason) });
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void refresh();
  }, []);

  const repair = async (id: string, label: string) => {
    setBusy(id);
    try {
      const result = await api.repairDiagnostic(id);
      setSelfcheck(await api.selfcheck(true));
      setNotice({
        tone: 'success',
        text: `${label} اجرا شد: ${result.before} → ${result.after} (${result.duration_ms} ms)`,
      });
      await refresh();
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setBusy(null);
    }
  };

  const rerun = async () => {
    setBusy('selfcheck');
    try {
      const report = await api.selfcheck(true);
      setSelfcheck(report);
      setNotice({
        tone: 'success',
        text: `خودآزمایی کامل شد: ${report.counts.diagnoses} یافته، امتیاز ${report.health_score}`,
      });
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setBusy(null);
    }
  };

  const heal = async () => {
    setHealing(true);
    try {
      const result = await api.selfcheckHeal();
      setSelfcheck(result.report);
      setNotice({
        tone: 'success',
        text: result.performed.length
          ? `${result.performed.length} اصلاح مجاز اجرا شد؛ وضعیت جدید: ${result.report.state}`
          : 'موردی برای اصلاح خودکار مجاز وجود نداشت؛ اقدام‌های دستی در کارت‌ها آمده است.',
      });
      await refresh();
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setHealing(false);
    }
  };

  const healSections = async () => {
    setHealing(true);
    try {
      const result = await api.dashboardHealthHeal();
      setSectionHealth(result.health);
      const fixed = result.attempted.filter((item) => item.ok).length;
      setNotice({
        tone: 'success',
        text: result.attempted.length
          ? `${fixed} اصلاح مجاز روی بخش‌های ناسالم اجرا شد؛ امتیاز جدید ${result.health.score} از ۱۰۰.`
          : `هیچ بخشی اصلاح مجاز نخواست؛ امتیاز سلامت بخش‌ها ${result.health.score} از ۱۰۰ است.`,
      });
      await refresh();
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setHealing(false);
    }
  };

  if (loading) {
    return (
      <div className="screen-wrap">
        <div className="feed-loading"><span className="spinner" /> در حال اجرای خودآزمایی رانتایم…</div>
      </div>
    );
  }

  const logCheck = snapshot?.checks.find((check) => check.id === 'logs');
  const logTail = typeof logCheck?.evidence.tail === 'string' ? logCheck.evidence.tail : null;

  return (
    <div className="screen-wrap">
      <div className="section-heading">
        <div>
          <div className="eyebrow">خودممیزی و ریشه‌یابی</div>
          <h1>سلامت واقعی Runtime</h1>
          <p>
            هر یافته از شواهد زندهٔ همین فرایند می‌آید: بررسی‌های سلامت، امضای خطاهای لاگ،
            یکپارچگی SQLite، تازگی بیلد فرانت، کاوشگر توانایی‌ها، نتیجهٔ مأموریت‌ها، حافظهٔ
            فرایند و مجوز فایل‌ها. اصلاح‌ها فقط از فهرست مجاز اجرا می‌شوند.
          </p>
        </div>
        <button type="button" className="button button-quiet" onClick={() => void rerun()} disabled={busy !== null}>
          <Icon name="refresh" size={16} /> خودآزمایی دوباره
        </button>
      </div>

      {notice && <div className={`inline-notice inline-notice-${notice.tone}`} role="status">{notice.text}</div>}

      {snapshot && selfcheck && (
        <>
          <section className={`diagnostics-hero diagnostics-hero-${snapshot.state.toLowerCase()}`}>
            <div className="diagnostics-hero-main">
              <span className="eyebrow">وضعیت کلی</span>
              <strong>{STATE_LABELS[snapshot.state] ?? snapshot.state}</strong>
              <small dir="ltr">{snapshot.checked_at} · {snapshot.duration_ms} ms</small>
            </div>
            <div className="diagnostics-counts">
              <span><strong>{snapshot.counts.ok}</strong> سالم</span>
              <span><strong>{snapshot.counts.warning}</strong> هشدار</span>
              <span><strong>{snapshot.counts.error}</strong> خطا</span>
            </div>
          </section>

          <Tabs
            ariaLabel="بخش‌های سلامت"
            value={tab}
            onChange={(next) => setTab(next as SystemTab)}
            items={[
              { id: 'sections', label: 'سلامت بخش‌ها', icon: 'server', count: sectionHealth?.sections.length },
              { id: 'audit', label: 'خودآزمایی', icon: 'activity', count: selfcheck.counts.diagnoses },
              { id: 'checks', label: 'بررسی‌ها', icon: 'shieldCheck', count: snapshot.counts.ok },
              { id: 'history', label: 'تاریخچهٔ اصلاح', icon: 'clock', count: audit.length },
              { id: 'logs', label: 'لاگ', icon: 'file' },
            ]}
          />

          {tab === 'sections' && (
            sectionHealth ? (
              <>
                <section className={`dash-health-hero dash-health-${sectionHealth.status.toLowerCase()}`}>
                  <div className="dash-health-score">
                    <strong>{sectionHealth.score}</strong>
                    <span>امتیاز سلامت بخش‌ها</span>
                  </div>
                  <div className="dash-health-summary">
                    <strong>{SECTION_STATUS_LABELS[sectionHealth.status] ?? sectionHealth.status}</strong>
                    <p dir="rtl">
                      {sectionHealth.sections.filter((item) => item.status === 'PASS').length} بخش سالم از{' '}
                      {sectionHealth.sections.length} · بررسی {sectionHealth.checked_at}
                    </p>
                    <button
                      type="button"
                      className="button button-quiet button-compact"
                      disabled={healing}
                      onClick={() => void healSections()}
                    >
                      <Icon name="sparkles" size={15} />
                      {healing ? 'در حال اصلاح خودکار…' : 'تشخیص و اصلاح خودکار بخش‌های خراب'}
                    </button>
                  </div>
                </section>

                <div className="dash-health-grid">
                  {sectionHealth.sections.map((section) => (
                    <article key={section.id} className={`dash-section dash-${section.status.toLowerCase()}`}>
                      <header className="dash-section-head">
                        <strong>{section.label}</strong>
                        <span className={`upgrade-chip dash-chip-${section.status.toLowerCase()}`}>
                          {SECTION_STATUS_LABELS[section.status] ?? section.status}
                        </span>
                      </header>
                      <ul className="dash-section-sources">
                        {section.sources.map((source) => (
                          <li key={source.id}>
                            <code dir="ltr">{source.id}</code>
                            <span>{source.detail}</span>
                          </li>
                        ))}
                      </ul>
                      {section.repair && (
                        <footer className="dash-section-repair">
                          <Icon name="refresh" size={14} />
                          <span>
                            اصلاح مجاز: <code dir="ltr">{section.repair}</code>
                          </span>
                        </footer>
                      )}
                    </article>
                  ))}
                </div>
              </>
            ) : (
              <div className="inline-notice inline-notice-danger">
                سلامت بخش‌ها در دسترس نیست؛ اگر رانتایم هنوز این نسخه را اجرا نمی‌کند آن را
                به‌روزرسانی کنید.
              </div>
            )
          )}

          {tab === 'audit' && (
            <>
              <section className={`selfcheck-hero selfcheck-${selfcheck.state.toLowerCase()}`}>
                <div className="selfcheck-score">
                  <strong>{selfcheck.health_score}</strong>
                  <span>امتیاز سلامت</span>
                </div>
                <div className="selfcheck-summary">
                  <strong>{STATE_LABELS[selfcheck.state] ?? selfcheck.state}</strong>
                  <p>
                    {selfcheck.counts.critical} بحرانی · {selfcheck.counts.warning} هشدار ·{' '}
                    {selfcheck.counts.info} اطلاع
                  </p>
                  <p className="selfcheck-formula">
                    امتیاز = ۱۰۰ − ۲۵×بحرانی − ۱۰×هشدار؛ شکستهای historical مأموریتها در همین امتیاز محاسبه میشوند.
                  </p>
                  <small dir="ltr">
                    {selfcheck.checked_at} · {selfcheck.duration_ms} ms
                  </small>
                </div>
                <button
                  type="button"
                  className="button button-primary button-compact"
                  onClick={() => void heal()}
                  disabled={healing || busy !== null || selfcheck.auto_repairs.length === 0}
                  title={
                    selfcheck.auto_repairs.length
                      ? `اصلاح‌های مجاز: ${selfcheck.auto_repairs.join(', ')}`
                      : 'یافته‌ای با اصلاح خودکار مجاز وجود ندارد'
                  }
                >
                  {healing ? <span className="spinner spinner-small" /> : <Icon name="sparkles" size={15} />}
                  {healing ? 'در حال اصلاح…' : 'بهینه‌سازی خودکار'}
                </button>
              </section>

              {selfcheck.health_dimensions && (
                <div className="selfcheck-dimensions">
                  <span>
                    رانتایم اکنون: <b>{selfcheck.health_dimensions.current_runtime.diagnostics_state ?? 'نامشخص'}</b>
                  </span>
                  <span>
                    ارائهدهنده: <b>{selfcheck.health_dimensions.provider.aggregate_state ?? selfcheck.health_dimensions.provider.check_status ?? 'نامشخص'}</b>
                    {selfcheck.health_dimensions.provider.auth_failed_routes.length > 0 &&
                      ` · ${selfcheck.health_dimensions.provider.auth_failed_routes.length} مسیر احراز ناموفق`}
                  </span>
                  <span>
                    مأموریتها (۲۴ ساعت): <b>{selfcheck.health_dimensions.recent_missions.recent_failure_count} شکست</b>
                    {' · '}{selfcheck.health_dimensions.recent_missions.recent_completed_count} موفق
                  </span>
                  <span>
                    تستها: <b>وارد امتیاز نشدهاند</b>
                  </span>
                </div>
              )}

              <div className="selfcheck-coverage">
                <span className="selfcheck-coverage-label">پوشش توانایی/ابزار (نه پوشش تست)</span>
                <span>
                  <strong>{selfcheck.coverage.available}</strong> از {selfcheck.coverage.capabilities} توانایی در دسترس
                </span>
                <span><strong>{selfcheck.coverage.actions}</strong> عملیات تایپ‌شده</span>
                <span><strong>{selfcheck.coverage.tools}</strong> ابزار</span>
                <span title={selfcheck.coverage.never_checked.join(', ')}>
                  <strong>{selfcheck.coverage.never_checked.length}</strong> هرگز کاوش‌نشده
                </span>
                <span title={selfcheck.coverage.probe_only.join(', ')}>
                  <strong>{selfcheck.coverage.probe_only.length}</strong> فقط‌کاوش
                </span>
              </div>

              <section className="panel-card upgrade-plan">
                <div className="panel-heading">
                  <div>
                    <span className="eyebrow">نقشهٔ ارتقا</span>
                    <h2>نقشهٔ ارتقا از شواهد فعلی</h2>
                  </div>
                  <span className="upgrade-count">
                    {selfcheck.upgrade_plan.filter((step) => step.automatic).length} خودکار ·{' '}
                    {selfcheck.upgrade_plan.filter((step) => !step.automatic).length} دستی
                  </span>
                </div>
                {selfcheck.upgrade_plan.length === 0 ? (
                  <p className="upgrade-empty">
                    شواهد فعلی گامی برای ارتقا پیشنهاد نمی‌کند؛ گزارش با هر چرخه تازه می‌شود.
                  </p>
                ) : (
                  <ol className="upgrade-list">
                    {selfcheck.upgrade_plan.map((step) => (
                      <UpgradeStepRow key={step.id} step={step} />
                    ))}
                  </ol>
                )}
              </section>

              {selfcheck.diagnoses.length === 0 ? (
                <div className="empty-panel">
                  <Icon name="shieldCheck" size={26} />
                  <strong>هیچ یافته‌ای وجود ندارد</strong>
                  <p>همهٔ شواهد زنده سالم‌اند؛ این گزارش با هر چرخهٔ زمان‌بندی‌شده تازه می‌شود.</p>
                </div>
              ) : (
                <div className="diagnosis-list">
                  {selfcheck.diagnoses.map((diagnosis) => (
                    <DiagnosisCard
                      key={diagnosis.id}
                      diagnosis={diagnosis}
                      busy={busy}
                      onRepair={(id, label) => void repair(id, label)}
                    />
                  ))}
                </div>
              )}
            </>
          )}

          {tab === 'checks' && (
            <div className="diagnostics-grid">
              {snapshot.checks.map((check) => (
                <article className={`diagnostic-card diagnostic-${check.status}`} key={check.id}>
                  <div className="diagnostic-head">
                    <span className="diagnostic-dot" />
                    <strong>{check.title}</strong>
                    <span>{CHECK_LABELS[check.status] ?? check.status}</span>
                  </div>
                  <p>{check.detail}</p>
                  {check.repair && (() => {
                    const repairId = check.repair;
                    const label = snapshot.repairs.find((item) => item.id === repairId)?.label ?? repairId;
                    return (
                      <button
                        type="button"
                        className="button button-quiet button-compact"
                        disabled={busy !== null}
                        onClick={() => void repair(repairId, label)}
                      >
                        <Icon name="sparkles" size={15} />
                        {busy === repairId ? 'در حال اصلاح…' : 'اصلاح خودکار'}
                      </button>
                    );
                  })()}
                </article>
              ))}
            </div>
          )}

          {tab === 'history' && (
            <section className="panel-card">
              <div className="panel-heading">
                <div>
                  <span className="eyebrow">تاریخ خودترمیمی</span>
                  <h2>اصلاح‌ها و تصمیم‌های ثبت‌شده</h2>
                </div>
                <Icon name="clock" size={18} />
              </div>
              {audit.length === 0 ? (
                <div className="empty-panel">
                  <Icon name="clock" size={24} />
                  <strong>هنوز اصلاح خودکاری ثبت نشده است</strong>
                  <p>پس از هر اصلاح، نتیجهٔ قبل/بعد در audit ذخیره می‌شود.</p>
                </div>
              ) : (
                <div className="brain-decision-list">
                  {audit.map((item) => (
                    <div className="brain-decision" key={String(item.id)}>
                      <code dir="ltr">{String(item.action)}</code>
                      <span className={`decision-chip decision-${String(item.decision).toLowerCase()}`}>{String(item.decision)}</span>
                      <small dir="ltr">{String(item.created_at).slice(0, 19).replace('T', ' ')}</small>
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}

          {tab === 'logs' && (
            <section className="panel-card">
              <div className="panel-heading">
                <div>
                  <span className="eyebrow">لاگ سیستم</span>
                  <h2>انتهای لاگ محلی (پاک‌سازی‌شده)</h2>
                </div>
                <Icon name="file" size={18} />
              </div>
              <pre className="log-tail" dir="ltr">{logTail ?? 'لاگ محلی در دسترس نیست.'}</pre>
            </section>
          )}
        </>
      )}
    </div>
  );
}
