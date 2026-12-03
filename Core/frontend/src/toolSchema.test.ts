import { describe, expect, it } from 'vitest';
import { parseToolParams, toolSchemaDefaults } from './toolSchema';

describe('tool runner schema defaults', () => {
  it('prefers a real example for a known tool', () => {
    expect(toolSchemaDefaults({ id: 'workspace.file.read', parameters: {} })).toEqual({
      path: 'Core/README.md',
    });
  });

  it('fills required fields from declared defaults', () => {
    const payload = toolSchemaDefaults({
      id: 'custom.tool',
      parameters: {
        properties: {
          mode: { type: 'string', default: 'safe' },
          limit: { type: 'integer' },
          dry_run: { type: 'boolean' },
          tags: { type: 'array' },
        },
        required: ['mode', 'limit', 'dry_run', 'tags'],
      },
    });
    expect(payload).toEqual({ mode: 'safe', limit: 0, dry_run: false, tags: [] });
  });

  it('leaves optional fields out so the editor stays explicit', () => {
    const payload = toolSchemaDefaults({
      id: 'custom.tool',
      parameters: {
        properties: { path: { type: 'string' }, note: { type: 'string' } },
        required: ['path'],
      },
    });
    expect(payload).toEqual({ path: '' });
  });

  it('falls back to all properties when required is absent', () => {
    const payload = toolSchemaDefaults({
      id: 'custom.tool',
      parameters: { properties: { path: { type: 'string' } } },
    });
    expect(payload).toEqual({ path: '' });
  });
});

describe('tool runner parameter parsing', () => {
  it('accepts an object and preserves value types', () => {
    const result = parseToolParams('{"path": "Core", "limit": 5, "deep": true}');
    expect(result).toEqual({
      ok: true,
      params: { path: 'Core', limit: 5, deep: true },
    });
  });

  it('treats an empty editor as an empty object', () => {
    expect(parseToolParams('   ')).toEqual({ ok: true, params: {} });
  });

  it('rejects arrays and primitives', () => {
    expect(parseToolParams('[]')).toMatchObject({ ok: false });
    expect(parseToolParams('"text"')).toMatchObject({ ok: false });
    expect(parseToolParams('null')).toMatchObject({ ok: false });
  });

  it('rejects malformed JSON with a Persian explanation', () => {
    const result = parseToolParams('{path: Core}');
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toContain('JSON');
  });
});
