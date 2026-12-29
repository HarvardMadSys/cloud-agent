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

type Notes = Parameters<typeof api.setOperatorModelNotes>[1];

const NOTES: Notes = { 'house-deep': { description: 'Strongest', recommended: false } };

/** The server's notes, which a save replaces. A test changes them as another tab does. */
let stored: Notes;
/** Answers the save that is out, once the test holds the saves. */
let answerSave: (() => Promise<void>) | null;

/** Saves wait for `answerSave` from now on. What they send is stored when they are answered. */
function holdSaves() {
  vi.mocked(api.setOperatorModelNotes).mockImplementation((_id, notes) => {
    const save = held<api.OperatorModelConnection>();
    answerSave = () => {
      stored = notes;
      return save.answer(providedConnection({ model_notes: notes }));
    };
    return save.promise;
  });
}
const saves = () => vi.mocked(api.setOperatorModelNotes).mock.calls.map(([, notes]) => notes);

async function openNotes() {
  render(<AdminModelsPage />);
  return openNotesDialog();
}
async function openNotesDialog() {
  fireEvent.click(await screen.findByRole('button', { name: 'Actions for House models' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Notes for users' }));
  return screen.getByRole('dialog', { name: 'Notes for users' });
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  vi.mocked(api.getOperatorModelUsage).mockResolvedValue({ rows: [], truncated: false });
  stored = NOTES;
  vi.mocked(api.listOperatorModelConnections).mockImplementation(async () =>
    providedList([providedConnection({ model_notes: stored })]),
  );
  vi.mocked(api.setOperatorModelNotes).mockImplementation(async (_id, notes) => {
    stored = notes;
    return providedConnection({ model_notes: notes });
  });
});
afterEach(cleanup);

describe('the notes users read about provided models', () => {
  it('shows each model’s note, saves them all at once, and leaves what is recommended as it was', async () => {
    stored = { ...NOTES, 'house-fast': { description: '', recommended: true } };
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

  it('keeps a recommendation that is still being saved', async () => {
    holdSaves();
    render(<AdminModelsPage />);
    fireEvent.click(await screen.findByRole('switch', { name: 'Recommend house-fast' }));
    await waitFor(() => expect(saves()).toHaveLength(1));
    const form = await openNotesDialog();
    fireEvent.change(within(form).getByLabelText('Note for house-deep'), {
      target: { value: 'Deep' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    await answerSave!();
    await waitFor(() => expect(saves()).toHaveLength(2));
    expect(saves()[1]).toEqual({
      'house-deep': { description: 'Deep', recommended: false },
      'house-fast': { description: '', recommended: true },
    });
    await answerSave!();
    expect(screen.getByRole('switch', { name: 'Recommend house-fast' })).toBeChecked();
  });

  it('changes only the notes written here, and keeps what another tab saved since', async () => {
    const form = await openNotes();
    stored = {
      'house-deep': { description: 'From the other tab', recommended: true },
    };
    fireEvent.change(within(form).getByLabelText('Note for house-fast'), {
      target: { value: 'Fast' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(saves()).toEqual([
      {
        'house-deep': { description: 'From the other tab', recommended: true },
        'house-fast': { description: 'Fast', recommended: false },
      },
    ]);
  });

  it('sends nothing when no note was changed', async () => {
    const form = await openNotes();
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(api.setOperatorModelNotes).not.toHaveBeenCalled();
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
    holdSaves();
    render(<AdminModelsPage />);
    await screen.findByRole('region', { name: 'House models' });
    expect(recommend('house-deep')).not.toBeChecked();

    fireEvent.click(recommend('house-deep'));
    expect(recommend('house-deep')).toBeChecked();
    await waitFor(() => expect(saves()).toHaveLength(1));
    fireEvent.click(recommend('house-fast'));
    expect(recommend('house-fast')).toBeChecked();
    const notes = { 'house-deep': { description: 'Strongest', recommended: true } };
    expect(saves()).toEqual([notes]);

    await answerSave!();
    const both = { ...notes, 'house-fast': { description: '', recommended: true } };
    await waitFor(() => expect(saves()).toEqual([notes, both]));
    await answerSave!();
    expect(recommend('house-deep')).toBeChecked();
    expect(recommend('house-fast')).toBeChecked();
    expect(saves()).toHaveLength(2);
  });

  it('keeps a note that another tab saved since the page read them', async () => {
    render(<AdminModelsPage />);
    await screen.findByRole('region', { name: 'House models' });
    const theirs = { 'house-deep': { description: 'From the other tab', recommended: false } };
    stored = theirs;
    fireEvent.click(recommend('house-fast'));
    await waitFor(() =>
      expect(saves()).toEqual([
        { ...theirs, 'house-fast': { description: '', recommended: true } },
      ]),
    );
  });

  it('is not undone by a read of the list that was sent before it', async () => {
    render(<AdminModelsPage />);
    await screen.findByRole('region', { name: 'House models' });
    cleanup();
    // The page opens with what it read last, and reads again.
    const early = held<ReturnType<typeof providedList>>();
    vi.mocked(api.listOperatorModelConnections).mockReturnValueOnce(early.promise);
    render(<AdminModelsPage />);
    fireEvent.click(recommend('house-fast'));
    await waitFor(() => expect(saves()).toHaveLength(1));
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
