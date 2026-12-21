// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api/compute', () => ({
  getChameleonDefaults: vi.fn(),
  saveChameleonDefaults: vi.fn(),
}));

import { getChameleonDefaults, saveChameleonDefaults } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { applyChanges, reviewAndApply, reviewChanges, startEditing } from '@/test/reviewedSettings';

import ChameleonSettings from './ChameleonSettings';

const getDefaults = vi.mocked(getChameleonDefaults);
const saveDefaults = vi.mocked(saveChameleonDefaults);

const defaults = {
  duration: 24,
  node_types: ['compute_zen3', 'compute_cascadelake_r'],
  image: 'CC-Ubuntu24.04',
  flavor: 'baremetal',
  network: 'sharednet1',
  public_network: 'public',
  ssh_username: 'cc',
};

const field = (name: string) => screen.getByLabelText(name) as HTMLInputElement;
const CARD = 'Chameleon defaults';
const reviewButton = () => screen.getByRole('button', { name: `Review ${CARD} changes` });

beforeEach(() => {
  vi.clearAllMocks();
  getDefaults.mockResolvedValue({ defaults });
});

afterEach(() => cleanup());

describe('Chameleon defaults', () => {
  it('shows the saved defaults and saves only a change, after its review', async () => {
    saveDefaults.mockImplementation(async (sent) => ({ defaults: sent }));
    const onSaved = vi.fn();
    render(<ChameleonSettings onSaved={onSaved} />);

    expect(await screen.findByDisplayValue('CC-Ubuntu24.04')).toBeInTheDocument();
    expect(field('Chameleon preferred node types (top to bottom)').value).toBe(
      'compute_zen3\ncompute_cascadelake_r',
    );
    expect(field('Chameleon image')).toBeDisabled();
    startEditing(CARD);
    expect(reviewButton()).toBeDisabled();

    fireEvent.change(field('Chameleon initial duration (hours)'), { target: { value: '48' } });
    fireEvent.change(field('Chameleon preferred node types (top to bottom)'), {
      target: { value: 'compute_icelake_r650, compute_zen3\ncompute_zen3' },
    });
    fireEvent.change(field('Chameleon image'), { target: { value: 'CC-Ubuntu22.04' } });
    const dialog = reviewChanges(CARD);
    expect(dialog).toHaveTextContent('3 changes');
    expect(dialog).toHaveTextContent(/Initial duration \(hours\)Current value24New value48/);
    expect(dialog).toHaveTextContent(
      /Preferred node types \(top to bottom\)Current valuecompute_zen3, compute_cascadelake_rNew valuecompute_icelake_r650, compute_zen3/,
    );
    expect(dialog).toHaveTextContent(/ImageCurrent valueCC-Ubuntu24.04New valueCC-Ubuntu22.04/);
    applyChanges(dialog);

    await waitFor(() =>
      expect(saveDefaults).toHaveBeenCalledWith({
        ...defaults,
        duration: 48,
        node_types: ['compute_icelake_r650', 'compute_zen3'],
        image: 'CC-Ubuntu22.04',
      }),
    );
    expect(await screen.findByRole('status')).toHaveTextContent('Chameleon defaults saved.');
    expect(field('Chameleon image')).toBeDisabled();
    expect(
      screen.queryByRole('button', { name: `Review ${CARD} changes` }),
    ).not.toBeInTheDocument();
    // So the page reads the catalog again, and the forms that start from it see the change.
    expect(onSaved).toHaveBeenCalledOnce();
  });

  it("refuses a duration past the catalog's bound before sending anything", async () => {
    render(<ChameleonSettings maxDuration={72} />);
    await screen.findByDisplayValue('CC-Ubuntu24.04');
    expect(field('Chameleon initial duration (hours)')).toHaveAttribute('max', '72');

    startEditing(CARD);
    fireEvent.change(field('Chameleon initial duration (hours)'), { target: { value: '73' } });
    fireEvent.submit(reviewButton().closest('form')!);
    expect(await screen.findByRole('alert')).toHaveTextContent('from 1 to 72 hours');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(saveDefaults).not.toHaveBeenCalled();
  });

  it('leaves the upper bound to the control plane until the catalog gives it', async () => {
    render(<ChameleonSettings />);
    await screen.findByDisplayValue('CC-Ubuntu24.04');
    expect(field('Chameleon initial duration (hours)')).not.toHaveAttribute('max');

    startEditing(CARD);
    fireEvent.change(field('Chameleon initial duration (hours)'), { target: { value: '0' } });
    fireEvent.submit(reviewButton().closest('form')!);
    expect(await screen.findByRole('alert')).toHaveTextContent('at least 1');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(saveDefaults).not.toHaveBeenCalled();
  });

  it('keeps the draft and says why when the control plane refuses it', async () => {
    saveDefaults.mockRejectedValue(new APIError('invalid', 'Image is invalid.', 422));
    const onSaved = vi.fn();
    render(<ChameleonSettings onSaved={onSaved} />);
    await screen.findByDisplayValue('CC-Ubuntu24.04');

    startEditing(CARD);
    fireEvent.change(field('Chameleon network'), { target: { value: 'sharednet2' } });
    const dialog = reviewAndApply(CARD);

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Image is invalid.');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Back to editing' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Image is invalid.');
    expect(field('Chameleon network').value).toBe('sharednet2');
    expect(reviewButton()).toBeEnabled();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('offers to read again when the defaults cannot be read', async () => {
    getDefaults.mockRejectedValueOnce(new APIError('unavailable', 'Unavailable', 503));
    render(<ChameleonSettings />);

    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));

    expect(await screen.findByDisplayValue('CC-Ubuntu24.04')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('hands an access refusal to the page instead of showing it', async () => {
    const denied = new APIError('forbidden', 'Forbidden', 403);
    getDefaults.mockRejectedValue(denied);
    const onAccessDenied = vi.fn();
    render(<ChameleonSettings onAccessDenied={onAccessDenied} />);

    await waitFor(() => expect(onAccessDenied).toHaveBeenCalledWith(denied));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
