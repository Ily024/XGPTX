import { describe, expect, it } from 'vitest';
import { capabilityState, formatDate, missionState, shorten } from './presentation';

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

  it('shortens long strings without changing short text', () => {
    expect(shorten('short')).toBe('short');
    expect(shorten('a'.repeat(12), 8)).toBe('aaaaaaa…');
  });
});
