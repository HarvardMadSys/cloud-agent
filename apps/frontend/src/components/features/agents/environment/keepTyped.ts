import type { EnvironmentConfig, VariableEdit } from '@/lib/api/environments';
import { variableEdits } from './VariableEditor';

/** What the environment dialog holds. */
export interface EnvironmentForm {
  value: EnvironmentConfig;
  variables: VariableEdit[];
}

export const TYPED_FIELDS = [
  'name',
  'setup_script',
  'start_script',
  'verify_script',
  'update_script',
  'actions',
] as const;

export function savedForm(value: EnvironmentConfig): EnvironmentForm {
  return { value, variables: variableEdits(value.variables) };
}

/**
 * The form after the server answers with `saved`, when it was edited after the request went out.
 * Whatever changed between `asked` and `now` stays as typed; the rest is the server's.
 */
export function keepTyped(
  asked: EnvironmentForm,
  now: EnvironmentForm,
  saved: EnvironmentForm,
): EnvironmentForm {
  const typed = TYPED_FIELDS.filter((field) => !alike(now.value[field], asked.value[field]));
  return {
    value: {
      ...saved.value,
      ...Object.fromEntries(typed.map((field) => [field, now.value[field]])),
    },
    variables: keepTypedVariables(asked.variables, now.variables, saved.variables),
  };
}

/** By content, as an edit makes a new list of actions. No text is the same as an empty one. */
export const alike = (a: unknown, b: unknown) =>
  JSON.stringify(a ?? '') === JSON.stringify(b ?? '');

/** Each row becomes an edit of the version now saved: the server refuses to keep a missing one. */
function keepTypedVariables(
  asked: VariableEdit[],
  now: VariableEdit[],
  saved: VariableEdit[],
): VariableEdit[] {
  const live = new Set(now.filter((row) => row.operation !== 'remove').map((row) => row.name));
  // A name both removed and added again has two rows; the added one stands for it.
  const rows = now.filter((row) => row.operation !== 'remove' || !live.has(row.name));
  const shown = new Set(rows.map((row) => row.name));
  const askedFor = new Set(
    asked.filter((row) => row.operation !== 'remove').map((row) => row.name),
  );
  return [
    ...rows.flatMap((row): VariableEdit[] => {
      const base = saved.find((variable) => variable.name === row.name);
      if (asked.includes(row)) return base ? [base] : [];
      if (base && row.operation === 'keep' && !typedBack(row, asked, base))
        // Kept but for its phase or type: the value is the server's.
        return [{ ...base, ...keptKind(row, asked, base) }];
      if (base)
        return [
          {
            ...row,
            ...keptKind(row, asked, base),
            operation: row.operation === 'keep' ? 'replace' : row.operation,
            ...originalOf(base),
          },
        ];
      // No longer saved: a value that is known here can be added again.
      return row.operation === 'replace' || (row.operation === 'keep' && !row.secret)
        ? [{ ...row, operation: 'replace', ...originalOf() }]
        : [];
    }),
    // Saved, but on no row: removed here since, or added by the request itself.
    ...saved
      .filter((variable) => !shown.has(variable.name))
      .map((variable) =>
        askedFor.has(variable.name)
          ? { ...variable, operation: 'remove' as const, value: undefined }
          : variable,
      ),
  ];
}

/** The phase and the type of a row: each the server's, unless it was changed after the request. */
function keptKind(row: VariableEdit, asked: VariableEdit[], base: VariableEdit) {
  const sent = asked.find(({ name, operation }) => name === row.name && operation !== 'remove');
  let secret = row.secret || base.secret;
  // A value typed for a Secret is never saved as plain text, whichever side made it one.
  if (row.operation === 'replace') secret = row.secret || (base.secret && !sent?.secret);
  else if (row.secret === sent?.secret) secret = base.secret;
  return { phase: row.phase === sent?.phase ? base.phase : row.phase, secret };
}

/**
 * Whether a plain variable was typed back, after the request went out, to what the form had first:
 * that row says to keep its value, and the server now has another.
 */
function typedBack(row: VariableEdit, asked: VariableEdit[], base: VariableEdit): boolean {
  if (row.secret || base.secret || row.value === base.value) return false;
  const sent = asked.find(({ name, operation }) => name === row.name && operation !== 'remove');
  return sent !== undefined && sent.value !== row.value;
}

const originalOf = (base?: VariableEdit) => ({
  original_name: base?.original_name,
  original_secret: base?.original_secret,
  original_value: base?.original_value,
  original_empty: base?.original_empty,
});
