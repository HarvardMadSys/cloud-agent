'use client';

// The Overview's security checklist: every check with its status, a line
// saying what it found, and a link to where it is fixed. Passed checks stay
// listed, so the administrator sees what was checked.

import Link from 'next/link';

import type { AdminSecurityChecks, SecurityCheckStatus } from '@/lib/api/adminOverview';

import { dateTime } from '../shared';
import { OverviewCard, type CardRead } from './OverviewCard';
import { checklistSummary, checkRow, type CheckFix, type CheckRow } from './security';

const STATUS: Record<SecurityCheckStatus, { label: string; text: string; dot: string }> = {
  failed: {
    label: 'Failed',
    text: 'text-red-700 dark:text-red-400',
    dot: 'bg-red-500',
  },
  warning: {
    label: 'Warning',
    text: 'text-amber-700 dark:text-amber-300',
    dot: 'bg-amber-500',
  },
  passed: {
    label: 'Passed',
    text: 'text-emerald-700 dark:text-emerald-400',
    dot: 'bg-emerald-500',
  },
};

const FIX_LINK =
  'ui-focus-ring w-fit rounded text-[13px] font-medium text-accent underline-offset-2 hover:underline';

export function SecurityChecklistCard({
  read,
  onRetry,
}: {
  read: CardRead<AdminSecurityChecks>;
  onRetry: () => void;
}) {
  return (
    <OverviewCard
      title="Security checklist"
      scope={read.data ? checklistSummary(read.data.checks) : undefined}
      scopeTitle={read.data ? `Checked ${dateTime(read.data.generated_at)}` : undefined}
      read={read}
      onRetry={onRetry}
      className="col-span-full"
    >
      {({ checks, generated_at: generatedAt }) => (
        <ul aria-label="Security checks" className="mt-2 divide-y divide-border">
          {checks.map((check) => (
            <Check key={check.id} row={checkRow(check, generatedAt)} />
          ))}
        </ul>
      )}
    </OverviewCard>
  );
}

function Check({ row }: { row: CheckRow }) {
  const status = STATUS[row.status];
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-3 gap-y-1 py-2.5 text-[13px] sm:grid-cols-[5.5rem_9rem_minmax(0,1fr)_auto]">
      <span className="col-start-2 row-start-1 inline-flex items-center gap-1.5 sm:col-start-1">
        <span aria-hidden="true" className={`h-1.5 w-1.5 shrink-0 rounded-full ${status.dot}`} />
        <span className={`font-medium ${status.text}`}>{status.label}</span>
      </span>
      <span className="col-start-1 row-start-1 font-medium text-foreground sm:col-start-2">
        {row.title}
      </span>
      <p className="col-span-2 text-muted sm:col-span-1 sm:col-start-3 sm:row-start-1">
        {row.line}
      </p>
      {/* One link per fix; a row failing for two reasons stacks both. */}
      <div className="col-span-2 flex flex-wrap gap-x-3 gap-y-1 sm:col-span-1 sm:col-start-4 sm:row-start-1 sm:flex-col">
        {row.fixes.map((fix) => (
          <FixLink key={fix.href} fix={fix} />
        ))}
      </div>
    </li>
  );
}

function FixLink({ fix }: { fix: CheckFix }) {
  return fix.external ? (
    <a href={fix.href} target="_blank" rel="noopener noreferrer" hrefLang="en" className={FIX_LINK}>
      {fix.label}
    </a>
  ) : (
    <Link href={fix.href} prefetch={false} className={FIX_LINK}>
      {fix.label}
    </Link>
  );
}
