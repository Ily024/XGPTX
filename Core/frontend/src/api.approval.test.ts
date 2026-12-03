// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api, createMissionEventSource } from './api';

const okResponse = () => ({
  ok: true,
  status: 200,
  json: async () => ({ ok: true }),
});

describe('approval and event API contract', () => {
  beforeEach(() => {
    document.cookie = 'xgpt_csrf=csrf-token; path=/';
    vi.stubGlobal('fetch', vi.fn(async () => okResponse()));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('posts real mission and registered-action denials', async () => {
    await api.denyToolMission('m-1');
    await api.denyAction('a-1', 'terminal.profile.apply');

    const calls = vi.mocked(fetch).mock.calls;
    expect(calls[0][0]).toBe('/api/v1/missions/m-1/deny-tool');
    expect(calls[0][1]?.method).toBe('POST');
    expect(calls[1][0]).toBe('/api/v1/approvals/a-1/deny');
    expect(JSON.parse(String(calls[1][1]?.body))).toEqual({
      action_id: 'terminal.profile.apply',
    });
  });

  it('sends the live approval id with mission decisions', async () => {
    await api.approveToolMission('m-1', 'approval-9');
    await api.denyToolMission('m-1', 'approval-9');

    const calls = vi.mocked(fetch).mock.calls;
    expect(calls[0][0]).toBe('/api/v1/missions/m-1/approve-tool');
    expect(JSON.parse(String(calls[0][1]?.body))).toEqual({
      approval_id: 'approval-9',
    });
    expect(calls[1][0]).toBe('/api/v1/missions/m-1/deny-tool');
    expect(JSON.parse(String(calls[1][1]?.body))).toEqual({
      approval_id: 'approval-9',
    });
  });

  it('exposes durable mission event history', async () => {
    await api.missionEventHistory('m-1');
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe(
      '/api/v1/missions/m-1/event-history',
    );
  });

  it('adds an SSE replay cursor only when one is provided', () => {
    const urls: string[] = [];
    class FakeEventSource {
      constructor(url: string) {
        urls.push(url);
      }
    }
    vi.stubGlobal('EventSource', FakeEventSource);

    createMissionEventSource('m-1');
    createMissionEventSource('m-1', 42);

    expect(urls).toEqual([
      '/api/v1/missions/m-1/events',
      '/api/v1/missions/m-1/events?after=42',
    ]);
  });
});
