// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import FormerSignUpRulesPage from './page';

const replace = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({ useRouter: () => ({ replace }) }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  window.history.replaceState(null, '', '/');
});

const SETTING = '#accounts.signup_domains';

it.each([
  ['/admin/users/policy', `/admin/settings/sign-in${SETTING}`],
  ['/admin/users/policy#signup-domains', `/admin/settings/sign-in${SETTING}`],
  ['/admin/users/policy?from=mail', `/admin/settings/sign-in?from=mail${SETTING}`],
  ['/admin/users/policy#signin-records', '/admin/security#sign-in-records'],
])('leads from %s to %s', (from, to) => {
  window.history.replaceState(null, '', from);
  render(<FormerSignUpRulesPage />);
  expect(replace.mock.calls).toEqual([[to]]);
});
