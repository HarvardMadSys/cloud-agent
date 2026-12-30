// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { saveComputeDeploymentProfile } from '@/lib/api/compute';

import NewSetupPage from './page';

const router = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => router, useSearchParams: () => null }));
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: () => new Promise(() => {}),
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  saveComputeDeploymentProfile: vi.fn(),
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('saves a setup made by hand, keeps it with a refusal, and goes back to the setups', async () => {
  vi.mocked(saveComputeDeploymentProfile)
    .mockRejectedValueOnce(new Error('The bundle holds another revision.'))
    .mockResolvedValueOnce({} as never);
  render(<NewSetupPage />);
  for (const [label, value] of [
    ['Name', 'Primary Kata host'],
    ['ID', 'primary-kata'],
    ['Release revision', 'a'.repeat(40)],
    ['Host environment', 'SANDBOX=kata'],
    ['MCP private key', 'mcp key'],
    ['MCP verified hosts', 'mcp hosts'],
    ['Control private key', 'control key'],
    ['Control verified hosts', 'control hosts'],
  ])
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  const save = screen.getByRole('button', { name: 'Save setup' });
  // Without its bundle nothing is sent.
  fireEvent.click(save);
  expect(saveComputeDeploymentProfile).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('Release bundle'), {
    target: { files: [new File(['bundle'], 'release.tar.gz')] },
  });
  fireEvent.submit(save.closest('form')!);
  expect(await screen.findByRole('alert')).toHaveTextContent('The bundle holds another revision.');
  expect(screen.getByLabelText('MCP private key')).toHaveValue('mcp key');
  fireEvent.submit(save.closest('form')!);
  await waitFor(() => expect(router.push).toHaveBeenCalledWith('/admin/settings/servers/setup'));
  expect(saveComputeDeploymentProfile).toHaveBeenLastCalledWith({
    id: 'primary-kata',
    label: 'Primary Kata host',
    deployment_sha: 'a'.repeat(40),
    deploy_root: '/opt/cloud-agent',
    environment: 'SANDBOX=kata',
    files: {
      '.compute-secrets/mcp.key': 'mcp key',
      '.compute-secrets/mcp.known_hosts': 'mcp hosts',
      '.compute-secrets/control.key': 'control key',
      '.compute-secrets/control.known_hosts': 'control hosts',
    },
    source_bundle_base64: btoa('bundle'),
    install_prerequisites: true,
    timeout_seconds: 3600,
  });
});
