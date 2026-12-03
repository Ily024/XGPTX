// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

import { api, type Provider, type ProviderTemplate } from './api';
import { ProviderSetup } from './ProviderSetup';

vi.mock('./api', () => ({
  api: {
    modelTemplates: vi.fn(),
    setupProvider: vi.fn(),
    removeProvider: vi.fn(),
    checkProvider: vi.fn(),
  },
}));

const template = (overrides: Partial<ProviderTemplate> = {}): ProviderTemplate => ({
  id: 'groq-auto',
  name: 'Groq',
  env_var: 'GROQ_API_KEY',
  base_url: 'https://api.groq.com/openai/v1',
  model: 'llama-3.3-70b-versatile',
  cost_class: 'unknown',
  key_optional: false,
  key_configured: false,
  user_setup: false,
  ...overrides,
});

const providers: Provider[] = [];
const templatesMock = vi.mocked(api.modelTemplates);
const setupMock = vi.mocked(api.setupProvider);
const removeMock = vi.mocked(api.removeProvider);
const checkMock = vi.mocked(api.checkProvider);

beforeEach(() => {
  cleanup();
  vi.clearAllMocks();
  templatesMock.mockResolvedValue({ templates: [template(), template({ id: 'openrouter-auto', name: 'OpenRouter' })] });
  checkMock.mockImplementation(async (templateId: string) => ({
    template_id: templateId,
    check: {
      provider_id: templateId,
      configured: true,
      credential_configured: true,
      valid: false,
      http_status: null,
      latency_ms: 240,
      reason: 'Provider catalog is unreachable or timed out',
      model_count: 0,
    },
    providers: [],
    templates: [template({ id: templateId, key_configured: true })],
  }));
});

describe('ProviderSetup', () => {
  it('sets up a curated provider in one flow and never leaves the key in the DOM', async () => {
    setupMock.mockResolvedValue({
      template_id: 'groq-auto',
      provider_id: 'groq-auto',
      providers: [],
      templates: [template({ key_configured: true, user_setup: true })],
    });
    const onUpdated = vi.fn();
    render(<ProviderSetup providers={providers} onUpdated={onUpdated} onCatalogReload={vi.fn()} />);

    expect(await screen.findByText('Groq')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: 'وارد کردن کلید' })[0]);
    const input = screen.getByLabelText('کلید Groq') as HTMLInputElement;
    expect(input.type).toBe('password');
    fireEvent.change(input, { target: { value: 'groq-secret-9283' } });
    fireEvent.click(screen.getByRole('button', { name: 'ذخیره و اتصال' }));

    await waitFor(() => {
      expect(setupMock).toHaveBeenCalledWith('groq-auto', 'groq-secret-9283');
    });
    expect(onUpdated.mock.calls.length).toBeGreaterThanOrEqual(1);
    expect(await screen.findByText(/پینگ ناموفق بود/)).toBeTruthy();
    expect((await screen.findAllByText(/تایمآوت/)).length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toContain('unreachable');
    expect(checkMock).toHaveBeenCalledWith('groq-auto');
    expect(document.body.textContent).not.toContain('groq-secret-9283');
  });

  it('offers replacement and removal for a configured template', async () => {
    templatesMock.mockResolvedValue({
      templates: [template({ key_configured: true, user_setup: true })],
    });
    removeMock.mockResolvedValue({
      template_id: 'groq-auto',
      provider_id: 'groq-auto',
      providers: [],
      templates: [template()],
    });
    render(<ProviderSetup providers={providers} onUpdated={vi.fn()} onCatalogReload={vi.fn()} />);
    expect(await screen.findByRole('button', { name: 'جایگزینی کلید' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'تست کلید' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'حذف کلید' }));
    await waitFor(() => expect(removeMock).toHaveBeenCalledWith('groq-auto'));
    expect(await screen.findByText(/حذف شد/)).toBeTruthy();
  });

  it('surfaces backend errors as safe alerts', async () => {
    templatesMock.mockRejectedValue(new Error('کلید نامعتبر است'));
    render(<ProviderSetup providers={providers} onUpdated={vi.fn()} onCatalogReload={vi.fn()} />);
    expect((await screen.findByRole('alert')).textContent).toContain('کلید نامعتبر است');
  });

  it('shows real ping, HTTP status and free-model count on a successful key check', async () => {
  templatesMock.mockResolvedValue({
    templates: [template({ key_configured: true })],
  });
  checkMock.mockResolvedValue({
    template_id: 'groq-auto',
    check: {
      provider_id: 'groq-auto',
      configured: true,
      credential_configured: true,
      valid: true,
      http_status: 200,
      latency_ms: 315,
      reason: null,
      model_count: 12,
      free_models: 4,
    },
    providers: [],
    templates: [template({ key_configured: true })],
  });
  render(<ProviderSetup providers={providers} onUpdated={vi.fn()} onCatalogReload={vi.fn()} />);
  expect(await screen.findByText('Groq')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'تست کلید' }));

  expect(await screen.findByText(/پینگ موفق/)).toBeTruthy();
  expect((await screen.findByText(/HTTP 200/)).textContent).toContain('4 رایگان');
  });
  it('auto-checks a keyless free provider and offers a manual re-test', async () => {
    templatesMock.mockResolvedValue({
      templates: [template({ id: 'kilo-gateway', name: 'Kilo', key_optional: true, key_configured: false })],
    });
    checkMock.mockResolvedValue({
      template_id: 'kilo-gateway',
      check: {
        provider_id: 'kilo-gateway',
        configured: true,
        credential_configured: false,
        valid: true,
        http_status: 200,
        latency_ms: 680,
        reason: null,
        model_count: 463,
        free_models: 13,
      },
      providers: [],
      templates: [template({ id: 'kilo-gateway', name: 'Kilo', key_optional: true, key_configured: false })],
    });
    render(<ProviderSetup providers={providers} onUpdated={vi.fn()} onCatalogReload={vi.fn()} />);
    expect(await screen.findByText(/پینگ موفق/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'تست اتصال' })).toBeTruthy();
    expect(checkMock).toHaveBeenCalledWith('kilo-gateway');
  });


  it('auto-checks once per mount even when callback identities change', async () => {
    templatesMock.mockResolvedValue({
      templates: [template({ id: 'kilo-gateway', name: 'Kilo', key_optional: true, key_configured: false })],
    });
    checkMock.mockResolvedValue({
      template_id: 'kilo-gateway',
      check: {
        provider_id: 'kilo-gateway',
        configured: true,
        credential_configured: false,
        valid: true,
        http_status: 200,
        latency_ms: 420,
        reason: null,
        model_count: 31,
        free_models: 9,
      },
      providers: [],
      templates: [template({ id: 'kilo-gateway', name: 'Kilo', key_optional: true })],
    });
    const onUpdated = vi.fn();
    const onCatalogReload = vi.fn();
    const onTemplatesLoaded = vi.fn();
    const { rerender } = render(
      <ProviderSetup
        providers={providers}
        onUpdated={onUpdated}
        onCatalogReload={onCatalogReload}
        onTemplatesLoaded={onTemplatesLoaded}
      />,
    );
    expect(await screen.findByText(/پینگ موفق/)).toBeTruthy();
    rerender(
      <ProviderSetup
        providers={providers}
        onUpdated={vi.fn()}
        onCatalogReload={vi.fn()}
        onTemplatesLoaded={vi.fn()}
      />,
    );
    await waitFor(() => expect(checkMock).toHaveBeenCalledTimes(1));
    expect(templatesMock).toHaveBeenCalledTimes(1);
    expect(onTemplatesLoaded).toHaveBeenCalledTimes(1);
    expect(onCatalogReload).toHaveBeenCalledTimes(1);
  });

  it('automatically pings a configured key on mount without showing its value', async () => {
    templatesMock.mockResolvedValue({
      templates: [template({ id: 'openrouter-auto', name: 'OpenRouter', key_configured: true })],
    });
    checkMock.mockResolvedValue({
      template_id: 'openrouter-auto',
      check: {
        provider_id: 'openrouter-auto',
        configured: true,
        credential_configured: true,
        valid: true,
        http_status: 200,
        latency_ms: 310,
        reason: null,
        model_count: 42,
        free_models: 12,
      },
      providers: [],
      templates: [template({ id: 'openrouter-auto', name: 'OpenRouter', key_configured: true })],
    });
    render(<ProviderSetup providers={providers} onUpdated={vi.fn()} onCatalogReload={vi.fn()} />);
    expect(await screen.findByText(/پینگ موفق/)).toBeTruthy();
    expect(checkMock).toHaveBeenCalledWith('openrouter-auto');
    expect(document.body.textContent).not.toContain('GROQ_API_KEY_VALUE');
  });

  it('shows separate live catalog evidence and never echoes raw catalog errors', async () => {
    templatesMock.mockResolvedValue({
      templates: [
        template({
          id: 'unorouter-auto',
          name: 'Unorouter Free',
          env_var: 'UNOROUTER_API_KEY',
          base_url: 'https://api.unorouter.com/v1',
          model: 'nemotron-3.5-lightning-30b-a3b:free',
          key_configured: true,
        }),
      ],
    });
    checkMock.mockResolvedValue({
      template_id: 'unorouter-auto',
      check: {
        provider_id: 'unorouter-auto',
        configured: true,
        credential_configured: true,
        valid: false,
        http_status: null,
        latency_ms: 120,
        reason: 'raw upstream catalog body with sk-secret-9283',
        model_count: 0,
        catalog_evidence: {
          models: 274,
          free: 78,
          added: 64,
          error: 'Unorouter pricing catalog returned invalid JSON with sk-secret-9283',
        },
      },
      providers: [],
      templates: [
        template({
          id: 'unorouter-auto',
          name: 'Unorouter Free',
          env_var: 'UNOROUTER_API_KEY',
          base_url: 'https://api.unorouter.com/v1',
          model: 'nemotron-3.5-lightning-30b-a3b:free',
          key_configured: true,
        }),
      ],
    });
    render(
      <ProviderSetup
        providers={[
          {
            id: 'unorouter-auto',
            name: 'Unorouter Free',
            model: 'nemotron-3.5-lightning-30b-a3b:free',
            models: [],
            api_key_env: 'UNOROUTER_API_KEY',
            tasks: [],
            cost_class: 'unknown',
            cost_evidence_url: null,
            cost_verified: false,
            configured: true,
            credential_configured: true,
            key_optional: false,
            catalog_discovery: true,
            catalog_verified: false,
            state: 'UNVERIFIED',
            last_checked_at: null,
            last_successful_check_at: null,
            last_successful_request_at: null,
            failure_reason: null,
            model_count: 12,
            free_model_count: 12,
            catalog_free_count: 78,
            catalog_evidence: {
              models: 274,
              free: 78,
              added: 64,
              error: 'Unorouter pricing catalog returned invalid JSON with sk-secret-9283',
            },
            circuit: null,
            usage: null,
          },
        ]}
        onUpdated={vi.fn()}
        onCatalogReload={vi.fn()}
      />,
    );
    expect(await screen.findByText(/274 مدل/)).toBeTruthy();
    expect(screen.getByText(/78 رایگان/)).toBeTruthy();
    expect(screen.getByText('کاتالوگ: داده معتبر نیافت')).toBeTruthy();
    expect(screen.queryByText('کاتالوگ: احراز هویت ناموفق')).toBeNull();
    expect(document.body.textContent).not.toContain('raw upstream catalog body');
    expect(document.body.textContent).not.toContain('sk-secret-9283');
  });

  it('keeps a manual test available when a shared key is in use', async () => {
    templatesMock.mockResolvedValue({
      templates: [
        template({
          id: 'openrouter-auto',
          name: 'OpenRouter',
          env_var: 'OPENROUTER_API_KEY',
        }),
      ],
    });
    render(
      <ProviderSetup
        providers={[
          {
            id: 'openrouter-auto',
            name: 'OpenRouter Free',
            model: 'llama:free',
            models: [],
            api_key_env: 'OPENROUTER_API_KEY',
            tasks: [],
            cost_class: 'free',
            cost_evidence_url: null,
            cost_verified: false,
            configured: true,
            credential_configured: true,
            key_optional: false,
            catalog_discovery: true,
            catalog_verified: false,
            state: 'UNVERIFIED',
            last_checked_at: null,
            last_successful_check_at: null,
            last_successful_request_at: null,
            failure_reason: null,
            model_count: 3,
            free_model_count: 3,
            circuit: null,
            usage: null,
          },
        ]}
        onUpdated={vi.fn()}
        onCatalogReload={vi.fn()}
      />,
    );
    expect(await screen.findByText('OpenRouter')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'تست اتصال' })).toBeTruthy();
    expect(screen.getByText(/OPENROUTER_API_KEY/)).toBeTruthy();
  });

  it('does not claim an empty catalog was checked when no evidence exists', async () => {
    templatesMock.mockResolvedValue({
      templates: [template({ key_configured: true })],
    });
    checkMock.mockResolvedValue({
      template_id: 'groq-auto',
      check: {
        provider_id: 'groq-auto',
        configured: true,
        credential_configured: true,
        valid: false,
        http_status: null,
        latency_ms: 120,
        reason: 'Provider catalog is unreachable or timed out',
        model_count: 0,
        catalog_evidence: { models: 0, free: 0, added: 0, error: null },
      },
      providers: [],
      templates: [template({ key_configured: true })],
    });
    render(
      <ProviderSetup
        providers={[
          {
            id: 'groq-auto',
            name: 'Groq',
            model: 'llama-3.3-70b-versatile',
            models: [],
            api_key_env: 'GROQ_API_KEY',
            tasks: [],
            cost_class: 'unknown',
            cost_evidence_url: null,
            cost_verified: false,
            configured: true,
            credential_configured: true,
            key_optional: false,
            catalog_discovery: true,
            catalog_verified: false,
            state: 'DEGRADED',
            last_checked_at: null,
            last_successful_check_at: null,
            last_successful_request_at: null,
            failure_reason: null,
            model_count: 1,
            free_model_count: 0,
            catalog_free_count: 0,
            catalog_evidence: { models: 0, free: 0, added: 0, error: null },
            circuit: null,
            usage: null,
          },
        ]}
        onUpdated={vi.fn()}
        onCatalogReload={vi.fn()}
      />,
    );
    expect(await screen.findByText('Groq')).toBeTruthy();
    expect(screen.queryByText(/کاتالوگ زنده/)).toBeNull();
    expect(screen.getByText(/پینگ ناموفق/)).toBeTruthy();
  });

});
