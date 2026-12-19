// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api/compute', () => ({
  getChameleonDefaults: vi.fn(),
  saveChameleonDefaults: vi.fn(),
}));

import { getChameleonDefaults, saveChameleonDefaults } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';

import { chooseOption } from '@/components/ui/__tests__/select';
import type { ComputeConnection } from '@/lib/api/compute';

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
  ssh_connection_id: '',
};

const field = (name: string) => screen.getByLabelText(name) as HTMLInputElement;
const save = () => screen.getByRole('button', { name: 'Save defaults' });

beforeEach(() => {
  vi.clearAllMocks();
  getDefaults.mockResolvedValue({ defaults });
});

afterEach(() => cleanup());

describe('Chameleon defaults', () => {
  it('shows the saved defaults and saves only a change', async () => {
    saveDefaults.mockImplementation(async (sent) => ({ defaults: sent }));
    const onSaved = vi.fn();
    render(<ChameleonSettings onSaved={onSaved} />);

    expect(await screen.findByDisplayValue('CC-Ubuntu24.04')).toBeInTheDocument();
    expect(field('Chameleon preferred node types (top to bottom)').value).toBe(
      'compute_zen3\ncompute_cascadelake_r',
    );
    expect(save()).toBeDisabled();

    fireEvent.change(field('Chameleon initial duration (hours)'), { target: { value: '48' } });
    fireEvent.change(field('Chameleon preferred node types (top to bottom)'), {
      target: { value: 'compute_icelake_r650, compute_zen3\ncompute_zen3' },
    });
    fireEvent.change(field('Chameleon image'), { target: { value: 'CC-Ubuntu22.04' } });
    fireEvent.click(save());

    await waitFor(() =>
      expect(saveDefaults).toHaveBeenCalledWith({
        ...defaults,
        duration: 48,
        node_types: ['compute_icelake_r650', 'compute_zen3'],
        image: 'CC-Ubuntu22.04',
      }),
    );
    expect(await screen.findByRole('status')).toHaveTextContent('Chameleon defaults saved.');
    expect(save()).toBeDisabled();
    // So the page reads the catalog again, and the forms that start from it see the change.
    expect(onSaved).toHaveBeenCalledOnce();
  });

  it("refuses a duration past the catalog's bound before sending anything", async () => {
    render(<ChameleonSettings maxDuration={72} />);
    await screen.findByDisplayValue('CC-Ubuntu24.04');
    expect(field('Chameleon initial duration (hours)')).toHaveAttribute('max', '72');

    fireEvent.change(field('Chameleon initial duration (hours)'), { target: { value: '73' } });
    fireEvent.submit(save().closest('form')!);
    expect(await screen.findByRole('alert')).toHaveTextContent('from 1 to 72 hours');
    expect(saveDefaults).not.toHaveBeenCalled();
  });

  it('saves the one saved SSH key new servers sign in with', async () => {
    saveDefaults.mockImplementation(async (sent) => ({ defaults: sent }));
    const keys = [{ id: 'node-key', name: 'Node key', provider_id: 'existing_ssh' }];
    render(<ChameleonSettings sshKeys={keys as ComputeConnection[]} />);
    await screen.findByDisplayValue('CC-Ubuntu24.04');
    expect(screen.queryByText('SSH public key')).not.toBeInTheDocument();

    chooseOption(screen.getByLabelText('Chameleon sign-in SSH key'), 'Node key');
    fireEvent.click(save());

    await waitFor(() =>
      expect(saveDefaults).toHaveBeenCalledWith({ ...defaults, ssh_connection_id: 'node-key' }),
    );
  });

  it('leaves the upper bound to the control plane until the catalog gives it', async () => {
    render(<ChameleonSettings />);
    await screen.findByDisplayValue('CC-Ubuntu24.04');
    expect(field('Chameleon initial duration (hours)')).not.toHaveAttribute('max');

    fireEvent.change(field('Chameleon initial duration (hours)'), { target: { value: '0' } });
    fireEvent.submit(save().closest('form')!);
    expect(await screen.findByRole('alert')).toHaveTextContent('at least 1');
    expect(saveDefaults).not.toHaveBeenCalled();
  });

  it('keeps the draft and says why when the control plane refuses it', async () => {
    saveDefaults.mockRejectedValue(new APIError('invalid', 'Image is invalid.', 422));
    const onSaved = vi.fn();
    render(<ChameleonSettings onSaved={onSaved} />);
    await screen.findByDisplayValue('CC-Ubuntu24.04');

    fireEvent.change(field('Chameleon network'), { target: { value: 'sharednet2' } });
    fireEvent.click(save());

    expect(await screen.findByRole('alert')).toHaveTextContent('Image is invalid.');
    expect(field('Chameleon network').value).toBe('sharednet2');
    expect(save()).toBeEnabled();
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
