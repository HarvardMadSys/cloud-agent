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

const WORKSPACE = /^(?:\/workspace\/|\.\/)/;

/** A subagent's edits count: it works in the same workspace. */
export function savedEdits(events: readonly AgentEvent[]): SavedEdits {
  const paths = new Set<string>();
  let count = 0;
  for (const event of events) {
    if (event.kind !== 'tool_use' || event.resultState !== 'received' || event.outputIsError) {
      continue;
    }
    const reading = readToolCall(event);
    if (reading?.kind !== 'change') continue;
    count += 1;
    paths.add(reading.path.replace(WORKSPACE, ''));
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
