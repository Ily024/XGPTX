import { useEffect, useMemo, useRef, useState } from 'react';
import { Icon, type IconName } from '../Icon';

export type PaletteEntry = {
  id: string;
  label: string;
  hint?: string;
  group: string;
  icon: IconName;
  run: () => void;
};

export function CommandPalette({
  open,
  onClose,
  entries,
}: {
  open: boolean;
  onClose: () => void;
  entries: PaletteEntry[];
}) {
  const [query, setQuery] = useState('');
  const [index, setIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return entries;
    return entries.filter((entry) =>
      `${entry.label} ${entry.hint ?? ''} ${entry.group}`.toLowerCase().includes(needle),
    );
  }, [entries, query]);

  const closeRef = useRef(onClose);
  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setIndex(0);
    const previous = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeRef.current();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    window.requestAnimationFrame(() => inputRef.current?.focus());
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.body.style.overflow = previousOverflow;
      if (previous && document.contains(previous)) previous.focus();
    };
  }, [open]);

  useEffect(() => {
    setIndex(0);
  }, [query]);

  if (!open) return null;

  const activate = (entry: PaletteEntry | undefined) => {
    if (!entry) return;
    onClose();
    entry.run();
  };

  const groups = filtered.reduce<Record<string, PaletteEntry[]>>((acc, entry) => {
    (acc[entry.group] ??= []).push(entry);
    return acc;
  }, {});

  return (
    <div className="palette-wrap" role="dialog" aria-modal="true" aria-label="جستجوی سریع">
      <button type="button" className="palette-backdrop" aria-label="بستن" onClick={onClose} />
      <div className="palette">
        <div className="palette-search">
          <Icon name="search" size={18} />
          <input
            ref={inputRef}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="به کجا بروم یا چه کاری انجام دهم؟"
            aria-label="جستجوی سریع"
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                event.preventDefault();
                onClose();
              } else if (event.key === 'ArrowDown') {
                event.preventDefault();
                setIndex((current) => Math.min(current + 1, filtered.length - 1));
              } else if (event.key === 'ArrowUp') {
                event.preventDefault();
                setIndex((current) => Math.max(current - 1, 0));
              } else if (event.key === 'Enter') {
                event.preventDefault();
                activate(filtered[index]);
              }
            }}
          />
          <kbd>ESC</kbd>
        </div>
        <div className="palette-list">
          {filtered.length === 0 ? (
            <div className="palette-empty">
              <Icon name="search" size={20} />
              <span>چیزی با این عبارت پیدا نشد.</span>
            </div>
          ) : (
            Object.entries(groups).map(([group, items]) => (
              <div className="palette-group" key={group}>
                <div className="palette-group-label">{group}</div>
                {items.map((entry) => {
                  const position = filtered.indexOf(entry);
                  return (
                    <button
                      type="button"
                      key={entry.id}
                      className={`palette-item${position === index ? ' palette-item-active' : ''}`}
                      onMouseEnter={() => setIndex(position)}
                      onClick={() => activate(entry)}
                    >
                      <span className="palette-icon"><Icon name={entry.icon} size={17} /></span>
                      <span className="palette-copy">
                        <strong>{entry.label}</strong>
                        {entry.hint && <small>{entry.hint}</small>}
                      </span>
                      <Icon name="chevron" size={14} />
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>
        <div className="palette-foot">
          <span><kbd>↑</kbd><kbd>↓</kbd> حرکت</span>
          <span><kbd>↵</kbd> انتخاب</span>
          <span className="palette-foot-brand">XGPT Command</span>
        </div>
      </div>
    </div>
  );
}
