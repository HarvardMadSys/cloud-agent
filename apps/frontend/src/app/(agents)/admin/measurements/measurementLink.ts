// The page's address. It has two views, each with parameters of its own names, so that an address
// says by itself which of them it is for. One without parameters is the view Startup.

import {
  EMPTY_SELECTION,
  MEASUREMENTS_PATH,
  SAMPLE_KEYS,
  selectionFromQuery,
  selectionQuery,
  type MeasurementSelection,
} from './selection';
import {
  NO_STARTUP_SELECTION,
  startupsFromQuery,
  startupsQuery,
  type StartupSelection,
} from './startups/startupSelection';

export type MeasurementView = 'startup' | 'samples';

export interface MeasurementLink {
  view: MeasurementView;
  /** What each view shows. The one that is not on screen keeps what it was left with. */
  startups: StartupSelection;
  samples: MeasurementSelection;
  /** Why the address cannot be read; the page shows it and reads nothing. */
  error: string | null;
}

/** Names the second view where nothing else in the address does. */
const VIEW = 'view';
const SAMPLES: MeasurementView = 'samples';
export const SAMPLES_PATH = `${MEASUREMENTS_PATH}?${VIEW}=${SAMPLES}`;

export function linkFromQuery(query: string): MeasurementLink {
  const params = new URLSearchParams(query);
  const link = { startups: NO_STARTUP_SELECTION, samples: EMPTY_SELECTION };
  const view = params.get(VIEW);
  if (view !== null && view !== SAMPLES)
    return { ...link, view: 'startup', error: `This page has no view ${view}.` };
  params.delete(VIEW);
  if (view === SAMPLES || [...params.keys()].some((key) => SAMPLE_KEYS.includes(key))) {
    const { selection, error } = selectionFromQuery(params.toString());
    return { ...link, view: SAMPLES, samples: selection, error };
  }
  const { selection, error } = startupsFromQuery(params);
  return { ...link, view: 'startup', startups: selection, error };
}

/** Null for an address that cannot be read: it stays until something else is chosen. */
export function queryFromLink({ view, startups, samples, error }: MeasurementLink): string | null {
  if (error !== null) return null;
  if (view === 'startup') return startupsQuery(startups);
  return selectionQuery(samples) || `${VIEW}=${SAMPLES}`;
}

/** The row that is open in a drawer. */
export const openRow = ({ view, startups, samples }: MeasurementLink): string | null =>
  view === 'startup' ? (startups.startup?.toString() ?? null) : samples.measurement;

/** What a link held the list to that no control of the page can choose. */
export function linkedTo({ view, startups, samples }: MeasurementLink): string[] {
  const { job_id, thread_id, attempt_id, interaction_id } = samples;
  const names =
    view === 'startup'
      ? [startups.turn, startups.task]
      : [job_id, thread_id, attempt_id, interaction_id];
  return names.filter((name) => name !== null);
}

/** The page with one startup open, over the others of its turn. */
export function startupHref(turn: string, attemptId: number): string {
  const query = startupsQuery({ ...NO_STARTUP_SELECTION, turn, startup: attemptId });
  return `${MEASUREMENTS_PATH}?${query}`;
}
