// What the view Startup shows, and the parameters that carry it.

import type { StartupFilters, StartupListFilters, StartupState } from '@/lib/api/adminStartups';

import type { StartupRange } from '../../reads/startups';
import { STATE_NAMES } from './startupNames';

export interface StartupSelection extends StartupRange {
  agent: string | null;
  /** `unknown` for the startups it was not recorded for, as with `path`. */
  version: string | null;
  profile: string | null;
  path: string | null;
  server: string | null;
  state: StartupState | null;
  /** A link names a turn or a task, whose startups are listed from any time. */
  turn: string | null;
  task: string | null;
  /** The number of the run whose startup is open in the drawer. */
  startup: number | null;
}

const DEFAULT_DAYS = 7;
const PERIOD_DAYS = [1, 7, 30, 90, 365];

export const NO_STARTUP_SELECTION: StartupSelection = {
  days: DEFAULT_DAYS,
  since: null,
  until: null,
  agent: null,
  version: null,
  profile: null,
  path: null,
  server: null,
  state: null,
  turn: null,
  task: null,
  startup: null,
};

const TEXT_KEYS = ['agent', 'version', 'profile', 'path', 'server', 'turn', 'task'] as const;
const KEYS: readonly string[] = ['days', 'since', 'until', 'state', 'startup', ...TEXT_KEYS];

type Read = { selection: StartupSelection; error: string | null };
const refuse = (error: string): Read => ({ selection: NO_STARTUP_SELECTION, error });

const isState = (value: string): value is StartupState => Object.hasOwn(STATE_NAMES, value);

/** The range that a link asks for, or why it is none. */
function rangeFrom(params: URLSearchParams): StartupRange | string {
  const [days, since, until] = ['days', 'since', 'until'].map((key) => params.get(key) || null);
  if (since === null && until === null) {
    if (days === null) return { days: DEFAULT_DAYS, since, until };
    if (PERIOD_DAYS.includes(Number(days))) return { days: Number(days), since, until };
    return 'This link has an unsupported period.';
  }
  if (days !== null) return 'This link has an unsupported period.';
  if (since === null || until === null) return 'This link is missing one end of its period.';
  return Date.parse(since) < Date.parse(until)
    ? { days: null, since, until }
    : 'This link has an empty or inverted period.';
}

/** A parameter that cannot be read is an error: without it the page would show more than asked. */
export function startupsFromQuery(params: URLSearchParams): Read {
  const unknown = [...params.keys()].find((key) => !KEYS.includes(key));
  if (unknown !== undefined) return refuse(`Unsupported filter: ${unknown}.`);
  const range = rangeFrom(params);
  if (typeof range === 'string') return refuse(range);
  const state = params.get('state') || null;
  if (state !== null && !isState(state))
    return refuse(`This link asks for state=${state}, which no startup has.`);
  const run = params.get('startup') || null;
  const startup = run === null ? null : Number(run);
  if (run !== null && !(/^\d+$/.test(run) && Number.isSafeInteger(startup)))
    return refuse(`This link asks for startup=${run}, which is not the number of a run.`);
  const texts = Object.fromEntries(TEXT_KEYS.map((key) => [key, params.get(key) || null]));
  return {
    selection: { ...NO_STARTUP_SELECTION, ...range, ...texts, state, startup },
    error: null,
  };
}

export function startupsQuery(selection: StartupSelection): string {
  const params = new URLSearchParams();
  const { days } = selection;
  if (days !== null && days !== DEFAULT_DAYS) params.set('days', String(days));
  for (const key of ['since', 'until', ...TEXT_KEYS, 'state', 'startup'] as const) {
    const value = selection[key];
    if (value !== null) params.set(key, String(value));
  }
  return params.toString();
}

/** Whether the list is held to one turn or one task, wherever it is in time. */
export const namesOne = ({ turn, task }: StartupSelection) => turn !== null || task !== null;

/** What the selection leaves of the range but for its server, which narrows all of the page. */
export const isNarrowed = ({ agent, version, profile, path }: StartupSelection) =>
  [agent, version, profile, path].some((value) => value !== null);

export const NOT_NARROWED = { agent: null, version: null, profile: null, path: null } as const;

/** What the figures, the stages and the list are read with. */
export function startupFilters(selection: StartupSelection): StartupFilters {
  const { agent, version, profile, path, server } = selection;
  return {
    runtime: agent ?? undefined,
    runtime_version: version ?? undefined,
    execution_profile: profile ?? undefined,
    path: path ?? undefined,
    host: server ?? undefined,
  };
}

export function listFilters(selection: StartupSelection): StartupListFilters {
  const { state, turn, task } = selection;
  return {
    ...startupFilters(selection),
    state: state ?? undefined,
    job_id: turn ?? undefined,
    thread_id: task ?? undefined,
  };
}

export const rangeOf = ({ days, since, until }: StartupSelection): StartupRange => ({
  days,
  since,
  until,
});
