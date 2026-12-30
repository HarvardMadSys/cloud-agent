'use client';

import { StatStrip } from '@/components/ui/StatStrip';
import type { AdminUsageProvidedCost } from '@/lib/api/adminUsage';
import { compactCount } from '@/lib/metricFormat';
import { formatUsd } from '@/lib/money';

import { Figure, NO_READING, ServersFigure, turnsNow, type Shown } from '../Figure';
import { SERVERS_HREF } from '../serverName';
import { number } from '../shared';
import { reportedTokens } from '../usage/dashboard';
import { hasNoPrice } from '../usage/dashboard';
import { costHint } from '../usage/Headline';
import type { SandboxObservation } from '../sandboxes/present';
import { isIdle } from '../sandboxes/sandboxKinds';
import { useSilentHosts } from '../sandboxes/useSilentHosts';
import { RUNNING_HREF, SANDBOXES_HREF, USAGE_DAYS, usageHref } from './present';
import type { OverviewReads } from './useOverview';

const NO_SANDBOXES: SandboxObservation[] = [];
const WEEK = `Last ${USAGE_DAYS} days`;

function costOf(cost: AdminUsageProvidedCost | null): Shown {
  if (cost === null) return NO_READING;
  const value = hasNoPrice(cost) ? NO_READING.value : formatUsd(cost.cost_microusd);
  return { value, title: costHint(cost), note: WEEK };
}

export function Figures({ label, reads }: { label?: string; reads: OverviewReads }) {
  const { overview, servers, sandboxes, week } = reads;
  const usage = usageHref(week.data?.filters ?? null);
  const silent = useSilentHosts(
    sandboxes.data?.sandboxes ?? NO_SANDBOXES,
    sandboxes.data?.appliedAtMs,
  );
  return (
    <StatStrip label={label}>
      <Figure label="Turns running" href={RUNNING_HREF} read={overview}>
        {({ turns }) => turnsNow(turns, servers.data?.turnsAtOnce ?? null)}
      </Figure>
      <Figure label="Sandboxes" href={SANDBOXES_HREF} read={sandboxes}>
        {({ sandboxes: rows }) => {
          const idle = rows.filter(
            ({ sandbox }) => isIdle(sandbox) && !silent.has(sandbox.host),
          ).length;
          return {
            value: number(rows.length),
            note: idle === 0 ? 'None idle' : `${number(idle)} idle`,
          };
        }}
      </Figure>
      <ServersFigure
        label="Servers online"
        href={SERVERS_HREF}
        read={{ data: servers.data?.list ?? null, error: servers.error }}
      />
      <Figure label="Turns" href={usage} read={week}>
        {({ usage: { summary } }) => ({ value: number(summary.run_count), note: WEEK })}
      </Figure>
      <Figure label="Tokens" href={usage} read={week}>
        {({ usage: { summary } }) => {
          // No turn has no totals either, and used none.
          const tokens = summary.run_count === 0 ? 0 : reportedTokens(summary);
          return {
            value: compactCount(tokens),
            title: tokens === null ? 'No usage reported yet' : `${number(tokens)} tokens`,
            note: WEEK,
          };
        }}
      </Figure>
      <Figure label="Estimated cost" href={usage} read={week}>
        {({ usage: { provided_cost: cost } }) => costOf(cost)}
      </Figure>
    </StatStrip>
  );
}
