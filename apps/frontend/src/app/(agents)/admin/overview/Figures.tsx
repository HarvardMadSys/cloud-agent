'use client';

// The Overview's headline figures, one strip: each is a count an area below
// shows, and opens the page that area opens.

import { Stat, StatStrip } from '@/components/ui/StatStrip';
import Link from 'next/link';
import type { ReactNode } from 'react';

import type {
  AdminOverview,
  AdminOverviewTopUsers,
  AdminSecurityChecks,
} from '@/lib/api/adminOverview';
import { compactCount } from '@/lib/metricFormat';

import { EMPTY_VALUE } from '../console';
import type { ServerSummary } from '../hosts/serverStatus';
import { number } from '../shared';
import { reportedTokens } from '../usage/dashboard';
import { SECURITY_ID } from './attention';
import { SERVERS_HREF } from '../serverName';
import type { AreaRead } from './OverviewSection';
import { failedTurnsHref, isOnline, PENDING_HREF, USAGE_DAYS, usageHref } from './present';

const FIGURE_LINK =
  'ui-focus-ring rounded-sm underline decoration-border-strong decoration-1 underline-offset-4 hover:decoration-foreground';

interface Shown {
  value: string;
  unit?: string;
  href: string;
  /** The exact figure, when the value is shortened. */
  title?: string;
}

/** One figure: a link to where it is acted on, or a dash while its read is coming or failed. */
function Figure<T>({
  label,
  note,
  read,
  children,
}: {
  label: string;
  note?: string;
  read: AreaRead<T>;
  children: (data: T) => Shown;
}) {
  if (read.data === null) {
    return (
      <Stat
        label={label}
        value={<span className={EMPTY_VALUE}>—</span>}
        note={read.error ? 'Could not load' : 'Loading…'}
      />
    );
  }
  const shown = children(read.data);
  const name = `${label}: ${[shown.value, shown.unit].filter(Boolean).join(' ')}`;
  const value: ReactNode = shown.href.startsWith('#') ? (
    <a href={shown.href} aria-label={name} title={shown.title} className={FIGURE_LINK}>
      {shown.value}
    </a>
  ) : (
    <Link
      href={shown.href}
      prefetch={false}
      aria-label={name}
      title={shown.title}
      className={FIGURE_LINK}
    >
      {shown.value}
    </Link>
  );
  return <Stat label={label} value={value} unit={shown.unit} note={note} />;
}

export function Figures({
  overview,
  servers,
  topUsers,
  security,
}: {
  overview: AreaRead<AdminOverview>;
  servers: AreaRead<ServerSummary[]>;
  topUsers: AreaRead<AdminOverviewTopUsers>;
  security: AreaRead<AdminSecurityChecks>;
}) {
  const week = `Last ${USAGE_DAYS} days`;
  return (
    <StatStrip label="Headline figures">
      <Figure label="Waiting for approval" read={overview}>
        {(data) => ({ value: number(data.pending_applications.count), href: PENDING_HREF })}
      </Figure>
      <Figure label="Failed turns" note="Last 24 hours" read={overview}>
        {(data) => ({
          value: number(data.failed_turns.count),
          href: failedTurnsHref(data.failed_turns),
        })}
      </Figure>
      <Figure label="Servers online" read={servers}>
        {(data) => ({
          value: number(data.filter(isOnline).length),
          unit: `of ${number(data.length)}`,
          href: SERVERS_HREF,
        })}
      </Figure>
      <Figure label="Turns" note={week} read={topUsers}>
        {(data) => ({ value: number(data.summary.run_count), href: usageHref(data) })}
      </Figure>
      <Figure label="Tokens" note={week} read={topUsers}>
        {(data) => {
          const tokens = reportedTokens(data.summary);
          return {
            value: compactCount(tokens),
            href: usageHref(data),
            title: tokens === null ? 'No usage reported yet' : `${number(tokens)} tokens`,
          };
        }}
      </Figure>
      <Figure label="Security checks passed" read={security}>
        {(data) => ({
          value: number(data.checks.filter((check) => check.status === 'passed').length),
          unit: `of ${number(data.checks.length)}`,
          href: `#${SECURITY_ID}`,
        })}
      </Figure>
    </StatStrip>
  );
}
