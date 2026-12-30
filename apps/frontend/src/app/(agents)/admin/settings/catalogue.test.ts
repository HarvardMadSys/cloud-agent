import { describe, expect, it } from 'vitest';

import type {
  SettingField,
  SettingValue,
  ValueRef,
} from '@/components/features/admin/values/types';
import { idOf as valueId } from '@/components/features/admin/values/words';
import { configurationOf, SERVER_SETTINGS, SETTING_IDS } from '@/test/settings';

import {
  appliesIn,
  catalogueOf,
  governorOf,
  savedIn,
  secretsToEnterAgain,
  toField,
  valueFrom,
  type ServerChoices,
} from './catalogue';

const SERVERS: ServerChoices = { names: new Map([['runner-a', 'cedar']]), available: null };
const idOf = (key: string) => `application//accounts.${key}`;

/** A setting of one server or its lease, as the control plane publishes it. */
const definitionOf = (wanted: string) =>
  [...SERVER_SETTINGS.server, ...SERVER_SETTINGS.lease]
    .flatMap(({ settings }) => settings)
    .find(({ key }) => key === wanted)!;

/** The account settings that apply with `values`, which are named without `accounts.`. */
function applying(values: Record<string, SettingValue>) {
  const catalogue = catalogueOf(configurationOf(), SERVERS);
  const defaults = new Map(catalogue.fields.map((field) => [field.key, field.default]));
  const valueOf = ({ key }: { key: string }) =>
    values[key.replace(/^accounts\./, '')] ?? defaults.get(key);
  const fieldOf = (key: string) =>
    catalogue.fields.find((field) => field.key === `accounts.${key}`)!;
  return {
    shows: (key: string) => appliesIn(catalogue, fieldOf(key), valueOf),
    governor: (key: string) => governorOf(catalogue, fieldOf(key), valueOf)?.key,
  };
}

const SMTP = ['smtp_host', 'smtp_password', 'smtp_from'];
const SES = ['tencent_ses_region', 'tencent_ses_from_email', 'tencent_ses_template_verification'];
const TENCENT_SMS = ['tencent_sms_app_id', 'tencent_sms_template_id'];
const CREDENTIALS = ['tencent_secret_id', 'tencent_secret_key'];
const CODES = ['sms_code_ttl_s'];
const ALL = [...SMTP, ...SES, ...CODES, ...TENCENT_SMS, ...CREDENTIALS];
const tencentMail = { email_provider: 'tencent_ses' };
const tencentSms = { sms_provider: 'tencent' };

describe('the settings that apply', () => {
  it.each<[string, Record<string, SettingValue>, string[]]>([
    ['SMTP mail, phone sign-in off', {}, SMTP],
    ['Tencent mail', tencentMail, [...SES, ...CREDENTIALS]],
    ['phone sign-in without a provider', { sms_enabled: true }, [...SMTP, ...CODES]],
    // The account is of either: it shows for SMS alone too.
    ['Tencent SMS alone', tencentSms, [...SMTP, ...TENCENT_SMS, ...CREDENTIALS]],
    [
      'Tencent for both',
      { ...tencentMail, ...tencentSms },
      [...SES, ...TENCENT_SMS, ...CREDENTIALS],
    ],
  ])('with %s', (_name, values, shown) => {
    const { shows } = applying(values);
    expect(ALL.filter(shows).sort()).toEqual([...shown].sort());
  });

  it('name the switch or provider that would make another apply', () => {
    const { governor } = applying({});
    expect(governor('tencent_ses_region')).toBe('accounts.email_provider');
    expect(governor('tencent_sms_app_id')).toBe('accounts.sms_provider');
    expect(governor('sms_code_ttl_s')).toBe('accounts.sms_enabled');
    expect(governor('smtp_host')).toBeUndefined();
  });

  it('are those of the same server or lease', () => {
    const lease = (allocation: string, key: string): SettingField => ({
      ...toField(definitionOf(key), []),
      allocation,
    });
    const replacing = lease('elm', 'rotation_enabled');
    const catalogue = {
      published: [replacing, lease('oak', 'rotation_enabled')],
      when: new Map(
        ['elm', 'oak'].map((name) => [
          valueId(lease(name, 'max_node_age_seconds')),
          [{ rotation_enabled: true }],
        ]),
      ),
    };
    const valueOf = ({ allocation, key }: ValueRef) =>
      key === 'rotation_enabled' && allocation === 'oak';
    const age = (name: string) => lease(name, 'max_node_age_seconds');
    expect(appliesIn(catalogue, age('oak'), valueOf)).toBe(true);
    expect(appliesIn(catalogue, age('elm'), valueOf)).toBe(false);
    expect(governorOf(catalogue, age('elm'), valueOf)).toBe(replacing);
  });
});

describe('a saved secret and where it is sent', () => {
  const again = (changed: string[], configured = true) => {
    const configuration = configurationOf({ 'application/accounts.smtp_password': { configured } });
    const catalogue = catalogueOf(configuration, SERVERS);
    return secretsToEnterAgain(new Set(changed.map(idOf)), configuration, catalogue);
  };

  it('must be entered again, or removed, to save a new destination', () => {
    expect(again(['smtp_host'])).toEqual({
      [idOf('smtp_password')]: expect.stringMatching(
        /^Enter .* again, or remove it, to change .*: a saved secret is sent only where/,
      ),
    });
    expect(again(['smtp_host', 'smtp_port'])[idOf('smtp_password')]).toMatch(/ change .* and .*:/);
  });

  it('asks nothing when it is entered, never saved, or not sent anywhere new', () => {
    expect(again(['smtp_host', 'smtp_password'])).toEqual({});
    expect(again(['smtp_host'], false)).toEqual({});
    expect(again(['smtp_from'])).toEqual({});
  });
});

describe('the settings that still have forms of their own', () => {
  const FORMS = /^(compute|autoscaling)\//;
  const named = (fields: SettingField[]) => fields.map(({ document, key }) => `${document}/${key}`);

  it('have no rows, and every other setting has one', () => {
    const { subjects, fields, published } = catalogueOf(configurationOf(), SERVERS);
    expect(SETTING_IDS.some((id) => FORMS.test(id))).toBe(true);
    expect(named(fields)).toEqual(SETTING_IDS.filter((id) => !FORMS.test(id)));
    expect(named(published)).toEqual(SETTING_IDS);
    const groups = subjects.flatMap((one) => [...one.groups, ...one.advanced]);
    expect(groups.filter((group) => !group.fields.length)).toEqual([]);
  });

  it.each(['compute', 'autoscaling'])('are those of %s', (document) => {
    const configuration = configurationOf();
    const [page] = configuration.pages;
    const [group] = page.groups;
    const settings = group.settings.map((one) => ({ ...one, document })) as typeof group.settings;
    const pages = [{ ...page, groups: [{ ...group, settings }] }];
    const { subjects, fields, published } = catalogueOf({ ...configuration, pages }, SERVERS);
    expect(fields).toEqual([]);
    expect(subjects).toMatchObject([{ key: page.key, groups: [], advanced: [] }]);
    expect(published).toHaveLength(settings.length);
  });
});

it('reads a value with the revision of its document and the servers it has reached', () => {
  const configuration = configurationOf(
    { 'servers/agent_timeout_s': { servers: { online: 2, using: 1, not_yet: ['runner-a'] } } },
    { servers: { revision: 9 } },
  );
  const catalogue = catalogueOf(configuration, SERVERS);
  const field = catalogue.fields.find(({ key }) => key === 'agent_timeout_s')!;
  expect(savedIn(configuration, catalogue, SERVERS, field)).toMatchObject({
    revision: 9,
    rollout: { using: 1, notYet: ['cedar'] },
  });
});

it('lists the servers for new sandboxes by name, the saved one in its place in any state', () => {
  const servers: ServerChoices = {
    names: new Map([
      ['runner-a', 'oak-10'],
      ['runner-b', 'cedar'],
      ['runner-c', 'oak-9'],
    ]),
    available: ['runner-a', 'runner-b'],
  };
  const { published } = catalogueOf(
    configurationOf({ 'servers/active_host': { value: 'runner-c' } }),
    servers,
  );
  const location = published.find(({ key }) => key === 'active_host')!;
  expect(location.choices).toEqual([
    { value: '', label: 'Any server' },
    { value: 'runner-b', label: 'cedar' },
    { value: 'runner-c', label: 'oak-9' },
    { value: 'runner-a', label: 'oak-10' },
  ]);
});

describe('a setting of one server', () => {
  it('says what it is without a value, for which there is no default', () => {
    const slots = definitionOf('slots');
    expect(toField(slots, ['Server elm'])).toMatchObject({
      path: ['Server elm'],
      default: '',
      unset: 'The number from its installation',
    });
    expect(valueFrom(slots, null)).toBe('');
    expect(valueFrom(slots, 6)).toBe(6);
  });

  it('keeps the order of a list where it matters, and what follows from a choice', () => {
    expect(toField(definitionOf('node_types'), []).ordered).toBe(true);
    const { choices } = toField(definitionOf('management_mode'), []);
    expect(choices?.map(({ consequence }) => Boolean(consequence))).toEqual([true, true]);
  });
});
