// What the buttons that change sandboxes say: the verb, the sandboxes in the
// right number and whose they are, and what to type before deleting them
// without an archive, which loses their files for good.

import type { ConfirmQuestion } from '@/components/ui/useConfirm';

import type { SandboxAction } from './sandboxActions';
import { countOf } from '../shared';

/** The actions that delete sandboxes, whose buttons are red. */
export const DESTRUCTIVE: ReadonlySet<SandboxAction> = new Set(['delete', 'discard']);

/** What Delete without archive loses, said in its typed confirmation. */
export const DISCARD_WARNING =
  'Workspace files and native session history deleted without an archive cannot be recovered.';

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
  if (kind === 'archive') return `Remove ${sandboxes} from inventory`;
  return `Restore ${sandboxes} to inventory`;
}

const ACTION_VERBS: Record<SandboxAction, string> = {
  stop: 'Stop',
  archive: 'Remove',
  restore: 'Restore',
  recover: 'Restore',
  delete: 'Archive and delete',
  discard: 'Permanently delete',
};

/** The question before `kind` is applied to `count` sandboxes: `text` says what follows from it. */
export function sandboxQuestion(kind: SandboxAction, count: number, text: string): ConfirmQuestion {
  return {
    title: sandboxActionButton(kind, count, []),
    danger: DESTRUCTIVE.has(kind),
    confirmLabel: ACTION_VERBS[kind],
    children: text,
  };
}

/** The phrase typed before deleting `count` sandboxes without an archive. */
export function discardPhrase(count: number): string {
  return `delete ${countOf(count, 'sandbox', 'sandboxes')}`;
}

/** What deleting `count` sandboxes without an archive does, above the phrase. */
export function discardSummary(count: number): string {
  return `Delete ${countOf(count, 'sandbox', 'sandboxes')} without an S3 archive? Nothing is uploaded first, and live native resume ends. Chat history remains.`;
}
