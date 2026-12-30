// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { ComputeConnection } from '@/lib/api/compute';
import { connectionFields } from '@/test/compute';

import { timeTitle } from '../shared';
import { OneSshKeyNote } from './OneSshKey';
import SshKeyName from './SshKeyName';

afterEach(cleanup);

const added = new Date(Date.now() - 2 * 3_600_000).toISOString();

function key(over: Partial<ComputeConnection> = {}): ComputeConnection {
  return {
    ...connectionFields,
    id: 'node-key',
    name: 'Node key',
    provider_id: 'existing_ssh',
    configuration: {},
    status: 'verified',
    masked_summary: 'SSH private key configured',
    revision: 2,
    blocked_reasons: [],
    public_key_fingerprint: 'SHA256:nodeKey',
    created_at: added,
    added_by: null,
    ...over,
  };
}

describe('a named SSH key', () => {
  it('says its fingerprint and when it was added, exactly and in UTC on hover', () => {
    const { container } = render(<SshKeyName sshKey={key()} />);

    expect(container).toHaveTextContent(/^Node keySHA256:nodeKeyAdded 2h ago$/);
    const time = screen.getByText('2h ago');
    expect(time).toHaveAttribute('dateTime', added);
    // The exact local time, and the same instant in UTC below it.
    expect(time).toHaveAttribute('title', timeTitle(added));
    expect(time.getAttribute('title')).toMatch(/\n.* UTC$/);
  });

  it('names who added it as the Audit log does', () => {
    const { container, rerender } = render(
      <SshKeyName
        sshKey={key({
          added_by: {
            actor_id: 'admin-token',
            actor_type: 'break_glass',
            actor_account_id: null,
            actor_label: null,
            actor_deleted: false,
            actor_erased: false,
          },
        })}
      />,
    );
    expect(container).toHaveTextContent('Added 2h ago by Shared recovery token');
    expect(screen.getByText('Shared recovery token')).toHaveAttribute(
      'title',
      'The deployment’s ADMIN_TOKEN, which belongs to no person',
    );

    rerender(
      <SshKeyName
        sshKey={key({
          added_by: {
            actor_id: 'admin:01KQ7GRACE0000000000000000',
            actor_type: 'admin',
            actor_account_id: '01KQ7GRACE0000000000000000',
            actor_label: 'grace',
            actor_deleted: true,
            actor_erased: false,
          },
        })}
      />,
    );
    // The name it had, the end of its id, and that it is closed; the full id is in its card.
    expect(container).toHaveTextContent('Added 2h ago by grace …000000 Closed');

    // An erased account keeps the closed state; it reads as erased.
    rerender(
      <SshKeyName
        sshKey={key({
          added_by: {
            actor_id: 'admin:01KQ7GRACE0000000000000000',
            actor_type: 'admin',
            actor_account_id: '01KQ7GRACE0000000000000000',
            actor_label: 'grace',
            actor_deleted: true,
            actor_erased: true,
          },
        })}
      />,
    );
    expect(container).toHaveTextContent('Added 2h ago by grace …000000 Erased');
  });

  it('says what is missing instead of a fingerprint, and nothing it does not know', () => {
    const { container } = render(
      <SshKeyName sshKey={key({ public_key_fingerprint: null, created_at: null })} />,
    );

    // Saved before its public half was kept, and from before the time was sent.
    expect(container).toHaveTextContent(
      /^Node keyNo fingerprint yet: Check reads it from the private key\.$/,
    );
  });

  it('is how the autoscaling form names the key every server signs in with', () => {
    const { container } = render(<OneSshKeyNote sshKey={key()} />);

    expect(container).toHaveTextContent(
      'SSH keyNode keySHA256:nodeKeyAdded 2h agoChange it in Settings → Servers',
    );
    expect(screen.getByRole('link')).toHaveAttribute(
      'href',
      '/admin/settings/servers#compute-setting-ssh-key',
    );
  });
});
