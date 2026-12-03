// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { api } from './api';
import { BrainPanel } from './BrainPanel';

const jsonResponse = (body: unknown) => ({
  ok: true,
  status: 200,
  json: async () => body,
});

describe('knowledge graph API contract', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({ results: [], nodes: [] })));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('requests bounded graph and search endpoints without mutating state', async () => {
    await api.brainGraph(500);
    await api.brainSearch('create app', 500);
    await api.brainGraph(0);
    await api.brainSearch('', -4);

    const calls = vi.mocked(fetch).mock.calls;
    expect(calls.map(([url]) => url)).toEqual([
      '/api/v1/brain/graph?limit=50',
      '/api/v1/brain/search?q=create%20app&limit=50',
      '/api/v1/brain/graph?limit=1',
      '/api/v1/brain/search?q=&limit=1',
    ]);
    for (const [, init] of calls) {
      expect(init?.method ?? 'GET').toBe('GET');
      expect((init?.headers as Headers).has('X-CSRF-Token')).toBe(false);
    }
  });
});

const brainSnapshot = {
  project: {},
  product_stage: 'autonomous-assistant',
  knowledge_graph: {
    node_count: 2,
    edge_count: 1,
    kinds: { file: 1, symbol: 1 },
    relations: { defines: 1 },
    built_at: '2026-11-25T00:00:00+00:00',
    roots: ['xgpt_os'],
    source: 'local files + Core audit/memory evidence',
  },
  memory: { count: 0, kinds: {}, categories: {}, recent: [] },
  decisions: [],
  capabilities: { available: [], total: 0 },
  tools: [],
  opencode: {
    installed: false,
    path: null,
    integration: 'none',
    server: {
      state: 'UNKNOWN',
      backend: {
        url: null,
        version: null,
        pid: null,
        process_alive: false,
        port: null,
        health_state: 'unknown',
        auth_required: false,
        authenticated: false,
        models_count: null,
      },
      legacy_port_41814: { reachable: false },
      supervisor: { runit_service: false },
    },
  },
};

const graphSnapshot = {
  built_at: '2026-11-25T00:00:00+00:00',
  counts: { nodes: 2, edges: 1, visible_nodes: 2, visible_edges: 1 },
  nodes: [
    {
      id: 'file:xgpt_os/app.py',
      kind: 'file',
      title: 'app.py',
      path: 'xgpt_os/app.py',
      summary: 'Python module from disk',
      tags: ['python'],
      evidence: {},
    },
    {
      id: 'symbol:xgpt_os/app.py:create_app:49',
      kind: 'symbol',
      title: 'create_app',
      path: 'xgpt_os/app.py',
      summary: 'Factory defined in the local module',
      tags: ['python'],
      evidence: {},
    },
  ],
  edges: [
    {
      source: 'file:xgpt_os/app.py',
      relation: 'defines',
      target: 'symbol:xgpt_os/app.py:create_app:49',
      evidence: {},
    },
  ],
};

const searchResponse = {
  query: 'create_app',
  total: 1,
  truncated: false,
  results: [
    {
      id: 'symbol:xgpt_os/app.py:create_app:49',
      kind: 'symbol',
      title: 'create_app',
      path: 'xgpt_os/app.py',
      summary: 'خلاصهٔ واقعی از کد محلی',
      score: 13.5,
      related: [{ relation: 'defines', id: 'file:xgpt_os/app.py' }],
    },
  ],
};

describe('BrainPanel knowledge graph tab', () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('opens the graph tab, searches, and shows real summaries and related ids', async () => {
    vi.spyOn(api, 'brain').mockResolvedValue(brainSnapshot as never);
    vi.spyOn(api, 'brainGraph').mockResolvedValue(graphSnapshot as never);
    vi.spyOn(api, 'brainSearch').mockResolvedValue(searchResponse as never);

    render(createElement(BrainPanel));
    expect(await screen.findByText(/حافظه، تصمیم/)).toBeTruthy();

    fireEvent.click(screen.getByRole('tab', { name: /نقشه دانش/ }));
    expect(await screen.findByText('Factory defined in the local module')).toBeTruthy();
    expect(api.brainGraph).toHaveBeenCalledWith(50);

    fireEvent.change(screen.getByLabelText('جستجوی نقشه دانش'), {
      target: { value: 'create_app' },
    });
    fireEvent.click(screen.getByRole('button', { name: /جستجو/ }));

    expect(await screen.findByText('خلاصهٔ واقعی از کد محلی')).toBeTruthy();
    expect(screen.getByText(/defines → file:xgpt_os\/app.py/)).toBeTruthy();
    expect(api.brainSearch).toHaveBeenCalledWith('create_app', 50);

    fireEvent.click(screen.getByRole('tab', { name: /حافظه/ }));
    await waitFor(() => {
      expect(screen.getByText('حافظهٔ اخیر')).toBeTruthy();
    });
    expect(
      screen.getByText('خلاصهٔ واقعی از کد محلی').closest('.panel-card')?.className,
    ).toContain('panel-hidden');
  });
});
