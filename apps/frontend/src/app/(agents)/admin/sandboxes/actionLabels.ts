// What the buttons that change sandboxes say: the verb, the sandboxes in the
// right number and whose they are, and what to type before deleting them
// without an archive, which loses their files for good.

import type { SandboxAction } from './sandboxActions';
import { countOf } from '../shared';

/** The actions that delete sandboxes, whose buttons are red. */
export const DESTRUCTIVE: ReadonlySet<SandboxAction> = new Set(['delete', 'discard']);

/** What Delete without archive loses, said in its typed confirmation. */
export const DISCARD_WARNING =
  'Workspace files and agent session history deleted without an archive cannot be recovered.';

/** The field's label in that confirmation. */
export const DISCARD_PROMPT = 'Type the phrase below to confirm';

/** Whose sandboxes: one owner by name, several by their number. */
function ownedBy(owners: string[]): string {
  if (owners.length === 0) return '';
  if (owners.length === 1) return ` owned by ${owners[0]}`;
  return ` owned by ${countOf(owners.length, 'person', 'people')}`;
}

/**
 * The button that applies `kind` to `count` sandboxes, for example "Archive
 * and delete 1 sandbox owned by ada@example.edu" or "Permanently delete 3
 * sandboxes owned by 2 people".
 */
export function sandboxActionButton(kind: SandboxAction, count: number, owners: string[]): string {
  const noun =
    kind === 'stop'
      ? countOf(count, 'idle sandbox', 'idle sandboxes')
      : countOf(count, 'sandbox', 'sandboxes');
  const sandboxes = `${noun}${ownedBy(owners)}`;
  if (kind === 'stop') return `Stop ${sandboxes}`;
  if (kind === 'delete') return `Archive and delete ${sandboxes}`;
  if (kind === 'discard') return `Permanently delete ${sandboxes}`;
  if (kind === 'recover')
    return `Restore ${sandboxes} from ${count === 1 ? 'its checkpoint' : 'their checkpoints'}`;
  if (kind === 'archive') return `Remove ${sandboxes} from the list`;
  return `Put ${sandboxes} back on the list`;
}

export const ACTION_VERBS: Record<SandboxAction, string> = {
  stop: 'Stop',
  archive: 'Remove',
  restore: 'Put back',
  recover: 'Restore',
  delete: 'Archive and delete',
  discard: 'Permanently delete',
};

const QUESTIONS: Record<SandboxAction, (sandboxes: string) => string> = {
  stop: (sandboxes) => `Stop ${sandboxes}?`,
  archive: (sandboxes) => `Remove ${sandboxes} from the list?`,
  restore: (sandboxes) => `Put ${sandboxes} back on the list?`,
  recover: (sandboxes) => `Restore ${sandboxes} from a checkpoint?`,
  delete: (sandboxes) => `Archive and delete ${sandboxes}?`,
  discard: (sandboxes) => `Delete ${sandboxes} without archive?`,
};

/**
 * The title of the dialog that asks before `kind` is applied to `count` of the `selected`
 * sandboxes, the others being left alone.
 */
export function sandboxQuestion(kind: SandboxAction, count: number, selected: number): string {
  if (selected === 1) return QUESTIONS[kind]('this sandbox');
  return QUESTIONS[kind](
    count === selected ? `${count} sandboxes` : `${count} of ${selected} selected sandboxes`,
  );
}

/** The phrase typed before deleting `count` sandboxes without an archive. */
export function discardPhrase(count: number): string {
  return `delete ${countOf(count, 'sandbox', 'sandboxes')}`;
}
