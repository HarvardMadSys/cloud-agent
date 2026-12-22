'use client';

// The Overview's security checklist: every check with its status, a line
// saying what it found, and a link to where it is fixed. Passed checks stay
// listed, so the administrator sees what was checked.

import Link from 'next/link';

import type { AdminSecurityChecks, SecurityCheckStatus } from '@/lib/api/adminOverview';

import { DETAIL_LINK, Status, type StatusTone } from '../console';
import { dateTime } from '../shared';
import { SECURITY_ID } from './attention';
import { OverviewSection, type AreaRead } from './OverviewSection';
import { checklistSummary, checkRow, type CheckFix, type CheckRow } from './security';

const STATUS: Record<SecurityCheckStatus, { label: string; tone: StatusTone }> = {
  failed: { label: 'Failed', tone: 'bad' },
  warning: { label: 'Warning', tone: 'warning' },
  passed: { label: 'Passed', tone: 'good' },
};

const FIX_LINK = `w-fit ${DETAIL_LINK}`;

export function SecurityChecklist({
  read,
  onRetry,
}: {
  read: AreaRead<AdminSecurityChecks>;
  onRetry: () => void;
}) {
  return (
    <OverviewSection
      id={SECURITY_ID}
      title="Security checklist"
      scope={read.data ? checklistSummary(read.data.checks) : undefined}
      scopeTitle={read.data ? `Checked ${dateTime(read.data.generated_at)}` : undefined}
      read={read}
      onRetry={onRetry}
    >
      {({ checks, generated_at: generatedAt }) => (
        <ul aria-label="Security checks">
          {checks.map((check) => (
            <Check key={check.id} row={checkRow(check, generatedAt)} />
          ))}
        </ul>
      )}
    </OverviewSection>
  );
}

function Check({ row }: { row: CheckRow }) {
  const status = STATUS[row.status];
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-6 gap-y-1 border-b border-border/60 py-2.5 text-sm leading-5 sm:grid-cols-[5.5rem_10rem_minmax(0,1fr)_auto]">
      <span className="col-start-2 row-start-1 sm:col-start-1">
        <Status tone={status.tone}>{status.label}</Status>
      </span>
      <span className="col-start-1 row-start-1 font-medium text-foreground sm:col-start-2">
        {row.title}
      </span>
      <p className="col-span-2 text-secondary sm:col-span-1 sm:col-start-3 sm:row-start-1">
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
