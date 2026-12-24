import type { AgentDiffFile, DiffLine } from '../types';

// `diff --git <old> <new>`. Git quotes a name that holds a double quote, a backslash, a control
// character or, by default, a byte outside ASCII.
const DIFF_HEADER = /^diff --git (?:a\/.+?|"(?:[^"\\]|\\.)*") (?:b\/(.+)|"b\/((?:[^"\\]|\\.)*)")$/;

// The single-letter escapes of Git's quote_c_style; every other escaped byte is three octal
// digits.
const GIT_PATH_ESCAPES: Readonly<Record<string, number>> = {
  a: 0x07,
  b: 0x08,
  t: 0x09,
  n: 0x0a,
  v: 0x0b,
  f: 0x0c,
  r: 0x0d,
  '"': 0x22,
  '\\': 0x5c,
};

/** The header lines that give a file's mode, when it is that of a symlink. */
const LINK_MODE = /^(?:index \S+|(?:new|deleted) file mode) 120000$/;

/** The name a quoted Git path spells, or null when its bytes are not UTF-8. */
export function unquoteGitPath(quoted: string): string | null {
  const encoder = new TextEncoder();
  const bytes: number[] = [];
  for (const [, escape, text] of quoted.matchAll(/\\([0-3][0-7]{2}|.)|([^\\]+)/g)) {
    if (text !== undefined) bytes.push(...encoder.encode(text));
    else if (escape.length === 3) bytes.push(Number.parseInt(escape, 8));
    else bytes.push(GIT_PATH_ESCAPES[escape] ?? escape.charCodeAt(0));
  }
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(new Uint8Array(bytes));
  } catch {
    // Read loosely, two names could read the same. The workspace leaves such a name out too.
    return null;
  }
}

/**
 * The changed file's path, or null for any other line and for a file the workspace cannot open: a
 * name that is not UTF-8, or prefixes changed by a repository's diff config.
 */
function diffHeaderPath(line: string): string | null {
  const header = DIFF_HEADER.exec(line);
  if (!header) return null;
  const path = header[1] ?? unquoteGitPath(header[2]);
  return path || null;
}

/** Inside a hunk the first character says what a line is, so a removed `--count;` is a removal. */
function markerOf(line: string, inHunk: boolean): DiffLine['marker'] {
  if (line.startsWith('@@')) return 'hunk';
  if (inHunk && line.startsWith('+')) return 'add';
  return inHunk && line.startsWith('-') ? 'del' : 'ctx';
}

export function toDiffFileDetails(patch: string): AgentDiffFile[] {
  if (!patch) return [];
  const files: AgentDiffFile[] = [];
  let current: AgentDiffFile | null = null;
  let inHunk = false;

  for (const line of patch.split('\n')) {
    if (line.startsWith('diff --git ')) {
      // Git writes a change of file type as a deletion and a creation under one name. A file the
      // workspace cannot name is left out with its lines.
      const path = diffHeaderPath(line);
      inHunk = false;
      if (current !== null && path === current.path) continue;
      current = path === null ? null : { path, add: 0, del: 0, lines: [] };
      if (current) files.push(current);
      continue;
    }
    if (!current) continue;
    if (!inHunk && LINK_MODE.test(line)) current.symlink = true;
    if (line.startsWith('index ')) continue;

    const marker = markerOf(line, inHunk);
    if (marker === 'hunk') inHunk = true;
    else if (marker === 'add') current.add += 1;
    else if (marker === 'del') current.del += 1;
    current.lines.push({ marker, text: line });
  }
  return files;
}
