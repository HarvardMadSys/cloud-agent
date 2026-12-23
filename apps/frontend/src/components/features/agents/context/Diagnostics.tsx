'use client';

// The events, file activity and commands, folded until the reader opens them. The choice is kept in
// this browser; folded, the sections are not mounted and read nothing.

import { useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useLocale } from '@/components/providers';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { fadeInPlace, glideAround } from '@/lib/glide';

const OPEN_KEY = 'agents.context.diagnostics.open';

function readOpen(): boolean {
  try {
    return window.localStorage.getItem(OPEN_KEY) === '1';
  } catch {
    return false;
  }
}

export function Diagnostics({ children }: { children: ReactNode }) {
  const { t } = useLocale();
  const id = useId();
  const [open, setOpen] = useState(readOpen);
  const body = useRef<HTMLDivElement>(null);
  const pressed = useRef(false);
  const toggle = () => {
    pressed.current = true;
    glideAround(body.current, { closing: [...(body.current?.children ?? [])] });
    setOpen(!open);
    try {
      window.localStorage.setItem(OPEN_KEY, open ? '0' : '1');
    } catch {
      // A browser that stores nothing keeps the choice while the view is shown.
    }
  };
  // Only what a press opens fades in: a view that starts open is simply there.
  useLayoutEffect(() => {
    if (pressed.current && open && body.current) fadeInPlace(body.current);
  }, [open]);
  return (
    <div data-context-section="" className="min-w-0 border-t border-border pt-2">
      <h3>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={toggle}
          className="ui-focus-ring -mx-2 flex min-h-11 w-[calc(100%+1rem)] flex-wrap items-center gap-x-2 rounded-lg px-2 py-2 text-left transition-colors hover:bg-surface-hover"
        >
          <DisclosureChevron open={open} className="text-muted" />
          <span className="text-[15px] font-semibold tracking-[-0.01em] text-foreground">
            {t('context.diagnostics')}
          </span>
          <span className="text-[13px] text-secondary">{t('context.diagnostics.caption')}</span>
        </button>
      </h3>
      {/* A display class would override `hidden`, so the folded region has none. */}
      <div ref={body} id={id} hidden={!open} className={open ? 'mt-4 grid gap-8' : undefined}>
        {open ? children : null}
      </div>
    </div>
  );
}
