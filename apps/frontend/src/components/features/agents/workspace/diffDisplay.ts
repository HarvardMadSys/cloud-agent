// A changed file as the diff views draw it: its hunks without Git's header
// lines, and what those headers said about the file.

import { unquoteGitPath } from '../adapt/diff';
import type { AgentDiffFile, DiffLine } from '../types';

/** What a file's Git headers say about it, beyond the lines it adds and removes. */
export type DiffFileFact =
  | { kind: 'added' | 'deleted' | 'typeChanged' | 'binary' }
  | { kind: 'renamed' | 'copied'; from: string }
  | { kind: 'modeChanged'; from: string; to: string };

export interface DiffDisplay {
  /** The hunks: each one's `@@` line and the lines it keeps, removes and adds. */
  lines: DiffLine[];
  facts: DiffFileFact[];
}

// Inside a hunk a kept line starts with a space, and `\ No newline at end of
// file` with a backslash; added and removed lines have markers of their own.
const HUNK_TEXT = /^(?:[ \\]|$)/;

// A file's lines are never changed once read, and a large diff is drawn again
// for each refresh and change of view, so each file is read once.
const displays = new WeakMap<Pick<AgentDiffFile, 'lines'>, DiffDisplay>();

/** A path as a header writes it: quoted, in Git's C style, when it holds unusual bytes. */
function headerPath(text: string): string {
  if (text.length < 2 || !text.startsWith('"') || !text.endsWith('"')) return text;
  return unquoteGitPath(text.slice(1, -1)) ?? text;
}

function factsFrom(headers: string[]): DiffFileFact[] {
  const field = (prefix: string) =>
    headers.find((header) => header.startsWith(prefix))?.slice(prefix.length);
  const created = field('new file mode ') !== undefined;
  const removed = field('deleted file mode ') !== undefined;
  const facts: DiffFileFact[] = [];
  // Git writes a change of type, such as a file that became a symlink, as a
  // deletion and a creation under one name.
  if (created && removed) facts.push({ kind: 'typeChanged' });
  else if (created) facts.push({ kind: 'added' });
  else if (removed) facts.push({ kind: 'deleted' });
  const renamed = field('rename from ');
  if (renamed !== undefined) facts.push({ kind: 'renamed', from: headerPath(renamed) });
  const copied = field('copy from ');
  if (copied !== undefined) facts.push({ kind: 'copied', from: headerPath(copied) });
  const oldMode = field('old mode ');
  const newMode = field('new mode ');
  if (oldMode && newMode) facts.push({ kind: 'modeChanged', from: oldMode, to: newMode });
  if (headers.some((header) => header.startsWith('Binary files ') || header === 'GIT binary patch'))
    facts.push({ kind: 'binary' });
  return facts;
}

/**
 * The file's hunks, without the header lines Git writes before them: `---`
 * and `+++`, modes, similarity, renames, copies and binary notes. The
 * adapter leaves out `diff --git` and `index` already, and keeps the rest,
 * which other readers use to tell a deleted file.
 */
export function diffDisplay(file: Pick<AgentDiffFile, 'lines'>): DiffDisplay {
  const known = displays.get(file);
  if (known) return known;
  const lines: DiffLine[] = [];
  const headers: string[] = [];
  let inHunk = false;
  for (const line of file.lines) {
    if (line.marker === 'hunk') inHunk = true;
    else if (line.marker === 'ctx' && !(inHunk && HUNK_TEXT.test(line.text))) {
      // Outside a hunk every line is a header: the file's own, or those of a
      // second part under the same name, which a change of type writes.
      inHunk = false;
      headers.push(line.text);
      continue;
    }
    lines.push(line);
  }
  const display = { lines, facts: factsFrom(headers) };
  displays.set(file, display);
  return display;
}
