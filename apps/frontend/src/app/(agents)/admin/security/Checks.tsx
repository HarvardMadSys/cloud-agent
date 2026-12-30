'use client';

import Link from 'next/link';

import { timeTitle } from '@/components/features/admin/dates';
import { Bone } from '@/components/ui/Bone';
import { Section } from '@/components/ui/Section';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import type { AdminSecurityChecks, SecurityCheckStatus } from '@/lib/api/adminOverview';

import { DETAIL_LINK, LINK_REACH } from '../console';
import { CHECK_TITLES, checkRow, type CheckFix, type CheckRow } from '../overview/security';
import { ReadNotice } from '../ReadNotice';

const STATUS: Record<SecurityCheckStatus, { label: string; tone: StatusTone }> = {
  failed: { label: 'Failed', tone: 'error' },
  warning: { label: 'Warning', tone: 'warning' },
  passed: { label: 'Passed', tone: 'success' },
};

const FIX_LINK = `w-fit whitespace-nowrap ${LINK_REACH} ${DETAIL_LINK}`;

/** Beside a row that names one place, the kind of place is enough. */
function placeOf({ href, external }: CheckFix): string {
  if (external) return 'Guide';
  return href.startsWith('/admin/settings') ? 'Setting' : 'Audit log';
}

function FixLink({ fix, alone }: { fix: CheckFix; alone: boolean }) {
  const place = alone
    ? { 'aria-label': fix.label, children: placeOf(fix) }
    : { children: fix.label };
  return fix.external ? (
    <a
      href={fix.href}
      target="_blank"
      rel="noopener noreferrer"
      hrefLang="en"
      className={FIX_LINK}
      {...place}
    />
  ) : (
    <Link href={fix.href} prefetch={false} className={FIX_LINK} {...place} />
  );
}

const ROW =
  'grid grid-cols-[5.25rem_minmax(0,1fr)_auto] items-baseline gap-x-4 gap-y-1 border-b border-border/60 py-3 text-sm leading-5';

/** The rows that are known to come, as tall as they will be, so what is below stays where it is. */
function ChecksToCome() {
  return (
    <>
      <p role="status" className="sr-only">
        Reading the checks…
      </p>
      <ul aria-hidden="true" className="-mt-2">
        {Object.values(CHECK_TITLES).map((title) => (
          <li key={title} className={ROW}>
            <Bone className="h-2.5 w-14" />
            <div className="min-w-0 sm:flex sm:items-center sm:gap-3">
              <span className="font-medium text-foreground">{title}</span>
              <span className="flex h-[60px] flex-col justify-around sm:h-auto sm:flex-1">
                <Bone className="h-2.5 w-full max-w-72" />
                <Bone className="h-2.5 w-full sm:hidden" />
                <Bone className="h-2.5 w-2/3 sm:hidden" />
              </span>
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}

function Check({ row }: { row: CheckRow }) {
  const status = STATUS[row.status];
  const alone = row.fixes.length === 1;
  return (
    <li className={ROW}>
      <StatusText tone={status.tone}>{status.label}</StatusText>
      <p className={`min-w-0 text-secondary ${alone ? '' : 'max-sm:col-span-2'}`}>
        <span className="font-medium text-foreground">{row.title}</span>{' '}
        <span className="block sm:ml-1 sm:inline">{row.line}</span>
      </p>
      {/* One link for each reason that the row names. */}
      <div
        className={`flex flex-wrap gap-x-4 gap-y-1 [@media(pointer:coarse)]:gap-y-7 sm:flex-col sm:items-end ${alone ? '' : 'max-sm:col-span-2 max-sm:col-start-2'}`}
      >
        {row.fixes.map((fix) => (
          <FixLink key={fix.href} fix={fix} alone={alone} />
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
            title={`Checked ${timeTitle(checks.generated_at)}`}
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
      {!checks && !error && <ChecksToCome />}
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
