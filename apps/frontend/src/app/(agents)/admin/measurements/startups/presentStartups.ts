import { listDay } from '@/components/features/admin/list/listTime';
import type {
  AdminStartup,
  AdminStartupGroup,
  AdminStartupStage,
  AdminStartupSummary,
} from '@/lib/api/adminStartups';

import { agentName } from '../../agents/agentNames';
import { isolationName } from '../../isolation';
import { periodWords } from '../../Period';
import { dateTime, number } from '../../shared';
import { milliseconds, type FormattedDuration, type TimingRow } from '../present';
import { pathName, startupStageName } from './startupNames';
import type { StartupSelection } from './startupSelection';

/** What the address calls a version or a path that was not recorded. */
export const NOT_RECORDED = 'unknown';

export const NO_LENGTH = 'None of them ended well, so there is nothing to compute this from.';

/** What a row of the groups holds the stages and the list to. */
export type GroupSelection = Pick<StartupSelection, 'agent' | 'version' | 'profile' | 'path'>;

const selectionOf = (group: AdminStartupGroup): GroupSelection => ({
  agent: group.runtime,
  version: group.runtime_version ?? NOT_RECORDED,
  profile: group.execution_profile,
  path: group.path ?? NOT_RECORDED,
});

/** Which row of the groups a selection is. */
export const groupKey = ({ agent, version, profile, path }: GroupSelection) =>
  JSON.stringify([agent, version, profile, path]);

export function versionName(version: string | null): string {
  return version === null || version === NOT_RECORDED ? 'version not recorded' : version;
}

/** `Codex 0.98.0`. */
export const agentLine = (runtime: string, version: string | null) =>
  `${agentName(runtime)} ${versionName(version)}`;

/** Those that failed, which the times leave out. */
function failedOnes(failed: number): TimingRow['excluded'] {
  if (failed === 0) return null;
  const title = 'The times are of the startups that ended well.';
  return { label: `${number(failed)} failed`, title, failed: true };
}

/** One row for each group. The execution profile is said only where the groups differ in it. */
export function groupRows(groups: AdminStartupGroup[]): TimingRow<GroupSelection>[] {
  const profiles = new Set(groups.map(({ execution_profile }) => execution_profile));
  const keys = new Set<string>();
  return groups.map((group) => {
    const { runtime, runtime_version: version, execution_profile: profile, path, failed } = group;
    const agent = agentLine(runtime, version);
    // A path recorded as unknown and one that was not recorded select the same startups.
    const own = groupKey(selectionOf(group));
    const key = keys.has(own) ? `${own} again` : own;
    keys.add(key);
    return {
      key,
      label: pathName(path),
      detail: profiles.size > 1 ? `${agent} · ${isolationName(profile)}` : agent,
      title: `${path ?? 'no path'} · ${profile}`,
      narrows: selectionOf(group),
      samples: group.count,
      excluded: failedOnes(failed),
      min: milliseconds(group.min_ms),
      p50: milliseconds(group.p50_ms),
      p95: milliseconds(group.p95_ms),
      max: milliseconds(group.max_ms),
    };
  });
}

/** `New sandbox · Codex 0.98.0`: what the stages are held to, or null. */
export function heldTo({ agent, version, profile, path }: GroupSelection): string | null {
  const parts = [
    path === null ? null : pathName(path === NOT_RECORDED ? null : path),
    agent === null ? null : version === null ? agentName(agent) : agentLine(agent, version),
    agent === null && version !== null ? `Version ${versionName(version)}` : null,
    profile === null ? null : isolationName(profile),
  ].filter((part) => part !== null);
  return parts.length ? parts.join(' · ') : null;
}

export interface StageRow {
  key: string;
  name: string;
  /** As it was recorded. */
  recorded: string | null;
  /** Whether it ran inside the stage above it. */
  inside: boolean;
  bySandboxManager: boolean;
  count: number;
  failed: number;
  p50: FormattedDuration;
  p95: FormattedDuration;
}

const stageKey = ({ name, within }: AdminStartupStage) => JSON.stringify([within, name]);

/**
 * The stages in the order they run, those that ran inside another after it. With `most`, only
 * about so many: those with the longest 95th percentile, and the stages that these ran inside.
 */
export function stageRows(stages: AdminStartupStage[], most = Infinity): StageRow[] {
  const kept = new Set<string>();
  const longest = [...stages].sort((a, b) => (b.p95_ms ?? -1) - (a.p95_ms ?? -1));
  for (const stage of longest) {
    if (kept.size >= most) break;
    kept.add(stageKey(stage));
    if (stage.within !== null) kept.add(JSON.stringify([null, stage.within]));
  }
  return stages
    .filter((stage) => kept.has(stageKey(stage)))
    .map((stage) => ({
      key: stageKey(stage),
      name: startupStageName(stage.name),
      recorded: stage.name,
      inside: stage.within !== null,
      bySandboxManager: stage.part === 'sandbox_manager',
      count: stage.count,
      failed: stage.failed,
      p50: milliseconds(stage.p50_ms),
      p95: milliseconds(stage.p95_ms),
    }));
}

/** `Turn 3`, and the run where the turn had another one before it. */
export const turnLine = ({ turn_no, attempt_no }: AdminStartup) =>
  attempt_no > 1 ? `Turn ${turn_no}, run ${attempt_no}` : `Turn ${turn_no}`;

/** When the first stage was recorded, for a range that begins before. */
export function recordedLate({ recorded_since, since }: AdminStartupSummary): string | null {
  return recorded_since !== null && Date.parse(recorded_since) > Date.parse(since)
    ? recorded_since
    : null;
}

/** `27 Dec, 07:00`, as the list says its times. */
const instant = (value: string) =>
  `${listDay(new Date(value))}, ${dateTime(value, { form: 'time' })}`;

/** Why a range has no startup, in a sentence, or null for one that has. */
export function whyNone(
  summary: AdminStartupSummary,
  selection: StartupSelection,
  serverName: string | null,
): string | null {
  if (summary.startups.count > 0) return null;
  const { attempts, recorded_since: recorded, never_started: never } = summary;
  if (recorded === null) return 'No startup has been recorded yet. Every turn records its own.';
  if (Date.parse(recorded) >= Date.parse(summary.until))
    return `Startups are recorded since ${instant(recorded)}, after this period.`;
  const on = serverName === null ? '' : ` on ${serverName}`;
  const when = `${on} ${periodWords(selection.days, selection)}`;
  const late = recordedLate(summary);
  const since = late ? ` Startups are recorded since ${instant(late)}.` : '';
  if (never > 0) {
    const ended =
      never === 1 ? '1 run ended before its' : `${number(never)} runs ended before their`;
    return `No startup${when}. ${ended} startup began.${since}`;
  }
  // The attempts are those of every server.
  return `${attempts === 0 ? 'No turn started' : 'No startup was recorded'}${when}.${since}`;
}
