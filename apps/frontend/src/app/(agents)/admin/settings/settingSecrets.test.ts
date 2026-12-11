import { describe, expect, it } from 'vitest';

import type { AdminSettingDefinition } from '@/lib/api/adminSettings';

import { secretsToEnterAgain } from './settingSecrets';
import { accountProviderSnapshot } from './settingsTestFixtures';

function field(
  key: string,
  label: string,
  over: Partial<AdminSettingDefinition> = {},
): AdminSettingDefinition {
  return {
    key,
    label,
    description: '',
    category: 'Accounts',
    kind: 'string',
    default: '',
    secret: false,
    ...over,
  };
}

const FIELDS = [
  field('host', 'SMTP host'),
  field('port', 'SMTP port', { kind: 'integer', default: 0 }),
  field('user', 'SMTP username'),
  field('password', 'SMTP password', { secret: true, sent_to: ['host', 'port'] }),
];

const saved = accountProviderSnapshot({}, { secret_configured: { password: true } });

describe('a saved secret and where it is sent', () => {
  it('must be entered again, or cleared, to save a new destination', () => {
    expect(secretsToEnterAgain(FIELDS, { host: 'smtp.elsewhere.example' }, saved)).toEqual({
      password:
        'Enter SMTP password again, or clear it, to change SMTP host: ' +
        'a saved secret is sent only where it was entered for.',
    });
    expect(
      secretsToEnterAgain(FIELDS, { host: 'smtp.elsewhere.example', port: 2525 }, saved),
    ).toHaveProperty('password', expect.stringContaining('to change SMTP host and SMTP port:'));
  });

  it('asks nothing when it is entered, never saved, or not sent anywhere new', () => {
    expect(
      secretsToEnterAgain(FIELDS, { host: 'smtp.elsewhere.example', password: 'new' }, saved),
    ).toEqual({});
    expect(
      secretsToEnterAgain(
        FIELDS,
        { host: 'smtp.elsewhere.example' },
        accountProviderSnapshot({}, { secret_configured: { password: false } }),
      ),
    ).toEqual({});
    expect(secretsToEnterAgain(FIELDS, { user: 'mailer' }, saved)).toEqual({});
  });
});
