// The files a run changed with its agent's own edit and write calls. A command can change files
// too, and no record says which, so this is never the whole list.

import { readToolCall } from '../conversation/toolCallReading';
import type { AgentEvent } from '../types';

export interface SavedEdits {
  /** Calls that succeeded, an edit and a write alike. */
  count: number;
  /** Each file once, in the order first changed. */
  paths: string[];
}

/** Where every agent's CLI starts, so what a relative path is from. */
const WORKSPACE = '/workspace/';

/** A recorded path from the workspace's root, or null when it is outside the workspace. */
function workspacePath(path: string): string | null {
  const parts: string[] = [];
  for (const part of (path.startsWith('/') ? path : WORKSPACE + path).split('/')) {
    if (part === '..') parts.pop();
    else if (part && part !== '.') parts.push(part);
  }
  const resolved = `/${parts.join('/')}`;
  return resolved.startsWith(WORKSPACE) ? resolved.slice(WORKSPACE.length) : null;
}

/** A subagent's edits count: it works in the same workspace. */
export function savedEdits(events: readonly AgentEvent[]): SavedEdits {
  const paths = new Set<string>();
  let count = 0;
  for (const event of events) {
    if (event.kind !== 'tool_use' || event.resultState !== 'received' || event.outputIsError) {
      continue;
    }
    const reading = readToolCall(event);
    const path = reading?.kind === 'change' ? workspacePath(reading.path) : null;
    if (path === null) continue;
    count += 1;
    paths.add(path);
  }
  return { count, paths: [...paths] };
}

const nameOf = (path: string) => path.slice(path.lastIndexOf('/') + 1);

/** Each file's name, or its path where two of them share the name. */
export function fileNames(paths: readonly string[]): string[] {
  const names = paths.map(nameOf);
  return paths.map((path, index) =>
    names.filter((name) => name === names[index]).length > 1 ? path : names[index],
  );
}
