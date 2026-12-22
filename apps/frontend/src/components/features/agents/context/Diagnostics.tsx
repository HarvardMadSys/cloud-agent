'use client';

// The Context view's Diagnostics: the context events, the file activity and
// the commands, folded until the reader opens them. The choice is kept in this
// browser, so opening a step from a row and coming back finds it open. Folded,
// its sections are not mounted, and read nothing.

import { useId, useState, type ReactNode } from 'react';
import { useLocale } from '@/components/providers';

export const DIAGNOSTICS_OPEN_STORAGE_KEY = 'agents.context.diagnostics.open';

function readOpen(): boolean {
  try {
    return window.localStorage.getItem(DIAGNOSTICS_OPEN_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

export function Diagnostics({ children }: { children: ReactNode }) {
  const { t } = useLocale();
  const id = useId();
  const [open, setOpen] = useState(readOpen);
  const toggle = () => {
    setOpen(!open);
    try {
      window.localStorage.setItem(DIAGNOSTICS_OPEN_STORAGE_KEY, open ? '0' : '1');
    } catch {
      // A browser that stores nothing keeps the choice while the view is shown.
    }
  };
  return (
    <div className="min-w-0">
      <h3>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={toggle}
          className="ui-focus-ring flex w-full flex-wrap items-baseline gap-x-2 rounded-xl border border-border bg-surface px-3 py-2.5 text-left hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11"
        >
          <span aria-hidden="true" className="text-xs text-muted">
            {open ? '▾' : '▸'}
          </span>
          <span className="text-sm font-semibold text-foreground">{t('context.diagnostics')}</span>
          <span className="text-[12px] text-secondary">{t('context.diagnostics.caption')}</span>
        </button>
      </h3>
      {/* A display class would override `hidden`, so the folded region has none. */}
      <div id={id} hidden={!open} className={open ? 'mt-3 grid gap-3' : undefined}>
        {open ? children : null}
      </div>
    </div>
  );
}
