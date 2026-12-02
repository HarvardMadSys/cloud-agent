// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentAdminSettings,
  setAgentAdminSettings,
  type AgentAdminSettings,
} from '@/lib/api/adminSettings';
import { APIError } from '@/lib/utils/errors';

import ApplicationSettings from './ApplicationSettings';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));

const read = vi.mocked(getAgentAdminSettings);
const write = vi.mocked(setAgentAdminSettings);
const REFUSED = 'Invalid value for Product name (title). Use at most 20 characters.';

/** Two settings of one group, Site, so a refusal of one meets a reset of the other. */
function snapshot(values: AgentAdminSettings['values'] = {}, revision = 1): AgentAdminSettings {
  return {
    revision,
    definitions: [
      {
        key: 'title',
        label: 'Product name',
        description: 'Name shown in the app.',
        category: 'Site',
        kind: 'string',
        default: 'Cloud Agent',
        secret: false,
      },
      {
        key: 'runtime',
        label: 'Default runtime',
        description: 'Runtime offered first.',
        category: 'Site',
        kind: 'string',
        default: 'codex',
        choices: ['codex', 'claude-code'],
        secret: false,
      },
    ],
    values: { title: 'Cloud Agent', runtime: 'claude-code', ...values },
    secret_configured: {},
    bootstrap: [],
  };
}

function openReset(label: string): HTMLElement {
  fireEvent.click(screen.getByLabelText(`More actions for ${label}`));
  fireEvent.click(screen.getByRole('menuitem', { name: `Restore default for ${label}` }));
  return screen.getByRole('dialog', { name: 'Restore default value?' });
}

async function restoreDefault(label: string): Promise<HTMLElement> {
  const dialog = openReset(label);
  await act(async () => {
    fireEvent.click(within(dialog).getByRole('button', { name: 'Restore default' }));
  });
  return dialog;
}

/** Have the server refuse a save of Product name, naming it; returns its input. */
async function refuseProductName(): Promise<HTMLElement> {
  write.mockRejectedValueOnce(new APIError('invalid_setting', REFUSED, 422, { setting: 'title' }));
  await screen.findByLabelText('Product name');
  fireEvent.click(screen.getByRole('button', { name: 'Edit Site settings' }));
  const field = screen.getByLabelText('Product name');
  fireEvent.change(field, { target: { value: 'status page please' } });
  fireEvent.click(screen.getByRole('button', { name: 'Review Site changes' }));
  const review = screen.getByRole('dialog', { name: 'Review changes' });
  await act(async () => {
    fireEvent.click(within(review).getByRole('button', { name: 'Apply changes' }));
  });
  expect(within(review).getByRole('alert')).toHaveTextContent(REFUSED);
  fireEvent.click(within(review).getByRole('button', { name: 'Back to editing' }));
  expect(field).toHaveAttribute('aria-invalid', 'true');
  return field;
}

beforeEach(() => {
  read.mockReset().mockResolvedValue(snapshot());
  write.mockReset();
});

afterEach(() => {
  cleanup();
});

describe('a refused save of an application setting', () => {
  it("stays at its field through another field's reset, cancelled or restored", async () => {
    render(<ApplicationSettings />);
    const field = await refuseProductName();

    const reset = openReset('Default runtime');
    expect(within(reset).queryByRole('alert')).not.toBeInTheDocument();
    fireEvent.click(within(reset).getByRole('button', { name: 'Cancel' }));
    expect(screen.getByLabelText('More actions for Default runtime')).toHaveFocus();
    expect(field).toHaveAttribute('aria-invalid', 'true');
    expect(field).toHaveAccessibleDescription(expect.stringContaining(REFUSED));

    // Restoring it saves only that field, which leaves the refused draft unanswered.
    write.mockResolvedValueOnce(snapshot({ runtime: 'codex' }, 2));
    await restoreDefault('Default runtime');
    expect(write).toHaveBeenLastCalledWith({ runtime: null }, 1, expect.any(AbortSignal));
    expect(screen.getByText('Default runtime restored to its default.')).toBeInTheDocument();
    expect(field).toHaveValue('status page please');
    expect(field).toHaveAttribute('aria-invalid', 'true');
    expect(field).toHaveAccessibleDescription(expect.stringContaining(REFUSED));
  });

  it('is answered by restoring the default of the field it names', async () => {
    render(<ApplicationSettings />);
    const field = await refuseProductName();
    write.mockResolvedValueOnce(snapshot({}, 2));
    await restoreDefault('Product name');
    expect(write).toHaveBeenLastCalledWith({ title: null }, 1, expect.any(AbortSignal));
    expect(field).toHaveValue('Cloud Agent');
    expect(field).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('of a reset that names no field is answered by that reset applied again', async () => {
    const refused = 'Default runtime is required by a scheduled task.';
    write.mockRejectedValueOnce(new APIError('UNKNOWN_ERROR', refused, 422));
    render(<ApplicationSettings />);
    await screen.findByLabelText('Product name');
    fireEvent.click(screen.getByRole('button', { name: 'Edit Site settings' }));
    const dialog = await restoreDefault('Default runtime');
    expect(within(dialog).getByRole('alert')).toHaveTextContent(refused);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    const group = screen.getByRole('form', { name: 'Site' });
    expect(within(group).getByRole('alert')).toHaveTextContent(refused);

    write.mockResolvedValueOnce(snapshot({ runtime: 'codex' }, 2));
    await restoreDefault('Default runtime');
    expect(screen.getByText('Default runtime restored to its default.')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
