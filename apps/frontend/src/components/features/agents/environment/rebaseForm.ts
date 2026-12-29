import type { VariableEdit } from '@/lib/api/environments';
import { alike, keepTyped, TYPED_FIELDS, type EnvironmentForm } from './keepTyped';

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
  /** Secrets typed here that may have a new value elsewhere as well: nothing tells. */
  unsure: string[];
}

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

/**
 * Whether both sides changed the same part of a variable, to something else each. `replaced`: it
 * is a Secret that was given a value elsewhere.
 */
function bothChanged(
  before: VariableEdit | undefined,
  mine: VariableEdit | undefined,
  theirs: VariableEdit | undefined,
  replaced: boolean,
): boolean {
  // Added or removed on one side: the whole variable is what was changed.
  if (!before || !mine || !theirs) {
    return (replaced || !alikeRow(theirs, before)) && !alikeRow(mine, theirs);
  }
  if (![before.phase, theirs.phase].includes(mine.phase) && theirs.phase !== before.phase) {
    return true;
  }
  if (mine.operation === 'keep') return false;
  // A Secret made plain elsewhere was given a value there too.
  const newValue = theirs.secret ? replaced : before.secret || !alike(theirs.value, before.value);
  return newValue && (mine.secret || theirs.secret || !alike(mine.value, theirs.value));
}

/**
 * Move the form `now`, which was edited from the version `base`, to the version `newest`: what was
 * not changed here takes the new values, and what was stays as typed. `replaced` names the Secrets
 * that were given a value since `base`, which their rows cannot show. `complete` says whether it
 * names them all.
 */
export function rebaseForm(
  base: EnvironmentForm,
  now: EnvironmentForm,
  newest: EnvironmentForm,
  replaced: ReadonlySet<string>,
  complete: boolean,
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
    const newSecret = Boolean(theirs?.secret && replaced.has(name));
    const keepsValue = !changedHere || mine?.operation === 'keep';
    if (newSecret && before?.secret && keepsValue) secrets.push(name);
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
  const form = keepTyped(base, edited, newest);
  const unsure = form.variables
    .filter((row) => !complete && row.operation === 'replace' && row.original_secret)
    .map((row) => row.name)
    .filter((name) => !variables.includes(name));
  return { form, fields, variables, secrets, removed, unsure };
}
