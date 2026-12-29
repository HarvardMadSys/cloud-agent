import type { VariableEdit } from '@/lib/api/environments';
import { keepTyped, TYPED_FIELDS, type EnvironmentForm } from './keepTyped';

type TypedField = (typeof TYPED_FIELDS)[number];

/** What an edited form had in common with a version saved elsewhere in the meantime. */
export interface Rebased {
  form: EnvironmentForm;
  /** Changed in both places, each to something else; the form keeps what was typed. */
  fields: TypedField[];
  variables: string[];
  /** Secrets with a new value elsewhere, which the form now holds. */
  secrets: string[];
  /** Secrets edited here without a new value, but removed elsewhere: there is none left to keep. */
  removed: string[];
}

const alike = (a: unknown, b: unknown) => JSON.stringify(a ?? '') === JSON.stringify(b ?? '');

/** The row that a save makes the variable `name` of: none for one that is removed. */
const live = (rows: VariableEdit[], name: string) =>
  rows.find((row) => row.name === name && row.operation !== 'remove');

const sameKind = (a?: VariableEdit, b?: VariableEdit) =>
  a?.secret === b?.secret && a?.phase === b?.phase;

function alikeRow(a?: VariableEdit, b?: VariableEdit): boolean {
  if (!a || !b) return a === b;
  // A Secret typed here cannot be compared with one saved elsewhere.
  if (a.secret && b.secret && (a.operation === 'replace' || b.operation === 'replace')) {
    return false;
  }
  return sameKind(a, b) && (a.secret || alike(a.value, b.value));
}

/** Whether both sides changed a variable, to something else each. */
function bothChanged(
  before: VariableEdit | undefined,
  mine: VariableEdit | undefined,
  theirs: VariableEdit | undefined,
  newSecret: boolean,
): boolean {
  // Only its phase or type was changed here, so a new value elsewhere stays.
  if (mine?.operation === 'keep') return !sameKind(theirs, before) && !sameKind(mine, theirs);
  return (newSecret || !alikeRow(theirs, before)) && !alikeRow(mine, theirs);
}

/**
 * Move the form `now`, which was edited from the version `base`, to the version `newest`: what was
 * not changed here takes the new values, and what was stays as typed. `replaced` names the Secrets
 * that were given a value since `base`, which their rows cannot show.
 */
export function rebaseForm(
  base: EnvironmentForm,
  now: EnvironmentForm,
  newest: EnvironmentForm,
  replaced: ReadonlySet<string>,
): Rebased {
  const fields = TYPED_FIELDS.filter(
    (field) =>
      !alike(now.value[field], base.value[field]) &&
      !alike(newest.value[field], base.value[field]) &&
      !alike(now.value[field], newest.value[field]),
  );
  const variables: string[] = [];
  const secrets: string[] = [];
  const removed: string[] = [];
  const names = new Set([...now.variables, ...newest.variables].map((row) => row.name));
  for (const name of names) {
    const [before, mine, theirs] = [base, now, newest].map((form) => live(form.variables, name));
    const changedHere = !alikeRow(mine, before);
    const newSecret = Boolean(before?.secret && theirs?.secret && replaced.has(name));
    const keepsValue = !changedHere || mine?.operation === 'keep';
    if (newSecret && keepsValue) secrets.push(name);
    if (!changedHere) continue;
    if (before && !theirs && mine?.secret && keepsValue) removed.push(name);
    else if (bothChanged(before, mine, theirs, newSecret)) variables.push(name);
  }
  // Typed and typed back: not a change of this form.
  const edited: EnvironmentForm = {
    value: now.value,
    variables: now.variables.map((row) => {
      const before = base.variables.find((saved) => saved.name === row.name);
      return before && row.operation !== 'remove' && alikeRow(row, before) ? before : row;
    }),
  };
  return { form: keepTyped(base, edited, newest), fields, variables, secrets, removed };
}
