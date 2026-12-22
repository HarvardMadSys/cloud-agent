'use client';

import { Fragment, type ReactElement } from 'react';

import type { Translator } from '@/lib/i18n/translate';
import { formatBytes, formatCpu } from '@/lib/metricFormat';
import type { TurnResources } from '../types';

/** One item of the turn footer's line. */
export interface FooterFigure {
  key: string;
  node: ReactElement;
  /** It keeps the room of an item that is not known yet, and is not drawn. */
  reserved?: boolean;
}

/** What the line keeps room for while it is read. */
export interface PendingFigures {
  /** The figures a sampler measured. */
  usage: boolean;
  /** The measurements' button, until the turn's events say whether it made a call. */
  details: boolean;
  /** Whether the wait for the figures shows yet (`useSkeleton`). */
  drawn: boolean;
}

interface Stat {
  label: string;
  value: string;
}

export function resourceStats(resources: TurnResources, t: Translator): Stat[] {
  const net =
    formatBytes(resources.netRxBytes) || formatBytes(resources.netTxBytes)
      ? `↓${formatBytes(resources.netRxBytes) ?? '—'} ↑${formatBytes(resources.netTxBytes) ?? '—'}`
      : null;
  // Disk is deliberately absent: its block io counter can miss a write absorbed above the block
  // layer and read zero (tests/external/test_resource_sampler_live.py).
  return [
    { label: 'CPU', value: formatCpu(resources.cpuUsec) },
    { label: t('turnFooter.peakMemory'), value: formatBytes(resources.memPeakBytes) },
    { label: t('turnFooter.network'), value: net },
  ].filter((stat): stat is Stat => Boolean(stat.value));
}

function measuredFigures(stats: Stat[]): FooterFigure[] {
  return stats.map((stat) => ({
    key: stat.label,
    node: (
      <span className="tabular-nums">
        <span className="text-secondary">{stat.label} </span>
        {stat.value}
      </span>
    ),
  }));
}

/** The figures' labels, each with a bar as wide as its value usually is. */
function pendingUsage(t: Translator, drawn: boolean): FooterFigure[] {
  return [
    { label: 'CPU', width: 'w-[4ch]' },
    { label: t('turnFooter.peakMemory'), width: 'w-[5ch]' },
    { label: t('turnFooter.network'), width: 'w-[13ch]' },
  ].map(({ label, width }) => ({
    key: label,
    reserved: !drawn,
    node: (
      <span aria-hidden="true" className={drawn ? undefined : 'invisible'}>
        <span className="text-secondary">{label} </span>
        <span
          className={`inline-block h-2 rounded-full bg-surface-hover motion-safe:animate-pulse ${width}`}
        />
      </span>
    ),
  }));
}

/** The line's first figures: what was measured, the room kept for it, or that it was not read. */
export function usageFigures(
  stats: Stat[],
  t: Translator,
  pending?: PendingFigures,
  failure?: ReactElement,
): FooterFigure[] {
  const waiting = pending?.usage === true && stats.length === 0;
  const figures = waiting ? pendingUsage(t, pending.drawn) : measuredFigures(stats);
  return failure ? [{ key: 'failure', node: failure }, ...figures] : figures;
}

export function pendingDetails(t: Translator): FooterFigure {
  return {
    key: 'details',
    reserved: true,
    node: (
      <span aria-hidden="true" className="invisible">
        {t('turnFooter.measurements')}
      </span>
    ),
  };
}

export function RunFigures({ figures }: { figures: FooterFigure[] }) {
  return (
    <span className="inline-flex flex-wrap items-center gap-x-1.5 gap-y-1">
      {figures.map(({ key, node, reserved }, index) => (
        // Each figure's own key, so a control keeps its element (and focus) when a figure before
        // it appears.
        <Fragment key={key}>
          {index > 0 ? (
            <span
              aria-hidden="true"
              className={reserved || figures[index - 1].reserved ? 'invisible' : undefined}
            >
              ·
            </span>
          ) : null}
          {node}
        </Fragment>
      ))}
    </span>
  );
}
