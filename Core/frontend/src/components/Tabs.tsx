import { useRef, useState } from 'react';
import { Icon, type IconName } from '../Icon';

export type TabItem = {
  id: string;
  label: string;
  icon?: IconName;
  count?: number;
  tone?: 'warning' | 'danger';
};

export function usePersistedTab<T extends string>(
  key: string,
  fallback: T,
  allowed: readonly T[],
): [T, (value: T) => void] {
  const [value, setValue] = useState<T>(() => {
    try {
      const stored = window.localStorage.getItem(`xgpt.tab.${key}`);
      if (stored && (allowed as readonly string[]).includes(stored)) return stored as T;
    } catch {
      /* storage is optional */
    }
    return fallback;
  });
  const update = (next: T) => {
    setValue(next);
    try {
      window.localStorage.setItem(`xgpt.tab.${key}`, next);
    } catch {
      /* storage is optional */
    }
  };
  return [value, update];
}

export function Tabs({
  items,
  value,
  onChange,
  ariaLabel,
  inline = false,
  className = '',
}: {
  items: TabItem[];
  value: string;
  onChange: (id: string) => void;
  ariaLabel: string;
  inline?: boolean;
  className?: string;
}) {
  const listRef = useRef<HTMLDivElement | null>(null);

  const move = (direction: number) => {
    const index = items.findIndex((item) => item.id === value);
    const next = (index + direction + items.length) % items.length;
    onChange(items[next].id);
    window.requestAnimationFrame(() => {
      const buttons = listRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]');
      buttons?.[next]?.focus();
    });
  };

  return (
    <div
      ref={listRef}
      className={`segmented-tabs${inline ? ' segmented-tabs-inline' : ''}${className ? ` ${className}` : ''}`}
      role="tablist"
      aria-label={ariaLabel}
      onKeyDown={(event) => {
        if (event.key === 'ArrowRight' || event.key === 'ArrowDown') {
          event.preventDefault();
          move(1);
        } else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
          event.preventDefault();
          move(-1);
        } else if (event.key === 'Home') {
          event.preventDefault();
          onChange(items[0].id);
        } else if (event.key === 'End') {
          event.preventDefault();
          onChange(items[items.length - 1].id);
        }
      }}
    >
      {items.map((item) => {
        const active = item.id === value;
        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={active}
            tabIndex={active ? 0 : -1}
            className={`segmented-tab${active ? ' segmented-tab-active' : ''}`}
            onClick={() => onChange(item.id)}
          >
            {item.icon && <Icon name={item.icon} size={15} />}
            <span>{item.label}</span>
            {typeof item.count === 'number' && (
              <span className={`segmented-tab-count${item.tone ? ` segmented-tab-count-${item.tone}` : ''}`}>
                {item.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
