// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, describe, expect, it } from 'vitest';

import { openReview, saveIn } from './editingTestHelpers';
import { Editor, field, saver } from './editorTestFixture';
import type { SaveOutcome } from './types';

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
  render(<Editor fields={FIELDS} initial={INITIAL} server={server} />);
  return server;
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
