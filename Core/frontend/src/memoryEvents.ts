/**
 * Lightweight in-page signal used to keep the existing MemoryPanel in sync
 * after a memory approval executes through the canonical gateway.
 *
 * It is deliberately not a store or a second source of truth: the panel still
 * reloads from the backend API when the signal fires.
 */
export const MEMORY_CHANGED_EVENT = 'xgpt:memory-changed';

export function announceMemoryChanged(): void {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(new Event(MEMORY_CHANGED_EVENT));
}

export function onMemoryChanged(handler: () => void): () => void {
  if (typeof window === 'undefined') return () => {};
  window.addEventListener(MEMORY_CHANGED_EVENT, handler);
  return () => window.removeEventListener(MEMORY_CHANGED_EVENT, handler);
}
