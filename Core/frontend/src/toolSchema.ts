export type ToolParameterSchema = {
  properties?: Record<string, { type?: string; default?: unknown }>;
  required?: string[];
};

/** Realistic inputs for tools whose schema is intentionally permissive. */
export const TOOL_EXAMPLES: Record<string, Record<string, unknown>> = {
  'workspace.git.status': {},
  'workspace.file.read': { path: 'Core/README.md' },
  'workspace.file.list': { path: 'Core/xgpt_os' },
  'workspace.code.search': { query: 'autopilot', include: '*.py', max_results: 10 },
  'workspace.test.run': { target: 'tests/test_intent.py', timeout_ms: 60_000 },
  'terminal.profile.preview': { profile: 'cyber' },
  'terminal.profile.apply': { profile: 'pro-glass' },
  'terminal.profile.rollback': {},
  'shizuku.device.info': {},
  'shizuku.screen.state': {},
  'shizuku.doze.whitelist': {},
};

function emptyValue(type: string | undefined): unknown {
  if (type === 'number' || type === 'integer') return 0;
  if (type === 'boolean') return false;
  if (type === 'array') return [];
  if (type === 'object') return {};
  return '';
}

/**
 * Build a starting payload for the runner: prefer a real example, then the
 * declared defaults, then a type-appropriate empty value. Only required keys
 * are filled so the editor stays small and explicit.
 */
export function toolSchemaDefaults(tool: {
  id: string;
  parameters: unknown;
}): Record<string, unknown> {
  const example = TOOL_EXAMPLES[tool.id];
  if (example) return { ...example };

  const schema = (tool.parameters ?? {}) as ToolParameterSchema;
  const properties = schema.properties ?? {};
  const required = schema.required ?? Object.keys(properties);
  const values: Record<string, unknown> = {};
  for (const key of required) {
    const property = properties[key] ?? {};
    values[key] =
      property.default !== undefined
        ? property.default
        : emptyValue(property.type);
  }
  return values;
}

export type ParsedToolParams =
  | { ok: true; params: Record<string, unknown> }
  | { ok: false; error: string };

/**
 * Parse the runner textarea. The gateway expects a JSON object, so arrays,
 * primitives, and malformed text are rejected with a Persian reason before any
 * request is sent.
 */
export function parseToolParams(text: string): ParsedToolParams {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text.trim() || '{}');
  } catch {
    return {
      ok: false,
      error: 'JSON معتبر نیست؛ کلیدها و رشته‌ها را با گیومه ببندید.',
    };
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return {
      ok: false,
      error: 'ورودی باید یک شیء JSON باشد، نه آرایه یا مقدار ساده.',
    };
  }
  return { ok: true, params: parsed as Record<string, unknown> };
}
