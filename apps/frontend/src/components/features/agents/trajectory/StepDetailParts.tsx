'use client';

// Shared viewers for the trajectory inspector. Everything rendered here is untrusted stored data:
// it is shown as text, never as HTML, and the copy actions copy exactly what was recorded.

import { useRef, useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';

import { useT } from '@/components/providers';
import { useCopy } from '@/components/ui/CopyFeedback';
import { CrossfadeLabel } from '@/components/ui/CrossfadeLabel';
import {
  SLIDING_INDICATOR,
  SLIDING_STRIP,
  useSlidingIndicator,
} from '@/components/ui/useSlidingIndicator';
import { announce } from '@/lib/announce';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatBytes } from '@/lib/metricFormat';
import { saveFile } from '@/lib/saveFile';
import { isTruncatedPayload } from './payload';
import type { StepStatus } from './trajectorySteps';

export const STATUS_LABEL: Record<StepStatus, TranslationKey> = {
  completed: 'stepDetails.state.completed',
  failed: 'stepDetails.state.failed',
  skipped: 'stepDetails.state.skipped',
  waiting: 'stepDetails.state.waiting',
  cancelled: 'stepDetails.state.cancelled',
  recorded: 'stepDetails.state.recorded',
  unknown: 'stepDetails.state.unknown',
  not_recorded: 'stepDetails.state.notRecorded',
};

/** A stored timestamp, or the fact that none was recorded. */
export function recordedAt(value: string | null | undefined, t: Translator): string {
  if (!value || !Number.isFinite(Date.parse(value))) return t('stepDetails.notRecorded');
  return new Date(value).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'medium' });
}

/** A recorded count. Null and missing mean the runtime did not record it. */
export function recordedCount(value: number | null | undefined, t: Translator): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString('en-US')
    : t('stepDetails.notRecorded');
}

/**
 * Copies `text()` for a control, which shows `copied` itself: only while it still offers what was
 * copied, since another step can take its place. `what` names the text in the reader's language,
 * for a screen reader and for the toast that says it could not be copied.
 */
export function useStepCopy(text: () => string, what: string) {
  const t = useT();
  const { state, copy } = useCopy();
  const taken = useRef<string | null>(null);
  const press = async () => {
    taken.current = text();
    if (await copy(taken.current)) announce(t('stepDetails.copied', { what }));
    else toast.error(t('stepDetails.copyFailed', { what: what.toLowerCase() }));
  };
  return { copied: state === 'copied' && taken.current === text(), press };
}

/** Copy `text` for a shortcut, which has no control to say whether it worked. */
export async function copyText(text: string, what: string, t: Translator): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
    toast.success(t('stepDetails.copied', { what }));
  } catch {
    toast.error(t('stepDetails.copyFailed', { what: what.toLowerCase() }));
  }
}

/** A titled block whose heading can jump to the tab that expands it. */
export function DetailSection({
  title,
  onOpen,
  children,
}: {
  title: string;
  onOpen?: () => void;
  children: ReactNode;
}) {
  const t = useT();
  return (
    <section className="space-y-1.5">
      <div className="flex items-baseline justify-between gap-2">
        <h4 className="text-[12px] font-medium text-secondary">{title}</h4>
        {onOpen ? (
          <button
            type="button"
            onClick={onOpen}
            className="rounded px-1 text-[12px] text-secondary transition-colors hover:text-foreground"
          >
            {t('stepDetails.openTab')}
          </button>
        ) : null}
      </div>
      {children}
    </section>
  );
}

export function DetailRows({ children }: { children: ReactNode }) {
  return <dl className="grid grid-cols-[7rem_1fr] gap-x-3 gap-y-1 text-[12px]">{children}</dl>;
}

export function DetailRow({
  label,
  children,
  tone = 'default',
  tip,
}: {
  label: string;
  children: ReactNode;
  tone?: 'default' | 'muted' | 'error';
  /** What the value counts, on hover over its label. */
  tip?: string;
}) {
  const value =
    tone === 'error'
      ? 'text-rose-600 dark:text-rose-400'
      : tone === 'muted'
        ? 'text-muted'
        : 'text-gray-800 dark:text-gray-200';
  return (
    <>
      <dt className="text-secondary" title={tip}>
        {label}
      </dt>
      <dd className={`min-w-0 [overflow-wrap:anywhere] ${value}`}>{children}</dd>
    </>
  );
}

export function EmptyNote({ children }: { children: ReactNode }) {
  return <p className="text-[12px] text-secondary">{children}</p>;
}

/** A recorded payload may have been cut by the platform. */
export function TruncationNote({
  payload,
  className = '',
}: {
  payload: Record<string, unknown>;
  className?: string;
}) {
  const t = useT();
  if (!isTruncatedPayload(payload)) return null;
  const bytes = payload.original_payload_bytes;
  const size = typeof bytes === 'number' ? formatBytes(bytes) : null;
  return (
    <p
      role="note"
      className={`rounded bg-amber-50 px-2 py-1 text-[12px] text-amber-800 dark:bg-amber-500/10 dark:text-amber-300 ${className}`}
    >
      {size ? t('stepDetails.truncatedAt', { size }) : t('stepDetails.truncated')}
    </p>
  );
}

/** A button that copies `text()` and says so in its own place. */
export function CopyTextButton({
  text,
  what,
  label,
}: {
  text: () => string;
  what: string;
  label: string;
}) {
  const t = useT();
  const { copied, press } = useStepCopy(text, what);
  return (
    <button
      type="button"
      onClick={() => void press()}
      className="ui-press rounded border border-gray-200 px-2 py-0.5 text-[12px] text-secondary hover:border-gray-300 hover:text-foreground dark:border-white/10 dark:hover:border-white/20"
    >
      <CrossfadeLabel id={copied ? 'copied' : 'copy'}>
        {copied ? t('stepDetails.copiedLabel') : label}
      </CrossfadeLabel>
    </button>
  );
}

export function TextBlock({
  text,
  what,
  maxHeight = 'max-h-80',
}: {
  text: string;
  what: string;
  maxHeight?: string;
}) {
  const t = useT();
  if (!text) {
    return <EmptyNote>{t('stepDetails.nothingRecorded')}</EmptyNote>;
  }
  return (
    <div className="space-y-1">
      <pre
        className={`${maxHeight} overflow-auto whitespace-pre-wrap break-words rounded-md bg-gray-50 p-2.5 font-mono text-[12px] leading-relaxed text-gray-800 dark:bg-gray-950 dark:text-gray-200`}
      >
        {text}
      </pre>
      <div className="flex justify-end">
        <CopyTextButton text={() => text} what={what} label={t('stepDetails.copy')} />
      </div>
    </div>
  );
}

/** Any recorded JSON value: a string stays a string, everything else is pretty-printed. */
export function ValueBlock({
  value,
  what,
  maxHeight = 'max-h-80',
}: {
  value: unknown;
  what: string;
  maxHeight?: string;
}) {
  const t = useT();
  if (typeof value === 'string') {
    return <TextBlock text={value} what={what} maxHeight={maxHeight} />;
  }
  let text: string;
  try {
    text = JSON.stringify(value, null, 2) ?? '';
  } catch {
    return <EmptyNote>{t('stepDetails.unrenderable')}</EmptyNote>;
  }
  if (!text) return <EmptyNote>{t('stepDetails.nothingRecorded')}</EmptyNote>;
  return (
    <div className="space-y-1">
      <pre
        className={`${maxHeight} overflow-auto whitespace-pre-wrap break-words rounded-md bg-gray-50 p-2.5 font-mono text-[12px] leading-relaxed text-gray-800 dark:bg-gray-950 dark:text-gray-200`}
      >
        {text}
      </pre>
      <div className="flex justify-end">
        <CopyTextButton text={() => text} what={what} label={t('stepDetails.copy')} />
      </div>
    </div>
  );
}

/** A stored event, collapsed, for the Raw tabs. */
export function StoredRecord({ title, event }: { title: string; event: unknown }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const text = JSON.stringify(event, null, 2) ?? '';
  return (
    <div className="rounded border border-gray-200 dark:border-white/10">
      <div className="flex items-center gap-2 px-2 py-1.5">
        <button
          type="button"
          onClick={() => setOpen((value) => !value)}
          aria-expanded={open}
          className="min-w-0 flex-1 truncate text-left font-mono text-[12px] text-gray-600 dark:text-gray-300"
        >
          {title}
        </button>
        <CopyTextButton
          text={() => text}
          what={t('stepDetails.event')}
          label={t('stepDetails.copy')}
        />
      </div>
      {open ? (
        <pre className="max-h-80 overflow-auto border-t border-gray-100 bg-gray-50 p-2.5 font-mono text-[12px] leading-relaxed text-gray-800 dark:border-white/5 dark:bg-gray-950 dark:text-gray-200">
          {text}
        </pre>
      ) : null}
    </div>
  );
}

export function DownloadButton({ text, filename }: { text: string; filename: string }) {
  const t = useT();
  function download() {
    saveFile(new Blob([text], { type: 'application/x-ndjson' }), filename);
  }
  return (
    <button
      type="button"
      onClick={download}
      className="rounded border border-gray-200 px-2 py-0.5 text-[12px] text-secondary transition-colors hover:border-gray-300 hover:text-foreground dark:border-white/10 dark:hover:border-white/20"
    >
      {t('stepDetails.download')}
    </button>
  );
}

export function TabStrip<T extends string>({
  idPrefix,
  tabs,
  active,
  onSelect,
}: {
  idPrefix: string;
  tabs: Array<{ key: T; label: TranslationKey }>;
  active: T;
  onSelect: (tab: T) => void;
}) {
  const t = useT();
  // One rule slides under the tabs, which another step can have others of.
  const rule = useSlidingIndicator<HTMLDivElement>(
    active,
    tabs.map((tab) => t(tab.label)).join('\n'),
  );
  return (
    <div
      ref={rule.strip}
      role="tablist"
      aria-label={t('stepDetails.views')}
      className={`flex gap-1 overflow-x-auto border-b border-gray-200 px-3 dark:border-white/10 ${SLIDING_STRIP}`}
      onKeyDown={(event) => {
        const keys = tabs.map((tab) => tab.key);
        const index = keys.indexOf(active);
        let next = -1;
        if (event.key === 'ArrowRight') next = (index + 1) % keys.length;
        if (event.key === 'ArrowLeft') next = (index - 1 + keys.length) % keys.length;
        if (event.key === 'Home') next = 0;
        if (event.key === 'End') next = keys.length - 1;
        if (next < 0) return;
        event.preventDefault();
        onSelect(keys[next]);
        const target = document.getElementById(`${idPrefix}-tab-${keys[next]}`);
        target?.focus();
      }}
    >
      {tabs.map((tab) => (
        <button
          key={tab.key}
          id={`${idPrefix}-tab-${tab.key}`}
          type="button"
          role="tab"
          aria-selected={active === tab.key}
          aria-controls={`${idPrefix}-panel-${tab.key}`}
          tabIndex={active === tab.key ? 0 : -1}
          onClick={() => onSelect(tab.key)}
          className="ui-tab ui-press-wide shrink-0 px-2.5 py-2 text-[12px] aria-selected:font-medium group-data-[sliding]/strip:aria-selected:border-b-transparent"
        >
          {t(tab.label)}
        </button>
      ))}
      <span
        ref={rule.indicator}
        aria-hidden="true"
        className={`${SLIDING_INDICATOR} -mt-0.5 h-0.5 bg-accent`}
      />
    </div>
  );
}

export function TabPanel({
  idPrefix,
  tab,
  children,
}: {
  idPrefix: string;
  tab: string;
  children: ReactNode;
}) {
  return (
    <div
      // Another tab is another panel, which fades in and starts from its top.
      key={tab}
      id={`${idPrefix}-panel-${tab}`}
      role="tabpanel"
      aria-labelledby={`${idPrefix}-tab-${tab}`}
      tabIndex={0}
      className="ui-enter min-h-0 flex-1 space-y-4 overflow-y-auto p-4 text-[12px] focus:outline-none"
    >
      {children}
    </div>
  );
}
