import { describe, expect, it } from 'vitest';
import { accountDisplayName, profileName } from './accountName';

describe('the account’s one name', () => {
  const named = (first_name: string, last_name: string) => ({ first_name, last_name });

  it('puts the name saved in My settings first, then the sign-up name, then the sign-in', () => {
    expect(accountDisplayName(named('Ada', 'Lovelace'), 'Jason', 'ada@example.com')).toBe(
      'Ada Lovelace',
    );
    expect(accountDisplayName(named('', 'Lovelace'), 'Jason', 'ada@example.com')).toBe('Lovelace');
    expect(accountDisplayName(named('', ''), ' Jason ', 'ada@example.com')).toBe('Jason');
    expect(accountDisplayName(named(' ', ''), null, 'ada@example.com')).toBe('ada@example.com');
    // Before the profile answers, the sign-up name stands in.
    expect(accountDisplayName(null, 'Jason', 'ada@example.com')).toBe('Jason');
  });

  it('reads no name from a profile without one', () => {
    expect(profileName(undefined)).toBe('');
    expect(profileName(named('  ', ''))).toBe('');
    expect(profileName(named(' Ada ', ' Lovelace '))).toBe('Ada Lovelace');
  });
});
