import { beforeAll, describe, expect, it } from 'vitest';

import { loadDictionary, translate, type Translator } from '@/lib/i18n/translate';
import {
  describeMcpAuthorizationFailure,
  describeProviderAuthorizationFailure,
} from './authorizationOutcome';

const en: Translator = (key, vars) => translate('en', key, vars);
const zh: Translator = (key, vars) => translate('zh-CN', key, vars);

beforeAll(() => loadDictionary('zh-CN'));

// Both return pages are reached by links anyone can write, so what they say
// has to be chosen by the outcome a redirect names, not copied out of it.

describe('describeMcpAuthorizationFailure', () => {
  it('shows the callback’s own reasons as they are', () => {
    for (const reason of [
      'GitHub sign-in was cancelled. You can try again.',
      'missing state or code',
      'this authorization expired, was already used, or was started by another account',
      'the connection changed during authorization',
    ]) {
      expect(describeMcpAuthorizationFailure(reason)).toBe(reason);
    }
  });

  it('words an authorization server’s error code itself', () => {
    expect(describeMcpAuthorizationFailure('access_denied')).toBe(
      'Sign-in did not complete: access was cancelled or denied (access_denied). Try again.',
    );
  });

  it('falls back to fixed text when there is no reason', () => {
    expect(describeMcpAuthorizationFailure(null)).toBe('Sign-in did not complete. Try again.');
    expect(describeMcpAuthorizationFailure('  ')).toBe('Sign-in did not complete. Try again.');
  });

  it('quotes anything else as unverified detail after the app’s own words', () => {
    expect(describeMcpAuthorizationFailure('the token endpoint answered 400')).toBe(
      'Sign-in did not complete. Try again. ' +
        'Unverified detail from the redirect: “the token endpoint answered 400”',
    );
  });

  it('shortens the detail and strips what could disguise it', () => {
    const spoof = `Your account is locked.\n‮evil‬ ${'Call support now. '.repeat(20)}`;
    const described = describeMcpAuthorizationFailure(spoof);
    const quoted = /“(.*)”$/.exec(described)?.[1] ?? '';

    expect(described.startsWith('Sign-in did not complete. Try again. ')).toBe(true);
    expect(Array.from(quoted)).toHaveLength(120);
    expect(quoted.endsWith('…')).toBe(true);
    expect(quoted).not.toMatch(/[\n‮‬]/);
  });

  it('adds no empty quotation when nothing printable is left', () => {
    expect(describeMcpAuthorizationFailure('\u202E\u202C')).toBe(
      'Sign-in did not complete. Try again.',
    );
  });

  it('does not treat an inherited property name as a known code', () => {
    expect(describeMcpAuthorizationFailure('constructor')).toContain('Unverified detail');
  });
});

describe('describeProviderAuthorizationFailure', () => {
  it('words a known error code and ignores the free-text description', () => {
    expect(
      describeProviderAuthorizationFailure(
        en,
        'GitHub',
        'access_denied',
        'Your GitHub account was suspended. Visit evil.example to restore it.',
      ),
    ).toBe('Access was cancelled or denied (access_denied).');
  });

  it('quotes an unknown provider error as unverified detail', () => {
    expect(describeProviderAuthorizationFailure(en, 'GitLab', 'odd_error', null)).toBe(
      'GitLab did not complete the authorization. ' +
        'Unverified detail from the redirect: “odd_error”',
    );
    expect(describeProviderAuthorizationFailure(en, 'GitHub', null, 'Something went wrong')).toBe(
      'GitHub did not complete the authorization. ' +
        'Unverified detail from the redirect: “Something went wrong”',
    );
  });

  it('says a known error code in the reader’s language', () => {
    expect(describeProviderAuthorizationFailure(zh, 'GitHub', 'access_denied', 'Call us')).toBe(
      '授权已被取消或拒绝（access_denied）。',
    );
    expect(describeProviderAuthorizationFailure(zh, 'GitHub', 'redirect_uri_mismatch', null)).toBe(
      '应用登记的回调地址与本站不符（redirect_uri_mismatch）。',
    );
  });

  it('labels an unknown error as unverified in the reader’s language, quoting it as sent', () => {
    expect(describeProviderAuthorizationFailure(zh, 'GitLab', 'odd_error', null)).toBe(
      'GitLab 未完成授权。来自重定向的未经核实的说明：“odd_error”',
    );
    // Shortened and flattened as in English; a placeholder in it stays text.
    const described = describeProviderAuthorizationFailure(
      zh,
      'GitHub',
      null,
      `{summary}\u202E${'x'.repeat(200)}`,
    );
    expect(described).toMatch(/^GitHub 未完成授权。来自重定向的未经核实的说明：“\{summary\} x+…”$/);
    expect(Array.from(described.split('“')[1]!)).toHaveLength(121);
  });

  it('says only that the provider did not finish when the link carries nothing', () => {
    expect(describeProviderAuthorizationFailure(zh, 'GitLab', ' ', '\u200B')).toBe(
      'GitLab 未完成授权。',
    );
  });
});
