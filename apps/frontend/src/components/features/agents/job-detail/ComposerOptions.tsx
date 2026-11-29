'use client';

import { useId, useRef, useState, type ReactNode } from 'react';
import { useT } from '@/components/providers';

/**
 * The standing notes for the next message, behind one toolbar button, so the
 * toolbar keeps to attach, model and send. The panel stays mounted while
 * closed, because the message box is described by what it holds.
 */
export function useComposerOptions() {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  return {
    id,
    trigger,
    open,
    toggle: () => setOpen((value) => !value),
    close: () => {
      setOpen(false);
      trigger.current?.focus();
    },
  };
}

type ComposerOptions = ReturnType<typeof useComposerOptions>;

export function ComposerOptionsButton({ options }: { options: ComposerOptions }) {
  const t = useT();
  return (
    <button
      ref={options.trigger}
      type="button"
      aria-expanded={options.open}
      aria-controls={options.id}
      aria-label={t('composer.options')}
      title={t('composer.options')}
      onClick={options.toggle}
      className={`ui-focus-ring inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md transition-colors [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11 ${
        options.open
          ? 'bg-surface-hover text-foreground'
          : 'text-muted hover:bg-surface-hover hover:text-foreground'
      }`}
    >
      <svg
        aria-hidden="true"
        viewBox="0 0 20 20"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.5}
        className="h-[17px] w-[17px]"
      >
        <path strokeLinecap="round" d="M3.5 6h7m4 0h2M3.5 14h2m4 0h7M12.5 4v4M7.5 12v4" />
      </svg>
    </button>
  );
}

export function ComposerOptionsPanel({
  options,
  children,
}: {
  options: ComposerOptions;
  children: ReactNode;
}) {
  const t = useT();
  return (
    <div
      id={options.id}
      role="group"
      aria-label={t('composer.options')}
      hidden={!options.open}
      // A nested control that handles Escape itself claims it first.
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || event.defaultPrevented) return;
        event.preventDefault();
        options.close();
      }}
      className="mx-3 mb-1 rounded-xl bg-surface-muted py-2 dark:bg-white/[0.04]"
    >
      {children}
    </div>
  );
}
