// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/adminOperatorModels';

import ProvidedModelsSettings from './ProvidedModels';
import {
  PROVIDED_ID,
  providedConnection,
  providedList,
  refusal,
} from './providedModelsTestFixtures';

// What accounts read about each provided model in the composer's Model menu:
// a few words the administrator writes, and a Recommended tag.

vi.mock('@/lib/api/adminOperatorModels', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminOperatorModels')>()),
  listOperatorModelConnections: vi.fn(),
  createOperatorModelConnection: vi.fn(),
  updateOperatorModelConnection: vi.fn(),
  refreshOperatorModels: vi.fn(),
  deleteOperatorModelConnection: vi.fn(),
  getOperatorModelUsage: vi.fn(),
  setOperatorModelNotes: vi.fn(),
}));

/** The notes form of the House models card, opened. */
async function openNotes() {
  render(<ProvidedModelsSettings />);
  const house = await screen.findByRole('article', { name: 'House models' });
  fireEvent.click(within(house).getByRole('button', { name: 'Describe models for accounts' }));
  return within(house).getByLabelText('Description of house-fast').closest('form')!;
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  vi.mocked(api.listOperatorModelConnections).mockResolvedValue(
    providedList([
      providedConnection({
        model_notes: { 'house-deep': { description: 'Strongest', recommended: false } },
      }),
    ]),
  );
});
afterEach(cleanup);

describe('describing provided models for accounts', () => {
  it('shows each listed model’s note and saves them all at once, leaving out a model with none', async () => {
    const answer = providedConnection({
      model_notes: {
        'house-fast': { description: 'Fast', recommended: true },
        'house-deep': { description: 'Strongest', recommended: false },
      },
    });
    vi.mocked(api.setOperatorModelNotes).mockResolvedValue(answer);
    const form = await openNotes();
    expect(within(form).getByText(/at most 60 characters/)).toBeVisible();
    const fast = within(form).getByLabelText('Description of house-fast');
    const deep = within(form).getByLabelText('Description of house-deep');
    expect(fast).toHaveValue('');
    expect(deep).toHaveValue('Strongest');
    expect(fast).toHaveAttribute('maxLength', '60');
    expect(within(form).getByLabelText('Recommend house-fast')).not.toBeChecked();

    fireEvent.change(fast, { target: { value: '  Fast ' } });
    fireEvent.click(within(form).getByLabelText('Recommend house-fast'));
    fireEvent.click(within(form).getByRole('button', { name: 'Save descriptions' }));
    expect(await within(form).findByRole('status')).toHaveTextContent(
      'Saved. Accounts see them the next time they open New task.',
    );
    expect(api.setOperatorModelNotes).toHaveBeenCalledExactlyOnceWith(PROVIDED_ID, {
      'house-fast': { description: 'Fast', recommended: true },
      'house-deep': { description: 'Strongest', recommended: false },
    });
    expect(within(form).getByLabelText('Recommend house-fast')).toBeChecked();

    // Clearing a note sends the model without one.
    vi.mocked(api.setOperatorModelNotes).mockResolvedValue(
      providedConnection({
        model_notes: { 'house-fast': { description: 'Fast', recommended: true } },
      }),
    );
    fireEvent.change(deep, { target: { value: '' } });
    expect(within(form).getByRole('status')).toHaveTextContent('');
    fireEvent.click(within(form).getByRole('button', { name: 'Save descriptions' }));
    await waitFor(() => expect(api.setOperatorModelNotes).toHaveBeenCalledTimes(2));
    expect(vi.mocked(api.setOperatorModelNotes).mock.calls[1][1]).toEqual({
      'house-fast': { description: 'Fast', recommended: true },
    });
  });

  it('says why a note was refused, and keeps what was written', async () => {
    vi.mocked(api.setOperatorModelNotes).mockRejectedValue(
      refusal('operator_model_note_unknown_model', 'Not listed.', 422),
    );
    const form = await openNotes();
    const fast = within(form).getByLabelText('Description of house-fast');
    fireEvent.change(fast, { target: { value: 'Fast' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save descriptions' }));
    expect(await within(form).findByRole('alert')).toHaveTextContent(
      'A model you described is no longer listed for this key. Reload the page and try again.',
    );
    expect(fast).toHaveValue('Fast');
    expect(within(form).getByRole('status')).toHaveTextContent('');
  });
});
