// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api/compute', () => ({
  getCloudLabDefaults: vi.fn(),
  saveCloudLabDefaults: vi.fn(),
}));

import { getCloudLabDefaults, saveCloudLabDefaults } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { applyChanges, reviewAndApply, reviewChanges, startEditing } from '@/test/reviewedSettings';

import CloudLabSettings from './CloudLabSettings';

const getDefaults = vi.mocked(getCloudLabDefaults);
const saveDefaults = vi.mocked(saveCloudLabDefaults);

const CARD = 'CloudLab defaults';

const defaults = {
  project: 'mad-cloudlab',
  duration: 4,
  profile_project: 'cloud-agent',
  profile_name: 'kata-node',
  ssh_username: 'researcher',
  node_types: ['r6615', 'c6620', 'r650', 'r6525', 'c6525-100g', 'c6525-25g'],
  node_type_binding: 'phystype',
};

beforeEach(() => {
  vi.clearAllMocks();
  getDefaults.mockResolvedValue({ revision: 3, defaults });
});

afterEach(() => cleanup());

describe('admin CloudLab settings', () => {
  it('loads the saved CloudLab defaults', async () => {
    render(<CloudLabSettings />);

    expect(await screen.findByLabelText('CloudLab project')).toHaveValue('mad-cloudlab');
    expect(screen.getByLabelText('Initial duration (hours)')).toHaveValue(4);
    expect(screen.getByLabelText('Template project')).toHaveValue('cloud-agent');
    expect(screen.getByLabelText('Template name')).toHaveValue('kata-node');
    expect(screen.getByLabelText('CloudLab SSH user')).toHaveValue('researcher');
    expect(screen.getByLabelText('Preferred node types (top to bottom)')).toHaveValue(
      defaults.node_types.join('\n'),
    );
    expect(screen.getByLabelText('Node type profile parameter')).toHaveValue('phystype');
    expect(screen.queryByText('Advanced')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Allocation defaults' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Machine template and access' })).toBeVisible();
    expect(screen.getByLabelText('Preferred node types (top to bottom)')).toBeVisible();
    expect(screen.getByLabelText('CloudLab project')).toBeVisible();
    expect(screen.getByLabelText('Initial duration (hours)')).toBeVisible();
    expect(screen.getByLabelText('Template project')).toBeVisible();
    expect(screen.getByLabelText('Template name')).toBeVisible();
    expect(screen.getByLabelText('CloudLab SSH user')).toBeVisible();
    expect(screen.queryByLabelText(/SSH key/)).not.toBeInTheDocument();
    expect(screen.getByLabelText('Node type profile parameter')).toBeVisible();
    expect(screen.queryByText('SSH public key')).not.toBeInTheDocument();
    expect(screen.getByLabelText('CloudLab project')).toBeDisabled();
    expect(
      screen.queryByRole('button', { name: `Review ${CARD} changes` }),
    ).not.toBeInTheDocument();
    startEditing(CARD);
    expect(screen.getByLabelText('CloudLab project')).toBeEnabled();
    expect(screen.getByRole('button', { name: `Review ${CARD} changes` })).toBeDisabled();
  });

  it('saves preferred node types in the entered order and removes repeated entries', async () => {
    const updated = {
      ...defaults,
      node_types: ['r650', 'r6615', 'c6620'],
      node_type_binding: 'hardware',
    };
    saveDefaults.mockResolvedValue({ revision: 4, defaults: updated });
    render(<CloudLabSettings />);

    const preferences = await screen.findByLabelText('Preferred node types (top to bottom)');
    startEditing(CARD);
    fireEvent.change(preferences, {
      target: { value: ' r650, r6615\nc6620\nr650 ' },
    });
    fireEvent.change(screen.getByLabelText('Node type profile parameter'), {
      target: { value: 'hardware' },
    });
    const dialog = reviewChanges(CARD);
    expect(dialog).toHaveTextContent(
      /Preferred node types \(top to bottom\)Current valuer6615, c6620, r650, r6525, c6525-100g, c6525-25gNew valuer650, r6615, c6620/,
    );
    expect(dialog).toHaveTextContent(
      /Node type profile parameterCurrent valuephystypeNew valuehardware/,
    );
    applyChanges(dialog);

    await waitFor(() => expect(saveDefaults).toHaveBeenCalledWith(updated, 3));
    expect(preferences).toHaveValue('r650\nr6615\nc6620');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(preferences).toBeDisabled();
    expect(screen.getByRole('button', { name: `Edit ${CARD}` })).toBeVisible();
  });

  it('saves an explicitly cleared preferred list as empty', async () => {
    const updated = { ...defaults, node_types: [] };
    saveDefaults.mockResolvedValue({ revision: 4, defaults: updated });
    render(<CloudLabSettings />);

    const preferences = await screen.findByLabelText('Preferred node types (top to bottom)');
    startEditing(CARD);
    fireEvent.change(preferences, { target: { value: ' \n ' } });
    expect(reviewAndApply(CARD)).toHaveTextContent(/New value\(empty\)/);

    await waitFor(() => expect(saveDefaults).toHaveBeenCalledWith(updated, 3));
  });

  it('keeps template edits visible and submits them with the allocation defaults', async () => {
    const updated = { ...defaults, profile_name: 'new-template', ssh_username: 'new-user' };
    saveDefaults.mockResolvedValue({ revision: 4, defaults: updated });
    render(<CloudLabSettings />);

    await screen.findByLabelText('CloudLab project');
    startEditing(CARD);
    const template = screen.getByLabelText('Template name');
    expect(template).toBeVisible();
    fireEvent.change(template, { target: { value: 'new-template' } });
    fireEvent.change(screen.getByLabelText('CloudLab SSH user'), {
      target: { value: 'new-user' },
    });

    expect(screen.getByLabelText('Template name')).toBe(template);
    expect(template).toHaveValue('new-template');
    reviewAndApply(CARD);

    await waitFor(() => expect(saveDefaults).toHaveBeenCalledWith(updated, 3));
  });

  it('saves edited defaults and uses the returned values', async () => {
    const updated = { ...defaults, project: 'next-project', duration: 12 };
    saveDefaults.mockResolvedValue({ revision: 4, defaults: updated });
    const onSaved = vi.fn();
    render(<CloudLabSettings onSaved={onSaved} />);

    const project = await screen.findByLabelText('CloudLab project');
    startEditing(CARD);
    fireEvent.change(project, { target: { value: 'next-project' } });
    fireEvent.change(screen.getByLabelText('Initial duration (hours)'), {
      target: { value: '12' },
    });
    expect(screen.getByText('2 unsaved changes')).toBeInTheDocument();
    fireEvent.submit(project.closest('form')!);
    const dialog = screen.getByRole('dialog', { name: 'Review changes' });
    expect(dialog).toHaveTextContent('2 changes');
    expect(dialog).toHaveTextContent(
      /CloudLab projectCurrent valuemad-cloudlabNew valuenext-project/,
    );
    expect(dialog).toHaveTextContent(/Initial duration \(hours\)Current value4New value12/);
    expect(saveDefaults).not.toHaveBeenCalled();
    applyChanges(dialog);

    await waitFor(() => expect(saveDefaults).toHaveBeenCalledWith(updated, 3));
    expect(await screen.findByRole('status')).toHaveTextContent('CloudLab defaults saved.');
    expect(project).toBeDisabled();
    expect(screen.getByRole('button', { name: `Edit ${CARD}` })).toHaveFocus();
    expect(onSaved).toHaveBeenCalledOnce();
  });

  it('keeps a failed edit available for retry', async () => {
    saveDefaults.mockRejectedValue(new Error('Settings unavailable'));
    const onSaved = vi.fn();
    render(<CloudLabSettings onSaved={onSaved} />);

    const input = await screen.findByLabelText('Template name');
    startEditing(CARD);
    fireEvent.change(input, { target: { value: 'new-template' } });
    const dialog = reviewAndApply(CARD);

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Settings unavailable');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Back to editing' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Settings unavailable');
    expect(screen.getByLabelText('Template name')).toHaveValue('new-template');
    expect(screen.getByRole('button', { name: `Review ${CARD} changes` })).toBeEnabled();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('shows what another administrator saved meanwhile, and saves only its own changes over it', async () => {
    const theirs = { ...defaults, project: 'their-project', duration: 8, node_types: ['r650'] };
    getDefaults
      .mockResolvedValueOnce({ revision: 3, defaults })
      .mockResolvedValueOnce({ revision: 5, defaults: theirs });
    saveDefaults.mockRejectedValueOnce(new APIError('revision_conflict', 'Changed.', 409));
    render(<CloudLabSettings />);

    const template = await screen.findByLabelText('Template name');
    startEditing(CARD);
    fireEvent.change(template, { target: { value: 'new-template' } });
    fireEvent.change(screen.getByLabelText('Initial duration (hours)'), {
      target: { value: '12' },
    });
    const refused = reviewAndApply(CARD);

    expect(await within(refused).findByRole('alert')).toHaveTextContent(
      'Another administrator changed the CloudLab defaults.',
    );
    // It compares with what is saved no more.
    expect(within(refused).getByRole('button', { name: 'Apply changes' })).toBeDisabled();
    fireEvent.click(within(refused).getByRole('button', { name: 'Back to editing' }));
    expect(screen.getByRole('alert')).toHaveTextContent('with your changes kept');
    expect(template).toHaveValue('new-template');
    expect(screen.getByLabelText('CloudLab project')).toHaveValue('their-project');
    expect(screen.getByLabelText('Preferred node types (top to bottom)')).toHaveValue('r650');

    const mine = { ...theirs, profile_name: 'new-template', duration: 12 };
    saveDefaults.mockResolvedValueOnce({ revision: 6, defaults: mine });
    const dialog = reviewChanges(CARD);
    expect(dialog).toHaveTextContent('2 changes');
    expect(dialog).toHaveTextContent(/Initial duration \(hours\)Current value8New value12/);
    applyChanges(dialog);

    await waitFor(() => expect(saveDefaults).toHaveBeenLastCalledWith(mine, 5));
    expect(await screen.findByRole('status')).toHaveTextContent('CloudLab defaults saved.');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says why the defaults could not be read again after a conflict, and tries once more', async () => {
    getDefaults
      .mockResolvedValueOnce({ revision: 3, defaults })
      .mockRejectedValueOnce(new Error('Not reachable'))
      .mockResolvedValueOnce({ revision: 5, defaults: { ...defaults, duration: 8 } });
    saveDefaults.mockRejectedValue(new APIError('revision_conflict', 'Changed.', 409));
    render(<CloudLabSettings />);

    const template = await screen.findByLabelText('Template name');
    startEditing(CARD);
    fireEvent.change(template, { target: { value: 'new-template' } });
    const dialog = reviewAndApply(CARD);
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Not reachable');
    expect(template).toHaveValue('new-template');

    applyChanges(dialog);
    await waitFor(() =>
      expect(within(dialog).getByRole('alert')).toHaveTextContent('Another administrator'),
    );
    expect(screen.getByLabelText('Initial duration (hours)')).toHaveValue(8);
    expect(template).toHaveValue('new-template');
  });

  it('keeps template defaults editable after the server returns a validation error', async () => {
    saveDefaults.mockRejectedValue(new APIError('VALIDATION_ERROR', 'Invalid template', 422));
    render(<CloudLabSettings />);

    const project = await screen.findByLabelText('CloudLab project');
    startEditing(CARD);
    fireEvent.change(project, { target: { value: 'next-project' } });
    const dialog = reviewAndApply(CARD);

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Invalid template');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Back to editing' }));
    expect(screen.getByLabelText('Template name')).toBeVisible();
    expect(screen.getByLabelText('Template name')).toHaveValue('kata-node');

    reviewAndApply(CARD);
    await waitFor(() => expect(saveDefaults).toHaveBeenCalledTimes(2));

    fireEvent.change(project, { target: { value: 'another-project' } });
    expect(screen.getByLabelText('Template name')).toBeVisible();
  });
});
