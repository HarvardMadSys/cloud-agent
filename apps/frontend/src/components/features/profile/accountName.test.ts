import { describe, expect, it } from 'vitest';
import { accountDisplayName, formNames, profileName, splitName } from './accountName';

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

  it('splits a full name at its first space, the rest as Last', () => {
    expect(splitName('Ada Lovelace')).toEqual(named('Ada', 'Lovelace'));
    expect(splitName(' Ludwig  van   Beethoven ')).toEqual(named('Ludwig', 'van Beethoven'));
    // One word, or a name written without spaces, is all First.
    expect(splitName('Jason')).toEqual(named('Jason', ''));
    expect(splitName('田沐昕')).toEqual(named('田沐昕', ''));
    expect(splitName('  ')).toEqual(named('', ''));
    expect(splitName(null)).toEqual(named('', ''));
  });

  it('cuts each part to the longest name the server keeps', () => {
    const long = 'a'.repeat(120);
    expect(splitName(`${long} ${long}`)).toEqual(named('a'.repeat(100), 'a'.repeat(100)));
    // A cut that ends on a space leaves none behind.
    expect(splitName(`Ada ${'b'.repeat(99)} c`)).toEqual(named('Ada', 'b'.repeat(99)));
  });

  it('starts the profile form from the saved names, else from the sign-up name', () => {
    expect(formNames(named('', ''), 'Ada Lovelace')).toEqual(named('Ada', 'Lovelace'));
    expect(formNames(named(' ', ''), undefined)).toEqual(named('', ''));
    // A saved name, even only a Last one, is kept as saved.
    expect(formNames(named('Ada', 'Lovelace'), 'Jason Lee')).toEqual(named('Ada', 'Lovelace'));
    expect(formNames(named('', 'Lovelace'), 'Jason Lee')).toEqual(named('', 'Lovelace'));
  });
});
