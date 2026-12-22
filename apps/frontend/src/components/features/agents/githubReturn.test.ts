// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';

import { peekComposerDraft, rememberReturn, takeReturnPath } from './githubReturn';

const DRAFT = {
  task: 'Fix the flaky test',
  repo: 'o/n',
  runtime: 'claude-code',
  chosenModel: '',
  chosenModelConnectionId: '',
};

afterEach(() => sessionStorage.clear());

describe('the path a trip to GitHub comes back to', () => {
  it.each(['/', '/?repo=a%2Fb', '/settings/models?connected=1', '/athr_1'])(
    'comes back to %s once',
    (path) => {
      rememberReturn(path, DRAFT, 'alice');

      expect(takeReturnPath()).toBe(path);
      expect(takeReturnPath()).toBeNull();
      expect(peekComposerDraft('alice')).toEqual(DRAFT);
    },
  );

  // The router reads a backslash as a slash and drops a tab or newline, so each of these names
  // another host.
  const elsewhere = ['/\\evil.example', '/\t/evil.example', '/\n/evil.example', '//evil.example'];

  it.each(elsewhere)('leaves the app for %j', (path) => {
    expect(new URL(path, 'https://agents.example/').host).toBe('evil.example');
  });

  it.each([...elsewhere, '/\u0000x', 'https://evil.example', 'evil.example', ''])(
    'notes nothing for %j',
    (path) => {
      rememberReturn(path, DRAFT, 'alice');

      expect(sessionStorage.length).toBe(0);
      expect(takeReturnPath()).toBeNull();
    },
  );

  it.each(elsewhere)('does not come back to %j found in storage', (path) => {
    sessionStorage.setItem(
      'agents.github.return',
      JSON.stringify({ value: path, savedAt: Date.now() }),
    );

    expect(takeReturnPath()).toBeNull();
    // Taken all the same, so a later callback does not find it either.
    expect(sessionStorage.getItem('agents.github.return')).toBeNull();
  });
});
