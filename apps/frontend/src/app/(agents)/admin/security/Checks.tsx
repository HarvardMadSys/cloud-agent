'use client';

import Link from 'next/link';

import { Section } from '@/components/ui/Section';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import type { AdminSecurityChecks, SecurityCheckStatus } from '@/lib/api/adminOverview';

import { DETAIL_LINK } from '../console';
import { checkRow, type CheckFix, type CheckRow } from '../overview/security';
import { ReadNotice } from '../ReadNotice';
import { dateTime } from '../shared';

const STATUS: Record<SecurityCheckStatus, { label: string; tone: StatusTone }> = {
  failed: { label: 'Failed', tone: 'error' },
  warning: { label: 'Warning', tone: 'warning' },
  passed: { label: 'Passed', tone: 'success' },
};

const FIX_LINK = `w-fit whitespace-nowrap ${DETAIL_LINK}`;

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

function Check({ row }: { row: CheckRow }) {
  const status = STATUS[row.status];
  return (
    <li className="grid grid-cols-[5.25rem_minmax(0,1fr)] items-baseline gap-x-4 gap-y-1 border-b border-border/60 py-3 text-sm leading-5 sm:grid-cols-[5.25rem_minmax(0,1fr)_auto]">
      <StatusText tone={status.tone}>{status.label}</StatusText>
      <p className="min-w-0 text-secondary">
        <span className="font-medium text-foreground">{row.title}</span>{' '}
        <span className="block sm:ml-1 sm:inline">{row.line}</span>
      </p>
      {/* One link for each reason that the row names. */}
      <div className="col-start-2 flex flex-wrap gap-x-4 gap-y-1 sm:col-start-3 sm:flex-col sm:items-end">
        {row.fixes.map((fix) => (
          <FixLink key={fix.href} fix={fix} />
        ))}
      </div>
    </li>
  );
}

function passed({ checks }: AdminSecurityChecks): string {
  const count = checks.filter((check) => check.status === 'passed').length;
  return `${count} of ${checks.length} passed`;
}

export function Checks({
  checks,
  error,
  onRetry,
}: {
  checks: AdminSecurityChecks | null;
  error: string | null;
  onRetry: () => void;
}) {
  return (
    <Section
      title="Checks"
      actions={
        checks && (
          <span
            title={`Checked ${dateTime(checks.generated_at)}`}
            className="text-xs tabular-nums text-secondary"
          >
            {passed(checks)}
          </span>
        )
      }
    >
      <ReadNotice
        error={error}
        stale={checks !== null}
        what="checks"
        label="Retry the checks"
        onRetry={onRetry}
        className="py-2"
      />
      {checks && (
        <ul aria-label="Security checks" className="-mt-2">
          {checks.checks.map((check) => (
            <Check key={check.id} row={checkRow(check, checks.generated_at)} />
          ))}
        </ul>
      )}
    </Section>
  );
}
