// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { adminSandboxHref, adminUserHref } from './adminLinks';
import { serverChoices, serverName, ServerName, serverTitle } from './serverName';

afterEach(cleanup);

describe('server names', () => {
  it('names a host by the server it reported, else by its ID, as the Servers page does', () => {
    expect(serverName('runner-host-a', 'rack-a-03')).toBe('rack-a-03');
    expect(serverName('runner-host-a', '  rack-a-03 ')).toBe('rack-a-03');
    for (const reported of [undefined, null, '', '   ', 42, { name: 'x' }]) {
      expect(serverName('runner-host-a', reported)).toBe('runner-host-a');
    }
  });

  it('puts the host IDs a name stands for on hover, and nothing twice', () => {
    expect(serverTitle(['rack-a-03'], ['runner-host-a'])).toBe('rack-a-03 · host ID runner-host-a');
    expect(serverTitle(['box-a', 'box-b'], ['runner-a', 'runner-b'])).toBe(
      'box-a, box-b · host IDs runner-a, runner-b',
    );
    expect(serverTitle(['runner-host-a'], ['runner-host-a'])).toBe('runner-host-a');
  });

  it('offers each host once, by name, and tells hosts on one server apart by ID', () => {
    expect(
      serverChoices(
        [
          { host: 'gpu-kata', physical_host: 'gpu-box' },
          { host: 'gpu-runc', physical_host: 'gpu-box' },
          { host: 'gpu-kata', physical_host: 'gpu-box' },
          { host: 'cpu-1', physical_host: 'atlas' },
          { host: 'lonely', physical_host: null },
        ],
        'removed-host',
      ),
    ).toEqual([
      { value: 'cpu-1', label: 'atlas' },
      { value: 'gpu-kata', label: 'gpu-box · gpu-kata' },
      { value: 'gpu-runc', label: 'gpu-box · gpu-runc' },
      { value: 'lonely', label: 'lonely' },
      // A chosen host no longer listed stays a choice, under its ID.
      { value: 'removed-host', label: 'removed-host' },
    ]);
  });

  it('shows one server by name, linking to the Servers page when asked', () => {
    render(
      <>
        <ServerName host="runner-host-a" reported="rack-a-03" />
        <ServerName host="runner-host-b" reported={null} link />
      </>,
    );
    expect(screen.getByText('rack-a-03')).toHaveAttribute(
      'title',
      'rack-a-03 · host ID runner-host-a',
    );
    expect(screen.getByText('rack-a-03').closest('a')).toBeNull();
    const link = screen.getByRole('link', { name: 'runner-host-b' });
    expect(link).toHaveAttribute('href', '/admin/hosts');
    expect(link).toHaveAttribute('title', 'runner-host-b');
  });
});

describe('admin links', () => {
  it('finds a person on People by account ID, and opens a sandbox by its ID', () => {
    expect(adminUserHref('acct 1/2')).toBe('/admin/users?q=acct%201%2F2');
    expect(adminSandboxHref('sandbox/1')).toBe('/admin/sandboxes/sandbox%2F1');
  });
});
