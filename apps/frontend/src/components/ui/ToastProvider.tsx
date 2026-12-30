'use client';

import { useLayoutEffect, useRef, useState } from 'react';
import { resolveValue, useToaster, type Toast } from 'react-hot-toast';
import { CrossfadeLabel } from '@/components/ui/CrossfadeLabel';
import { UI_DURATION_EXIT_MS } from '@/lib/motion';
import { raise } from '@/lib/topLayer';
import { TOAST_GAP_PX, useHeldTimers, useToastTop } from '@/components/providers/toastPlacement';

/** What a toast says at a glance: done, failed or still going. */
function Mark({ type }: { type: 'success' | 'error' | 'loading' }) {
  if (type === 'loading') {
    return (
      <svg
        viewBox="0 0 16 16"
        fill="none"
        strokeWidth={1.75}
        className="h-4 w-4 animate-spin text-secondary"
      >
        <circle cx="8" cy="8" r="6" className="stroke-border-strong" />
        <path d="M8 2a6 6 0 0 1 6 6" stroke="currentColor" strokeLinecap="round" />
      </svg>
    );
  }
  const done = type === 'success';
  return (
    <svg
      viewBox="0 0 16 16"
      fill="currentColor"
      className={`h-4 w-4 ${done ? 'text-status-success' : 'text-status-error'}`}
    >
      <circle cx="8" cy="8" r="7" />
      <path
        d={done ? 'm5 8.2 2.1 2.1L11 6.2' : 'M8 4.6v4M8 11.2v.2'}
        fill="none"
        className="stroke-surface-raised"
        strokeWidth={1.75}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

const PANEL =
  'flex max-w-[350px] items-start gap-2.5 rounded-xl border border-border bg-surface-raised px-3.5 py-2.5 text-sm font-medium leading-5 text-foreground shadow-card';

function ToastBody({ toast }: { toast: Toast }) {
  const words = resolveValue(toast.message, toast);
  if (toast.type === 'custom') return <>{words}</>;
  return (
    <>
      {toast.type === 'blank' ? null : (
        <span aria-hidden="true" className="flex h-5 shrink-0 items-center">
          {/* Under one id, progress gives way to how it ended. */}
          <CrossfadeLabel id={toast.type}>
            <Mark type={toast.type} />
          </CrossfadeLabel>
        </span>
      )}
      <div {...toast.ariaProps} className="min-w-0 [overflow-wrap:anywhere]">
        {words}
      </div>
    </>
  );
}

/**
 * One toast. Its place moves by a transform, so a new one above slides it
 * down, and the toast inside that place fades and settles on transitions
 * (`ui-toast`): dismissed half way in, it turns round from where it is drawn.
 */
function ToastItem({
  toast,
  y,
  onHeight,
}: {
  toast: Toast;
  y: number;
  onHeight: (id: string, height: number) => void;
}) {
  const place = useRef<HTMLDivElement>(null);
  const [arrived, setArrived] = useState(false);
  const report = useRef(onHeight);
  report.current = onHeight;
  const { id } = toast;
  useLayoutEffect(() => {
    const element = place.current!;
    // Reading the height also settles the first style, which the transition starts from.
    const measure = () => report.current(id, element.getBoundingClientRect().height);
    measure();
    setArrived(true);
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [id]);
  const state = !toast.visible ? 'leaving' : arrived ? 'shown' : 'arriving';
  return (
    <div
      ref={place}
      className="ui-toast-place absolute right-0 top-0 flex max-w-full justify-end"
      style={{ transform: `translateY(${y}px)` }}
    >
      <div
        data-state={state}
        className={toast.type === 'custom' ? 'ui-toast' : `ui-toast ${PANEL}`}
      >
        <ToastBody toast={toast} />
      </div>
    </div>
  );
}

/**
 * The page's toasts, newest first, under the page's header at its right: over
 * the header they covered the task's status, Changes and actions, which most
 * of them are about. `react-hot-toast` keeps the list and its timers; the look
 * and the motion are the app's own.
 */
export function ToastProvider() {
  const { toasts, handlers } = useToaster({
    duration: 4000,
    // Progress stays until what it reports on replaces or dismisses it.
    loading: { duration: Infinity },
    // Out of the page once it has faded out.
    removeDelay: UI_DURATION_EXIT_MS,
  });
  const list = useRef<HTMLDivElement>(null);
  const top = useToastTop(toasts.length > 0);
  useHeldTimers(list, toasts.length > 0, handlers);
  // Each toast that comes is over what is open by then, such as a menu. One that goes changes
  // nothing: a menu opened since stays over the others.
  const known = useRef<string[]>([]);
  useLayoutEffect(() => {
    const ids = toasts.map(({ id }) => id);
    const came = ids.some((id) => !known.current.includes(id));
    known.current = ids;
    if (came && list.current) raise(list.current);
  }, [toasts]);
  return (
    <div ref={list} data-toasts="" className="pointer-events-none fixed inset-x-4 top-0 z-[9999]">
      {toasts.map((toast) => (
        <ToastItem
          key={toast.id}
          toast={toast}
          y={top + handlers.calculateOffset(toast, { gutter: TOAST_GAP_PX })}
          onHeight={handlers.updateHeight}
        />
      ))}
    </div>
  );
}
