'use client';

// The Context trend's controls, adapted with the trend from bowenliang123/dsh-context
// `trendChart.tsx` (Apache-2.0, commit 32982aa6aa2c70fbda6b81281de98a72ea625001). The views for a
// closer look wait behind Advanced.

import { useLocale } from '@/components/providers';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { TERM_CLASS } from '@/components/ui/Term';
import { FilterChip } from '@/components/ui/FilterChip';
import type { Granularity, Mode } from './trendModel';
import { DNA_MAX_COLUMNS } from './useDnaBands';

export type Overlay = 'none' | 'duration';
type View = 'areas' | 'dna';

export interface TrendState {
  granularity: Granularity;
  mode: Mode;
  adaptive: boolean;
  overlay: Overlay;
  view: View;
}

interface Applies {
  overview: boolean;
  dnaAllowed: boolean;
  hasDuration: boolean;
}

/**
 * How many Advanced views are set away from their default and apply to the plot. One kept while its
 * view is disabled, such as DNA per run, draws nothing and is not counted.
 */
export function advancedInUse(state: TrendState, applies: Applies): number {
  const changed = [
    state.mode !== 'total',
    state.view === 'dna' && applies.dnaAllowed,
    state.overlay === 'duration' && applies.hasDuration,
    state.adaptive && !applies.overview,
  ];
  return changed.filter(Boolean).length;
}

/** Whether a column is one request or one run. */
export function GranularityControl({
  value,
  update,
}: {
  value: Granularity;
  update: (patch: Partial<TrendState>) => void;
}) {
  const { t } = useLocale();
  return (
    <SegmentedControl
      kind="pressed"
      size="sm"
      className="-my-1"
      label={t('dashboard.trend.granularity')}
      value={value}
      onChange={(granularity) => update({ granularity })}
      items={[
        { value: 'step', label: t('dashboard.trend.step') },
        { value: 'turn', label: t('dashboard.trend.turn') },
      ]}
    />
  );
}

export function TrendControls({
  state,
  overview,
  hasPoints,
  onOverview,
  advanced,
  onAdvanced,
  advancedId,
  dnaAllowed,
  hasDuration,
}: {
  state: TrendState;
  overview: boolean;
  hasPoints: boolean;
  dnaAllowed: boolean;
  hasDuration: boolean;
  onOverview: (overview: boolean) => void;
  advanced: boolean;
  onAdvanced: (open: boolean) => void;
  advancedId: string;
}) {
  const { t } = useLocale();
  const inUse = advancedInUse(state, { overview, dnaAllowed, hasDuration });
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <FilterChip
        pressed={overview}
        disabled={!hasPoints}
        onClick={() => onOverview(!overview)}
        title={t('dashboard.trend.overviewTip')}
      >
        <span className={TERM_CLASS}>{t('dashboard.trend.overview')}</span>
      </FilterChip>
      <button
        type="button"
        aria-expanded={advanced}
        aria-controls={advancedId}
        onClick={() => onAdvanced(!advanced)}
        // As large as the chips beside it. Open is not a setting that is on, so it has no hairline.
        className="ui-focus-ring ui-press-wide inline-flex min-h-7 items-center rounded-md px-2 text-xs font-medium text-secondary ready:hover:bg-surface-hover ready:hover:text-foreground aria-expanded:text-foreground [@media(pointer:coarse)]:min-h-11"
      >
        {!advanced && inUse > 0
          ? t('dashboard.trend.advancedInUse', { count: inUse })
          : t('dashboard.trend.advanced')}
        <DisclosureChevron open={advanced} className="ml-1 inline-block align-text-bottom" />
      </button>
    </div>
  );
}

export function AdvancedControls({
  id,
  open,
  state,
  update,
  dnaAllowed,
  hasDuration,
  overview,
}: {
  id: string;
  open: boolean;
  state: TrendState;
  update: (patch: Partial<TrendState>) => void;
  dnaAllowed: boolean;
  hasDuration: boolean;
  overview: boolean;
}) {
  const { t } = useLocale();
  const dnaTip = dnaAllowed
    ? t('dashboard.trend.dnaTip')
    : overview
      ? t('dashboard.trend.overviewTip')
      : t('dashboard.trend.dnaDisabled', { max: DNA_MAX_COLUMNS });
  return (
    <div
      id={id}
      hidden={!open}
      data-disclosure-body=""
      // A display class would override `hidden`, so the closed group has none.
      className={open ? 'flex flex-wrap items-center gap-x-4 gap-y-2.5 pb-3' : undefined}
    >
      <SegmentedControl
        kind="pressed"
        size="sm"
        className="-my-1"
        label={t('dashboard.trend.mode')}
        value={state.mode}
        onChange={(mode) => update({ mode })}
        items={[
          { value: 'total', label: t('dashboard.trend.total') },
          {
            value: 'delta',
            label: t('dashboard.trend.delta'),
            term: true,
            title: t('dashboard.trend.deltaTip'),
          },
        ]}
      />
      <SegmentedControl
        kind="pressed"
        size="sm"
        className="-my-1"
        label={t('dashboard.trend.view')}
        value={state.view}
        onChange={(view) => update({ view })}
        items={[
          {
            value: 'areas',
            label: t('dashboard.trend.areas'),
            term: true,
            title: t('dashboard.trend.areasTip'),
          },
          { value: 'dna', label: 'DNA', disabled: !dnaAllowed, term: true, title: dnaTip },
        ]}
      />
      <SegmentedControl
        kind="pressed"
        size="sm"
        className="-my-1"
        label={t('dashboard.trend.extras')}
        value={state.overlay}
        onChange={(overlay) => update({ overlay })}
        items={[
          { value: 'none', label: t('dashboard.trend.noOverlay') },
          {
            value: 'duration',
            label: t('dashboard.trend.duration'),
            disabled: !hasDuration,
            term: true,
            title: t('dashboard.trend.durationTip'),
          },
        ]}
      />
      <FilterChip
        pressed={state.adaptive}
        disabled={overview}
        onClick={() => update({ adaptive: !state.adaptive })}
        title={overview ? t('dashboard.trend.overviewTip') : t('dashboard.trend.adaptiveTip')}
      >
        <span className={TERM_CLASS}>{t('dashboard.trend.adaptive')}</span>
      </FilterChip>
    </div>
  );
}
