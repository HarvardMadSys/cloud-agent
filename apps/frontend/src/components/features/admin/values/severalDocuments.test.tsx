// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, describe, expect, it } from 'vitest';

import { openReview, saveBar, saveIn } from './editingTestHelpers';
import { Editor, field, saver } from './editorTestFixture';
import type { SaveOutcome, SettingField } from './types';

const CHOICES = [
  { value: 'observe', label: 'Watches the lease' },
  { value: 'manage', label: 'Manages the lease', consequence: 'The provider is asked for time.' },
];
/** The same setting of two servers, and two of the lease of one, as one editor holds them. */
const FIELDS = [
  field('elm-turns', 'number', { document: 'server', host: 'elm', label: 'Turns on elm' }),
  field('oak-turns', 'number', { document: 'server', host: 'oak', label: 'Turns on oak' }),
  field('mode', 'choice', {
    document: 'lease',
    allocation: 'oak-1',
    label: 'This deployment',
    default: 'observe',
    choices: CHOICES,
  }),
];
const INITIAL = { 'elm-turns': 4, 'oak-turns': 4 };

const editor = (answers: SaveOutcome[] = []) => {
  const server = saver(answers);
  const draw = (fields: SettingField[], whyGone?: (field: SettingField) => string) => (
    <Editor fields={fields} initial={INITIAL} server={server} whyGone={whyGone} />
  );
  const { rerender } = render(draw(FIELDS));
  /** The page holds only `fields` from now on. */
  const hold = (...of: Parameters<typeof draw>) => rerender(draw(...of));
  return { ...server, hold };
};
const type = (name: string, value: string) =>
  fireEvent.change(screen.getByRole('textbox', { name }), { target: { value } });
const choose = (label: string) => {
  fireEvent.click(screen.getByRole('combobox', { name: 'This deployment' }));
  fireEvent.click(screen.getByRole('option', { name: label }));
};

afterEach(() => {
  act(() => toast.remove());
  cleanup();
});

describe('the values of several servers and a lease in one editor', () => {
  it('are sent with the server or the lease that each is of', async () => {
    const server = editor();
    type('Turns on elm', '6');
    choose('Manages the lease');
    saveIn(await openReview());
    await screen.findByText('2 settings saved');
    expect(server.sent[0].changes).toEqual([
      { document: 'server', host: 'elm', key: 'elm-turns', from: 4, to: 6, revision: 1 },
      {
        document: 'lease',
        allocation: 'oak-1',
        key: 'mode',
        from: 'observe',
        to: 'manage',
        revision: 1,
      },
    ]);
  });

  it('take back each with the revision of its own document', async () => {
    const saved = [
      { document: 'server', host: 'elm', revision: 7 },
      { document: 'server', host: 'oak', revision: 3 },
      { document: 'lease', allocation: 'oak-1', revision: 5 },
    ];
    const server = editor([{ saved }]);
    type('Turns on elm', '6');
    type('Turns on oak', '8');
    choose('Manages the lease');
    saveIn(await openReview());
    await screen.findByText('3 settings saved');
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await screen.findByText('Changed back');
    expect(server.sent[1].changes.map(({ key, to, revision }) => [key, to, revision])).toEqual([
      ['elm-turns', 4, 7],
      ['oak-turns', 4, 3],
      ['mode', null, 5],
    ]);
  });

  it('say a refusal of a setting that is not changed at a change of the same server', async () => {
    const message = 'This server cannot take that.';
    editor([{ refused: [{ document: 'server', host: 'oak', key: 'other', message }] }]);
    type('Turns on elm', '6');
    type('Turns on oak', '8');
    const dialog = await openReview();
    saveIn(dialog);
    const said = await within(dialog).findByText(message);
    const [elm, oak] = within(dialog).getAllByRole('listitem');
    expect(oak).toContainElement(said);
    expect(elm).not.toContainElement(said);
  });

  it('stay in the bar when their setting is gone, and come back with it', async () => {
    const { sent, hold } = editor();
    type('Turns on elm', '6');
    choose('Manages the lease');
    hold(FIELDS.slice(0, 2), ({ allocation }) => `Lease ${allocation} has ended.`);
    const bar = within(saveBar());
    expect(bar.getByText('1 unsaved change')).toBeVisible();
    expect(
      bar.getByText('This deployment will not be saved. Lease oak-1 has ended.'),
    ).toBeVisible();

    saveIn(await openReview());
    await screen.findByText('1 setting saved');
    expect(sent[0].changes.map(({ key }) => key)).toEqual(['elm-turns']);
    expect(saveBar()).toHaveClass('visible');
    // A reload asks first.
    expect(fireEvent(window, new Event('beforeunload', { cancelable: true }))).toBe(false);

    hold(FIELDS);
    expect(bar.queryByText(/will not be saved/)).toBeNull();
    expect(bar.getByText('1 unsaved change')).toBeVisible();
    expect(screen.getByRole('combobox', { name: 'This deployment' })).toHaveTextContent(
      'Manages the lease',
    );
  });

  /** A save that is out until it is answered. */
  function held() {
    let answer: (outcome: SaveOutcome) => void = () => {};
    const server = editor();
    server.save.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    return { ...server, answer: (outcome: SaveOutcome) => act(async () => answer(outcome)) };
  }
  const refused = { failed: 'The provider cannot be reached.' };

  it('are counted once while a save is out, though their setting goes', async () => {
    const { hold, answer } = held();
    type('Turns on elm', '6');
    choose('Manages the lease');
    const dialog = await openReview();
    saveIn(dialog);
    hold(FIELDS.slice(0, 2));
    expect(within(dialog).getAllByRole('listitem')).toHaveLength(2);
    expect(screen.queryByText(/will not be saved/)).toBeNull();
    await answer(refused);
    expect(within(dialog).getAllByRole('listitem')).toHaveLength(1);
    expect(within(dialog).getByText(refused.failed)).toBeVisible();
    expect(screen.getByText(/^This deployment will not be saved/)).toBeInTheDocument();
  });

  it('say why the save failed where nothing of it is left to review', async () => {
    const { hold, answer } = held();
    choose('Manages the lease');
    saveIn(await openReview());
    hold(FIELDS.slice(0, 2));
    await answer(refused);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByText(refused.failed)).toBeVisible();
    expect(screen.getByText(/^This deployment will not be saved/)).toBeVisible();
  });

  it('do not say so of values that are there after all, while the save is looked for', async () => {
    const { answer, store } = held();
    type('Turns on elm', '6');
    saveIn(await openReview());
    act(() => void store.set!([{ ...FIELDS[0], from: 4, to: 6, revision: 1 }]));
    await answer({ ...refused, look: () => new Promise(() => {}) });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(saveBar()).toHaveClass('invisible');
    expect(screen.queryByText(refused.failed)).toBeNull();
  });

  it('are discarded with their setting gone, and offered back', async () => {
    const { hold } = editor();
    type('Turns on elm', '6');
    hold(FIELDS.slice(1));
    const said = 'Turns on elm will not be saved. It does not apply any more.';
    expect(within(saveBar()).getByText(said)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Discard Turns on elm' }));
    expect(saveBar()).toHaveClass('invisible');
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    expect(saveBar()).toHaveClass('visible');
  });

  it('are none where a secret was opened and not entered', () => {
    const { hold } = editor();
    const secret = field('token', 'secret', { label: 'Token' });
    hold([...FIELDS, secret]);
    fireEvent.click(screen.getByRole('button', { name: 'Add Token' }));
    hold(FIELDS);
    expect(saveBar()).toHaveClass('invisible');
  });

  it('say what follows from a choice, only where it is the new one', async () => {
    editor();
    choose('Manages the lease');
    const dialog = await openReview();
    expect(within(dialog).getByText('The provider is asked for time.')).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    choose('Watches the lease');
    type('Turns on elm', '6');
    expect(await openReview()).not.toHaveTextContent('The provider is asked for time.');
  });
});
