// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentRunnerHost } from '@/lib/api/admin';
import type { RuntimeUpgradeItem } from '@/lib/api/adminRuntimeUpgrades';
import { openSelect } from '@/components/ui/__tests__/select';
import AgentVersions from './AgentVersions';
import type { NamedHost } from '../hosts/HostSettings';

const MUSE = '1.4.25-R9361.1';
const PINNED = { muse: { runtime: 'muse', versions: [MUSE], deprecated: null, error: null } };

/** A server whose image holds Codex, and whatever else it has downloaded. */
function server(name: string, downloaded: Record<string, string[]> = {}): NamedHost {
  return {
    name,
    host: {
      host: name,
      runtime_versions: { codex: '0.145.0' },
      runtime_versions_available: { codex: ['0.145.0'], ...downloaded },
    } as unknown as AgentRunnerHost,
  };
}

function muse(changes: Partial<RuntimeUpgradeItem> = {}): RuntimeUpgradeItem {
  return {
    runtime: 'muse',
    current_version: null,
    default_version: null,
    latest_version: MUSE,
    latest_error: null,
    update_available: true,
    upgrade: null,
    source: 'release',
    publisher: 'Meta',
    ...changes,
  };
}

function groupNames(menu: HTMLElement): (string | null | undefined)[] {
  return within(openSelect(menu))
    .getAllByRole('group')
    .map((group) => document.getElementById(group.getAttribute('aria-labelledby')!)?.textContent);
}

afterEach(cleanup);

describe('a vendor release no image carries', () => {
  it('is offered for install before any server holds it, after a review', async () => {
    const onUpdate = vi.fn().mockResolvedValue({ saved: true });
    render(
      <AgentVersions
        menu={[['codex', ['0.145.0']]]}
        servers={[server('runner-a')]}
        selected={{}}
        busy={false}
        onChange={vi.fn()}
        updates={[muse()]}
        onUpdate={onUpdate}
        releases={PINNED}
      />,
    );

    const menu = screen.getByLabelText('Muse Code');
    // No image default to fall back on: without a version it does not run.
    expect(menu).toHaveTextContent('Not installed');
    expect(groupNames(menu)).toEqual(['Download from Meta']);
    fireEvent.click(screen.getByRole('button', { name: `Install ${MUSE}` }));
    const dialog = screen.getByRole('dialog', { name: 'Review changes' });
    expect(dialog).toHaveTextContent(/Muse CodeCurrent valueNot installedNew value1.4.25-R9361.1/);
    expect(onUpdate).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Apply changes' }));
    expect(onUpdate).toHaveBeenCalledWith('muse', MUSE);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    // No server holds it, so the servers' inventory has no row for it.
    expect(screen.queryByRole('cell', { name: 'Muse Code' })).not.toBeInTheDocument();
  });

  it('names the servers that cannot run it yet once it is installed', () => {
    render(
      <AgentVersions
        menu={[
          ['codex', ['0.145.0']],
          ['muse', [MUSE]],
        ]}
        servers={[server('runner-a', { muse: [MUSE] }), server('runner-b')]}
        selected={{ muse: MUSE }}
        busy={false}
        onChange={vi.fn()}
        updates={[muse({ current_version: MUSE, update_available: false })]}
        releases={PINNED}
      />,
    );

    expect(
      screen.getByText('Not yet on runner-b: new chats there cannot run it until it downloads.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Install/ })).not.toBeInTheDocument();
    // Its image default is none, which is not a server failing to report one.
    const row = screen
      .getAllByRole('row')
      .find(
        (candidate) =>
          within(candidate).queryByText('runner-a') && within(candidate).queryByText('Muse Code'),
      )!;
    expect(
      within(row)
        .getAllByRole('cell')
        .map((cell) => cell.textContent),
    ).toEqual(['Muse Code', 'None', MUSE]);
  });

  it('says new chats cannot run a saved version no server holds', () => {
    render(
      <AgentVersions
        menu={[['codex', ['0.145.0']]]}
        servers={[server('runner-b')]}
        selected={{ muse: MUSE }}
        busy={false}
        onChange={vi.fn()}
        updates={[muse({ current_version: MUSE, update_available: false })]}
        releases={PINNED}
      />,
    );

    expect(
      screen.getByText(
        'No server holds the saved version. New chats cannot run it until it downloads again.',
      ),
    ).toBeInTheDocument();
  });
});
