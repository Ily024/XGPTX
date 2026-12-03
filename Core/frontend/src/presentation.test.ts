import { describe, expect, it } from 'vitest';
import {
  capabilityState,
  formatAge,
  formatDate,
  missionState,
  providerAvailabilityNotice,
  shorten,
} from './presentation';

describe('truthful status presentation', () => {
  it('keeps unavailable and unknown separate from verified availability', () => {
    expect(capabilityState('AVAILABLE').tone).toBe('success');
    expect(capabilityState('UNKNOWN').tone).toBe('neutral');
    expect(capabilityState('PERMISSION_REQUIRED').tone).toBe('warning');
    expect(capabilityState('DISCONNECTED').tone).toBe('warning');
    expect(capabilityState('ERROR').tone).toBe('danger');
  });

  it('makes a plan status explicit that no steps were executed', () => {
    expect(missionState('awaiting_review').label).toContain('اجرا نشده');
    expect(missionState('completed').tone).toBe('success');
    expect(missionState('blocked_provider').tone).toBe('warning');
  });

  it('handles missing or invalid timestamps without claiming freshness', () => {
    expect(formatDate(null)).toBe('هنوز بررسی نشده');
    expect(formatDate('not-a-date')).toBe('زمان نامشخص');
    expect(formatDate('2026-11-22T12:00:00Z')).not.toBe('هنوز بررسی نشده');
  });

  it('reports stale success evidence as an age, never as fresh', () => {
    const now = new Date('2026-12-02T18:00:00Z');
    expect(formatAge(null, now)).toBe('هرگز');
    expect(formatAge('not-a-date', now)).toBe('نامشخص');
    expect(formatAge('2026-12-02T17:59:30Z', now)).toBe('همین حالا');
    expect(formatAge('2026-12-02T17:30:00Z', now)).toContain('دقیقه');
    // 38.2 hours old: the exact case the dashboard used to call "available".
    expect(formatAge('2026-12-01T03:48:00Z', now)).toContain('ساعت');
    expect(formatAge('2026-11-29T18:00:00Z', now)).toContain('روز');
    // A future timestamp must not produce a negative age.
    expect(formatAge('2026-12-02T19:00:00Z', now)).toBe('همین حالا');
  });

  it('shortens long strings without changing short text', () => {
    expect(shorten('short')).toBe('short');
    expect(shorten('a'.repeat(12), 8)).toBe('aaaaaaa…');
  });
});

describe('providerAvailabilityNotice', () => {
  const now = new Date('2026-12-02T18:00:00Z');

  it('stays silent when a route is available or nothing is configured', () => {
    expect(providerAvailabilityNotice([], now)).toBeNull();
    expect(
      providerAvailabilityNotice(
        [{ state: 'AVAILABLE', last_successful_request_at: '2026-12-02T17:00:00Z' }],
        now,
      ),
    ).toBeNull();
  });

  it('names the age of the newest success instead of a vague failure', () => {
    const text = providerAvailabilityNotice(
      [
        { state: 'DEGRADED', last_successful_request_at: '2026-12-01T03:48:00Z' },
        { state: 'AUTH_FAILED', last_successful_request_at: null },
      ],
      now,
    );
    expect(text).toContain('مسیر ثبت‌شده');
    expect(text).toContain('۳۸ ساعت پیش');
    expect(text).toContain('۴۲۹');
  });

  it('says no answer was ever recorded when there is no evidence', () => {
    const text = providerAvailabilityNotice(
      [{ state: 'NOT_CONFIGURED', last_successful_request_at: null }],
      now,
    );
    expect(text).toContain('هیچ پاسخی ثبت نشده است');
    expect(text).not.toContain('تازه‌ترین پاسخ موفق:');
  });
});
