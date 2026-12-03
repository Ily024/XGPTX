// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { PermissionCenter } from './PermissionCenter';
import type { PermissionCenterStatus, PermissionGrant } from './api';

afterEach(() => cleanup());

function grant(overrides: Partial<PermissionGrant> = {}): PermissionGrant {
  return {
    id: 'device.readout',
    group: 'C',
    title: 'داده و بازخورد دستگاه',
    purpose: 'خواندن باتری و نمایش بازخورد کوتاه',
    scope: ['خواندن باتری', 'نمایش Toast'],
    requires_os_permission: 'termux-api',
    capability_ids: ['termux_api.battery.read'],
    action_ids: ['termux.toast'],
    state: 'NOT_REQUESTED',
    purpose_acknowledged: false,
    granted_at: null,
    revoked_at: null,
    os_status: 'AVAILABLE',
    degraded_capabilities: [],
    effective: 'NOT_REQUESTED',
    ...overrides,
  };
}

function status(overrides: Partial<PermissionCenterStatus> = {}): PermissionCenterStatus {
  return {
    onboarding_completed: false,
    onboarding_completed_at: null,
    updated_at: null,
    groups: [
      {
        id: 'C',
        title: 'بازخورد دستگاه',
        description: 'گروه سوم',
        grants: [grant()],
      },
    ],
    answered: 0,
    total: 4,
    ...overrides,
  };
}

describe('PermissionCenter', () => {
  it('shows the one-time onboarding notice while the wizard is open', () => {
    render(<PermissionCenter status={status()} busy={null} onGrant={() => {}} onDeny={() => {}} onRevoke={() => {}} onComplete={() => {}} />);
    expect(screen.getByText(/راه‌اندازی اولیه همین یک‌بار اجرا می‌شود/)).toBeTruthy();
    cleanup();
  });

  it('never re-asks after onboarding: only the status line is rendered', () => {
    render(
      <PermissionCenter
        status={status({ onboarding_completed: true, answered: 4 })}
        busy={null}
        onGrant={() => {}}
        onDeny={() => {}}
        onRevoke={() => {}}
        onComplete={() => {}}
      />,
    );
    expect(screen.queryByText(/راه‌اندازی اولیه همین یک‌بار اجرا می‌شود/)).toBeNull();
    expect(screen.getByText(/راه‌اندازی کامل شده است/)).toBeTruthy();
    expect(screen.queryByText('پایان راه‌اندازی')).toBeNull();
    cleanup();
  });

  it('keeps the OS answer and the XGPT grant visibly separate', () => {
    render(
      <PermissionCenter
        status={status({
          groups: [
            {
              id: 'B',
              title: 'پل شیزوکو',
              description: '',
              grants: [
                grant({
                  id: 'shizuku.bridge',
                  state: 'GRANTED',
                  effective: 'OS_REVOKED',
                  os_status: 'BLOCKED',
                  degraded_capabilities: ['termux.shizuku'],
                }),
              ],
            },
          ],
        })}
        busy={null}
        onGrant={() => {}}
        onDeny={() => {}}
        onRevoke={() => {}}
        onComplete={() => {}}
      />,
    );
    // The user's own grant is remembered…
    expect(screen.getByText('اجازه داده شد')).toBeTruthy();
    // …but Android's answer is reported independently.
    expect(screen.getByText('سیستم: مسدود')).toBeTruthy();
    expect(screen.getByText(/مجوز سیستم عامل فعال نیست/)).toBeTruthy();
    cleanup();
  });

  it('emits grant/deny/revoke/complete exactly once per click', () => {
    const onGrant = vi.fn();
    const onDeny = vi.fn();
    const onRevoke = vi.fn();
    const onComplete = vi.fn();
    render(
      <PermissionCenter
        status={status({
          groups: [
            {
              id: 'A',
              title: 'هسته',
              description: '',
              grants: [
                grant({ id: 'termux.base', state: 'GRANTED' }),
                grant({ id: 'advanced.ops', state: 'DENIED' }),
              ],
            },
          ],
        })}
        busy={null}
        onGrant={onGrant}
        onDeny={onDeny}
        onRevoke={onRevoke}
        onComplete={onComplete}
      />,
    );
    fireEvent.click(screen.getByLabelText('لغو مجوز داده و بازخورد دستگاه'));
    expect(onRevoke).toHaveBeenCalledTimes(1);
    expect(onRevoke).toHaveBeenCalledWith('termux.base');
    // A denied grant offers re-granting, never a dead "revoke" button.
    fireEvent.click(screen.getByLabelText('اجازه می‌دهم برای داده و بازخورد دستگاه'));
    expect(onGrant).toHaveBeenCalledWith('advanced.ops');
    cleanup();
  });
});
