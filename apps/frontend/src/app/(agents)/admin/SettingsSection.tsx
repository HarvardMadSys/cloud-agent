'use client';

import { useCallback, useEffect, useState, type ReactNode } from 'react';

export function SettingsSection({
  title,
  description,
  children,
  className = 'mt-4',
}: {
  title: string;
  description?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={className}>
      <h3 className="text-sm font-semibold leading-6 text-foreground">{title}</h3>
      {description && <p className="text-xs leading-5 text-secondary">{description}</p>}
      <div className="mt-2">{children}</div>
    </div>
  );
}

export type ReportPending = (id: string, pending: boolean) => void;

/**
 * Settings most deployments keep at their defaults, collapsed until opened. What it holds stays
 * mounted while collapsed, so drafts survive; an unsaved change or an error keeps it open.
 */
export function AdvancedSettings({
  count,
  description,
  open,
  onOpenChange,
  pending = false,
  className = 'mt-4',
  children,
}: {
  count: number;
  description: string;
  /** Without this it keeps its own state. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  pending?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const [ownOpen, setOwnOpen] = useState(false);
  const expanded = (open ?? ownOpen) || pending;
  const change = (next: boolean) => {
    setOwnOpen(next);
    onOpenChange?.(next);
  };
  return (
    <details
      data-advanced-settings=""
      open={expanded}
      onToggle={(event) => {
        // The browser also opens it, for find in page, a link or a search result.
        if (event.currentTarget.open !== expanded) change(event.currentTarget.open);
      }}
      className={`group/advanced ${className}`}
    >
      <summary
        aria-disabled={pending || undefined}
        onClick={(event) => {
          // State, not the browser, toggles it, so a render never undoes a click.
          event.preventDefault();
          if (!pending) change(!expanded);
        }}
        className="ui-focus-ring -ml-2.5 flex min-h-11 w-fit cursor-pointer list-none flex-wrap items-center gap-x-2 gap-y-1 rounded-lg px-2.5 py-2 text-sm text-secondary transition-colors hover:bg-surface-hover aria-disabled:cursor-default [&::-webkit-details-marker]:hidden"
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 20 20"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
          className="h-3.5 w-3.5 shrink-0 text-muted transition-transform duration-snappy ease-spring-snappy group-open/advanced:rotate-90"
        >
          <path d="m8 5 5 5-5 5" />
        </svg>
        <span className="font-medium">Advanced</span>
        <span className="text-xs text-muted">
          {count} {count === 1 ? 'setting' : 'settings'}
        </span>
        {pending && <span className="ml-2 text-xs text-status-warning">Unsaved changes</span>}
      </summary>
      <div className="pt-1">
        <p className="text-xs leading-5 text-secondary">{description}</p>
        <div className="mt-5">{children}</div>
      </div>
    </details>
  );
}

/**
 * Whether any editor in a section holds an unsaved change or an error, and the callback editors
 * report that through with `useReportPending`.
 */
export function usePendingEditors(): [boolean, ReportPending] {
  const [pending, setPending] = useState<ReadonlySet<string>>(() => new Set());
  const report = useCallback<ReportPending>((id, isPending) => {
    setPending((previous) => {
      if (previous.has(id) === isPending) return previous;
      const next = new Set(previous);
      if (isPending) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);
  return [pending.size > 0, report];
}

export function useReportPending(id: string, pending: boolean, report?: ReportPending) {
  useEffect(() => {
    if (!pending || !report) return;
    report(id, true);
    return () => report(id, false);
  }, [id, pending, report]);
}
