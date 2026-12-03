// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from './api';

const okResponse = () => ({
  ok: true,
  status: 200,
  json: async () => ({ ok: true }),
});

describe('conversation API contract', () => {
  beforeEach(() => {
    document.cookie = 'xgpt_csrf=csrf-token; path=/';
    vi.stubGlobal('fetch', vi.fn(async () => okResponse()));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('binds each mission to a conversation and keeps CSRF intact', async () => {
    await api.createMission('سلام', false, 'assistant', 'conv-1');

    const [url, init] = vi.mocked(fetch).mock.calls[0];
    expect(url).toBe('/api/v1/missions');
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({
      intent: 'سلام',
      mode: 'assistant',
      use_memory: false,
      conversation_id: 'conv-1',
    });
    expect((init?.headers as Headers).get('X-CSRF-Token')).toBe('csrf-token');
  });

  it('exposes current, list, create, activate, and history endpoints', async () => {
    await api.currentConversation();
    await api.conversations();
    await api.createConversation();
    await api.activateConversation('conv-1');
    await api.conversationMessages('conv-1');

    expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual([
      '/api/v1/conversations/current',
      '/api/v1/conversations',
      '/api/v1/conversations',
      '/api/v1/conversations/conv-1/activate',
      '/api/v1/conversations/conv-1/messages',
    ]);
  });
});
