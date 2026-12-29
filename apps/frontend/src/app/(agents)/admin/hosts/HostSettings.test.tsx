// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { HostSettingDefinition } from '@/lib/api/admin';

import { ServerDefaultsNote, ServerSettingsPanel } from './HostSettings';
import { expectWaiting, press } from '@/test/heldRequest';
import { runnerHost } from '@/test/runnerHost';

afterEach(cleanup);

function definition(key: string, label = key): HostSettingDefinition {
  return {
    key,
    label,
    env: key.toUpperCase(),
    description: `Description of ${label}.`,
    unit: 'count',
    default: 8,
    minimum: 1,
    maximum: 128,
    scope: 'runner',
    guide: '',
  };
}

const definitions = [
  definition('sandbox_cpu_millicores'),
  definition('sandbox_memory_mib'),
  definition('sandbox_disk_mib'),
  definition('agent_timeout_s'),
  definition('source_import_max_mib'),
  definition('chat_idle_timeout_s'),
  definition('shared_resident_capacity'),
  definition('terminal_buffer_max_events'),
  definition('workspace_command_output_max_mib'),
  definition('storage_min_available_mib'),
  definition('lease_ttl_s'),
  definition('future_setting'),
];
const terminalLifetime: HostSettingDefinition = {
  ...definition('terminal_hard_ttl_s', 'Close any terminal after'),
  unit: 'seconds',
  default: 28800,
  minimum: 60,
  maximum: 86400,
  scope: 'sandbox_manager',
};

const host = runnerHost({
  settings_desired: { terminal_hard_ttl_s: 28800 },
  settings_applied: { terminal_hard_ttl_s: 28800 },
});

describe("one server's sandbox settings", () => {
  it('shows every setting of one server without a collapsed section', () => {
    render(
      <ServerSettingsPanel
        name="runner-a"
        host={host}
        definitions={definitions}
        globalValues={{}}
        busy={false}
        onChange={vi.fn()}
      />,
    );

    for (const setting of definitions) {
      expect(screen.getByLabelText(`${setting.label} for runner-a`)).toBeVisible();
    }
    expect(screen.getByRole('heading', { name: 'Turn handoff' })).toBeVisible();
    expect(document.querySelector('details')).toBeNull();
  });

  it('preserves a server draft and its unit when polling rerenders', () => {
    const onChange = vi.fn();
    const view = (secondsSinceSeen: number) => (
      <ServerSettingsPanel
        name="runner-a"
        host={{ ...host, seconds_since_seen: secondsSinceSeen }}
        definitions={[terminalLifetime]}
        globalValues={{}}
        busy={false}
        onChange={onChange}
      />
    );
    const { rerender } = render(view(1));
    const label = 'Close any terminal after for runner-a';

    expect(screen.getByLabelText(label)).toBeVisible();
    fireEvent.change(screen.getByLabelText(label), { target: { value: '2' } });
    expect(screen.getByLabelText(`${label} unit`)).toHaveTextContent('h');
    expect(screen.getByText('Open terminals older than 2 h will close.')).toBeVisible();
    rerender(view(2));

    const amount = screen.getByLabelText(label);
    expect(amount).toBeVisible();
    expect(amount).toHaveValue(2);
    expect(screen.getByLabelText(`${label} unit`)).toHaveTextContent('h');
    fireEvent.submit(amount.closest('form')!);
    expect(onChange).toHaveBeenCalledWith('terminal_hard_ttl_s', 7200);
  });

  it('keeps what a value was refused for through a press while another change is sent', () => {
    const onChange = vi.fn();
    const view = (busy: boolean) => (
      <ServerSettingsPanel
        name="runner-a"
        host={host}
        definitions={[terminalLifetime]}
        globalValues={{}}
        busy={busy}
        onChange={onChange}
      />
    );
    const { rerender } = render(view(false));
    fireEvent.change(screen.getByLabelText('Close any terminal after for runner-a'), {
      target: { value: '0' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    const refusal = screen.getByRole('alert').textContent;
    rerender(view(true));
    const clear = screen.getByRole('button', { name: 'Use default' });
    press(clear);
    expectWaiting(clear);
    expect(screen.getByRole('alert')).toHaveTextContent(refusal!);
    expect(onChange).not.toHaveBeenCalled();
    rerender(view(false));
    fireEvent.click(clear);
    expect(onChange).toHaveBeenCalledWith('terminal_hard_ttl_s', null);
  });
});

describe('ServerDefaultsNote', () => {
  it('links to each Settings tab whose values every server shares', () => {
    render(<ServerDefaultsNote />);
    for (const [name, tab] of [
      ['sandbox defaults', 'sandbox'],
      ['agent versions', 'versions'],
      ['compute setup', 'compute'],
    ]) {
      expect(screen.getByRole('link', { name })).toHaveAttribute(
        'href',
        `/admin/settings?tab=${tab}`,
      );
    }
  });
});
