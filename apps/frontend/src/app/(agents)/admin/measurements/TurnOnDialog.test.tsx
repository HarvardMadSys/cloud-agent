// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, onTestFinished, vi } from 'vitest';

vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin-1' } } }),
}));
vi.mock('@/lib/api/admin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(() => new Promise(() => {})),
}));

import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { getAgentRunnerHosts } from '@/lib/api/admin';
import { getComputeServers } from '@/lib/api/compute';
import { serversNamed } from '@/test/compute';
import { control } from '@/test/measurements';
import { runnerHost } from '@/test/runnerHost';
import { runnerPool } from '@/test/runnerPool';
import { TurnOnDialog } from './TurnOnDialog';

const quiet = {
  busy: false,
  refused: null,
  onEdit: () => {},
  onClose: () => {},
  onDenied: () => {},
};
const server = () => screen.getByRole('combobox', { name: 'Server' });

afterEach(cleanup);

it('does not offer to measure startups, also where the control plane still does', () => {
  const selectable = {
    sandbox_startup: ['attempt.startup'],
    terminal_open: ['terminal.open'],
    file_access: ['files.list', 'files.open'],
  };
  const onTurnOn = vi.fn();
  render(
    <TurnOnDialog
      control={control({ operations: { selectable, all: Object.values(selectable).flat() } })}
      {...quiet}
      onTurnOn={onTurnOn}
    />,
  );
  expect(screen.getAllByRole('checkbox')).toHaveLength(2);
  expect(screen.queryByText(/startup/i)).toBeNull();
  chooseOption(server(), 'All servers');
  fireEvent.click(screen.getByRole('button', { name: 'Turn on' }));
  expect(onTurnOn).toHaveBeenCalledWith({
    operations: ['terminal.open', 'files.list', 'files.open'],
    host: null,
  });
});

it('offers a server held from new turns while it answers, and no silent one', async () => {
  const at = (seconds: number) =>
    new Date(Date.UTC(2026, 11, 21, 12) + seconds * 1000).toISOString();
  const held = (host: string, heard: number) =>
    runnerHost({ host, status: 'draining', last_heartbeat_at: at(heard) });
  vi.mocked(getAgentRunnerHosts).mockResolvedValue(
    runnerPool({ hosts: [held('answers', -5), held('silent', -600)], observed_at: at(0) }),
  );
  render(<TurnOnDialog control={control()} {...quiet} onTurnOn={() => {}} />);
  await waitFor(() => expect(optionNames(server())).toContain('answers'));
  expect(optionNames(server())).not.toContain('silent');
});

it('offers each server by the name that the Servers page has for it', async () => {
  vi.mocked(getAgentRunnerHosts).mockResolvedValue(
    runnerPool({ hosts: [runnerHost({ host: 'runner-a' })] }),
  );
  vi.mocked(getComputeServers).mockResolvedValue(serversNamed({ 'runner-a': 'oak' }));
  onTestFinished(() => void vi.mocked(getComputeServers).mockReset());
  render(<TurnOnDialog control={control()} {...quiet} onTurnOn={() => {}} />);
  await act(async () => {});
  expect(optionNames(server())).toEqual(['Choose a server…', 'All servers', 'oak']);
});
