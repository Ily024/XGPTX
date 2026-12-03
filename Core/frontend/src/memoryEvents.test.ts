// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  MEMORY_CHANGED_EVENT,
  announceMemoryChanged,
  onMemoryChanged,
} from './memoryEvents';

afterEach(() => {
  vi.restoreAllMocks();
});

describe('memory change signal', () => {
  it('notifies subscribers after a memory approval executes', () => {
    const handler = vi.fn();
    const unsubscribe = onMemoryChanged(handler);

    announceMemoryChanged();
    expect(handler).toHaveBeenCalledTimes(1);

    unsubscribe();
    announceMemoryChanged();
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it('uses a namespaced event name', () => {
    expect(MEMORY_CHANGED_EVENT).toBe('xgpt:memory-changed');
  });
});
