import { expect, it } from 'vitest';

import type { AdminSettingDefinition } from '@/lib/api/adminSettings';

import { applicationCategories, savedIn } from './applicationFields';
import { accountProviderSnapshot } from './settingsTestFixtures';

const define = (
  key: string,
  over: Partial<AdminSettingDefinition> = {},
): AdminSettingDefinition => ({
  key,
  label: key,
  description: '',
  category: 'Accounts',
  kind: 'string',
  default: '',
  secret: false,
  ...over,
});

const snapshotOf = (definitions: AdminSettingDefinition[], over = {}) =>
  accountProviderSnapshot({}, { definitions, values: {}, secret_configured: {}, ...over });

const fieldsOf = (definitions: AdminSettingDefinition[], over = {}) =>
  applicationCategories(snapshotOf(definitions, over)).flatMap(({ groups, advanced }) =>
    [...groups, ...advanced].flatMap(({ fields }) => fields),
  );
const fieldOf = (definition: AdminSettingDefinition, over = {}) => fieldsOf([definition], over)[0];

it('gives each setting the control its definition asks for', () => {
  const kinds: [Partial<AdminSettingDefinition>, string][] = [
    [{ kind: 'boolean', default: false }, 'boolean'],
    [{ kind: 'integer', default: 1 }, 'number'],
    [{ kind: 'number', default: 1.5 }, 'number'],
    [{ choices: ['a', 'b'] }, 'choice'],
    [{ maximum_length: 4096 }, 'text'],
    [{ maximum_length: 50_000 }, 'longText'],
    [{ secret: true, maximum_length: 131_072 }, 'secret'],
  ];
  for (const [over, kind] of kinds) expect(fieldOf(define('new.one', over)).kind).toBe(kind);
  expect(fieldOf(define('new.one', { kind: 'integer' })).integer).toBe(true);
  expect(fieldOf(define('new.one', { kind: 'number' })).integer).toBe(false);
});

it('says where each setting is, and what a fixed one is fixed by', () => {
  const [host] = fieldsOf([define('accounts.smtp_host')]);
  expect(host.path).toEqual(['Accounts', 'Account email']);
  expect(host.readOnly).toBeUndefined();
  expect(fieldOf(define('new.one', { read_only: true })).readOnly).toBe('Set by the deployment');
  expect(fieldOf(define('new.key', { secret: true, read_only: true })).readOnly).toBe(
    'Cannot be replaced',
  );
});

it('counts the accounts that a new issuer unlinks', () => {
  expect(fieldOf(define('sign_in_provider.issuer')).consequence).toEqual({
    when: 'changed',
    count: 'provider_links',
  });
  expect(fieldOf(define('sign_in_provider.client_id')).consequence).toBeUndefined();
});

it('says that a saved GitHub App key takes precedence over a mounted one', () => {
  const key = define('github_app_private_key', { secret: true, description: 'The key.' });
  const described = (set: boolean) =>
    fieldOf(key, { secret_configured: { [key.key]: set } }).description;
  expect(described(false)).toBe('The key.');
  expect(described(true)).toBe('The key. The saved key takes precedence over a mounted one.');
});

it('reads a value that was never saved as the default, and a secret as set or not', () => {
  const [limit, token] = [
    define('new.limit', { kind: 'integer', default: 5 }),
    define('new.token', { secret: true }),
  ];
  const snapshot = snapshotOf([limit, token], { secret_configured: { 'new.token': true } });
  expect(savedIn(snapshot, fieldOf(limit)).value).toBe(5);
  expect(savedIn(snapshot, fieldOf(token)).value).toBe(true);
  expect(savedIn({ ...snapshot, values: { 'new.limit': 9 } }, fieldOf(limit)).value).toBe(9);
});
