// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { openReview } from './editingTestHelpers';
import { Editor, field, saver, type Values } from './editorTestFixture';
import type { Change, ChangedBeside, Conflict, Needed, SaveOutcome, SettingField } from './types';
import type { ValueEditorOptions } from './useValueEditor';

afterEach(() => {
  act(() => toast.remove());
  cleanup();
});

const NEW = { path: ['Servers', 'CloudLab'], unit: 'hours', minimum: 1, maximum: 168 };
const POOL = { document: 'pool', path: ['Pool'] };
/** What new servers get, and a pool that keeps those values once it is on. */
const FIELDS: SettingField[] = [
  field('lease', 'number', { ...NEW, document: 'compute', label: 'Lease length', default: 168 }),
  field('enabled', 'boolean', { ...POOL, label: 'Auto-scaling', costs: true }),
  field('account', 'choice', {
    ...POOL,
    label: 'Account',
    costs: true,
    choices: [
      { value: '', label: 'Not set' },
      { value: 'lab', label: 'Lab' },
    ],
  }),
  field('hours', 'number', { ...NEW, ...POOL, label: 'Pool lease', costs: true }),
  field('user', 'text', { ...POOL, label: 'SSH user' }),
];
const DEFAULTS: Record<string, string> = { hours: 'lease' };

const options: Omit<Partial<ValueEditorOptions>, 'fields'> = {
  resolve: (one, valueOf) => {
    if (one.key === 'user') return { ...one, defaultOf: 'new servers' };
    const from = DEFAULTS[one.key];
    if (!from) return one;
    const value = valueOf({ document: 'compute', key: from }) as number;
    return { ...one, default: value, defaultOf: 'new servers' };
  },
  keeper: (changes, valueOf) =>
    valueOf({ document: 'pool', key: 'enabled' })
      ? changes.find(({ key }) => key === 'enabled')
      : undefined,
};

function editor(answers: SaveOutcome[] = [], initial: Values = {}, more = {}) {
  const server = saver(answers);
  render(
    <Editor
      fields={FIELDS}
      initial={initial}
      server={server}
      defaults={3}
      {...options}
      {...more}
    />,
  );
  return server;
}

const rowOf = (key: string) =>
  document.getElementById(`control-${key}`)!.closest<HTMLElement>('[data-setting]')!;
const enter = (key: string, value: string) =>
  fireEvent.change(document.getElementById(`control-${key}`)!, { target: { value } });
const turnOn = () => fireEvent.click(document.getElementById('control-enabled')!);
const review = async () => within(await openReview());
const lines = (list: HTMLElement) =>
  within(list)
    .getAllByRole('listitem')
    .map((line) => line.textContent);

describe('A setting that follows the default of another', () => {
  it('shows that value, and says whose it is', () => {
    editor();
    expect(rowOf('hours')).toHaveTextContent('Default of new servers');
    expect(document.getElementById('control-hours')).toHaveValue('7');
    expect(rowOf('user')).not.toHaveTextContent('Default of');
  });

  it('follows what is entered for the other, and is no change itself', async () => {
    editor();
    enter('lease', '2');
    expect(document.getElementById('control-hours')).toHaveValue('2');
    const dialog = await review();
    expect(dialog.getAllByRole('heading', { level: 3 })).toHaveLength(1);
  });

  it('has a value of its own only where that differs', async () => {
    const server = editor();
    enter('hours', '3');
    expect(rowOf('hours')).toHaveTextContent('Was 7 days');
    const dialog = await review();
    fireEvent.click(dialog.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(server.save).toHaveBeenCalled());
    expect(server.sent[0].changes).toEqual([
      { document: 'pool', key: 'hours', from: 168, to: 72, revision: 1, defaults: 3 },
    ]);
  });
});

describe('A change that keeps the defaults of now', () => {
  it('names each of them with its value, and leaves out the empty ones', async () => {
    editor();
    turnOn();
    const dialog = await review();
    const kept = dialog.getByLabelText('Takes the values of new servers');
    expect(kept).toHaveTextContent('Pool lease7 days');
    expect(kept).not.toHaveTextContent('SSH user');
  });

  it('names an empty list, which is kept too and says that any will do', async () => {
    const types = field('types', 'list', {
      document: 'pool',
      label: 'Node types',
      default: [],
      defaultOf: 'new servers',
      unset: 'Any type',
    });
    editor([], {}, { fields: [...FIELDS, types] });
    turnOn();
    const dialog = await review();
    expect(dialog.getByLabelText('Takes the values of new servers')).toHaveTextContent(
      'Pool lease7 daysNode typesAny type',
    );
  });

  it('names none that is in the review itself', async () => {
    editor();
    turnOn();
    enter('hours', '3');
    const dialog = await review();
    expect(dialog.queryByLabelText('Takes the values of new servers')).toBeNull();
  });

  const CHANGED: SaveOutcome = {
    conflicts: [
      {
        document: 'pool',
        key: 'enabled',
        value: false,
        revision: 1,
        defaults: 5,
        beside: [{ document: 'compute', key: 'lease', value: 24, by: 'Ben Holt' }],
      },
    ],
  };

  it('asks again when one of them was changed, and saves with the newer ones', async () => {
    const server = editor([CHANGED]);
    turnOn();
    enter('user', 'ada');
    const dialog = await review();
    fireEvent.click(dialog.getByRole('button', { name: 'Save' }));
    const question = await dialog.findByRole('group', {
      name: 'Auto-scaling: values it was reviewed with were changed meanwhile',
    });
    expect(question).toHaveTextContent(
      'Servers › CloudLab › Lease length is now 1 day, changed by Ben Holt.',
    );
    fireEvent.click(within(question).getByRole('button', { name: 'Save with these' }));
    fireEvent.click(dialog.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(server.sent).toHaveLength(2));
    // One revision of the defaults goes with all of a document.
    expect(server.sent[1].changes.map(({ key, defaults }) => [key, defaults])).toEqual([
      ['enabled', 5],
      ['user', 5],
    ]);
  });

  describe('names what others changed', () => {
    const at = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString();
    const pool = (key: string) => ({ document: 'pool', key });
    const ON = { ...pool('enabled'), value: true, previous: false };
    const ada = { by: 'Ada Marsh', at: at(2) };
    const ask = async (beside: ChangedBeside[], more = {}) => {
      editor([{ conflicts: [{ ...pool('user'), value: '', revision: 2, beside }] }], {}, more);
      enter('user', 'ada');
      const dialog = await review();
      fireEvent.click(dialog.getByRole('button', { name: 'Save' }));
      return dialog.findByRole('group', { name: /^SSH user: values/ });
    };

    it('with what it was, where that is told', async () => {
      const question = await ask([{ ...pool('hours'), value: 48, previous: 16, ...ada }]);
      expect(question).toHaveTextContent(
        'Pool › Pool lease went from 16 hours to 2 days, changed by Ada Marsh, 2 minutes ago.',
      );
    });

    it('by person, each with their own', async () => {
      const question = await ask([
        { ...ON, ...ada },
        { ...pool('hours'), value: 48, previous: 16, by: 'Ben Holt', at: at(5) },
        { ...pool('account'), value: 'lab', ...ada, at: at(1) },
      ]);
      const [first, second] = within(question).getAllByRole('list');
      expect(first.previousSibling).toHaveTextContent(
        'Ada Marsh changed 2 settings, 1 minute ago:',
      );
      expect(lines(first)).toEqual([
        'Pool › Auto-scaling went from off to on',
        'Pool › Account is now Lab',
      ]);
      expect(second.previousSibling).toHaveTextContent(
        'Ben Holt changed 1 setting, 5 minutes ago:',
      );
      expect(lines(second)).toEqual(['Pool › Pool lease went from 16 hours to 2 days']);
    });

    const TIMES = ['a', 'b', 'c', 'd'].map((key) => field(key, 'number', { ...POOL, label: key }));
    const times = (by: object) => TIMES.map(({ key }) => ({ ...pool(key), value: 1, ...by }));
    const withTimes = { fields: [...FIELDS, ...TIMES] };

    it('the first of many, and the rest on request', async () => {
      const question = await ask([{ ...ON, ...ada }, ...times(ada)], withTimes);
      expect(question).toHaveTextContent('Ada Marsh changed 5 settings, 2 minutes ago:');
      const list = within(question).getByRole('list');
      expect(lines(list)).toEqual([
        'Pool › Auto-scaling went from off to on',
        'Pool › a is now 1',
        'Pool › b is now 1',
      ]);
      fireEvent.click(within(question).getByRole('button', { name: 'Show 2 more' }));
      expect(lines(within(question).getByRole('list'))).toHaveLength(5);
      fireEvent.click(within(question).getByRole('button', { name: 'Show less' }));
      expect(lines(within(question).getByRole('list'))).toHaveLength(3);
    });

    it('with everybody and every cost, however long the list is', async () => {
      const ben = { by: 'Ben Holt', at: at(5) };
      const question = await ask(
        [
          { ...pool('gone'), value: 2, ...ada },
          ...times(ben),
          { ...ON, ...ada },
          { ...pool('account'), value: 'lab', ...ada },
          { ...pool('hours'), value: 48, previous: 16, ...ada },
        ],
        withTimes,
      );
      expect(lines(within(question).getByRole('list'))).toEqual([
        // Nobody knows what it is, so nothing tells that it costs nothing.
        'gone is now 2',
        'Pool › Auto-scaling went from off to on',
        'Pool › Account is now Lab',
        'Pool › Pool lease went from 16 hours to 2 days',
      ]);
      expect(question).toHaveTextContent('Ben Holt changed 4 settings, 5 minutes ago.');
      fireEvent.click(within(question).getByRole('button', { name: 'Show 4 more' }));
      expect(within(question).getAllByRole('list').map(lines)[1]).toHaveLength(4);
    });

    it.each([
      [true, true, 'changed'],
      [true, false, 'set'],
      [false, true, 'removed'],
      [true, undefined, 'changed'],
    ])('says of a text that is only told to be set: %s after %s', async (value, previous, did) => {
      const text = field('bindings', 'longText', {
        document: 'pool',
        label: 'Parameters',
        path: ['Pool'],
      });
      const said = { ...pool('bindings'), value, previous, ...ada };
      const question = await ask([said], { fields: [...FIELDS, text] });
      expect(question).toHaveTextContent(
        `Pool › Parameters was ${did} by Ada Marsh, 2 minutes ago.`,
      );
    });
  });

  describe('is answered once for every change of the document', () => {
    const pool = (key: string) => ({ document: 'pool', key });
    const beside = [{ ...pool('enabled'), value: true, by: 'Ada Marsh' }];
    /** Three drafts, each entered at another revision, and what the first save is answered with. */
    const enterThree = async (conflicts: Conflict[]) => {
      const server = editor([{ conflicts }]);
      for (const [key, value] of [
        ['user', 'ada'],
        ['hours', '3'],
      ]) {
        enter(key, value);
        // Somebody else saves another setting, so the next one is entered at a later revision.
        fireEvent.click(screen.getByRole('button', { name: 'Somebody else saves' }));
      }
      fireEvent.click(screen.getByRole('combobox', { name: 'Account' }));
      fireEvent.click(screen.getByRole('option', { name: 'Lab' }));
      const dialog = await review();
      fireEvent.click(dialog.getByRole('button', { name: 'Save' }));
      const question = await dialog.findByRole('group', { name: /^SSH user: values/ });
      expect(revisions(server.sent[0])).toEqual({ user: 1, hours: 2, account: 3 });
      return { server, dialog, question };
    };
    const revisions = ({ changes }: { changes: Change[] }) =>
      Object.fromEntries(changes.map(({ key, revision }) => [key, revision]));

    it('which the next save then names the revision for', async () => {
      const { server, dialog, question } = await enterThree([
        { ...pool('user'), value: '', revision: 9, beside },
      ]);
      fireEvent.click(within(question).getByRole('button', { name: 'Save with these' }));
      expect(dialog.queryByRole('group', { name: /meanwhile$/ })).toBeNull();
      fireEvent.click(dialog.getByRole('button', { name: 'Save' }));
      await waitFor(() => expect(server.sent).toHaveLength(2));
      expect(revisions(server.sent[1])).toEqual({ user: 9, hours: 9, account: 9 });
    });

    it('but for one that has a question of its own', async () => {
      const { server, dialog, question } = await enterThree([
        { ...pool('user'), value: '', revision: 9, beside },
        { ...pool('hours'), value: 48, revision: 9, by: 'Ben Holt' },
      ]);
      fireEvent.click(within(question).getByRole('button', { name: 'Save with these' }));
      const own = dialog.getByRole('group', { name: 'Pool lease was changed meanwhile' });
      expect(dialog.getByRole('button', { name: 'Save' })).toHaveAttribute('aria-disabled', 'true');
      fireEvent.click(within(own).getByRole('button', { name: 'Keep mine' }));
      fireEvent.click(dialog.getByRole('button', { name: 'Save' }));
      await waitFor(() => expect(server.sent).toHaveLength(2));
      expect(revisions(server.sent[1])).toEqual({ user: 9, hours: 9, account: 9 });
    });

    it('and says at which revision that one was reviewed until it is answered', async () => {
      const { server, dialog, question } = await enterThree([
        { ...pool('user'), value: '', revision: 9, beside },
        { ...pool('hours'), value: 48, revision: 9, by: 'Ben Holt' },
      ]);
      fireEvent.click(within(question).getByRole('button', { name: 'Save with these' }));
      fireEvent.click(dialog.getByRole('button', { name: 'Close review' }));
      // Entered again, so its question is gone, and the service has to ask it once more.
      enter('hours', '4');
      const again = await review();
      fireEvent.click(again.getByRole('button', { name: 'Save' }));
      await waitFor(() => expect(server.sent).toHaveLength(2));
      expect(revisions(server.sent[1])).toEqual({ user: 9, hours: 2, account: 9 });
    });
  });

  it('asks also where nobody can tell which was changed', async () => {
    const [conflict] = 'conflicts' in CHANGED ? CHANGED.conflicts : [];
    editor([{ conflicts: [{ ...conflict, beside: undefined }] }]);
    turnOn();
    const dialog = await review();
    fireEvent.click(dialog.getByRole('button', { name: 'Save' }));
    const question = await dialog.findByRole('group', {
      name: 'Auto-scaling: settings were changed meanwhile',
    });
    fireEvent.click(within(question).getByRole('button', { name: 'Leave out Auto-scaling' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(document.getElementById('control-enabled')).not.toBeChecked();
  });

  it('takes back what the save stored besides', async () => {
    const server = editor([
      {
        saved: [
          {
            document: 'pool',
            revision: 2,
            replaced: [
              { key: 'enabled', previous: false },
              { key: 'hours', previous: null },
            ],
          },
        ],
      },
    ]);
    turnOn();
    const dialog = await review();
    fireEvent.click(dialog.getByRole('button', { name: 'Save' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(server.sent).toHaveLength(2));
    expect(server.sent[1].changes).toEqual([
      expect.objectContaining({ key: 'enabled', to: null, revision: 2, defaults: undefined }),
      expect.objectContaining({ key: 'hours', to: null, revision: 2 }),
    ]);
  });
});

describe('Settings that a change needs', () => {
  const REFUSED: SaveOutcome = {
    refused: [
      { document: 'pool', key: 'account', message: 'Choose an account.' },
      { document: 'pool', key: 'user', message: 'SSH user: auto-scaling needs a value.' },
      { document: 'compute', key: 'ssh', message: 'Choose the SSH key of new servers.' },
    ],
  };
  const refused = async (more = {}) => {
    const onShow = vi.fn();
    editor([REFUSED], {}, { onShow, ...more });
    turnOn();
    const dialog = await review();
    fireEvent.click(dialog.getByRole('button', { name: 'Save' }));
    await dialog.findByText('Choose the SSH key of new servers.');
    return { dialog, onShow };
  };

  it('are listed at that change, each with its link', async () => {
    const { dialog, onShow } = await refused();
    const said = dialog.getByRole('alert');
    expect(said).toHaveTextContent('Account: Choose an account.');
    expect(said).toHaveTextContent('SSH user: auto-scaling needs a value.');
    expect(dialog.getByRole('button', { name: 'Save' })).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(dialog.getByRole('button', { name: 'SSH user' }));
    expect(onShow).toHaveBeenCalledWith(expect.objectContaining({ key: 'user' }));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('stay under its row until each is entered', async () => {
    const { dialog } = await refused();
    fireEvent.click(dialog.getByRole('button', { name: 'Close review' }));
    const row = rowOf('enabled');
    expect(within(row).getByRole('button', { name: 'Account' })).toBeVisible();
    expect(document.getElementById('control-enabled')).toHaveAccessibleDescription(
      expect.stringContaining('Choose an account.'),
    );
    enter('user', 'ada');
    expect(row).toHaveTextContent('Choose an account.');
    expect(row).not.toHaveTextContent('SSH user');
    turnOn();
    expect(row).not.toHaveTextContent('Choose an account.');
  });

  it('go when another choice makes them needless', async () => {
    const { dialog } = await refused({
      applies: (one: SettingField, valueOf: (ref: SettingField) => unknown) =>
        one.key !== 'account' || valueOf(FIELDS[4]) !== 'ada',
    });
    fireEvent.click(dialog.getByRole('button', { name: 'Close review' }));
    enter('user', 'ada');
    expect(rowOf('enabled')).not.toHaveTextContent('Choose an account.');
  });
});

describe('What the page knows that a switch needs', () => {
  const ACCOUNT = { id: 'pool//account', message: 'Choose an account.' };
  const CHECK = {
    id: 'compute//ssh',
    message: 'Check my key first.',
    place: { label: 'SSH keys', href: '/admin/settings/servers/ssh-keys' },
    unsure: true,
  };
  const needing = (...needs: Needed[]) => ({
    resolve: (one: SettingField): SettingField =>
      one.key === 'enabled'
        ? { ...one, needs: needs.map((need) => ({ ...need, field: FIELDS[2] })) }
        : one,
  });
  const save = (dialog: Awaited<ReturnType<typeof review>>) =>
    dialog.getByRole('button', { name: 'Save' });

  it('is said while the switch is off, and holds the save once it is on', async () => {
    const server = editor([], {}, needing(ACCOUNT));
    expect(rowOf('enabled')).toHaveTextContent('Account: Choose an account.');
    expect(within(rowOf('enabled')).queryByRole('alert')).toBeNull();
    expect(document.getElementById('control-enabled')).not.toHaveAttribute('aria-invalid');
    turnOn();
    expect(within(rowOf('enabled')).getByRole('alert')).toHaveTextContent('Choose an account.');
    const dialog = await review();
    expect(dialog.getByRole('alert')).toHaveTextContent('Account: Choose an account.');
    expect(save(dialog)).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(save(dialog));
    expect(server.save).not.toHaveBeenCalled();
  });

  it('is not said of a switch that is on', () => {
    editor([], { enabled: true }, needing(ACCOUNT));
    expect(rowOf('enabled')).not.toHaveTextContent('Choose an account.');
    turnOn();
    expect(rowOf('enabled')).not.toHaveTextContent('Choose an account.');
  });

  it('holds nothing where it may be solved by now, and leads to its page', async () => {
    const server = editor([], {}, needing(CHECK));
    turnOn();
    const dialog = await review();
    expect(dialog.getByRole('link', { name: 'SSH keys' })).toHaveAttribute(
      'href',
      CHECK.place.href,
    );
    fireEvent.click(save(dialog));
    await waitFor(() => expect(server.save).toHaveBeenCalled());
  });

  it('is what the service says of it, once that has refused it', async () => {
    const message = 'my key was refused by its check.';
    const refused = [{ document: 'compute', key: 'ssh', message }];
    editor([{ refused }], {}, needing(CHECK));
    turnOn();
    const dialog = await review();
    fireEvent.click(save(dialog));
    await waitFor(() => expect(dialog.getByRole('alert')).toHaveTextContent(message));
    expect(dialog.queryByText(/Check my key first/)).toBeNull();
    expect(dialog.getByRole('link', { name: 'SSH keys' })).toBeVisible();
    expect(save(dialog)).toHaveAttribute('aria-disabled', 'true');
  });
});

describe('A value that is entered with another', () => {
  it('goes back with it', async () => {
    const [, enabled, account] = FIELDS;
    editor(
      [],
      { account: 'lab' },
      {
        along: ({ key }: SettingField, to: unknown) =>
          key === enabled.key ? [[account, to === undefined || to === false ? undefined : '']] : [],
      },
    );
    turnOn();
    expect(rowOf('account')).toHaveTextContent('Was Lab');
    fireEvent.click(within(rowOf('enabled')).getByRole('button', { name: 'Undo Auto-scaling' }));
    expect(rowOf('account')).not.toHaveTextContent('Was Lab');
  });
});

describe('A list whose entries are chosen', () => {
  const setups = field('setups', 'list', {
    default: [],
    label: 'Server setups',
    ordered: true,
    choices: [
      { value: 'a', label: 'Setup for cedar' },
      { value: 'b', label: 'Setup for larch' },
    ],
  });

  it('is named by their labels in the review', async () => {
    const server = saver();
    render(<Editor fields={[setups]} initial={{ setups: ['a', 'b'] }} server={server} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Remove Setup for larch' }));
    const dialog = await review();
    expect(dialog.getByRole('listitem')).toHaveTextContent('Setup for cedar, Setup for larch');
    fireEvent.click(dialog.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(server.sent[0].changes[0].to).toEqual(['a']));
  });
});
