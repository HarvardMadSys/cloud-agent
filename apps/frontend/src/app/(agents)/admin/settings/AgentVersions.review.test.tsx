// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentRunnerHost } from '@/lib/api/admin';
import type { RuntimeUpgradeItem } from '@/lib/api/adminRuntimeUpgrades';
import { chooseOption } from '@/components/ui/__tests__/select';
import { applyChanges } from '@/test/reviewedSettings';

import type { NamedHost } from '../hosts/HostSettings';
import AgentVersions from './AgentVersions';

const SERVERS: NamedHost[] = [
  {
    name: 'runner-a',
    host: {
      host: 'runner-a',
      runtime_versions: { codex: '0.145.0' },
      runtime_versions_available: { codex: ['0.145.0', '0.150.0'] },
    } as unknown as AgentRunnerHost,
  },
];

const saved = () => vi.fn(async () => ({ saved: true }));

afterEach(cleanup);

describe('a version change', () => {
  it('shows the version new sandboxes use now and the one they would use, before saving it', async () => {
    const onChange = saved();
    render(
      <AgentVersions
        menu={[['codex', ['0.145.0', '0.150.0']]]}
        servers={SERVERS}
        selected={{}}
        busy={false}
        onChange={onChange}
      />,
    );
    const menu = screen.getByLabelText('Codex');
    const button = screen.getByRole('button', { name: 'Review change' });
    expect(button).toBeDisabled();
    chooseOption(menu, '0.150.0');
    fireEvent.click(button);

    const review = screen.getByRole('dialog', { name: 'Review changes' });
    expect(review).toHaveTextContent(
      /CodexCurrent valueServer default \(0.145.0\)New value0.150.0/,
    );
    expect(onChange).not.toHaveBeenCalled();
    // Back to editing keeps the choice.
    fireEvent.click(within(review).getByRole('button', { name: 'Back to editing' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(menu).toHaveTextContent('0.150.0');

    fireEvent.click(button);
    applyChanges();
    expect(onChange).toHaveBeenCalledWith('codex', '0.150.0');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('reviews a roll back to the version new chats used before', async () => {
    const onRollback = saved();
    const updated: RuntimeUpgradeItem = {
      runtime: 'codex',
      current_version: '0.150.0',
      default_version: '0.145.0',
      latest_version: '0.150.0',
      latest_error: null,
      update_available: false,
      upgrade: {
        version: '0.150.0',
        state: 'updated',
        progress: 100,
        error: null,
        previous_version: '0.145.0',
        requested_at: '2026-12-01T00:00:00Z',
        activated_at: '2026-12-01T00:05:00Z',
        kind: 'update',
      },
    };
    render(
      <AgentVersions
        menu={[['codex', ['0.145.0', '0.150.0']]]}
        servers={SERVERS}
        selected={{ codex: '0.150.0' }}
        busy={false}
        onChange={saved()}
        updates={[updated]}
        onRollback={onRollback}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Roll back to 0.145.0' }));
    const review = screen.getByRole('dialog', { name: 'Review changes' });
    expect(review).toHaveTextContent(/CodexCurrent value0.150.0New value0.145.0/);
    expect(onRollback).not.toHaveBeenCalled();
    applyChanges(review);
    expect(onRollback).toHaveBeenCalledWith('codex', '0.145.0');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });
});
