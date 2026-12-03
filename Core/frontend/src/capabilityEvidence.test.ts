import { describe, expect, it } from 'vitest';
import {
  availabilityLabel,
  bridgeEvidence,
  runtimeEnvironmentLabel,
  shizukuGuidance,
  shellExecNotice,
} from './capabilityEvidence';
import type { AssistantCapability } from './api';

function bridge(
  availability: AssistantCapability['availability'],
  environment: string,
  evidence: Record<string, unknown> | null,
  runtimeEnvironment = environment,
): AssistantCapability {
  return {
    capability_id: 'termux.shizuku',
    name: 'Shizuku bridge',
    provider: 'shizuku-rish',
    environment: 'Android System / Shizuku',
    runtime_environment: runtimeEnvironment,
    availability,
    permission_status: 'GRANTED',
    last_verified_at: null,
    evidence,
    error: null,
    supported_actions: [],
    risk_level: 'LOW',
  };
}

describe('evidence-backed runtime presentation', () => {
  it('uses canonical environment labels and keeps native/PRoot distinct', () => {
    expect(runtimeEnvironmentLabel('NATIVE_TERMUX')).toBe('Termux بومی');
    expect(runtimeEnvironmentLabel('UBUNTU_PROOT')).toBe('Ubuntu / PRoot');
    expect(runtimeEnvironmentLabel('termux')).toBe('Termux بومی');
    expect(runtimeEnvironmentLabel('proot')).toBe('Ubuntu / PRoot');
    expect(runtimeEnvironmentLabel(null)).toBe('نامشخص');
    expect(runtimeEnvironmentLabel('NATIVE_TERMUX')).not.toBe(
      runtimeEnvironmentLabel('UBUNTU_PROOT'),
    );
  });

  it('reads bridge environment and uid only from probe evidence', () => {
    const evidence = bridge(
      'AVAILABLE',
      'NATIVE_TERMUX',
      { bridge: 'rish', environment: 'NATIVE_TERMUX', uid: 'uid=2000(shell)' },
    );
    const result = bridgeEvidence([evidence]);
    expect(result).toEqual({
      environment: 'NATIVE_TERMUX',
      label: 'Termux بومی',
      uid: 'uid=2000(shell)',
      available: true,
      availability: 'AVAILABLE',
    });
    expect(bridgeEvidence([])).toBeNull();
    expect(availabilityLabel('UNKNOWN')).toBe('نامشخص');
  });

  it('does not call an unchecked bridge disconnected', () => {
    const guidance = shizukuGuidance(
      { state: 'UNKNOWN' },
      null,
      null,
    );
    expect(guidance?.tone).toBe('info');
    expect(guidance?.text).toContain('نامشخص');
    expect(guidance?.text).not.toContain('Start');
  });

  it('explains the PRoot writable-DEX false positive instead of restarting Shizuku', () => {
    const guidance = shizukuGuidance(
      { state: 'DISCONNECTED' },
      'On Android 14+, app_process cannot load writable dex',
      { environment: 'UBUNTU_PROOT' },
    );
    expect(guidance?.tone).toBe('info');
    expect(guidance?.text).toContain('app_process');
    expect(guidance?.text).not.toContain('Start را بزنید');
  });

  it('tells the truth when the shell gateway is disabled or unknown', () => {
    expect(shellExecNotice(true)).toBeNull();
    expect(shellExecNotice(false)).toContain('XGPT_ENABLE_SHELL_EXEC=1');
    expect(shellExecNotice(false)).toContain('غیرفعال');
    expect(shellExecNotice(null)).toContain('هنوز');
  });

  it('keeps concrete remediation guidance for a genuinely blocked bridge', () => {
    expect(
      shizukuGuidance({ state: 'AVAILABLE' }, null, { environment: 'NATIVE_TERMUX' }),
    ).toBeNull();
    const guidance = shizukuGuidance(
      { state: 'BLOCKED_BY_SYSTEM' },
      'Request timeout',
      { environment: 'NATIVE_TERMUX' },
    );
    expect(guidance?.tone).toBe('warning');
    expect(guidance?.text).toContain('Start');
    expect(guidance?.text).toContain('Request timeout');
  });
});
