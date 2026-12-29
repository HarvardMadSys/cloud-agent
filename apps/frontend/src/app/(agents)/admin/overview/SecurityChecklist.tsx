'use client';

import Link from 'next/link';

import { Disclosure } from '@/components/ui/Disclosure';
import { SECTION_HEADING } from '@/components/ui/Section';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import type { AdminSecurityChecks, SecurityCheckStatus } from '@/lib/api/adminOverview';

import { DETAIL_LINK, FINE_PRINT } from '../console';
import { dateTime } from '../shared';
import type { PartRead } from '../useAdminRead';
import { checklistSummary, checkRow, type CheckFix, type CheckRow } from './security';

/** The heading's id, for a link that lands on it. */
export const SECURITY_ID = 'overview-security';

const STATUS: Record<SecurityCheckStatus, { label: string; tone: StatusTone }> = {
  failed: { label: 'Failed', tone: 'error' },
  warning: { label: 'Warning', tone: 'warning' },
  passed: { label: 'Passed', tone: 'success' },
};

const FIX_LINK = `w-fit ${DETAIL_LINK}`;

/** Every check, folded under one line that counts them: a failed one is also said at the top. */
export function SecurityChecklist({ read }: { read: PartRead<AdminSecurityChecks> }) {
  const { data, error } = read;
  const heading = (
    <h2 id={SECURITY_ID} className={SECTION_HEADING}>
      Security checklist
    </h2>
  );
  return (
    <section aria-labelledby={SECURITY_ID} className="border-t border-border pt-2">
      {data === null ? (
        <div className="flex min-h-8 items-center gap-3">
          {heading}
          {error !== null && <span className={FINE_PRINT}>Could not load.</span>}
        </div>
      ) : (
        <Disclosure
          summaryClassName="min-h-8 items-center"
          summary={
            <>
              {heading}
              <span className={FINE_PRINT} title={`Checked ${dateTime(data.generated_at)}`}>
                {checklistSummary(data.checks)}
              </span>
            </>
          }
        >
          <ul aria-label="Security checks">
            {data.checks.map((check) => (
              <Check key={check.id} row={checkRow(check, data.generated_at)} />
            ))}
          </ul>
        </Disclosure>
      )}
    </section>
  );
}

function Check({ row }: { row: CheckRow }) {
  const status = STATUS[row.status];
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-6 gap-y-1 border-b border-border/60 py-2.5 text-sm leading-5 sm:grid-cols-[5.5rem_10rem_minmax(0,1fr)_auto]">
      <span className="col-start-2 row-start-1 sm:col-start-1">
        <StatusText tone={status.tone}>{status.label}</StatusText>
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
