import { expect, it } from 'vitest';

import AdminIndexPage from './page';

it('opens Users, where the Admin link goes, for the bare /admin address', () => {
  let digest: string | undefined;
  try {
    AdminIndexPage();
  } catch (error) {
    digest = (error as { digest?: string }).digest;
  }
  expect(digest).toContain(';/admin/users;');
});
