// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/adminOperatorModels';
import { held } from '@/test/heldRequest';

import { openAbout } from '../aboutTestFixtures';
import AdminModelsPage from './page';
import { PROVIDED_ID, providedConnection, providedList, refusal } from './modelsTestFixtures';

vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-1',
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(async () => ({ revision: 1, definitions: [], values: {} })),
}));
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

const NOTES = { 'house-deep': { description: 'Strongest', recommended: false } };

async function openNotes() {
  render(<AdminModelsPage />);
  fireEvent.click(await screen.findByRole('button', { name: 'Actions for House models' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Notes for users' }));
  return screen.getByRole('dialog', { name: 'Notes for users' });
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  vi.mocked(api.getOperatorModelUsage).mockResolvedValue({ rows: [], truncated: false });
  vi.mocked(api.listOperatorModelConnections).mockResolvedValue(
    providedList([providedConnection({ model_notes: NOTES })]),
  );
});
afterEach(cleanup);

describe('the notes users read about provided models', () => {
  it('shows each model’s note, saves them all at once, and leaves what is recommended as it was', async () => {
    vi.mocked(api.listOperatorModelConnections).mockResolvedValue(
      providedList([
        providedConnection({
          model_notes: { ...NOTES, 'house-fast': { description: '', recommended: true } },
        }),
      ]),
    );
    const answer = providedConnection({
      model_notes: { 'house-fast': { description: 'Fast', recommended: true } },
    });
    vi.mocked(api.setOperatorModelNotes).mockResolvedValue(answer);
    const form = await openNotes();
    const fast = within(form).getByLabelText('Note for house-fast');
    const deep = within(form).getByLabelText('Note for house-deep');
    expect(fast).toHaveValue('');
    expect(deep).toHaveValue('Strongest');
    expect(fast).toHaveAttribute('maxLength', '60');

    fireEvent.change(fast, { target: { value: '  Fast ' } });
    fireEvent.change(deep, { target: { value: '' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    expect(
      await screen.findByText('Saved. Users see the notes the next time they open New task.'),
    ).toHaveAttribute('role', 'status');
    // A model nothing is said about is left out.
    expect(api.setOperatorModelNotes).toHaveBeenCalledExactlyOnceWith(PROVIDED_ID, {
      'house-fast': { description: 'Fast', recommended: true },
    });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(openAbout('house-fast')).toHaveTextContent('Note for users: Fast');
  });

  it('says where they are read', async () => {
    await openNotes();
    expect(openAbout('Notes for users')).toHaveTextContent(
      'Users see a note under the model’s name in the Model menu of New task',
    );
  });

  it('says why a note was refused, and keeps what was written', async () => {
    vi.mocked(api.setOperatorModelNotes).mockRejectedValue(
      refusal('operator_model_note_unknown_model', 'Not listed.', 422),
    );
    const form = await openNotes();
    const fast = within(form).getByLabelText('Note for house-fast');
    fireEvent.change(fast, { target: { value: 'Fast' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await within(form).findByRole('alert')).toHaveTextContent(
      'A model with a note is no longer listed for this key. Reload the page and try again.',
    );
    expect(fast).toHaveValue('Fast');
  });
});

describe('recommending a model', () => {
  const recommend = (model: string) => screen.getByRole('switch', { name: `Recommend ${model}` });

  it('shows at once, keeps the notes, and sends what is pressed meanwhile with the next save', async () => {
    const first = held<api.OperatorModelConnection>();
    const second = held<api.OperatorModelConnection>();
    vi.mocked(api.setOperatorModelNotes)
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise);
    render(<AdminModelsPage />);
    await screen.findByRole('region', { name: 'House models' });
    expect(recommend('house-deep')).not.toBeChecked();

    fireEvent.click(recommend('house-deep'));
    fireEvent.click(recommend('house-fast'));
    expect(recommend('house-deep')).toBeChecked();
    expect(recommend('house-fast')).toBeChecked();
    expect(api.setOperatorModelNotes).toHaveBeenCalledExactlyOnceWith(PROVIDED_ID, {
      'house-deep': { description: 'Strongest', recommended: true },
    });

    const notes = { 'house-deep': { description: 'Strongest', recommended: true } };
    await first.answer(providedConnection({ model_notes: notes }));
    const both = { ...notes, 'house-fast': { description: '', recommended: true } };
    expect(vi.mocked(api.setOperatorModelNotes).mock.calls[1]).toEqual([PROVIDED_ID, both]);
    await second.answer(providedConnection({ model_notes: both }));
    expect(recommend('house-deep')).toBeChecked();
    expect(recommend('house-fast')).toBeChecked();
    expect(api.setOperatorModelNotes).toHaveBeenCalledTimes(2);
  });

  it('is not undone by a read of the list that was sent before it', async () => {
    render(<AdminModelsPage />);
    await screen.findByRole('region', { name: 'House models' });
    cleanup();
    // The page opens with what it read last, and reads again.
    const early = held<ReturnType<typeof providedList>>();
    const after = providedConnection({
      model_notes: { ...NOTES, 'house-fast': { description: '', recommended: true } },
    });
    vi.mocked(api.listOperatorModelConnections)
      .mockReturnValueOnce(early.promise)
      .mockResolvedValue(providedList([after]));
    vi.mocked(api.setOperatorModelNotes).mockResolvedValue(after);
    render(<AdminModelsPage />);
    fireEvent.click(recommend('house-fast'));
    await waitFor(() => expect(api.listOperatorModelConnections).toHaveBeenCalledTimes(3));
    await early.answer(providedList([providedConnection({ model_notes: NOTES })]));
    expect(recommend('house-fast')).toBeChecked();
  });

  it('goes back, and says why, when it is not saved', async () => {
    vi.mocked(api.setOperatorModelNotes).mockRejectedValue(
      refusal('operator_model_note_unknown_model', 'Not listed.', 422),
    );
    render(<AdminModelsPage />);
    const house = await screen.findByRole('region', { name: 'House models' });
    fireEvent.click(recommend('house-fast'));
    expect(await within(house).findByRole('alert')).toHaveTextContent(
      'A model with a note is no longer listed for this key.',
    );
    await waitFor(() => expect(recommend('house-fast')).not.toBeChecked());
  });
});
