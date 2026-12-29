import { expect, it } from 'vitest';

import type { AdminSettingDefinition } from '@/lib/api/adminSettings';

import { parseValue } from './settingValues';

it('refuses a text over its limit before it is sent, counting characters as the server does', () => {
  const definition: AdminSettingDefinition = {
    key: 'accounts.terms_text',
    label: 'Terms of Service text',
    description: '',
    category: 'Accounts',
    kind: 'string',
    default: '',
    secret: false,
    maximum_length: 1000,
  };
  const emoji = '\u{1F600}'.repeat(1000);
  expect(parseValue(definition, emoji)).toEqual({ value: emoji });
  expect(parseValue(definition, `${emoji}.`)).toEqual({ error: 'Enter at most 1,000 characters.' });
});
