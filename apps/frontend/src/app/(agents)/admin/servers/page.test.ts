import { expect, it } from 'vitest';

import AdminServersPage from './page';

it('opens the Servers section, at /admin/hosts, for the /admin/servers address', () => {
  let digest: string | undefined;
  try {
    AdminServersPage();
  } catch (error) {
    digest = (error as { digest?: string }).digest;
  }
  expect(digest).toContain(';/admin/hosts;');
});
