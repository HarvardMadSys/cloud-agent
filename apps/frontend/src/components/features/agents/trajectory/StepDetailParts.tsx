'use client';

// Shared viewers for the trajectory inspector. Everything rendered here is untrusted stored data:
// it is shown as text, never as HTML, and the copy actions copy exactly what was recorded.

import { memo, useState, type ReactNode } from 'react';
import { flushSync } from 'react-dom';
import toast from 'react-hot-toast';

import { useT } from '@/components/providers';
import { Button, buttonClass } from '@/components/ui/Button';
import { About } from '@/components/ui/About';
import { CopyButton } from '@/components/ui/CopyButton';
import { TabStrip } from '@/components/ui/TabStrip';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { Callout } from '@/components/ui/Callout';
import { SCROLL_AREA, SCROLL_FOCUS } from '@/components/ui/ScrollArea';
import type { ToldSpan } from '@/lib/api/agents/spans';
import { stepCopyText } from './trajectoryNavigation';
import type { StepStatus, TrajectoryStep } from './trajectorySteps';
import { CodeBox } from '@/components/ui/CodeBox';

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

/** Copy `text` for a shortcut, which has no control to say whether it worked. */
export async function copyText(text: string, what: string, t: Translator): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
    toast.success(t('stepDetails.copied', { what }));
  } catch {
    toast.error(t('stepDetails.copyFailed', { what: what.toLowerCase() }));
  }
}

/**
 * Opens another tab from inside a panel, which takes the pressed button away with it, and moves
 * the focus to the tab that is now open.
 */
function openTab(button: HTMLElement, open: () => void) {
  const inspector = button.closest('[role="tabpanel"]')?.parentElement;
  flushSync(open);
  // The panel that is open now names its tab.
  const tab = inspector?.querySelector('[role="tabpanel"]')?.getAttribute('aria-labelledby');
  if (tab) document.getElementById(tab)?.focus();
}

/**
 * A block whose heading, where it has one, can jump to the tab that expands it. `about` is what
 * the (i) beside the heading opens.
 */
export function DetailSection({
  title,
  about,
  onOpen,
  children,
}: {
  title?: string;
  about?: ReactNode;
  onOpen?: () => void;
  children?: ReactNode;
}) {
  const t = useT();
  return (
    // Under a finger the (i) reaches 12px below its line.
    <section className={about ? 'space-y-1.5 [@media(pointer:coarse)]:space-y-3' : 'space-y-1.5'}>
      {title === undefined ? null : (
        <div className="flex items-center justify-between gap-2">
          <span className="flex min-w-0 items-center gap-1">
            <h4 className="text-[12px] font-medium text-secondary">{title}</h4>
            {about ? <About name={title}>{about}</About> : null}
          </span>
          {onOpen ? (
            <Button
              look="text"
              onClick={(event) => openTab(event.currentTarget, onOpen)}
              className="-my-[5px] shrink-0 [@media(pointer:coarse)]:-my-[13px]"
            >
              {t('stepDetails.openTab')}
            </Button>
          ) : null}
        </div>
      )}
      {children}
    </section>
  );
}

/** A step in the list that another step's details have. A press opens it. */
export function NamedStep({
  name,
  state,
  failed,
  onOpen,
  children,
}: {
  name: string;
  /** How it ended, where the list says it. */
  state?: string;
  failed: boolean;
  onOpen: () => void;
  children: ReactNode;
}) {
  return (
    <li>
      <button
        type="button"
        onClick={onOpen}
        className="ui-focus-ring flex w-full min-w-0 items-baseline gap-2 rounded border border-border px-2 py-1 text-left text-[12px] transition-colors hover:bg-surface-hover/60 [@media(pointer:coarse)]:py-3"
      >
        <span className="shrink-0 font-medium text-foreground">{name}</span>
        <span className="min-w-0 flex-1 truncate text-secondary">{children}</span>
        {state ? (
          <span className={`shrink-0 ${failed ? 'text-status-error' : 'text-secondary'}`}>
            {state}
          </span>
        ) : null}
      </button>
    </li>
  );
}

export function EmptyNote({ children }: { children: ReactNode }) {
  return <p className="text-[12px] text-secondary">{children}</p>;
}

/** How far the page has read what a turn did. */
export interface Reading {
  loading: boolean;
  /** Its last read failed: some of it may be missing. */
  failed: boolean;
}

export function Loading() {
  const t = useT();
  return (
    <p role="status" className="text-[12px] text-secondary">
      {t('measurements.loadingAttempt')}
    </p>
  );
}

/** Says that something is missing only once all of the turn has been read. */
export function NoneRecorded({ loading, failed, note }: Reading & { note: string }) {
  const t = useT();
  if (loading) return <Loading />;
  return <EmptyNote>{failed ? t('runDetails.recordsUnread') : note}</EmptyNote>;
}

/** Says that what is above or below it was cut before it was stored. */
export function TruncationNote({ cut }: { cut: boolean | undefined }) {
  const t = useT();
  return cut ? (
    <Callout as="p" role="note" className="text-[12px]">
      {t('stepDetails.truncated')}
    </Callout>
  ) : null;
}

/** Copies something the step recorded; `what` names it in the reader's language. */
export function CopyTextButton({
  text,
  what,
  label,
}: {
  text: string;
  what: string;
  label: string;
}) {
  const t = useT();
  return (
    <CopyButton
      text={text}
      label={label}
      copiedLabel={t('stepDetails.copiedLabel')}
      said={t('stepDetails.copied', { what })}
      onCopy={(copied) => {
        if (!copied) toast.error(t('stepDetails.copyFailed', { what: what.toLowerCase() }));
      }}
      className={buttonClass('secondary', 'compact')}
    />
  );
}

export function TextBlock({
  text,
  what,
  height,
}: {
  text: string;
  what: string;
  height?: 'sm' | 'md';
}) {
  const t = useT();
  if (!text) {
    return <EmptyNote>{t('stepDetails.nothingRecorded')}</EmptyNote>;
  }
  return (
    <div className="space-y-1">
      <CodeBox label={what} height={height}>
        {text}
      </CodeBox>
      <div className="flex justify-end">
        <CopyTextButton text={text} what={what} label={t('stepDetails.copy')} />
      </div>
    </div>
  );
}

/** Any recorded JSON value: a string stays a string, everything else is pretty-printed. */
export function ValueBlock({
  value,
  what,
  height,
}: {
  value: unknown;
  what: string;
  height?: 'sm' | 'md';
}) {
  const t = useT();
  if (typeof value === 'string') {
    return <TextBlock text={value} what={what} height={height} />;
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
      <CodeBox label={what} height={height}>
        {text}
      </CodeBox>
      <div className="flex justify-end">
        <CopyTextButton text={text} what={what} label={t('stepDetails.copy')} />
      </div>
    </div>
  );
}

function StoredRecordView({ span }: { span: ToldSpan }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const title = [`#${span.no}`, span.kind, span.name].filter(Boolean).join(' · ');
  const text = JSON.stringify(span, null, 2);
  return (
    <div className="rounded border border-border">
      <div className="flex items-center gap-2 px-2 py-1.5">
        <button
          type="button"
          onClick={() => setOpen((value) => !value)}
          aria-expanded={open}
          className="min-w-0 flex-1 truncate text-left font-mono text-[12px] text-secondary"
        >
          {title}
        </button>
        <CopyTextButton text={text} what={t('stepDetails.record')} label={t('stepDetails.copy')} />
      </div>
      {open ? (
        <CodeBox label={title} className="mx-2 mb-2">
          {text}
        </CodeBox>
      ) : null}
    </div>
  );
}

/**
 * A span as it is stored, collapsed, for the Raw tabs. Memoised: a running turn's are listed again
 * with every record it gains, and most are as they were.
 */
export const StoredRecord = memo(StoredRecordView);

export function StoredRecords({ spans }: { spans: readonly ToldSpan[] }) {
  return (
    <div className="space-y-1.5">
      {spans.map((span) => (
        <StoredRecord key={span.no} span={span} />
      ))}
    </div>
  );
}

/** What a step is made of, as it is stored. */
export function RawStep({ step }: { step: TrajectoryStep }) {
  const t = useT();
  const { spans } = step;
  return (
    <>
      <div className="flex items-center justify-between gap-2">
        <p className="text-secondary">
          {t(spans.length === 1 ? 'stepDetails.composedOf.one' : 'stepDetails.composedOf.other', {
            count: spans.length,
          })}{' '}
          <About name={t('stepDetails.records')}>{t('stepDetails.rawNote')}</About>
        </p>
        <CopyTextButton
          text={stepCopyText(step)}
          what={t('stepDetails.records')}
          label={t('stepDetails.copyAll')}
        />
      </div>
      <TruncationNote cut={step.truncated} />
      <StoredRecords spans={spans} />
    </>
  );
}

export function StepTabs<T extends string>({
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
  return (
    <TabStrip
      kind="tab"
      size="sm"
      idPrefix={idPrefix}
      label={t('stepDetails.views')}
      items={tabs.map((tab) => ({ value: tab.key, label: t(tab.label) }))}
      current={active}
      onChange={onSelect}
      className="px-3"
    />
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
      className={`ui-enter min-h-0 flex-1 space-y-4 p-4 text-[12px] ${SCROLL_AREA} ${SCROLL_FOCUS}`}
    >
      {children}
    </div>
  );
}
