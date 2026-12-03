export type AuthStatus = { authenticated: boolean; expires_at: string | null };
export type RuntimeSupervisor = { manager: string; name: string; state: string };
export type RuntimeHealth = {
  service: string;
  version: string;
  status: 'ok' | 'degraded';
  bind: string;
  port: number;
  pid?: number;
  uptime_seconds?: number;
  started_at?: string;
  mode?: 'service' | 'daemon' | 'foreground' | 'external' | 'none';
  supervisor?: RuntimeSupervisor;
};
export type RuntimeInfo = {
  state: 'RUNNING' | 'DEGRADED' | 'STARTING' | 'STALE' | 'FOREIGN' | 'STOPPED';
  mode: string;
  healthy: boolean;
  health_status: string | null;
  version: string | null;
  pid: number | null;
  pid_source: string | null;
  command: string | null;
  uptime_seconds: number | null;
  port: number;
  host: string;
  port_open: boolean;
  service: RuntimeSupervisor & { uptime_seconds?: number | null; detail?: string | null };
  stale_artifacts: string[];
  warnings: string[];
};
export type MissionStatus =
  | 'queued' | 'classifying' | 'running' | 'verifying' | 'completed'
  | 'blocked_provider' | 'awaiting_review' | 'failed' | 'cancelled' | 'interrupted';
export type PendingToolStatus =
  | 'PENDING' | 'APPROVED' | 'CONSUMED' | 'EXPIRED' | 'DENIED' | 'MISSING';

export type PendingTool = {
  approval_id: string;
  action_id: string;
  call_id: string;
  params: Record<string, unknown>;
  approval_status: PendingToolStatus;
  expires_at: string | null;
  source: 'tool' | 'autopilot';
};

export type Mission = {
  id: string;
  conversation_id: string;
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
  understanding: IntentResult | null;
  pending_tool?: PendingTool | null;
  created_at: string;
  updated_at: string;
};
export type IntentStep = {
  id: string;
  title: string;
  kind: 'probe' | 'read' | 'action' | 'verify' | 'report';
  capabilities: string[];
  action_id: string | null;
};
export type IntentResult = {
  id: string;
  label: string;
  confidence: number;
  language: 'fa' | 'en';
  entities: Record<string, unknown>;
  rationale: string[];
  plan: IntentStep[];
  actions: string[];
  autonomous: boolean;
  context_used: boolean;
};
export type Message = { id: number; role: 'user' | 'assistant' | 'system' | 'tool'; content: string; created_at: string };
export type Conversation = {
  id: string;
  title: string;
  archived: boolean;
  created_at: string;
  updated_at: string;
};
export type ConversationMessage = Message & { mission_id: string };
export type ConversationDetail = {
  conversation: Conversation;
  messages: ConversationMessage[];
};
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
  /** Set only when the Permission Center vetoed the probe (no new evidence). */
  probe_refused?: string;
  probe_kind: string;
  transport: string;
  test_detail: Record<string, unknown> | null;
};
export type AssistantCapability = {
  capability_id: string;
  name: string;
  provider: string;
  environment: string;
  runtime_environment: string;
  availability: 'AVAILABLE' | 'DEGRADED' | 'BLOCKED' | 'UNAVAILABLE' | 'UNKNOWN';
  permission_status: string;
  last_verified_at: string | null;
  evidence: Record<string, unknown> | null;
  error: string | null;
  supported_actions: string[];
  risk_level: string;
};

export type AssistantPlan = {
  intent_id: string;
  label: string;
  confidence: number;
  language: 'fa' | 'en';
  steps: IntentStep[];
  capabilities: AssistantCapability[];
  risk_level: string;
  requires_approval: boolean;
  rationale: string[];
};

export type AssistantInspection = {
  report: string;
  verified: boolean;
  checked: Array<{
    id: string;
    availability: AssistantCapability['availability'];
    error: string | null;
  }>;
};

export type ProviderState =
  | 'NOT_CONFIGURED' | 'UNVERIFIED' | 'AVAILABLE' | 'DEGRADED'
  | 'COOLDOWN' | 'OPEN' | 'AUTH_FAILED';

export type CircuitSnapshot = {
  state: 'CLOSED' | 'OPEN' | 'HALF_OPEN' | 'COOLDOWN';
  failures: number;
  total_failures: number;
  total_successes: number;
  last_error: string | null;
  last_failure_at: string | null;
  last_success_at: string | null;
  cooldown_remaining_seconds: number;
  recovery_remaining_seconds: number;
};

export type UsageRoute = {
  route_key: string;
  provider_id: string;
  model_id: string;
  requests: number;
  successes: number;
  failures: number;
  total_tokens: number;
  average_latency_ms: number;
  ewma_latency_ms: number;
  last_latency_ms: number;
  last_error: string | null;
  updated_at: string | null;
  circuit?: CircuitSnapshot;
};

export type GatewayUsage = {
  totals: { requests: number; successes: number; failures: number; total_tokens: number };
  routes: UsageRoute[];
};

export type ModelRoute = {
  route_key: string;
  provider_id: string;
  model_id: string;
  name: string;
  description: string;
  context_length: number;
  max_output_tokens: number;
  input_modalities: string[];
  output_modalities: string[];
  supports_tools: boolean;
  supports_json: boolean;
  supports_reasoning: boolean;
  is_free: boolean;
  may_train_on_prompts: boolean;
  pricing: Record<string, unknown>;
  tasks: string[];
  verified: Record<string, boolean>;
  priority: number;
  state: ProviderState;
  last_checked_at: string | null;
  last_successful_request_at: string | null;
  last_successful_check_at: string | null;
  catalog_verified: boolean;
  failure_reason: string | null;
  circuit: CircuitSnapshot;
  usage: Omit<UsageRoute, 'route_key' | 'provider_id' | 'model_id' | 'circuit'>;
};

export type LiveModel = ModelRoute & {
  ping_http_status: number | null;
  ping_ok: boolean;
  /** What the ping actually was: a real completion, a catalog GET, or skipped. */
  ping_kind?: 'completion' | 'catalog' | 'skipped';
  ping_latency_ms?: number | null;
  http_status: number | null;
  latency_ms: number | null;
  speed: 'fast' | 'medium' | 'slow' | null;
  responsive: boolean;
  score: number;
  rank: number | null;
  reason: string | null;
  failure_kind?: string | null;
  retry_after_seconds?: number | null;
};

/** Paid/unknown-priced model listed from a catalog ping only (never billed). */
export type ProfessionalModel = {
  route_key: string;
  provider_id: string;
  model_id: string;
  name: string;
  is_free: false;
  pricing: Record<string, unknown>;
  context_length: number | null;
  ping_http_status: number | null;
  ping_ok: boolean;
  ping_kind: 'catalog';
  ping_latency_ms: number | null;
  latency_ms: number | null;
  http_status: number | null;
  responsive: null;
  speed: null;
  score: number;
  rank: null;
  reason: string | null;
  failure_kind: string | null;
  retry_after_seconds: number | null;
};

/** One shared catalog ping per configured provider (HTTP status + latency). */
export type LiveProviderPing = {
  provider_id: string;
  http_status: number | null;
  latency_ms: number | null;
  ok: boolean;
  auth_error: boolean;
  retry_after_seconds: number | null;
  reason: string | null;
};

export type LiveModelsReport = {
  checked_at: string;
  checked: number;
  responsive_count: number;
  excluded: {
    paid_or_unknown_price: number;
    non_responsive: number;
    auth_blocked?: number;
    professional_catalog_only?: number;
    cooling_down?: number;
    deferred_probe_budget?: number;
  };
  models: LiveModel[];
  rejected: LiveModel[];
  /** Routes whose credential upstream rejected; visible by honesty, not re-probed. */
  auth_blocked?: LiveModel[];
  /** Free routes inside a real 429 cooldown; reported with zero new requests. */
  cooling_down?: LiveModel[];
  /** Free catalog routes skipped this run to protect the provider's quota. */
  deferred?: LiveModel[];
  /** Professional models with a real catalog ping (no billable completion). */
  professional?: ProfessionalModel[];
  providers?: LiveProviderPing[];
  cached?: boolean;
  cache_age_seconds?: number;
};

export type ProviderCredentialResponse = {
  provider_id: string;
  credential_configured: boolean;
  providers: Provider[];
};

export type ProviderTemplate = {
  id: string;
  name: string;
  env_var: string;
  base_url: string;
  model: string;
  cost_class: 'free' | 'paid' | 'unknown';
  key_optional: boolean;
  key_configured: boolean;
  user_setup: boolean;
};

export type ProviderSetupResponse = {
  template_id: string;
  provider_id: string;
  providers: Provider[];
  templates: ProviderTemplate[];
};

export type CatalogEvidence = {
  models: number;
  free: number;
  added: number;
  error: string | null;
  checked_at?: string;
};

export type ProviderCheckResponse = {
  template_id: string;
  check: {
    provider_id: string | null;
    configured: boolean;
    credential_configured: boolean;
    valid: boolean;
    http_status: number | null;
    latency_ms: number | null;
    reason: string | null;
    model_count: number;
    free_models?: number;
    routes_added?: number;
    catalog_evidence?: CatalogEvidence;
    checked_at?: string;
  };
  providers: Provider[];
  templates: ProviderTemplate[];
};

export type Provider = {
  id: string;
  name: string;
  model: string;
  models: string[];
  api_key_env: string;
  tasks: string[];
  cost_class: 'free' | 'paid' | 'unknown';
  cost_evidence_url: string | null;
  cost_verified: false;
  configured: boolean;
  credential_configured: boolean;
  key_optional: boolean;
  catalog_discovery: boolean;
  catalog_verified: boolean;
  state: ProviderState;
  last_checked_at: string | null;
  last_successful_check_at: string | null;
  last_successful_request_at: string | null;
  failure_reason: string | null;
  model_count: number;
  free_model_count: number;
  catalog_free_count?: number;
  catalog_evidence?: CatalogEvidence;
  circuit: CircuitSnapshot | null;
  usage: GatewayUsage['routes'][number] | null;
};

export type ModelsResponse = {
  state: string;
  models: Provider[];
  catalog: ModelRoute[];
  usage: GatewayUsage;
  autoroute?: AutoRouteSnapshot;
};

/**
 * GET /gateway and POST /models/refresh both answer with the `providers`
 * key (ModelRouter.snapshot()); only GET /models uses `models`.  Typing this
 * as ModelsResponse previously made the refresh handler read an undefined
 * `models` and clear the provider list after every catalog refresh.
 */
export type AutoRouteSnapshot = {
  ready_count: number;
  ready_routes: Array<{
    route_key: string;
    provider_id: string;
    model_id: string;
    state: string;
    verified_inference: boolean;
    fresh_success: boolean;
    latency_ms?: number | null;
  }>;
  blocked_auth_providers: string[];
  cooling_providers: string[];
  policy: string;
};

export type GatewaySnapshot = {
  state: string;
  providers: Provider[];
  catalog: ModelRoute[];
  usage: GatewayUsage;
  autoroute?: AutoRouteSnapshot;
};

export type ModelsRefreshResponse = GatewaySnapshot & {
  refreshed: Record<string, unknown>;
};
export type MemoryItem = {
  id: string;
  category: 'preference' | 'project' | 'workflow' | 'failure' | 'note';
  title: string;
  content: string;
  tags: string[];
  source: string;
  confidence: number;
  kind: 'user' | 'project' | 'execution';
  created_at: string;
  updated_at: string;
};
export type RegisteredAction = {
  id: string;
  description: string;
  risk: string;
  requires_approval: boolean;
  model_callable: boolean;
  parameters?: {
    type?: string;
    properties?: Record<string, { type?: string; default?: unknown; enum?: unknown[] }>;
    required?: string[];
    additionalProperties?: boolean;
  };
};
export type ActionExecutionResponse = {
  status: 'executed' | 'approval_required';
  action_id: string;
  result?: Record<string, unknown>;
  approval_id?: string;
};
export type ShellExecution = {
  id: number;
  actor: string;
  command: string;
  cwd: string;
  exit_code: number;
  duration_ms: number;
  truncated: boolean;
  backgrounded?: boolean;
  stdout: string;
  stderr: string;
  created_at: string;
};
export type ShellCommandParams = {
  command: string;
  cwd?: string;
  timeout_ms?: number;
};export type ShellExecResponse =
  | { status: 'executed'; action_id: string; result: ShellExecution }
  | { status: 'approval_required'; action_id: string; approval_id: string };

export type PermissionState = 'NOT_REQUESTED' | 'GRANTED' | 'DENIED';

export type PermissionGrant = {
  id: string;
  group: string;
  title: string;
  purpose: string;
  scope: string[];
  requires_os_permission: string;
  capability_ids: string[];
  action_ids: string[];
  state: PermissionState;
  purpose_acknowledged: boolean;
  granted_at: string | null;
  revoked_at: string | null;
  os_status: string;
  degraded_capabilities: string[];
  effective: string;
};

export type PermissionGroup = {
  id: string;
  title: string;
  description: string;
  grants: PermissionGrant[];
};

export type PermissionCenterStatus = {
  onboarding_completed: boolean;
  onboarding_completed_at: string | null;
  updated_at: string | null;
  groups: PermissionGroup[];
  answered: number;
  total: number;
};

export type PermissionMutation = {
  grant: PermissionGrant;
  permissions: PermissionCenterStatus;
};

export type ToolInfo = {
  id: string;
  description: string;
  risk: string;
  requires_approval: boolean;
  model_callable: boolean;
  parameters: Record<string, unknown>;
  timeout_ms: number | null;
  permissions: string[];
  category: string;
  backend: string;
};

export type DiagnosticCheck = {
  id: string;
  title: string;
  status: 'ok' | 'warning' | 'error' | 'info';
  detail: string;
  evidence: Record<string, unknown>;
  repair: string | null;
};

export type DiagnosticsSnapshot = {
  state: 'HEALTHY' | 'DEGRADED' | 'ERROR';
  checked_at: string;
  duration_ms: number;
  counts: { total: number; ok: number; warning: number; error: number };
  checks: DiagnosticCheck[];
  repairs: Array<{ id: string; label: string }>;
};

export type SectionHealthStatus = 'PASS' | 'WARN' | 'FAIL' | 'UNKNOWN';

export type DashboardSectionSource = {
  id: string;
  status: SectionHealthStatus;
  detail: string;
  repair: string | null;
};

export type DashboardSectionHealth = {
  id: string;
  label: string;
  status: SectionHealthStatus;
  repair: string | null;
  sources: DashboardSectionSource[];
};

export type DashboardHealth = {
  checked_at: string;
  status: 'PASS' | 'WARN' | 'FAIL';
  score: number;
  cache: 'hit' | 'fresh';
  sections: DashboardSectionHealth[];
  repairs: Array<{ id: string; label: string }>;
};

export type DashboardHealthHeal = {
  attempted: Array<{
    id: string;
    section: string;
    ok: boolean;
    error?: string;
    result?: Record<string, unknown>;
  }>;
  audit: {
    performed?: Array<{ repair: string }>;
    skipped?: Array<{ repair: string; reason: string }>;
    error?: string;
  } | null;
  health: DashboardHealth;
};

export type SelfAuditDiagnosis = {
  id: string;
  severity: 'critical' | 'warning' | 'info';
  title: string;
  cause: string;
  remediation: string;
  evidence: Record<string, unknown>;
  repair: string | null;
  auto_fixable: boolean;
  confidence: 'high' | 'medium';
};

export type UpgradeStep = {
  id: string;
  title: string;
  detail: string;
  command: string | null;
  severity: 'critical' | 'warning' | 'info';
  risk: 'low' | 'medium' | 'high';
  automatic: boolean;
  requires_approval: boolean;
};

export type SelfAuditReport = {
  state: 'HEALTHY' | 'DEGRADED' | 'ERROR';
  checked_at: string;
  duration_ms: number;
  health_score: number;
  counts: { critical: number; warning: number; info: number; diagnoses: number };
  diagnoses: SelfAuditDiagnosis[];
  upgrade_plan: UpgradeStep[];
  coverage: {
    capabilities: number;
    available: number;
    never_checked: string[];
    actions: number;
    tools: number;
    with_actions: string[];
    probe_only: string[];
  };
  evidence: Record<string, unknown>;
  auto_repairs: string[];
  health_dimensions?: {
    current_runtime: {
      diagnostics_state: string | null;
      supervisor_state: string | null;
      database_state: string | null;
    };
    provider: {
      check_status: string | null;
      aggregate_state: string | null;
      available_routes: string[];
      auth_failed_routes: string[];
    };
    recent_missions: {
      window: Record<string, unknown> | null;
      recent_failure_count: number;
      recent_completed_count: number;
      last_completed_at: string | null;
      newest_outcome: Record<string, unknown> | null;
      failures_after_last_success: boolean;
      success_after_last_failure: boolean;
    };
    tests: { collected: boolean; reason: string };
  };
};

export type EngineeringClaim = {
  id: string;
  category: string;
  subject: string;
  statement: string;
  source: string;
  verification_status: string;
  confidence: string;
  runtime_state: string | null;
  last_validated_at: string;
};

export type EngineeringFinding = {
  id: string;
  severity: 'critical' | 'high' | 'medium' | 'low';
  what: string;
  where: string;
  why: string;
  impact: string;
  repair: string;
  dependencies: string[];
  measurement: string;
  evidence: string[];
  confidence: string;
  // Recency metadata is present on repeated-failure findings so the UI can
  // separate a current outage from a resolved historical pattern.
  active?: boolean;
  last_seen_at?: string | null;
  occurrences_recent?: number;
  succeeded_since?: boolean;
  recency_window_hours?: number;
};

export type EngineeringProposal = {
  id: string;
  title: string;
  composition: string[];
  user_value: string;
  technical_feasibility: string;
  architectural_compatibility: string;
  required_components: string[];
  required_permissions: string[];
  implementation_cost: string;
  reliability_risks: string[];
  security_implications: string;
  measurable_benefit: string;
  status: string;
  evidence: string[];
};

export type EngineeringImprovement = {
  id: string;
  root_cause: string;
  evidence: string[];
  expected_benefit: string;
  affected_components: string;
  files_likely_change: string;
  implementation_plan: string;
  test_plan: string;
  rollback_plan: string;
  risk_classification: string;
  approval_requirements: string;
  priority: number;
  severity: string;
  status: string;
};

export type EnvironmentDiagnosisDimension = {
  id: string;
  title: string;
  state: string;
  source: string;
  evidence: string[];
  can_prove: string;
  cannot_prove: string;
  approval_required: boolean;
};

export type EnvironmentDiagnosisFinding = {
  id: string;
  severity: string;
  title: string;
  detail: string;
  remediation: string;
  auto_fixable: boolean;
  requires_approval: boolean;
};

export type EnvironmentDiagnosis = {
  generated_at: string;
  read_only: boolean;
  state: string;
  engine: string;
  audit_checked_at?: string | null;
  audit_age_seconds?: number | null;
  diagnostics_checked_at?: string | null;
  diagnostics_age_seconds?: number | null;
  dimensions: EnvironmentDiagnosisDimension[];
  findings: EnvironmentDiagnosisFinding[];
  limits: string[];
  evidence_rule: string;
};

export type EngineeringSnapshot = {
  generated_at: string;
  cache: 'hit' | 'miss';
  read_only: boolean;
  engine: string;
  knowledge_graph: {
    generated_at: string;
    source: string;
    counts: Record<string, number>;
    claims: EngineeringClaim[];
    components: Array<Record<string, unknown>>;
    imports: Record<string, number>;
    tests: Record<string, unknown>;
    derived_knowledge: Record<string, unknown>;
  };
  self_critic: EngineeringFinding[];
  innovations: EngineeringProposal[];
  improvements: EngineeringImprovement[];
  mission_learning: Record<string, unknown>;
  development: Record<string, unknown> | null;
  healing: Array<Record<string, unknown>>;
  safety: Record<string, boolean | string>;
  environment_diagnosis?: EnvironmentDiagnosis;
};

export type EngineeringAnswer = {
  focus: string;
  answer: {
    summary: string;
    items: Array<Record<string, unknown>>;
    evidence_ids: string[];
    verification: string;
    read_only: boolean;
  };
  snapshot: EngineeringSnapshot;
};

export type TerminalProfile = {
  id: string;
  title: string;
  description: string;
  prompt: string;
  accent: string;
  active: boolean;
};

export type TerminalAudit = {
  state: string;
  generated_at: string;
  shell: { path: string; name: string; version: string | null; zsh_available: boolean };
  environment: Record<string, string | null>;
  tools: Record<string, { installed: boolean; path: string | null; version: string | null }>;
  configs: Array<{
    path: string;
    exists: boolean;
    bytes: number;
    modified_at: string | null;
    syntax_ok: boolean | null;
    syntax_error: string | null;
    has_xgpt_profile: boolean;
  }>;
  startup_ms: number | null;
  termux: { properties_exists: boolean; font_exists: boolean; font_bytes: number };
  profile: { active?: string | null; applied_at?: string; backup?: string | null; rc?: string; verified?: boolean };
  recommendations: string[];
  profiles: TerminalProfile[];
};

export type OpenCodeStatus = {
  state: string;
  installed: boolean;
  binary_path: string | null;
  state_path: string;
  integration: string;
  backend: {
    url: string | null;
    port: number | null;
    pid: number | null;
    process_alive: boolean;
    version: string | null;
    health_state: string;
    health_http_status: number | null;
    auth_required: boolean;
    authenticated: boolean;
    models_count: number | null;
    first_catalog_model: string | null;
    probe_error?: string;
  };
  legacy_port_41814: { reachable: boolean; checked: boolean; http_status?: number | null };
  supervisor: { runit_service: boolean; scope: string };
};

export type KnowledgeNodeKind = 'file' | 'symbol' | 'test' | 'decision' | 'memory';
export type KnowledgeNode = {
  id: string;
  kind: KnowledgeNodeKind;
  title: string;
  path: string;
  summary: string;
  tags: string[];
  evidence: Record<string, unknown>;
};
export type KnowledgeEdge = {
  source: string;
  relation: 'defines' | 'imports' | 'tests' | 'informs' | 'mentions';
  target: string;
  evidence: Record<string, unknown>;
};
export type KnowledgeGraphSnapshot = {
  built_at: string | null;
  counts: { nodes: number; edges: number; visible_nodes: number; visible_edges: number };
  nodes: KnowledgeNode[];
  edges: KnowledgeEdge[];
};
export type KnowledgeSearchResult = {
  id: string;
  kind: KnowledgeNodeKind;
  title: string;
  path: string;
  summary: string;
  score: number;
  related: Array<{ relation: string; id: string }>;
};
export type KnowledgeSearchResponse = {
  query: string;
  total: number;
  truncated: boolean;
  results: KnowledgeSearchResult[];
};
export type BrainSnapshot = {
  project: Record<string, unknown>;
  product_stage: string;
  source?: {
    source: string;
    product_version: string;
    revision: string | null;
    short_revision: string | null;
    branch: string | null;
    dirty: boolean | null;
    dirty_paths: number | null;
    schema_version: number | null;
    canonical_core: string;
    canonical_modules: Array<{ path: string; present: boolean }>;
    canonical_modules_present: number;
    canonical_modules_total: number;
  };
  knowledge_graph?: {
    node_count: number;
    edge_count: number;
    kinds: Record<string, number>;
    relations: Record<string, number>;
    built_at: string | null;
    roots: string[];
    source: string;
  };
  memory: {
    count: number;
    kinds: Record<string, number>;
    categories: Record<string, number>;
    recent: MemoryItem[];
  };
  decisions: Array<Record<string, unknown>>;
  capabilities: { available: string[]; total: number };
  tools: ToolInfo[];
  opencode: {
    installed: boolean;
    path: string | null;
    integration: string;
    server: OpenCodeStatus;
  };
};

export class ApiError extends Error {
  status: number;
  code: string | null;
  constructor(status: number, message: string, code: string | null = null) {
    super(message);
    this.status = status;
    this.code = code;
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
    let code: string | null = null;
    try {
      const body = await response.json() as { detail?: unknown };
      if (typeof body.detail === 'string') {
        message = body.detail;
      } else if (body.detail && typeof body.detail === 'object') {
        const detail = body.detail as { code?: unknown; message?: unknown };
        if (typeof detail.code === 'string') code = detail.code;
        if (typeof detail.message === 'string') message = detail.message;
      }
    } catch {
      // Never surface raw HTML or provider payloads.
    }
    if (response.status === 401) {
      window.dispatchEvent(new Event('xgpt:session-expired'));
    }
    throw new ApiError(response.status, message, code);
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
  handoff: (token: string) => request<{ authenticated: boolean; expires_at: string }>(
    '/auth/handoff', { method: 'POST', body: JSON.stringify({ token }) }, false,
  ),
  logout: () => request<{ authenticated: boolean }>('/auth/logout', { method: 'POST' }),
  system: () => request<Record<string, unknown>>('/system'),
  runtime: () => request<RuntimeInfo>('/runtime'),
  project: () => request<Record<string, unknown>>('/project'),
  models: () => request<ModelsResponse>('/models'),
  liveModels: (deep = false, force = false) =>
    request<LiveModelsReport>(
      `/model${deep ? '?deep=true' : ''}${force ? `${deep ? '&' : '?'}force=true` : ''}`,
    ),
  gateway: () => request<GatewaySnapshot>('/gateway'),
  refreshCatalog: () => request<ModelsRefreshResponse>(
    '/models/refresh', { method: 'POST' },
  ),
  verifyRoute: (routeKey: string, deep = true, probeSuite = false) =>
    request<ModelRoute>('/models/verify', {
      method: 'POST',
      body: JSON.stringify({ route_key: routeKey, deep, probe_suite: probeSuite }),
    }),
  verifyModel: (id: string) => request<Provider>(`/models/${encodeURIComponent(id)}/verify`, { method: 'POST' }),
  saveModelCredential: (providerId: string, apiKey: string) =>
    request<ProviderCredentialResponse>('/models/credentials', {
      method: 'POST',
      body: JSON.stringify({ provider_id: providerId, api_key: apiKey }),
    }),
  modelTemplates: () => request<{ templates: ProviderTemplate[] }>('/models/templates'),
  setupProvider: (templateId: string, apiKey: string) =>
    request<ProviderSetupResponse>('/models/providers', {
      method: 'POST',
      body: JSON.stringify({ template_id: templateId, api_key: apiKey }),
    }),
  removeProvider: (templateId: string) =>
    request<ProviderSetupResponse>(
      `/models/providers/${encodeURIComponent(templateId)}`,
      { method: 'DELETE' },
    ),
  checkProvider: (templateId: string) =>
    request<ProviderCheckResponse>(
      `/models/providers/${encodeURIComponent(templateId)}/check`,
      { method: 'POST' },
    ),
  deleteModelCredential: (providerId: string) =>
    request<ProviderCredentialResponse>(
      `/models/credentials/${encodeURIComponent(providerId)}`,
      { method: 'DELETE' },
    ),
  remediateCapability: (id: string) =>
    request<{ capability: Capability; test_detail: Record<string, unknown> | null }>(
      `/capabilities/${encodeURIComponent(id)}/remediate`,
      { method: 'POST' },
    ),
  capabilities: () => request<{ capabilities: Capability[] }>('/capabilities'),
  assistantCapabilityModel: () =>
    request<{ capabilities: AssistantCapability[]; states: string[] }>(
      '/assistant/capability-model',
    ),
  assistantPlan: (text: string) =>
    request<{ plan: AssistantPlan; executed: false }>('/assistant/plan', {
      method: 'POST',
      body: JSON.stringify({ text }),
    }),
  assistantInspect: () =>
    request<AssistantInspection>('/assistant/inspect', { method: 'POST' }),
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
  executeShell: (params: ShellCommandParams, approvalId?: string) =>
    request<ShellExecResponse>(
      '/actions/termux.shell.exec/execute',
      {
        method: 'POST',
        body: JSON.stringify({ params, approval_id: approvalId ?? null }),
      },
    ),
  shellWorkspace: () => request<{ workspace: string }>('/shell/workspace'),
  permissions: () => request<PermissionCenterStatus>('/permissions'),
  completePermissionOnboarding: () =>
    request<PermissionCenterStatus>('/permissions/onboarding/complete', { method: 'POST' }),
  grantPermission: (id: string, purposeAcknowledged: boolean) =>
    request<PermissionMutation>(`/permissions/${encodeURIComponent(id)}/grant`, {
      method: 'POST',
      body: JSON.stringify({ purpose_acknowledged: purposeAcknowledged }),
    }),
  denyPermission: (id: string) =>
    request<PermissionMutation>(`/permissions/${encodeURIComponent(id)}/deny`, {
      method: 'POST',
    }),
  revokePermission: (id: string) =>
    request<PermissionMutation>(`/permissions/${encodeURIComponent(id)}/revoke`, {
      method: 'POST',
    }),
  shellHistory: () => request<{ items: ShellExecution[] }>('/shell/history'),
  approveToolMission: (missionId: string, approvalId?: string | null) =>
    request<{
      approved: boolean;
      already_applied: boolean;
      resumed: boolean;
      mission: Mission;
    }>(`/missions/${encodeURIComponent(missionId)}/approve-tool`, {
      method: 'POST',
      body: JSON.stringify({ approval_id: approvalId ?? null }),
    }),
  denyToolMission: (missionId: string, approvalId?: string | null) =>
    request<{ denied: boolean; already_denied: boolean; mission: Mission }>(
      `/missions/${encodeURIComponent(missionId)}/deny-tool`,
      {
        method: 'POST',
        body: JSON.stringify({ approval_id: approvalId ?? null }),
      },
    ),
  approveAction: (approvalId: string, actionId: string, params: Record<string, unknown>) =>
    request<{ approved: boolean; approval_id: string }>(
      `/approvals/${encodeURIComponent(approvalId)}/approve`,
      { method: 'POST', body: JSON.stringify({ action_id: actionId, params }) },
    ),
  denyAction: (approvalId: string, actionId: string) =>
    request<{ denied: boolean; approval_id: string }>(
      `/approvals/${encodeURIComponent(approvalId)}/deny`,
      { method: 'POST', body: JSON.stringify({ action_id: actionId }) },
    ),
  conversations: (query = '', archived = false) => {
    const params = new URLSearchParams();
    if (query.trim()) params.set('query', query.trim());
    if (archived) params.set('archived', '1');
    const suffix = params.toString();
    return request<{ conversations: Conversation[] }>(`/conversations${suffix ? `?${suffix}` : ''}`);
  },
  currentConversation: () => request<ConversationDetail>('/conversations/current'),
  createConversation: () => request<{ conversation: Conversation }>('/conversations', {
    method: 'POST',
  }),
  activateConversation: (id: string) => request<{ conversation: Conversation }>(
    `/conversations/${encodeURIComponent(id)}/activate`, { method: 'POST' },
  ),
  renameConversation: (id: string, title: string) => request<{ conversation: Conversation }>(
    `/conversations/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
    },
  ),
  archiveConversation: (id: string) => request<{ conversation: Conversation }>(
    `/conversations/${encodeURIComponent(id)}/archive`, { method: 'POST' },
  ),
  restoreConversation: (id: string) => request<{ conversation: Conversation }>(
    `/conversations/${encodeURIComponent(id)}/restore`, { method: 'POST' },
  ),
  deleteConversation: (id: string) => request<{ deleted: boolean }>(
    `/conversations/${encodeURIComponent(id)}?confirm=1`, { method: 'DELETE' },
  ),
  conversationMessages: (id: string) => request<{ messages: ConversationMessage[] }>(
    `/conversations/${encodeURIComponent(id)}/messages`,
  ),
  missions: () => request<{ missions: Mission[] }>('/missions'),
  mission: (id: string) => request<{ mission: Mission }>(`/missions/${encodeURIComponent(id)}`),
  missionEventHistory: (id: string) => request<{ events: MissionEvent[] }>(
    `/missions/${encodeURIComponent(id)}/event-history`,
  ),
  messages: (id: string) => request<{ messages: Message[] }>(`/missions/${encodeURIComponent(id)}/messages`),
  createMission: (
    intent: string,
    useMemory: boolean,
    mode: 'assistant' | 'plan' = 'assistant',
    conversationId?: string | null,
  ) => request<{ mission: Mission }>('/missions', {
    method: 'POST',
    body: JSON.stringify({
      intent,
      mode,
      use_memory: useMemory,
      conversation_id: conversationId ?? null,
    }),
  }),
  cancelMission: (id: string) => request<{ cancelled: boolean }>(
    `/missions/${encodeURIComponent(id)}/cancel`, { method: 'POST' },
  ),
  deleteMission: (id: string) => request<{ deleted: boolean }>(
    `/missions/${encodeURIComponent(id)}`, { method: 'DELETE' },
  ),
  memories: (query = '') => request<{ items: MemoryItem[] }>(`/memory?q=${encodeURIComponent(query)}`),
  saveMemory: (memory: { category: string; title: string; content: string; tags: string[]; confidence?: number; kind?: string }) =>
    request<{ item: MemoryItem }>('/memory', { method: 'POST', body: JSON.stringify(memory) }),
  deleteMemory: (id: string) => request<{ deleted: boolean }>(`/memory/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  audit: () => request<{ items: Array<Record<string, unknown>> }>('/audit'),
  analyzeIntent: (text: string, context?: Record<string, string>) =>
    request<{ intent: IntentResult; executed: boolean }>('/intent/analyze', {
      method: 'POST',
      body: JSON.stringify({ text, context: context ?? null }),
    }),
  brain: () => request<BrainSnapshot>('/brain'),
  brainGraph: (limit = 50) =>
    request<KnowledgeGraphSnapshot>(`/brain/graph?limit=${Math.max(1, Math.min(50, limit))}`),
  brainSearch: (query: string, limit = 50) =>
    request<KnowledgeSearchResponse>(
      `/brain/search?q=${encodeURIComponent(query)}&limit=${Math.max(1, Math.min(50, limit))}`,
    ),
  engineering: (refresh = false) =>
    request<EngineeringSnapshot>(`/engineering${refresh ? '?refresh=true' : ''}`),
  engineeringAnswer: (query: string) =>
    request<EngineeringAnswer>(`/engineering/answer?q=${encodeURIComponent(query)}`),
  terminal: () => request<{ audit: TerminalAudit; profiles: TerminalProfile[] }>('/terminal'),
  terminalProfile: (id: string) =>
    request<{ profile: TerminalProfile & { prompt_sample: string; snippet: string } }>(
      `/terminal/profiles/${encodeURIComponent(id)}`,
    ),
  tools: () => request<{ tools: ToolInfo[]; count: number }>('/tools'),
  diagnostics: () => request<DiagnosticsSnapshot>('/diagnostics'),
  dashboardHealth: () => request<DashboardHealth>('/dashboard/health'),
  dashboardHealthHeal: () =>
    request<DashboardHealthHeal>('/dashboard/health/heal', { method: 'POST' }),
  opencode: (fresh = false) =>
    request<OpenCodeStatus>(`/opencode${fresh ? '?fresh=true' : ''}`),
  selfcheck: (fresh = false) =>
    request<SelfAuditReport>(`/selfcheck${fresh ? '?fresh=true' : ''}`),
  selfcheckHeal: () =>
    request<{
      performed: Array<{ repair: string; ok: boolean; before?: string; after?: string; error?: string }>;
      skipped: Array<{ repair: string; reason: string; retry_in_seconds?: number }>;
      report: SelfAuditReport;
    }>('/selfcheck/heal', { method: 'POST' }),
  repairDiagnostic: (id: string) =>
    request<{
      status: string;
      repair_id: string;
      label: string;
      evidence: Record<string, unknown>;
      before: string;
      after: string;
      duration_ms: number;
    }>(`/diagnostics/${encodeURIComponent(id)}/repair`, { method: 'POST' }),
};

export function createMissionEventSource(id: string, after = 0): EventSource {
  const cursor = after > 0 ? `?after=${after}` : '';
  return new EventSource(
    `/api/v1/missions/${encodeURIComponent(id)}/events${cursor}`,
    { withCredentials: true },
  );
}
