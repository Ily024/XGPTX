export type AuthStatus = { authenticated: boolean; expires_at: string | null };
export type RuntimeHealth = { service: string; version: string; status: 'ok' | 'degraded'; bind: string; port: number };
export type MissionStatus =
  | 'queued' | 'classifying' | 'running' | 'verifying' | 'completed'
  | 'blocked_provider' | 'awaiting_review' | 'failed' | 'cancelled' | 'interrupted';
export type Mission = {
  id: string;
  title: string;
  intent: string;
  mode: 'assistant' | 'plan';
  status: MissionStatus;
  language: string;
  task_kind: string;
  provider_id: string | null;
  model_id: string | null;
  result: string | null;
  failure_reason: string | null;
  plan: {
    goal: string;
    risk: string;
    steps: Array<{
      id: string;
      title: string;
      description: string;
      required_capabilities: string[];
      risk: string;
      requires_approval: boolean;
    }>;
    open_questions: string[];
  } | null;
  created_at: string;
  updated_at: string;
};
export type Message = { id: number; role: 'user' | 'assistant' | 'system'; content: string; created_at: string };
export type MissionEvent = {
  id: number;
  mission_id: string;
  event_type: string;
  message: string;
  data: Record<string, unknown>;
  created_at: string;
};
export type Capability = {
  id: string;
  name: string;
  description: string;
  adapter: string;
  state: string;
  permission_state: string;
  required_platform: string;
  required_permissions: string[];
  supported_operations: string[];
  risk: string;
  user_consent: string;
  last_checked_at: string | null;
  last_successful_test_at: string | null;
  failure_reason: string | null;
};
export type Provider = {
  id: string;
  name: string;
  model: string;
  tasks: string[];
  cost_class: 'free' | 'paid' | 'unknown';
  cost_evidence_url: string | null;
  cost_verified: false;
  configured: boolean;
  credential_configured: boolean;
  catalog_verified: boolean;
  state: 'NOT_CONFIGURED' | 'UNVERIFIED' | 'AVAILABLE' | 'DEGRADED';
  last_checked_at: string | null;
  last_successful_check_at: string | null;
  last_successful_request_at: string | null;
  failure_reason: string | null;
};
export type MemoryItem = {
  id: string;
  category: 'preference' | 'project' | 'workflow' | 'failure' | 'note';
  title: string;
  content: string;
  tags: string[];
  source: string;
  created_at: string;
  updated_at: string;
};
export type RegisteredAction = {
  id: string;
  description: string;
  risk: string;
  requires_approval: boolean;
  model_callable: boolean;
};
export type ActionExecutionResponse = {
  status: 'executed' | 'approval_required';
  action_id: string;
  result?: Record<string, unknown>;
  approval_id?: string;
};
export type SuiteStatus = {
  opencode: { installed: boolean; binary: string | null };
  freetoken: {
    installed: boolean;
    running: boolean;
    endpoint: string;
    virtual_models: string[];
    active_models: number;
    providers: Array<{
      id: string;
      name: string;
      keyless: boolean;
      connected: boolean;
      key_url: string;
    }>;
  };
};

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

function cookieValue(name: string): string | null {
  const prefix = `${name}=`;
  const item = document.cookie.split(';').map((part) => part.trim()).find((part) => part.startsWith(prefix));
  return item ? decodeURIComponent(item.slice(prefix.length)) : null;
}

async function request<T>(path: string, init: RequestInit = {}, csrf = true): Promise<T> {
  const method = (init.method ?? 'GET').toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  if (csrf && !['GET', 'HEAD', 'OPTIONS'].includes(method)) {
    const token = cookieValue('xgpt_csrf');
    if (!token) throw new ApiError(401, 'نشست امن پیدا نشد؛ دوباره وارد شوید.');
    headers.set('X-CSRF-Token', token);
  }
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      ...init,
      method,
      headers,
      credentials: 'same-origin',
      cache: 'no-store',
    });
  } catch {
    throw new ApiError(0, 'Runtime در دسترس نیست؛ اتصال محلی را بررسی کنید.');
  }
  if (!response.ok) {
    let message = `خطای سرویس (${response.status})`;
    try {
      const body = await response.json() as { detail?: unknown };
      if (typeof body.detail === 'string') message = body.detail;
    } catch {
      // Never surface raw HTML or provider payloads.
    }
    if (response.status === 401) {
      window.dispatchEvent(new Event('xgpt:session-expired'));
    }
    throw new ApiError(response.status, message);
  }
  if (response.status === 204) return undefined as T;
  return await response.json() as T;
}

export const api = {
  health: () => request<RuntimeHealth>('/health'),
  authStatus: () => request<AuthStatus>('/auth/status'),
  pair: (pairingCode: string) => request<{ authenticated: boolean; expires_at: string }>(
    '/auth/pair', { method: 'POST', body: JSON.stringify({ pairing_code: pairingCode }) }, false,
  ),
  logout: () => request<{ authenticated: boolean }>('/auth/logout', { method: 'POST' }),
  system: () => request<Record<string, unknown>>('/system'),
  project: () => request<Record<string, unknown>>('/project'),
  models: () => request<{ state: string; models: Provider[] }>('/models'),
  verifyModel: (id: string) => request<Provider>(`/models/${encodeURIComponent(id)}/verify`, { method: 'POST' }),
  suiteStatus: () => request<SuiteStatus>('/suite/status'),
  activatePreset: (preset: string, model?: string, apiKey?: string) =>
    request<{ activated: boolean; preset: string; freetoken_running: boolean; models: Provider[] }>(
      '/models/preset',
      {
        method: 'POST',
        body: JSON.stringify({
          preset,
          model: model || null,
          api_key: apiKey || null,
        }),
      },
    ),
  upgradeSystem: () =>
    request<{ upgraded: boolean; branch: string; summary: string }>('/system/upgrade', {
      method: 'POST',
    }),
  capabilities: () => request<{ capabilities: Capability[] }>('/capabilities'),
  checkCapability: (id: string) => request<{ capability: Capability; test_detail: Record<string, unknown> | null }>(
    `/capabilities/${encodeURIComponent(id)}/check`, { method: 'POST' },
  ),
  checkAllCapabilities: () => request<{
    checked: Array<{ capability: Capability; detail: Record<string, unknown> | null }>;
    capabilities: Capability[];
  }>('/capabilities/check-all', { method: 'POST' }),
  actions: () => request<{ enabled: boolean; actions: RegisteredAction[] }>('/actions'),
  executeAction: (id: string, params: Record<string, unknown>, approvalId?: string) =>
    request<ActionExecutionResponse>(`/actions/${encodeURIComponent(id)}/execute`, {
      method: 'POST',
      body: JSON.stringify({ params, approval_id: approvalId ?? null }),
    }),
  approveAction: (approvalId: string, actionId: string, params: Record<string, unknown>) =>
    request<{ approved: boolean; approval_id: string }>(
      `/approvals/${encodeURIComponent(approvalId)}/approve`,
      { method: 'POST', body: JSON.stringify({ action_id: actionId, params }) },
    ),
  missions: () => request<{ missions: Mission[] }>('/missions'),
  mission: (id: string) => request<{ mission: Mission }>(`/missions/${encodeURIComponent(id)}`),
  messages: (id: string) => request<{ messages: Message[] }>(`/missions/${encodeURIComponent(id)}/messages`),
  createMission: (intent: string, useMemory: boolean, mode: 'assistant' | 'plan' = 'assistant') =>
    request<{ mission: Mission }>('/missions', {
      method: 'POST',
      body: JSON.stringify({ intent, mode, use_memory: useMemory }),
    }),
  cancelMission: (id: string) => request<{ cancelled: boolean }>(
    `/missions/${encodeURIComponent(id)}/cancel`, { method: 'POST' },
  ),
  deleteMission: (id: string) => request<{ deleted: boolean }>(
    `/missions/${encodeURIComponent(id)}`, { method: 'DELETE' },
  ),
  memories: (query = '') => request<{ items: MemoryItem[] }>(`/memory?q=${encodeURIComponent(query)}`),
  saveMemory: (memory: { category: string; title: string; content: string; tags: string[] }) =>
    request<{ item: MemoryItem }>('/memory', { method: 'POST', body: JSON.stringify(memory) }),
  deleteMemory: (id: string) => request<{ deleted: boolean }>(`/memory/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  audit: () => request<{ items: Array<Record<string, unknown>> }>('/audit'),
};

export function createMissionEventSource(id: string): EventSource {
  return new EventSource(`/api/v1/missions/${encodeURIComponent(id)}/events`, { withCredentials: true });
}
