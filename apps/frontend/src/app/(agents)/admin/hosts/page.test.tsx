// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

const replace = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({ useRouter: () => ({ replace }) }));

import AdminHostsPage from './page';

afterEach(() => {
  cleanup();
  replace.mockClear();
});

it.each([
  ['', '/admin/servers'],
  ['?server=alloc%201&from=mail', '/admin/servers?server=alloc%201&from=mail'],
  ['?from=mail#capacity', '/admin/servers?from=mail#capacity'],
])('sends the old address with %j to the Servers page', (rest, address) => {
  window.history.replaceState(null, '', `/admin/hosts${rest}`);
  render(<AdminHostsPage />);
  expect(replace).toHaveBeenCalledExactlyOnceWith(address);
});
