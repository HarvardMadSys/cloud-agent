// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import type { ComputeConnection } from '@/lib/api/compute';
import { connectionFields } from '@/test/compute';

import SshKeyFacts from './SshKeyFacts';

const key = (name: string): ComputeConnection => ({
  ...connectionFields,
  id: name,
  name,
  provider_id: 'existing_ssh',
  configuration: { public_key: `ssh-ed25519 ${name}` },
  status: 'verified',
  masked_summary: '',
  revision: 1,
  blocked_reasons: [],
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('takes the failed copy away with the key it is about', async () => {
  const writeText = vi.fn().mockRejectedValue(new Error('refused'));
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
  const { rerender } = render(<SshKeyFacts connection={key('one')} />);
  fireEvent.click(screen.getByRole('button', { name: 'Copy the public key of one' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not copy.');

  rerender(<SshKeyFacts connection={key('two')} />);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});
