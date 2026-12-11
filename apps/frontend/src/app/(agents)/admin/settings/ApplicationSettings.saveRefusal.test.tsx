// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { chooseOption } from '@/components/ui/__tests__/select';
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

/** Have the server refuse a save of Product name with `cause`; returns its input. */
async function refuseSiteSave(cause: Error): Promise<HTMLElement> {
  write.mockRejectedValueOnce(cause);
  await screen.findByLabelText('Product name');
  fireEvent.click(screen.getByRole('button', { name: 'Edit Site settings' }));
  const field = screen.getByLabelText('Product name');
  fireEvent.change(field, { target: { value: 'status page please' } });
  fireEvent.click(screen.getByRole('button', { name: 'Review Site changes' }));
  const review = screen.getByRole('dialog', { name: 'Review changes' });
  await act(async () => {
    fireEvent.click(within(review).getByRole('button', { name: 'Apply changes' }));
  });
  expect(within(review).getByRole('alert')).toHaveTextContent(cause.message);
  fireEvent.click(within(review).getByRole('button', { name: 'Back to editing' }));
  return field;
}

/** Have the server refuse a save of Product name, naming it; returns its input. */
async function refuseProductName(): Promise<HTMLElement> {
  const field = await refuseSiteSave(
    new APIError('invalid_setting', REFUSED, 422, { setting: 'title' }),
  );
  expect(field).toHaveAttribute('aria-invalid', 'true');
  return field;
}

/** Have the server refuse restoring Default runtime's default, naming no field. */
async function refuseRuntimeReset(refused: string): Promise<void> {
  write.mockRejectedValueOnce(new APIError('UNKNOWN_ERROR', refused, 422));
  await screen.findByLabelText('Product name');
  fireEvent.click(screen.getByRole('button', { name: 'Edit Site settings' }));
  const dialog = await restoreDefault('Default runtime');
  expect(within(dialog).getByRole('alert')).toHaveTextContent(refused);
  fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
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
    render(<ApplicationSettings />);
    await refuseRuntimeReset(refused);
    const group = screen.getByRole('form', { name: 'Site' });
    expect(within(group).getByRole('alert')).toHaveTextContent(refused);

    write.mockResolvedValueOnce(snapshot({ runtime: 'codex' }, 2));
    await restoreDefault('Default runtime');
    expect(screen.getByText('Default runtime restored to its default.')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it.each([
    ['names no field', undefined],
    ['names a field the save did not change', { setting: 'runtime' }],
  ])(
    'that %s is answered by restoring the default of the field the save changed',
    async (_case, details) => {
      const refused = 'Product name conflicts with Default runtime.';
      render(<ApplicationSettings />);
      const field = await refuseSiteSave(new APIError('invalid_setting', refused, 422, details));
      expect(screen.getByRole('alert')).toHaveTextContent(refused);

      // Restoring it leaves nothing of the refused save, so nothing still says why it failed.
      write.mockResolvedValueOnce(snapshot({}, 2));
      await restoreDefault('Product name');
      expect(screen.getByText('Product name restored to its default.')).toBeInTheDocument();
      expect(field).toHaveValue('Cloud Agent');
      expect(screen.getByText('No changes yet')).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(screen.getByLabelText('Default runtime')).toHaveAttribute('aria-invalid', 'false');
    },
  );

  it.each([
    [
      'is refused',
      new APIError('UNKNOWN_ERROR', 'Default runtime is required by a scheduled task.', 422),
    ],
    ['cannot be sent', new TypeError('Failed to fetch')],
  ])(
    "stays at its field when another field's reset %s, which says why above",
    async (_case, cause) => {
      render(<ApplicationSettings />);
      const field = await refuseProductName();

      write.mockRejectedValueOnce(cause);
      const dialog = await restoreDefault('Default runtime');
      expect(within(dialog).getByRole('alert')).toHaveTextContent(cause.message);
      fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
      expect(field).toHaveValue('status page please');
      expect(field).toHaveAttribute('aria-invalid', 'true');
      expect(field).toHaveAccessibleDescription(expect.stringContaining(REFUSED));
      const group = screen.getByRole('form', { name: 'Site' });
      expect(
        within(group)
          .getAllByRole('alert')
          .map(({ textContent }) => textContent),
      ).toEqual([REFUSED, cause.message]);
    },
  );

  it("stays at its field beside the refusal of that field's own reset", async () => {
    const kept = 'Product name is set by the deployment.';
    render(<ApplicationSettings />);
    const field = await refuseProductName();

    // The reset was refused, so the refused draft is still there, and so is why.
    write.mockRejectedValueOnce(new APIError('invalid_setting', kept, 422, { setting: 'title' }));
    const dialog = await restoreDefault('Product name');
    expect(within(dialog).getByRole('alert')).toHaveTextContent(kept);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(field).toHaveValue('status page please');
    expect(field).toHaveAttribute('aria-invalid', 'true');
    expect(field).toHaveAccessibleDescription(expect.stringContaining(REFUSED));
    expect(field).toHaveAccessibleDescription(expect.stringContaining(kept));
  });

  it('of a reset that names no field stays through an edit of another field', async () => {
    const refused = 'Default runtime is required by a scheduled task.';
    render(<ApplicationSettings />);
    await refuseRuntimeReset(refused);
    const group = screen.getByRole('form', { name: 'Site' });

    fireEvent.change(screen.getByLabelText('Product name'), { target: { value: 'Other' } });
    expect(within(group).getByRole('alert')).toHaveTextContent(refused);
    // An edit of the field it would have restored answers it.
    chooseOption(screen.getByLabelText('Default runtime'), 'codex');
    expect(within(group).queryByRole('alert')).not.toBeInTheDocument();
  });

  it("is the same alert at its field through another field's reset, so nothing says it again", async () => {
    render(<ApplicationSettings />);
    const field = await refuseProductName();
    const said = document.getElementById('application-setting-title-error');
    expect(said).toHaveTextContent(REFUSED);

    // Behind the reset's dialog the field still says why, as it did.
    const reset = openReset('Default runtime');
    expect(said).toBeInTheDocument();
    expect(field).toHaveAttribute('aria-invalid', 'true');
    fireEvent.click(within(reset).getByRole('button', { name: 'Cancel' }));
    expect(document.getElementById('application-setting-title-error')).toBe(said);

    write.mockResolvedValueOnce(snapshot({ runtime: 'codex' }, 2));
    await restoreDefault('Default runtime');
    expect(screen.getByRole('status')).toHaveTextContent(
      'Default runtime restored to its default.',
    );
    expect(document.getElementById('application-setting-title-error')).toBe(said);
    expect(screen.getAllByRole('alert')).toEqual([said]);
  });
});
