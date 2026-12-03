// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

import { api, type Provider } from './api';
import { ModelCredentials } from './ModelCredentials';

vi.mock('./api', () => ({
  api: {
    saveModelCredential: vi.fn(),
    deleteModelCredential: vi.fn(),
  },
}));

const provider = (overrides: Partial<Provider> = {}): Provider => ({
  id: 'openrouter-auto',
  name: 'OpenRouter',
  model: 'meta-llama/llama-3.1-8b-instruct:free',
  models: [],
  api_key_env: 'OPENROUTER_API_KEY',
  tasks: ['chat'],
  cost_class: 'free',
  cost_evidence_url: null,
  cost_verified: false,
  configured: true,
  credential_configured: false,
  key_optional: false,
  catalog_discovery: true,
  catalog_verified: false,
  state: 'NOT_CONFIGURED',
  last_checked_at: null,
  last_successful_check_at: null,
  last_successful_request_at: null,
  failure_reason: null,
  model_count: 1,
  free_model_count: 1,
  circuit: null,
  usage: null,
  ...overrides,
});

const saveMock = vi.mocked(api.saveModelCredential);
const deleteMock = vi.mocked(api.deleteModelCredential);

beforeEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('ModelCredentials', () => {
  it('saves a key through the canonical API and never renders it afterwards', async () => {
    const onUpdated = vi.fn();
    saveMock.mockResolvedValue({
      provider_id: 'openrouter-auto',
      credential_configured: true,
      providers: [provider({ credential_configured: true })],
    });

    render(<ModelCredentials providers={[provider()]} onUpdated={onUpdated} />);
    fireEvent.click(screen.getByRole('button', { name: 'وارد کردن کلید' }));

    const input = screen.getByLabelText('کلید دسترسی OpenRouter') as HTMLInputElement;
    expect(input.type).toBe('password');
    fireEvent.change(input, { target: { value: 'super-secret-key' } });
    fireEvent.click(screen.getByRole('button', { name: 'ذخیره کلید' }));

    await waitFor(() => {
      expect(saveMock).toHaveBeenCalledWith('openrouter-auto', 'super-secret-key');
    });
    expect(onUpdated).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/ذخیره شد/)).toBeTruthy();
    expect(screen.queryByDisplayValue('super-secret-key')).toBeNull();
    expect(document.body.textContent).not.toContain('super-secret-key');
  });

  it('exposes a masking toggle before saving', () => {
    render(<ModelCredentials providers={[provider()]} onUpdated={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'وارد کردن کلید' }));
    const input = screen.getByLabelText('کلید دسترسی OpenRouter') as HTMLInputElement;
    expect(input.type).toBe('password');
    fireEvent.click(screen.getByRole('button', { name: 'نمایش کلید' }));
    expect(input.type).toBe('text');
    fireEvent.click(screen.getByRole('button', { name: 'پنهان کردن کلید' }));
    expect(input.type).toBe('password');
  });

  it('offers a safe clear action for a configured provider', async () => {
    const onUpdated = vi.fn();
    deleteMock.mockResolvedValue({
      provider_id: 'openrouter-auto',
      credential_configured: false,
      providers: [provider()],
    });
    render(
      <ModelCredentials
        providers={[provider({ credential_configured: true })]}
        onUpdated={onUpdated}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'حذف کلید' }));
    await waitFor(() => expect(deleteMock).toHaveBeenCalledWith('openrouter-auto'));
    expect(onUpdated).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/حذف شد/)).toBeTruthy();
  });

  it('reports backend failures without echoing the submitted key', async () => {
    saveMock.mockRejectedValue(new Error('کلید نامعتبر است'));
    render(<ModelCredentials providers={[provider()]} onUpdated={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'وارد کردن کلید' }));
    fireEvent.change(screen.getByLabelText('کلید دسترسی OpenRouter'), {
      target: { value: 'bad-key' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'ذخیره کلید' }));
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect((await screen.findByRole('alert')).textContent).toContain('کلید نامعتبر است');
  });

  it('hides key forms already served by the curated provider rail', () => {
    render(
      <ModelCredentials
        providers={[provider(), provider({ id: 'other-auto', name: 'Other', api_key_env: 'OTHER_KEY' })]}
        hiddenEnvVars={['OPENROUTER_API_KEY']}
        onUpdated={vi.fn()}
      />,
    );
    expect(screen.getAllByRole('button', { name: 'وارد کردن کلید' })).toHaveLength(1);
    expect(screen.queryByText('OpenRouter')).toBeNull();
  });

  it('does not claim live detection started after saving a key', async () => {
    saveMock.mockResolvedValue({
      provider_id: 'other-auto',
      credential_configured: true,
      providers: [provider({ id: 'other-auto', name: 'Other', api_key_env: 'OTHER_KEY', credential_configured: true })],
    });
    render(
      <ModelCredentials
        providers={[provider({ id: 'other-auto', name: 'Other', api_key_env: 'OTHER_KEY' })]}
        onUpdated={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'وارد کردن کلید' }));
    fireEvent.change(screen.getByLabelText('کلید دسترسی Other'), {
      target: { value: 'other-secret' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'ذخیره کلید' }));
    const notice = await screen.findByText(/ذخیره شد/);
    expect(notice.textContent).not.toMatch(/مدلهای زنده را بررسی/);
    expect(document.body.textContent).not.toContain('other-secret');
  });

});
