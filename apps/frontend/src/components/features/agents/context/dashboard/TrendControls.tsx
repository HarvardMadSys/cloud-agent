'use client';

// The Context trend's controls, adapted with the trend from
// bowenliang123/dsh-context `trendChart.tsx` (Apache-2.0, commit
// 32982aa6aa2c70fbda6b81281de98a72ea625001; see `ContextTrend.tsx`). Per
// request or per run, and Overview (the whole task in the plot), are always
// shown. The views for a closer look (Total or Delta, Areas or DNA, the
// Duration overlay and the Adaptive scale) wait behind Advanced, which counts
// those set away from their default and in effect while it is closed. Each
// control with a term of its own explains it on hover.

import { useLocale } from '@/components/providers';
import { TERM_CLASS } from '@/components/ui/Term';
import { Toggle } from './DashCard';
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

/** Where the views that can be switched off on their own apply to the plot. */
interface Applies {
  overview: boolean;
  dnaAllowed: boolean;
  hasDuration: boolean;
}

/**
 * How many Advanced views are set away from their default and apply to the
 * plot, for the closed button. A setting kept while its view is disabled, such
 * as DNA per run, draws nothing and is not counted.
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

const CONTROL_ON = 'bg-accent-subtle font-semibold text-accent';
const CONTROL_OFF = 'bg-surface-muted text-secondary';

function controlClass(on: boolean): string {
  return `ui-focus-ring rounded-md px-2 py-0.5 text-[12px] [@media(pointer:coarse)]:min-h-11 ${
    on ? CONTROL_ON : CONTROL_OFF
  } disabled:cursor-not-allowed disabled:opacity-50`;
}

/** The trend's everyday controls: per request or per run, the whole task, and Advanced. */
export function TrendControls({
  state,
  overview,
  hasPoints,
  onOverview,
  update,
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
  update: (patch: Partial<TrendState>) => void;
  advanced: boolean;
  onAdvanced: (open: boolean) => void;
  advancedId: string;
}) {
  const { t } = useLocale();
  const inUse = advancedInUse(state, { overview, dnaAllowed, hasDuration });
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <Toggle
        label={t('dashboard.trend.granularity')}
        value={state.granularity}
        onChange={(granularity) => update({ granularity })}
        options={[
          { value: 'step', label: t('dashboard.trend.step') },
          { value: 'turn', label: t('dashboard.trend.turn') },
        ]}
      />
      <button
        type="button"
        aria-pressed={overview}
        disabled={!hasPoints}
        onClick={() => onOverview(!overview)}
        title={t('dashboard.trend.overviewTip')}
        className={controlClass(overview)}
      >
        <span className={TERM_CLASS}>{t('dashboard.trend.overview')}</span>
      </button>
      <button
        type="button"
        aria-expanded={advanced}
        aria-controls={advancedId}
        onClick={() => onAdvanced(!advanced)}
        className={controlClass(advanced)}
      >
        {!advanced && inUse > 0
          ? t('dashboard.trend.advancedInUse', { count: inUse })
          : t('dashboard.trend.advanced')}
        <span aria-hidden="true" className="ml-1">
          {advanced ? '▾' : '▸'}
        </span>
      </button>
    </div>
  );
}

/** The views for a closer look: changes, items, step time and a fitted scale. */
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
      // No role or name of its own: the Advanced button names it through
      // aria-controls, and each toggle in it is a named group.
      // A display class would override `hidden`, so the closed group has none.
      className={open ? 'mb-2 flex flex-wrap items-center gap-x-6 gap-y-1.5' : undefined}
    >
      <Toggle
        label={t('dashboard.trend.mode')}
        value={state.mode}
        onChange={(mode) => update({ mode })}
        options={[
          { value: 'total', label: t('dashboard.trend.total') },
          { value: 'delta', label: t('dashboard.trend.delta'), tip: t('dashboard.trend.deltaTip') },
        ]}
      />
      <Toggle
        label={t('dashboard.trend.view')}
        value={state.view}
        onChange={(view) => update({ view })}
        options={[
          { value: 'areas', label: t('dashboard.trend.areas'), tip: t('dashboard.trend.areasTip') },
          { value: 'dna', label: 'DNA', disabled: !dnaAllowed, tip: dnaTip },
        ]}
      />
      <Toggle
        label={t('dashboard.trend.extras')}
        value={state.overlay}
        onChange={(overlay) => update({ overlay })}
        options={[
          { value: 'none', label: t('dashboard.trend.noOverlay') },
          {
            value: 'duration',
            label: t('dashboard.trend.duration'),
            disabled: !hasDuration,
            tip: t('dashboard.trend.durationTip'),
          },
        ]}
      />
      <button
        type="button"
        aria-pressed={state.adaptive}
        disabled={overview}
        onClick={() => update({ adaptive: !state.adaptive })}
        title={overview ? t('dashboard.trend.overviewTip') : t('dashboard.trend.adaptiveTip')}
        className={controlClass(state.adaptive)}
      >
        <span className={TERM_CLASS}>{t('dashboard.trend.adaptive')}</span>
      </button>
    </div>
  );
}
