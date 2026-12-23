import type { EnvironmentConfig, VariableEdit } from '@/lib/api/environments';
import { variableEdits } from './VariableEditor';

/** What the environment dialog holds. */
export interface EnvironmentForm {
  value: EnvironmentConfig;
  variables: VariableEdit[];
}

const TYPED_FIELDS = [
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
  const typed = TYPED_FIELDS.filter((field) => now.value[field] !== asked.value[field]);
  return {
    value: {
      ...saved.value,
      ...Object.fromEntries(typed.map((field) => [field, now.value[field]])),
    },
    variables: keepTypedVariables(asked.variables, now.variables, saved.variables),
  };
}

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
      // Kept but for its phase or type: the value is the server's.
      if (base && row.operation === 'keep')
        return [{ ...base, phase: row.phase, secret: row.secret || base.secret }];
      if (base) return [{ ...row, ...originalOf(base) }];
      return row.operation === 'replace' ? [{ ...row, ...originalOf() }] : [];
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

const originalOf = (base?: VariableEdit) => ({
  original_name: base?.original_name,
  original_secret: base?.original_secret,
  original_value: base?.original_value,
});
