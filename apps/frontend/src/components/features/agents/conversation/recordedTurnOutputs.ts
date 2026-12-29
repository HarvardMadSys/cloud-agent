import type { AgentJobApi } from '@/lib/api/agents';
import type { ToldSpan } from '@/lib/trajectory/spans';
import { attemptsOf, type Trajectory } from '@/lib/trajectory/trajectory';
import { toDiffFileDetails } from '../adapt/diff';
import { isActiveJobState } from '../conversationJob';
import { recordedResultUrl } from '../recordedResultUrl';
import type { AgentJobState, DiffLine } from '../types';

/** A file from a recorded native diff, never the shared workspace's live Git view. */
interface RecordedTurnFile {
  path: string;
  lines: DiffLine[];
  /** Absent for binary and metadata-only changes. */
  add?: number;
  del?: number;
}

export interface RecordedTurnOutputs {
  /** The producing turn, retained when opening a historical file. */
  jobId: string;
  files: RecordedTurnFile[];
  prUrl?: string;
}

export interface RecordedFileSelection {
  jobId: string;
  file: RecordedTurnFile;
}

type RecordedTurnJob = Pick<
  AgentJobApi,
  'id' | 'state' | 'published_pr_url' | 'current_attempt_id'
>;

export function hasSettledTurn(state: AgentJobState | AgentJobApi['state'] | undefined): boolean {
  return state !== undefined && !isActiveJobState(state);
}

/** A clipped native diff must not advertise complete line counts. */
function hasCompleteHunks(lines: DiffLine[]): boolean {
  let remainingOld: number | undefined;
  let remainingNew: number | undefined;
  for (const { text } of lines) {
    if (text.startsWith('@@')) {
      if (remainingOld !== undefined && (remainingOld !== 0 || remainingNew !== 0)) return false;
      const hunk = /^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@/.exec(text);
      if (!hunk) return false;
      remainingOld = hunk[1] === undefined ? 1 : Number(hunk[1]);
      remainingNew = hunk[2] === undefined ? 1 : Number(hunk[2]);
      continue;
    }
    if (remainingOld === undefined || remainingNew === undefined) continue;
    if (text.startsWith('\\ No newline at end of file')) continue;
    if (text.startsWith('+')) remainingNew -= 1;
    else if (text.startsWith('-')) remainingOld -= 1;
    else if (text.startsWith(' ')) {
      remainingOld -= 1;
      remainingNew -= 1;
    } else if (text !== '') return false;
    if (remainingOld < 0 || remainingNew < 0) return false;
  }
  return remainingOld === undefined || (remainingOld === 0 && remainingNew === 0);
}

function recordedFiles({ output: text, facts }: ToldSpan): RecordedTurnFile[] {
  // Native adapters clip diff previews at 4,000 characters, sometimes without a flag, so at that
  // boundary the final file or hunk may be cut. Other runtimes emit a change marker or JSON.
  if (
    typeof text !== 'string' ||
    text.length >= 4000 ||
    facts.output_truncated ||
    !/^diff --git "?a\//.test(text)
  ) {
    return [];
  }
  const headers = text.split('\n').filter((line) => line.startsWith('diff --git '));
  const files = toDiffFileDetails(text);
  if (
    !files.length ||
    files.length !== headers.length ||
    new Set(files.map((file) => file.path)).size !== files.length
  ) {
    return [];
  }
  // A path containing " b/" can confuse an unquoted diff header, so the new-file marker must
  // agree.
  if (
    files.some((file) =>
      file.lines.some((line) => line.text.startsWith('+++ b/') && line.text.slice(6) !== file.path),
    )
  ) {
    return [];
  }
  if (
    files.some(
      (file) =>
        !hasCompleteHunks(file.lines) ||
        !file.lines.some(
          (line) =>
            line.marker === 'hunk' ||
            /^(?:Binary files |GIT binary patch|(?:new file|deleted file|old|new) mode |rename (?:from|to) |copy (?:from|to) )/.test(
              line.text,
            ),
        ),
    )
  ) {
    return [];
  }

  return files.map((file) => {
    const hasHunks = file.lines.some((line) => line.marker === 'hunk');
    return {
      path: file.path,
      lines: file.lines,
      ...(hasHunks ? { add: file.add, del: file.del } : {}),
    };
  });
}

const NO_FILES: RecordedTurnFile[] = [];
const filesOfDiffs = new WeakMap<ToldSpan, RecordedTurnFile[]>();

/** The files of the last diff that the turn's own attempt recorded. */
function filesOf(job: RecordedTurnJob, trajectory: Trajectory): RecordedTurnFile[] {
  const diff = attemptsOf(trajectory, job.id)
    .find((attempt) => attempt.attempt_id === job.current_attempt_id)
    ?.spans.findLast((span) => span.kind === 'event' && span.name === 'diff');
  if (!diff) return NO_FILES;
  const files = filesOfDiffs.get(diff) ?? recordedFiles(diff);
  filesOfDiffs.set(diff, files);
  return files;
}

function outputsOf(job: RecordedTurnJob, trajectory: Trajectory): RecordedTurnOutputs | null {
  if (!hasSettledTurn(job.state)) return null;
  const files = filesOf(job, trajectory);
  const prUrl = recordedResultUrl(job.published_pr_url);
  return files.length || prUrl ? { jobId: job.id, files, ...(prUrl ? { prUrl } : {}) } : null;
}

/**
 * Reads what each of a conversation's turns left. One reader belongs to one page: a turn's outputs
 * stay the object they were while the rest of the conversation goes on.
 */
export function createRecordedOutputsReader() {
  let known = new Map<string, RecordedTurnOutputs | null>();
  return (jobs: readonly RecordedTurnJob[], trajectory: Trajectory) => {
    const next = jobs.map((job) => {
      const outputs = outputsOf(job, trajectory);
      const before = known.get(job.id);
      const same = before?.files === outputs?.files && before?.prUrl === outputs?.prUrl;
      return [job.id, before && same ? before : outputs] as const;
    });
    known = new Map(next);
    return known;
  };
}
