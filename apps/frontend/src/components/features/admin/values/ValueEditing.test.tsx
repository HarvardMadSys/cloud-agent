// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/providers/ToastProvider';
import { UI_DURATION_EXIT_MS } from '@/lib/motion';
import { deferred } from '@/test/deferred';

import { openReview, saveBar, saveIn } from './editingTestHelpers';
import { Editor, field, saver } from './editorTestFixture';
import type { Replaced, SaveOutcome } from './types';
import { useValueEditor, type ValueEditorOptions, type ValueReader } from './useValueEditor';
import type { ConsequenceCount } from './ValueReview';
import { idOf } from './words';

const FIELDS = [
  field('turns', 'number', { label: 'Running turns', default: 4, minimum: 1, maximum: 100 }),
  field('longest', 'number', {
    label: 'Longest turn',
    unit: 'seconds',
    default: 7200,
    appliesTo: 'New turns',
    consequence: { when: 'lowered', text: 'Longer turns are stopped at the new limit.' },
  }),
  field('host', 'text', { label: 'Mail server', path: ['Email', 'SMTP'] }),
  field('password', 'secret', { label: 'Mail password', path: ['Email', 'SMTP'] }),
];
const INITIAL = { turns: 6, longest: 14_400, host: 'smtp.example.org', password: true };

const editor = (props: Partial<Parameters<typeof Editor>[0]> = {}) => {
  const server = props.server ?? saver();
  render(<Editor fields={FIELDS} initial={INITIAL} server={server} {...props} />);
  return server;
};
const type = (name: string, value: string) =>
  fireEvent.change(screen.getByRole('textbox', { name }), { target: { value } });

afterEach(async () => {
  // A message that is leaving is taken away by its id, which one of the next test may have.
  await waitFor(() => expect(document.querySelector('[data-state="leaving"]')).toBeNull());
  act(() => toast.remove());
  cleanup();
});

describe('unsaved changes', () => {
  it('are counted with their sections, and Undo or the old value takes one away', () => {
    editor();
    expect(saveBar()).toHaveAttribute('inert');
    type('Running turns', '8');
    type('Mail server', 'mail.example.org');
    expect(saveBar()).not.toHaveAttribute('inert');
    expect(saveBar()).toHaveTextContent('2 unsaved changesTasks, Email');
    expect(screen.getByText('Was 6')).toBeVisible();

    type('Running turns', '6');
    expect(saveBar()).toHaveTextContent('1 unsaved changeEmail');
    fireEvent.click(screen.getByRole('button', { name: 'Undo Mail server' }));
    expect(screen.getByRole('textbox', { name: 'Mail server' })).toHaveValue('smtp.example.org');
    expect(screen.getByRole('textbox', { name: 'Mail server' })).toHaveFocus();
    expect(saveBar()).toHaveAttribute('inert');
  });

  it('are taken back in one field with Escape', () => {
    editor();
    type('Mail server', 'mail.example.org');
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Mail server' }), { key: 'Escape' });
    expect(screen.getByRole('textbox', { name: 'Mail server' })).toHaveValue('smtp.example.org');
  });

  it('stay where Escape is for the input method', () => {
    editor();
    type('Mail server', 'mail.example.org');
    const server = screen.getByRole('textbox', { name: 'Mail server' });
    fireEvent.keyDown(server, { key: 'Escape', isComposing: true });
    expect(server).toHaveValue('mail.example.org');
  });

  it('come back after Discard', async () => {
    editor();
    type('Running turns', '8');
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Discard' }));
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveValue('6');
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveFocus();
    await screen.findByText('1 change discarded');
    const undo = screen.getByRole('button', { name: 'Undo' });
    undo.focus();
    fireEvent.click(undo);
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveValue('8');
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveFocus();
  });

  it('come back after Discard with the revision they were made from', async () => {
    const server = editor();
    fireEvent.click(screen.getByRole('button', { name: /^Replace/ }));
    fireEvent.change(document.getElementById('control-password')!, { target: { value: 'mine' } });
    fireEvent.click(screen.getByText('Somebody else saves'));
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Discard' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    const dialog = await openReview();
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    // Somebody may have replaced it in the save after that one, which only the server can tell.
    expect(server.sent[0].changes).toEqual([
      { document: 'settings', key: 'password', from: true, to: 'mine', revision: 1 },
    ]);
  });

  it('do not come back after Discard where they were saved meanwhile', async () => {
    editor();
    type('Running turns', '12');
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Discard' }));
    fireEvent.click(screen.getByText('Somebody else saves'));
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveValue('12');
    expect(saveBar()).toHaveAttribute('inert');
    // What I enter next, I enter over theirs.
    type('Running turns', '9');
    expect(await openReview()).toHaveTextContent('From12to9');
  });

  it('are not offered back once their editor is gone', async () => {
    const { unmount } = render(<Editor fields={FIELDS} initial={INITIAL} server={saver()} />);
    type('Running turns', '8');
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Discard' }));
    await screen.findByText('1 change discarded');
    unmount();
    render(<ToastProvider />);
    expect(screen.queryByText('1 change discarded')).not.toBeInTheDocument();
  });

  it('are not reviewed while a value is not allowed, which the bar leads to', () => {
    const onShow = vi.fn();
    editor({ onShow });
    type('Mail server', 'mail.example.org');
    type('Running turns', '0');
    expect(screen.getByRole('alert')).toHaveTextContent('Between 1 and 100.');
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toBeInvalid();
    const review = within(saveBar()).getByRole('button', { name: 'Review' });
    expect(review).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(review);
    expect(onShow).toHaveBeenCalledWith(FIELDS[0]);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    type('Running turns', '');
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a number.');
  });

  it('say at the bar and at the address that a saved secret is to be entered again', async () => {
    const onShow = vi.fn();
    const why = 'Enter Mail password again, or remove it, to change Mail server.';
    editor({
      fields: FIELDS.map((one) => (one.key === 'password' ? { ...one, sentTo: ['host'] } : one)),
      onShow,
      check: (changes): Record<string, string> =>
        changes.some(({ key }) => key === 'host') && !changes.some(({ key }) => key === 'password')
          ? { [idOf(FIELDS[3])]: why }
          : {},
    });
    type('Running turns', '8');
    expect(screen.queryByRole('button', { name: 'Enter Mail password again' })).toBeNull();
    type('Mail server', 'mail.example.org');
    const review = within(saveBar()).getByRole('button', { name: 'Review' });
    fireEvent.pointerEnter(review, { pointerType: 'mouse' });
    await waitFor(() => expect(review).toHaveAccessibleDescription(why));
    const server = screen.getByRole('textbox', { name: 'Mail server' });
    expect(server).toHaveAccessibleDescription(/Enter Mail password again$/);
    fireEvent.click(screen.getByRole('button', { name: 'Enter Mail password again' }));
    expect(onShow).toHaveBeenCalledWith(expect.objectContaining({ key: 'password' }));
    fireEvent.click(screen.getByRole('button', { name: 'Replace Mail password' }));
    fireEvent.change(screen.getByLabelText('Mail password'), { target: { value: 'new' } });
    expect(screen.queryByRole('button', { name: 'Enter Mail password again' })).toBeNull();
    expect(review).toHaveAttribute('aria-disabled', 'false');
  });

  it('leave out a setting that no longer applies, and keep it for when it does', () => {
    editor({
      applies: (one, valueOf) => one.key !== 'password' || valueOf({ ...one, key: 'host' }) !== '',
    });
    fireEvent.click(screen.getByRole('button', { name: 'Replace Mail password' }));
    fireEvent.change(screen.getByLabelText('Mail password'), { target: { value: 'new' } });
    type('Mail server', '');
    expect(screen.queryByLabelText('Mail password')).not.toBeInTheDocument();
    expect(saveBar()).toHaveTextContent('1 unsaved change');
    type('Mail server', 'mail.example.org');
    expect(screen.getByLabelText('Mail password')).toHaveValue('new');
    expect(saveBar()).toHaveTextContent('2 unsaved changes');
  });
});

it('keeps apart settings of one name in two documents', () => {
  const archive = field('enabled', 'boolean', { document: 'archive' });
  const compute = field('enabled', 'boolean', { document: 'compute' });
  const options: ValueEditorOptions = {
    fields: [archive, compute],
    savedOf: (one) => ({ value: one === archive, revision: 1 }),
    save: saver().save,
    // Each applies while its own value is on.
    applies: (one, valueOf) => valueOf(one) === true,
  };
  const { result } = renderHook(() => useValueEditor(options));
  expect(result.current.fields).toEqual([archive]);
  act(() => result.current.edit(compute, true));
  expect(result.current.fields).toEqual([archive, compute]);
  expect(result.current.unsaved.map(({ field: one }) => one)).toEqual([compute]);
});

describe('the review', () => {
  it('shows each change with where it is, what it is about and what follows', async () => {
    editor();
    type('Longest turn', '3');
    const dialog = await openReview();
    expect(dialog).toHaveAccessibleName('Review 1 change');
    expect(within(dialog).getByText('Tasks › Limits')).toBeVisible();
    expect(within(dialog).getByRole('heading', { name: 'Longest turn' })).toBeVisible();
    expect(within(dialog).getByText('Applies to new turns')).toBeVisible();
    expect(within(dialog).getByText('4 hours')).toBeVisible();
    expect(within(dialog).getByText('3 hours')).toBeVisible();
    expect(within(dialog).getByText('Longer turns are stopped at the new limit.')).toBeVisible();
    expect(within(dialog).getByRole('button', { name: 'Save' })).toHaveFocus();
    expect(within(dialog).queryByLabelText(/Note/)).not.toBeInTheDocument();
  });

  it('saves them together, with the note, and says so', async () => {
    const server = editor({ takesNote: true });
    type('Running turns', '8');
    type('Mail server', '');
    const dialog = await openReview();
    fireEvent.change(within(dialog).getByRole('textbox', { name: /^Note/ }), {
      target: { value: ' For the course. ' },
    });
    fireEvent.keyDown(document.activeElement!, { key: 'Enter', ctrlKey: true });
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(server.sent).toEqual([
      {
        note: 'For the course.',
        changes: [
          { document: 'settings', key: 'turns', from: 6, to: 8, revision: 1 },
          { document: 'settings', key: 'host', from: 'smtp.example.org', to: '', revision: 1 },
        ],
      },
    ]);
    expect(await screen.findByText('2 settings saved')).toBeVisible();
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveValue('8');
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveFocus();
    expect(saveBar()).toHaveAttribute('inert');
  });

  it('says what replacing a key that is in use does, and nothing for a first one', async () => {
    const key = field('signing', 'secret', {
      label: 'Server signing key',
      consequence: {
        when: 'changed',
        text: 'Running turns end, and every server must be set up again.',
      },
    });
    const enter = async (button: string) => {
      fireEvent.click(screen.getByRole('button', { name: button }));
      fireEvent.change(screen.getByLabelText('Server signing key'), { target: { value: 'new' } });
      return openReview();
    };
    editor({ fields: [key], initial: { signing: true } });
    expect(await enter('Replace Server signing key')).toHaveTextContent('Running turns end');
    cleanup();
    editor({ fields: [key], initial: { signing: false } });
    expect(await enter('Add Server signing key')).not.toHaveTextContent('Running turns end');
  });

  it('says of a change what it does together with the others', async () => {
    const provider = field('provider', 'text', {
      label: 'Provider',
      warn: () => 'Said under the row.',
      warnInReview: (valueOf) =>
        valueOf({ document: 'settings', key: 'on' }) ? 'The old settings do not carry over.' : null,
    });
    const on = field('on', 'boolean', { label: 'Pool' });
    render(<Editor fields={[provider, on]} initial={{ on: true }} server={saver()} />);
    fireEvent.change(document.getElementById('control-provider')!, { target: { value: 'b' } });
    const dialog = await openReview();
    expect(dialog).toHaveTextContent('The old settings do not carry over.');
    expect(dialog).not.toHaveTextContent('Said under the row.');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close review' }));
    fireEvent.click(document.getElementById('control-on')!);
    expect(await openReview()).toHaveTextContent('Said under the row.');
  });

  it('leaves one out, and closes with the last', async () => {
    editor();
    type('Running turns', '8');
    type('Mail server', 'mail.example.org');
    const dialog = await openReview();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Leave out Running turns' }));
    expect(dialog).toHaveAccessibleName('Review 1 change');
    expect(within(dialog).getByRole('button', { name: 'Save' })).toHaveFocus();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Leave out Mail server' }));
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveValue('6');
  });

  it('opens with Ctrl and S, and not without a change', async () => {
    editor();
    fireEvent.keyDown(document.body, { key: 's', ctrlKey: true });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    type('Running turns', '8');
    fireEvent.keyDown(document.body, { key: 's', ctrlKey: true });
    expect(await screen.findByRole('dialog', { name: 'Review 1 change' })).toBeVisible();
  });

  it('says a refusal at the change it names, and lets it be saved again', async () => {
    const refused: SaveOutcome = {
      refused: [{ document: 'settings', key: 'host', message: 'No server answers there.' }],
    };
    const onShow = vi.fn();
    const server = editor({ server: saver([refused]), onShow });
    type('Running turns', '8');
    type('Mail server', 'nowhere.example.org');
    let dialog = await openReview();
    saveIn(dialog);
    const said = await within(dialog).findByRole('alert');
    expect(said).toHaveTextContent('No server answers there.');
    expect(said.closest('li')).toHaveTextContent('Mail server');
    expect(within(dialog).getByRole('button', { name: 'Save' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.getByRole('alert')).toHaveTextContent('No server answers there.');
    expect(onShow).toHaveBeenCalledExactlyOnceWith(FIELDS[2]);
    dialog = await openReview();
    saveIn(dialog);
    expect(await screen.findByText('2 settings saved')).toBeVisible();
    expect(server.sent).toHaveLength(2);
  });

  it('says a refusal of a setting that is not in it at one that is', async () => {
    const refused: SaveOutcome = {
      refused: [{ document: 'settings', key: 'password', message: 'Enter the password again.' }],
    };
    editor({ server: saver([refused]) });
    type('Running turns', '8');
    type('Mail server', 'mail.example.org');
    const dialog = await openReview();
    saveIn(dialog);
    const said = await within(dialog).findByRole('alert');
    expect(said).toHaveTextContent('Enter the password again.');
    expect(said.closest('li')).toHaveTextContent('Mail server');
  });

  it('says a refusal of a saved secret at the change of where it is sent', async () => {
    const message = 'Enter the private key again.';
    editor({
      fields: [
        field('app_id', 'text', { label: 'App ID', path: ['GitHub'] }),
        field('private_key', 'secret', { path: ['GitHub'], sentTo: ['api_url'] }),
        field('api_url', 'text', { label: 'API address', path: ['Requests'] }),
      ],
      initial: {},
      server: saver([{ refused: [{ document: 'settings', key: 'private_key', message }] }]),
    });
    type('App ID', '4711');
    type('API address', 'https://github.example.org');
    const dialog = await openReview();
    saveIn(dialog);
    const said = await within(dialog).findByRole('alert');
    expect(said).toHaveTextContent(message);
    expect(said.closest('li')).toHaveTextContent('API address');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.getByLabelText('API address')).toHaveAccessibleDescription(/private key again/);
  });

  it('keeps the changes when nothing could be saved, and says why', async () => {
    const server = editor({ server: saver([{ failed: 'The server did not answer.' }]) });
    type('Running turns', '8');
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'The server did not answer.',
    );
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(server.sent).toHaveLength(2);
  });

  it('leaves a change that was entered while it was saving', async () => {
    const answer = deferred<SaveOutcome>();
    const server = saver();
    server.save.mockImplementationOnce(() => answer.promise);
    editor({ server });
    type('Running turns', '8');
    saveIn(await openReview());
    type('Running turns', '9');
    await act(async () => answer.resolve({ saved: [{ document: 'settings', revision: 2 }] }));
    expect(screen.getByRole('textbox', { name: 'Running turns', hidden: true })).toHaveValue('9');
    expect(saveBar()).toHaveTextContent('1 unsaved change');
  });

  it('sends one save at a time and stays open meanwhile', async () => {
    const answer = deferred<SaveOutcome>();
    const server = saver();
    server.save.mockImplementationOnce(() => answer.promise);
    editor({ server });
    type('Running turns', '8');
    const dialog = await openReview();
    saveIn(dialog);
    const button = await within(dialog).findByRole('button', { name: 'Saving' });
    fireEvent.click(button);
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(dialog).toBeVisible();
    expect(server.save).toHaveBeenCalledTimes(1);
    await act(async () => answer.resolve({ saved: [] }));
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
  });

  it('waits for what a change is counted to do, again where somebody else changed it', async () => {
    let counted = () => {};
    const Count: ConsequenceCount = ({ change, onCounted }) => {
      counted = onCounted;
      return <>Stops 3 turns of {String(change.from)}.</>;
    };
    editor({
      fields: [
        field('turns', 'number', {
          label: 'Running turns',
          consequence: { when: 'changed', count: 'stopped' },
        }),
      ],
      initial: { turns: 6 },
      counts: { stopped: Count },
      server: saver([
        { conflicts: [{ document: 'settings', key: 'turns', value: 12, revision: 4 }] },
      ]),
    });
    type('Running turns', '8');
    const dialog = await openReview();
    expect(within(dialog).getByText('Stops 3 turns of 6.')).toBeVisible();
    const save = within(dialog).getByRole('button', { name: 'Save' });
    expect(save).toHaveAttribute('aria-disabled', 'true');
    act(() => counted());
    expect(save).toHaveAttribute('aria-disabled', 'false');

    fireEvent.click(save);
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Keep mine' }));
    fireEvent.click(screen.getByText('Somebody else saves'));
    expect(within(dialog).getByText('Stops 3 turns of 12.')).toBeVisible();
    expect(save).toHaveAttribute('aria-disabled', 'true');
    act(() => counted());
    expect(save).toHaveAttribute('aria-disabled', 'false');
  });

  it('is opened again without what the last save failed with', async () => {
    editor({ server: saver([{ failed: 'The connection was lost.' }]) });
    type('Running turns', '8');
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByText('The connection was lost.')).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(await openReview()).not.toHaveTextContent('The connection was lost.');
  });
});

describe('a change by somebody else', () => {
  const theirs: SaveOutcome = {
    conflicts: [
      {
        document: 'settings',
        key: 'turns',
        value: 12,
        revision: 4,
        by: 'Ben Holt',
        at: new Date(Date.now() - 125_000).toISOString(),
      },
    ],
  };

  it('is asked about in the review, and Keep mine saves over it', async () => {
    const server = editor({ server: saver([theirs]) });
    type('Running turns', '8');
    const dialog = await openReview();
    saveIn(dialog);
    const question = await within(dialog).findByRole('group', {
      name: 'Running turns was changed meanwhile',
    });
    expect(question).toHaveTextContent('Ben Holt changed this to 12, 2 minutes ago.');
    expect(within(question).getByRole('button', { name: 'Keep Ben’s' })).toBeVisible();
    fireEvent.click(within(question).getByRole('button', { name: 'Keep mine' }));
    fireEvent.click(screen.getByText('Somebody else saves'));
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(server.sent[1].changes).toEqual([
      { document: 'settings', key: 'turns', from: 12, to: 8, revision: 4 },
    ]);
  });

  it('is asked about at once where it was read already, and Keep theirs drops mine', async () => {
    const server = editor();
    type('Running turns', '8');
    type('Mail server', 'mail.example.org');
    fireEvent.click(screen.getByText('Somebody else saves'));
    const dialog = await openReview();
    expect(within(dialog).getByRole('button', { name: 'Keep mine' })).toHaveFocus();
    expect(within(dialog).getByText('This was changed to 12 meanwhile.')).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Keep theirs' }));
    await waitFor(() => expect(dialog).toHaveAccessibleName('Review 1 change'));
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(server.sent[0].changes.map(({ key }) => key)).toEqual(['host']);
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveValue('12');
  });

  it('leaves the revision of the other changes as it was', async () => {
    const server = editor({ server: saver([theirs]) });
    type('Running turns', '8');
    type('Mail server', 'mail.example.org');
    const dialog = await openReview();
    saveIn(dialog);
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Keep mine' }));
    fireEvent.click(screen.getByText('Somebody else saves'));
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    // Somebody may have changed the mail server in between, which only the server can tell.
    expect(server.sent[1].changes.map(({ key, revision }) => [key, revision])).toEqual([
      ['turns', 4],
      ['host', 1],
    ]);
  });

  describe('of which no record says what it was', () => {
    const secret = (sentTo?: string[]) => [
      ...FIELDS.slice(0, 3),
      field('password', 'secret', { label: 'Mail password', path: ['Email', 'SMTP'], sentTo }),
    ];
    const ask = async (value: boolean, { sentTo = ['host'], host = '' } = {}) => {
      const said = { document: 'settings', key: 'password', value, revision: 4 };
      editor({
        fields: secret(sentTo),
        initial: { ...INITIAL, password: false },
        server: saver([{ conflicts: [said] }]),
      });
      if (host) type('Mail server', host);
      fireEvent.click(screen.getByRole('button', { name: /^Add/ }));
      fireEvent.change(document.getElementById('control-password')!, { target: { value: 'mine' } });
      const dialog = await openReview();
      saveIn(dialog);
      return within(dialog).findByRole('group', { name: /changed meanwhile$/ });
    };
    const UNKNOWN = 'Somebody changed settings meanwhile, and it is not known which.';

    it('says so of a secret that is as it was, and where it would be sent now', async () => {
      const question = await ask(false);
      expect(question).toHaveAccessibleName('Mail password: settings were changed meanwhile');
      expect(question).toHaveTextContent(
        `${UNKNOWN}Mail server is now smtp.example.org.Your new mail password would be sent there.`,
      );
      expect(within(question).getByRole('button', { name: 'Send it there' })).toBeVisible();
    });

    it('does not name a place that I change myself', async () => {
      const question = await ask(false, { host: 'mine.example.org' });
      expect(question).toHaveTextContent(new RegExp(`^${UNKNOWN}Keep mineKeep theirs$`));
    });

    it('says so of a value that is as it was', async () => {
      const said = { document: 'settings', key: 'turns', value: 6, revision: 4 };
      const server = editor({ server: saver([{ conflicts: [said] }]) });
      type('Running turns', '8');
      const dialog = await openReview();
      saveIn(dialog);
      const question = await within(dialog).findByRole('group', {
        name: 'Running turns: settings were changed meanwhile',
      });
      expect(question).toHaveTextContent(`${UNKNOWN}Keep mineKeep theirs`);
      fireEvent.click(within(question).getByRole('button', { name: 'Keep mine' }));
      saveIn(dialog);
      await waitFor(() => expect(dialog).not.toBeInTheDocument());
      expect(server.sent[1].changes).toEqual([
        { document: 'settings', key: 'turns', from: 6, to: 8, revision: 4 },
      ]);
    });

    it('says that a secret was set where it was not before', async () => {
      const question = await ask(true, { sentTo: [] });
      expect(question).toHaveTextContent(/^This was set meanwhile\.Keep mine/);
    });
  });

  it('is nothing to ask about where it is the value I want', async () => {
    editor();
    type('Running turns', '12');
    fireEvent.click(screen.getByText('Somebody else saves'));
    expect(saveBar()).toHaveAttribute('inert');
    // What I enter next, I enter over theirs.
    type('Running turns', '9');
    const dialog = await openReview();
    expect(dialog).toHaveTextContent('From12to9');
    expect(within(dialog).queryByRole('button', { name: 'Keep mine' })).not.toBeInTheDocument();
  });

  it.each(['a save of mine whose answer was lost', 'a save by somebody else'])(
    'ends my change with %s, and it does not come back when the value changes again',
    async (how) => {
      const server = saver();
      const page = (turns: number) => (
        <Editor fields={FIELDS} initial={INITIAL} server={server} theirs={{ turns }} />
      );
      const { rerender } = render(page(8));
      type('Running turns', '8');
      if (how.startsWith('a save of mine')) {
        server.save.mockImplementationOnce(async (changes) => {
          server.store.set?.(changes);
          return { failed: 'The connection was lost.' };
        });
        const dialog = await openReview();
        saveIn(dialog);
        await waitFor(() => expect(dialog).not.toBeInTheDocument());
      } else fireEvent.click(screen.getByText('Somebody else saves'));
      expect(saveBar()).toHaveAttribute('inert');
      rerender(page(6));
      fireEvent.click(screen.getByText('Somebody else saves'));
      expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveValue('6');
      expect(saveBar()).toHaveAttribute('inert');
    },
  );

  it('leaves the field of a secret open that I have not entered yet', () => {
    editor();
    fireEvent.click(screen.getByRole('button', { name: /^Replace/ }));
    expect(screen.getByLabelText('Mail password')).toHaveValue('');
    fireEvent.click(screen.getByText('Somebody else saves'));
    expect(screen.getByLabelText('Mail password')).toHaveValue('');
  });
});

describe('a change whose setting does not apply any more', () => {
  const provider = field('provider', 'text', { label: 'Send email with' });
  const fields = [provider, ...FIELDS];
  const props = {
    fields,
    initial: { ...INITIAL, provider: 'SMTP' },
    applies: ({ key }: { key: string }, valueOf: ValueReader) =>
      key !== 'host' || valueOf(provider) === 'SMTP',
    governor: () => provider,
  };

  it('is named with why, asked about before leaving, and can be discarded', async () => {
    editor({ ...props, theirs: { provider: 'Tencent' } });
    type('Mail server', 'mail.example.org');
    expect(saveBar()).toHaveTextContent('1 unsaved changeEmail');
    fireEvent.click(screen.getByText('Somebody else saves'));
    const said = 'Mail server will not be saved. Send email with is now Tencent.';
    expect(saveBar()).toHaveTextContent(said);
    expect(saveBar()).not.toHaveAttribute('inert');
    expect(within(saveBar()).queryByRole('button', { name: 'Review' })).toBeNull();

    type('Running turns', '8');
    expect(saveBar()).toHaveTextContent(`${said}Discard1 unsaved changeTasks`);
    const dialog = await openReview();
    expect(dialog).toHaveAccessibleName('Review 1 change');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));

    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Discard Mail server' }));
    expect(saveBar()).not.toHaveTextContent('Mail server');
    expect(within(saveBar()).getByRole('button', { name: 'Review' })).toHaveFocus();
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveValue('8');
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    expect(saveBar()).toHaveTextContent(said);
  });

  it('is still there after the others were saved', async () => {
    editor({ ...props, theirs: { provider: 'Tencent' } });
    type('Mail server', 'mail.example.org');
    fireEvent.click(screen.getByText('Somebody else saves'));
    type('Running turns', '8');
    const dialog = await openReview();
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(saveBar()).not.toHaveTextContent('unsaved change');
    expect(saveBar()).toHaveTextContent('Mail server will not be saved.');
  });

  it('is named with the reason of a setting that cannot be changed any more', () => {
    const readOnly = 'Cannot be replaced: stored credentials are encrypted with it.';
    const server = saver();
    const { rerender } = render(<Editor fields={FIELDS} initial={INITIAL} server={server} />);
    type('Mail server', 'mail.example.org');
    const locked = FIELDS.map((one) => (one.key === 'host' ? { ...one, readOnly } : one));
    rerender(<Editor fields={locked} initial={INITIAL} server={server} />);
    expect(saveBar()).toHaveTextContent(`Mail server will not be saved. ${readOnly}`);
  });
});

describe('Undo after a save', () => {
  it('saves the values from before, the default as the default', async () => {
    const server = editor({ initial: { ...INITIAL, turns: 4 } });
    type('Running turns', '8');
    type('Longest turn', '3');
    saveIn(await openReview());
    await screen.findByText('2 settings saved');
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    expect(await screen.findByText('Changed back')).toBeVisible();
    expect(server.sent[1].changes).toEqual([
      { document: 'settings', key: 'turns', from: 8, to: null, revision: 2 },
      { document: 'settings', key: 'longest', from: 10_800, to: 14_400, revision: 2 },
    ]);
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveValue('4');
  });

  it('is offered for the last save alone', async () => {
    editor();
    for (const turns of ['8', '9']) {
      type('Running turns', turns);
      const dialog = await openReview();
      saveIn(dialog);
      await waitFor(() => expect(dialog).not.toBeInTheDocument());
    }
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    await screen.findByText('Changed back');
    expect(screen.getByRole('textbox', { name: 'Running turns' })).toHaveValue('8');
  });

  it('says that it is done where the answer comes as the message with Undo goes', async () => {
    const server = editor();
    type('Running turns', '8');
    saveIn(await openReview());
    await screen.findByText('1 setting saved');
    const answer = deferred<SaveOutcome>();
    server.save.mockReturnValueOnce(answer.promise);
    vi.useFakeTimers();
    try {
      fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
      await act(async () => {
        answer.resolve({ saved: [{ document: 'settings', revision: 3 }] });
        await vi.advanceTimersByTimeAsync(0);
        // Before the page has drawn the answer.
        vi.advanceTimersByTime(UI_DURATION_EXIT_MS);
      });
      expect(screen.getByText('Changed back')).toBeVisible();
    } finally {
      vi.useRealTimers();
    }
  });

  it('is not offered where a secret was replaced, not even for the rest', async () => {
    const server = editor();
    type('Mail server', 'mail.example.org');
    fireEvent.click(screen.getByRole('button', { name: 'Replace Mail password' }));
    fireEvent.change(screen.getByLabelText('Mail password'), { target: { value: 'new' } });
    const dialog = await openReview();
    expect(within(dialog).getByText('New value')).toBeVisible();
    expect(dialog).not.toHaveTextContent('new');
    saveIn(dialog);
    expect(await screen.findByText('2 settings saved')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument();
    expect(server.sent).toHaveLength(1);
  });

  it('removes a secret that was added', async () => {
    const server = editor({ initial: { ...INITIAL, password: false } });
    fireEvent.click(screen.getByRole('button', { name: 'Add Mail password' }));
    fireEvent.change(screen.getByLabelText('Mail password'), { target: { value: 'new' } });
    saveIn(await openReview());
    await screen.findByText('1 setting saved');
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await screen.findByText('Changed back');
    expect(server.sent[1].changes).toEqual([
      { document: 'settings', key: 'password', from: true, to: null, revision: 2 },
    ]);
  });

  it('is not offered where there is nothing to bring back', async () => {
    editor();
    fireEvent.click(screen.getByRole('button', { name: 'About Mail password' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Remove' }));
    const dialog = await openReview();
    expect(within(dialog).getByText('Removed')).toBeVisible();
    expect(dialog).toHaveTextContent('Features that use it may stop working');
    saveIn(dialog);
    expect(await screen.findByText('1 setting saved')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument();
  });

  describe('of a text that the record cuts', () => {
    // In characters, as the server counts: each of these is two of JavaScript's.
    const old = `${'x'.repeat(4096)}${'😀'.repeat(900)}`;
    const TERMS = field('terms', 'longText', { label: 'Terms' });
    const cut = { start: 'x'.repeat(4096), length: 4996 };
    const save = async (replaced: Replaced) => {
      const server = saver([
        {
          saved: [
            {
              document: 'settings',
              revision: 2,
              replaced: [{ key: 'turns', previous: 6 }, replaced],
            },
          ],
        },
      ]);
      editor({ server, fields: [FIELDS[0], TERMS], initial: { turns: 6, terms: old } });
      type('Running turns', '8');
      type('Terms', 'new');
      saveIn(await openReview());
      return server;
    };
    const record = { key: 'terms', previous: `${cut.start}…`, final: 'Only the start.' };

    it('brings back the whole that the editor has', async () => {
      const server = await save({ ...record, cut });
      fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
      await screen.findByText('Changed back');
      expect(server.sent[1].changes.map(({ to }) => to)).toEqual([6, old]);
    });

    it('leaves it out where the editor has another one, and says so before', async () => {
      const server = await save({ ...record, cut: { ...cut, length: 4997 } });
      expect(await screen.findByText('2 settings saved. Undo leaves out Terms.')).toBeVisible();
      fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
      await screen.findByText('Changed back');
      expect(server.sent[1].changes.map(({ key }) => key)).toEqual(['turns']);
    });

    it('is not offered for it alone', async () => {
      const server = saver([
        { saved: [{ document: 'settings', revision: 2, replaced: [{ ...record }] }] },
      ]);
      editor({ server, fields: [TERMS], initial: { terms: old } });
      type('Terms', 'new');
      saveIn(await openReview());
      expect(
        await screen.findByText('1 setting saved. Terms cannot be changed back.'),
      ).toBeVisible();
      expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument();
    });
  });

  it('takes back only what the save changed, a default as the default', async () => {
    const saved = (...replaced: Replaced[]): SaveOutcome => ({
      saved: [{ document: 'settings', revision: 2, replaced }],
    });
    const server = editor({ server: saver([saved({ key: 'turns', previous: 4 })]) });
    type('Running turns', '8');
    type('Mail server', 'mail.example.org');
    saveIn(await openReview());
    expect(await screen.findByText('2 settings saved. Undo leaves out Mail server.')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await screen.findByText('Changed back');
    expect(server.sent[1].changes).toEqual([
      { document: 'settings', key: 'turns', from: 8, to: null, revision: 2 },
    ]);
  });

  it('says that somebody has changed the value again since', async () => {
    const server = saver();
    editor({ server });
    type('Running turns', '8');
    saveIn(await openReview());
    await screen.findByText('1 setting saved');
    server.answers.push({
      conflicts: [{ document: 'settings', key: 'turns', value: 12, revision: 4 }],
    });
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    expect(
      await screen.findByText('Not changed back. Running turns changed again since.'),
    ).toBeVisible();
  });
});

describe('the settings of one server', () => {
  const turns = () => screen.getByRole('textbox', { name: 'Running turns' });
  const server = (own?: number, everyServer = 6) => ({
    fields: [FIELDS[0]],
    initial: { turns: own },
    everyServer: { turns: everyServer },
  });
  const about = async () => {
    fireEvent.click(screen.getByRole('button', { name: 'About Running turns' }));
    return within(await screen.findByRole('dialog', { name: 'About Running turns' }));
  };
  const keep = async () =>
    fireEvent.click((await about()).getByRole('button', { name: 'Keep this value here' }));
  /** Saves, takes it back, and says what was sent both times. */
  const saveAndUndo = async (dialog: HTMLElement, { sent }: ReturnType<typeof saver>) => {
    saveIn(dialog);
    await screen.findByText('1 setting saved');
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await screen.findByText('Changed back');
    return sent.map(({ changes: [{ from, to }] }) => [from, to]);
  };

  it.each([
    ['another value than its own', 9, 'From9to6, as every server'],
    ['the same as its own', 6, 'From6to6, as every server'],
    ['another value than the default, its own', 4, 'From4to6, as every server'],
  ])('go back to %s for every server, and Undo gives it its own', async (_, own, said) => {
    const saves = editor(server(own));
    expect(screen.getByText('Every server: 6')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Use here too' }));
    expect(turns()).toHaveValue('6');
    const dialog = await openReview();
    expect(dialog).toHaveTextContent(said);
    expect(await saveAndUndo(dialog, saves)).toEqual([
      [own, null],
      [6, own],
    ]);
    expect(screen.getByText('Every server: 6')).toBeVisible();
  });

  it('take a value of their own, and Undo gives them back that of every server', async () => {
    const saves = editor(server());
    type('Running turns', '9');
    expect(screen.getByText('Was 6, as every server')).toBeVisible();
    const dialog = await openReview();
    expect(dialog).toHaveTextContent(/From6, as every serverto9(?!,)/);
    expect(await saveAndUndo(dialog, saves)).toEqual([
      [6, 9],
      [9, null],
    ]);
    expect(screen.queryByText('Every server: 6')).not.toBeInTheDocument();
  });

  it.each([
    ['its own value', 9, 9],
    ['the default', undefined, null],
  ])('without one for every server go back to %s', async (_, own, before) => {
    const lease = { ...FIELDS[0], document: 'lease', allocation: 'elm-1' };
    const revision = 2;
    const saved = [{ document: 'lease', allocation: 'elm-1', revision }];
    const saves = saver([{ saved }, { saved }]);
    editor({ fields: [lease], initial: { turns: own }, server: saves });
    type('Running turns', '12');
    const dialog = await openReview();
    expect(dialog).not.toHaveTextContent('as every server');
    expect((await saveAndUndo(dialog, saves))[1]).toEqual([12, before]);
  });

  it('without one for every server go back to the default', async () => {
    editor({ ...server(9), everyServer: {} });
    fireEvent.click((await about()).getByRole('button', { name: 'Use default' }));
    const dialog = await openReview();
    expect(within(dialog).getByText('4')).toBeVisible();
    expect(dialog).not.toHaveTextContent('as every server');
  });

  describe('of which one is not known here while it has no value', () => {
    const slots = {
      ...FIELDS[0],
      document: 'server',
      host: 'elm',
      default: '',
      unset: 'The number from its installation',
      consequence: { when: 'lowered', text: 'Turns above the new limit finish first.' } as const,
    };
    const where = { document: 'server', host: 'elm' };
    const saved: SaveOutcome = { saved: [{ ...where, revision: 2 }] };

    it.each([
      ['a number', 12, '', 'From12toThe number from its installation', [12, null], ['', 12]],
      ['none', undefined, '12', 'FromThe number from its installationto12', ['', 12], [12, null]],
    ])('goes back to %s with Undo', async (_, own, typed, said, sent, back) => {
      const saves = saver([saved, saved]);
      editor({ fields: [slots], initial: { turns: own }, server: saves });
      type('Running turns', typed);
      const dialog = await openReview();
      expect(dialog).toHaveTextContent(said);
      expect(within(dialog).getByText('Turns above the new limit finish first.')).toBeVisible();
      expect(await saveAndUndo(dialog, saves)).toEqual([sent, back]);
    });

    it('says so where somebody else took its value away', async () => {
      const gone = { ...where, key: 'turns', value: null, revision: 4, by: 'Ben Holt' };
      const saves = saver([{ conflicts: [gone] }]);
      editor({ fields: [slots], initial: { turns: 12 }, server: saves });
      type('Running turns', '9');
      const dialog = await openReview();
      saveIn(dialog);
      const said = 'Ben Holt changed this to the number from its installation.';
      expect(await within(dialog).findByText(said)).toBeVisible();
      fireEvent.click(within(dialog).getByRole('button', { name: 'Keep mine' }));
      expect(dialog).toHaveTextContent('FromThe number from its installationto9');
    });
  });

  it('say where somebody else took their own value away', async () => {
    const gone = { document: 'settings', key: 'turns', value: null, revision: 4, by: 'Ben Holt' };
    editor({ ...server(9), server: saver([{ conflicts: [gone] }]) });
    type('Running turns', '12');
    const dialog = await openReview();
    saveIn(dialog);
    const said = 'Ben Holt changed this to the value for every server.';
    expect(await within(dialog).findByText(said)).toBeVisible();
  });

  it('keep what every server has, once that is asked for', async () => {
    const saves = editor(server());
    // Entering it is no change.
    type('Running turns', '9');
    type('Running turns', '6');
    expect(saveBar()).toHaveAttribute('inert');
    await keep();
    expect(screen.getByText('Was 6, as every server')).toBeVisible();
    const dialog = await openReview();
    expect(dialog).toHaveTextContent(/From6, as every serverto6(?!,)/);
    expect(await saveAndUndo(dialog, saves)).toEqual([
      [6, 6],
      [6, null],
    ]);
  });

  it('ask whether to keep it where every server got another value meanwhile', async () => {
    const saves = saver();
    const { rerender } = render(<Editor {...server()} server={saves} />);
    await keep();
    rerender(<Editor {...server(undefined, 12)} server={saves} />);
    const dialog = await openReview();
    expect(within(dialog).getByText('This was changed to 12 meanwhile.')).toBeVisible();
    expect(dialog).toHaveTextContent(/From6to6/);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Keep mine' }));
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(saves.sent[0].changes[0]).toMatchObject({ from: 12, to: 6 });
  });

  it('ask nothing where every server got the value that this one was to have', async () => {
    const saves = saver();
    const { rerender } = render(<Editor {...server()} server={saves} />);
    type('Running turns', '12');
    rerender(<Editor {...server(undefined, 12)} server={saves} />);
    const dialog = await openReview();
    expect(within(dialog).queryByRole('button', { name: 'Keep mine' })).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    // What I enter next, I enter over theirs.
    type('Running turns', '9');
    expect(await openReview()).toHaveTextContent('From12, as every serverto9');
    expect(screen.queryByRole('button', { name: 'Keep mine' })).not.toBeInTheDocument();
  });
});

describe('leaving with unsaved changes', () => {
  const leaving = () => {
    const link = document.createElement('a');
    link.href = '/admin/users';
    const followed = vi.fn((event: MouseEvent) => event.preventDefault());
    link.addEventListener('click', followed);
    document.body.append(link);
    return { link, followed, done: () => link.remove() };
  };

  it('asks first, and Stay keeps them', async () => {
    editor();
    const { link, followed, done } = leaving();
    type('Running turns', '8');
    fireEvent.click(link);
    const dialog = await screen.findByRole('dialog', { name: 'Leave without saving?' });
    expect(dialog).toHaveTextContent('1 change is not saved: Running turns.');
    expect(within(dialog).getByRole('button', { name: 'Stay' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(dialog).not.toBeInTheDocument();
    expect(followed).not.toHaveBeenCalled();
    fireEvent.click(link);
    fireEvent.click(await screen.findByRole('button', { name: 'Leave' }));
    expect(followed).toHaveBeenCalledTimes(1);
    done();
  });

  it('asks nothing without a change, for a new tab, or inside the editor', () => {
    editor();
    const { link, followed, done } = leaving();
    fireEvent.click(link);
    expect(followed).toHaveBeenCalledTimes(1);
    type('Running turns', '8');
    fireEvent.click(link, { ctrlKey: true });
    link.href = `${window.location.pathname}?tab=accounts`;
    fireEvent.click(link);
    expect(followed).toHaveBeenCalledTimes(3);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    done();
  });

  it('asks before Back, but not while the page’s own addresses are gone through', async () => {
    const done = Promise.resolve();
    const traverseTo = vi.fn(() => ({ committed: done, finished: done }));
    const pages = Object.assign(new EventTarget(), { traverseTo });
    vi.stubGlobal('navigation', pages);
    /** Whether the browser may move to the page `key` of the tab, at `path`. */
    const moves = (path: string, key = 'users') =>
      pages.dispatchEvent(
        Object.assign(new Event('navigate', { cancelable: true }), {
          navigationType: 'traverse',
          destination: { url: `${window.location.origin}${path}`, key },
        }),
      );
    editor();
    type('Running turns', '8');
    expect(moves(`${window.location.pathname}?tab=accounts`, 'other')).toBe(true);
    expect(moves('/admin/users')).toBe(false);
    fireEvent.click(await screen.findByRole('button', { name: 'Leave' }));
    expect(traverseTo).toHaveBeenCalledWith('users');
    expect(moves('/admin/users')).toBe(true);
    // The browser did not leave, so it asks again.
    await waitFor(() => expect(moves('/admin/users')).toBe(false), { timeout: 3000 });
    vi.unstubAllGlobals();
  });

  it('asks in the browser’s words before the tab closes', () => {
    editor();
    const close = () => {
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    expect(close()).toBe(false);
    type('Running turns', '8');
    expect(close()).toBe(true);
  });
});
