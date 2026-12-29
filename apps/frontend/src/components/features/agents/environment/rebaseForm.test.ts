import { describe, expect, it } from 'vitest';
import type { EnvironmentConfig, VariableEdit } from '@/lib/api/environments';
import { savedEnvironment, savedVariable } from '@/test/environments';
import { savedForm } from './keepTyped';
import { rebaseForm } from './rebaseForm';

const plain = savedVariable({ name: 'REGION', value: 'east' });
const secret = savedVariable({ name: 'TOKEN', secret: true, value: null });
const action = (command: string) => ({ id: 'a', name: 'Lint', command, cwd: '' });
const base = savedEnvironment({
  variables: [plain, secret],
  setup_script: 'npm ci',
  start_script: 'start',
  actions: [action('lint')],
});

function rebase(
  typed: Partial<EnvironmentConfig>,
  rows: Record<string, Partial<VariableEdit>>,
  elsewhere: Partial<EnvironmentConfig>,
  replaced: string[] = [],
) {
  const from = savedForm(base);
  const now = {
    value: { ...from.value, ...typed },
    variables: from.variables.map((row) => (rows[row.name] ? { ...row, ...rows[row.name] } : row)),
  };
  const result = rebaseForm(
    from,
    now,
    savedForm({ ...base, revision: 2, ...elsewhere }),
    new Set(replaced),
  );
  return { ...result, row: (name: string) => result.form.variables.find((v) => v.name === name) };
}

describe('moving an edited form to a newer version', () => {
  it('takes what was changed elsewhere and keeps what was typed, with nothing to name', () => {
    const { form, row, ...changed } = rebase(
      { setup_script: 'pnpm i' },
      { REGION: { value: 'west', operation: 'replace' } },
      { start_script: 'serve', variables: [plain, { ...secret, phase: 'setup' }] },
    );
    expect(form.value).toMatchObject({
      revision: 2,
      setup_script: 'pnpm i',
      start_script: 'serve',
    });
    expect(row('REGION')).toMatchObject({ value: 'west', operation: 'replace' });
    expect(row('TOKEN')).toMatchObject({ phase: 'setup', operation: 'keep' });
    expect(changed).toEqual({ fields: [], variables: [], secrets: [], removed: [] });
  });

  it('names what was changed in both places, and keeps what was typed', () => {
    const { form, row, fields, variables } = rebase(
      { setup_script: 'pnpm i', start_script: 'same', actions: [action('eslint')] },
      { REGION: { value: 'west', operation: 'replace' } },
      {
        setup_script: 'yarn',
        start_script: 'same',
        actions: [action('biome')],
        variables: [{ ...plain, value: 'north' }, secret],
      },
    );
    expect(fields).toEqual(['setup_script', 'actions']);
    expect(variables).toEqual(['REGION']);
    expect(form.value).toMatchObject({ setup_script: 'pnpm i', actions: [action('eslint')] });
    expect(row('REGION')).toMatchObject({ value: 'west', original_value: 'north' });
  });

  it('counts what was typed and typed back as not changed', () => {
    const { form, row, fields, variables } = rebase(
      { actions: [action('lint')] },
      { REGION: { value: 'east', operation: 'replace' } },
      { actions: [action('biome')], variables: [{ ...plain, value: 'north' }, secret] },
    );
    expect([fields, variables]).toEqual([[], []]);
    expect(form.value.actions).toEqual([action('biome')]);
    expect(row('REGION')).toMatchObject({ value: 'north', operation: 'keep' });
  });

  it('counts a script that was typed and cleared again as not changed', () => {
    const { form, fields } = rebase({ update_script: '' }, {}, { update_script: 'generate' });
    expect(fields).toEqual([]);
    expect(form.value.update_script).toBe('generate');
  });

  it('names a Secret replaced elsewhere, apart from one that was typed here as well', () => {
    expect(rebase({}, {}, {}, ['TOKEN'])).toMatchObject({ secrets: ['TOKEN'], variables: [] });
    const typed = { TOKEN: { value: 'typed-secret', operation: 'replace' as const } };
    const both = rebase({}, typed, {}, ['TOKEN']);
    expect(both).toMatchObject({ secrets: [], variables: ['TOKEN'] });
    expect(both.row('TOKEN')).toMatchObject({ value: 'typed-secret', operation: 'replace' });
    // The service does not say so of every change, such as a restore.
    expect(rebase({}, typed, {}).variables).toEqual([]);
    // Another phase here does not undo the new value.
    const phase = rebase({}, { TOKEN: { phase: 'setup' } }, {}, ['TOKEN']);
    expect(phase).toMatchObject({ secrets: ['TOKEN'], variables: [] });
    expect(phase.row('TOKEN')).toMatchObject({ phase: 'setup', operation: 'keep' });
  });

  it('names what was removed in one place and changed in the other', () => {
    const removedHere = { REGION: { operation: 'remove' as const, value: undefined } };
    const theirs = { variables: [{ ...plain, value: 'north' }, secret] };
    expect(rebase({}, removedHere, theirs).variables).toEqual(['REGION']);
    expect(rebase({}, removedHere, theirs).row('REGION')?.operation).toBe('remove');
    expect(rebase({}, removedHere, { variables: [secret] }).variables).toEqual([]);

    const typed = rebase({}, { REGION: { phase: 'setup' } }, { variables: [secret] });
    expect(typed.variables).toEqual(['REGION']);
    expect(typed.row('REGION')).toMatchObject({ operation: 'replace', value: 'east' });
    // There is no value to add again.
    const gone = rebase({}, { TOKEN: { phase: 'setup' } }, { variables: [plain] });
    expect(gone).toMatchObject({ removed: ['TOKEN'], variables: [] });
    expect(gone.row('TOKEN')).toBeUndefined();
  });
});
