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
  ['?from=mail#capacity', '/admin/servers?from=mail#capacity'],
  ['?server=alloc%201', '/admin/servers/alloc%201'],
  ['?server=alloc%201&from=mail#capacity', '/admin/servers/alloc%201?from=mail#capacity'],
  ['?from=mail#server=alloc%201', '/admin/servers/alloc%201?from=mail'],
  ['?server=', '/admin/servers?server='],
])('sends the old address with %j to its new address', (rest, address) => {
  window.history.replaceState(null, '', `/admin/hosts${rest}`);
  render(<AdminHostsPage />);
  expect(replace).toHaveBeenCalledExactlyOnceWith(address);
});
