// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { chooseOption, optionNames } from '@/components/ui/__tests__/select';

import { Editor, field, saver, type Values } from './editorTestFixture';
import { SettingRow } from './SettingRow';
import type { SettingField } from './types';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const editor = (fields: SettingField[], initial: Values = {}) =>
  render(<Editor fields={fields} initial={initial} server={saver()} />);
const row = (of: SettingField, over: Partial<ComponentProps<typeof SettingRow>> = {}) => {
  const said = { onChange: vi.fn(), onUndo: vi.fn() };
  render(<SettingRow field={of} value={of.default} id="one" {...said} {...over} />);
  return said;
};
const about = async (label: string) => {
  fireEvent.click(screen.getByRole('button', { name: `About ${label}` }));
  return screen.findByRole('dialog', { name: `About ${label}` });
};

describe('the control of a setting', () => {
  it('is a switch where it is on or off', () => {
    editor([field('mail', 'boolean', { label: 'Tell administrators' })], { mail: true });
    const control = screen.getByRole('switch', { name: 'Tell administrators' });
    expect(control).toBeChecked();
    fireEvent.click(control);
    expect(control).not.toBeChecked();
    expect(screen.getByText('Was on')).toBeVisible();
  });

  it('is a menu of names, and keeps a saved value that is none of them', () => {
    const choices = [
      { value: 'smtp', label: 'SMTP' },
      { value: 'ses', label: 'Amazon SES' },
    ];
    editor([field('service', 'choice', { label: 'Service', default: 'smtp', choices })], {
      service: 'relay',
    });
    const menu = screen.getByRole('combobox', { name: 'Service' });
    expect(menu).toHaveTextContent('relay');
    expect(screen.getByText('Default SMTP')).toBeVisible();
    expect(optionNames(menu)).toEqual(['SMTP', 'Amazon SES', 'relay']);
    chooseOption(menu, 'Amazon SES');
    expect(menu).toHaveTextContent('Amazon SES');
    expect(screen.getByText('Was relay')).toBeVisible();
  });

  it('is an amount in its unit', () => {
    editor([field('longest', 'number', { label: 'Longest turn', unit: 'seconds' })], {
      longest: 14_400,
    });
    expect(screen.getByRole('textbox', { name: 'Longest turn' })).toHaveValue('4');
    expect(screen.getByRole('combobox', { name: 'Unit of Longest turn' })).toHaveTextContent(
      'hours',
    );
  });

  it('is a list with its entries', () => {
    editor([field('branches', 'list', { label: 'Branches', default: [] })], {
      branches: ['main'],
    });
    fireEvent.click(screen.getByRole('button', { name: 'Remove main' }));
    expect(screen.getByText('Was main')).toBeVisible();
  });

  it('keeps the lines of a text that is pasted with several', () => {
    editor([field('key', 'text', { label: 'Private key' })]);
    const input = screen.getByRole('textbox', { name: 'Private key' });
    expect(input.tagName).toBe('INPUT');
    expect(input).toHaveAttribute('placeholder', 'Not set');
    fireEvent.paste(input, {
      clipboardData: { getData: () => '-----BEGIN KEY-----\r\nabc\r\n-----END KEY-----\r\n' },
    });
    const area = screen.getByRole('textbox', { name: 'Private key' });
    expect(area.tagName).toBe('TEXTAREA');
    expect(area).toHaveValue('-----BEGIN KEY-----\nabc\n-----END KEY-----');
    expect(area).toHaveFocus();
  });

  it('only says its value where it cannot be changed', () => {
    row(field('bucket', 'text', { label: 'Bucket', readOnly: 'Holds copies' }), {
      value: 'example-archives',
    });
    expect(screen.getByText('example-archives')).toBeVisible();
    expect(screen.getByText('Holds copies')).toBeVisible();
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Show all' })).not.toBeInTheDocument();
  });

  it('says only the first lines of a long value that cannot be changed, until asked', () => {
    vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockReturnValue(5360);
    vi.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(60);
    row(field('terms', 'longText', { label: 'Terms text', readOnly: 'Set by its files' }), {
      value: 'One.\n\nTwo.',
    });
    const value = screen.getByRole('group', { name: 'Terms text' });
    expect(value).toHaveClass('line-clamp-3');
    fireEvent.click(screen.getByRole('button', { name: 'Show all' }));
    expect(value).not.toHaveClass('line-clamp-3');
    fireEvent.click(screen.getByRole('button', { name: 'Show less' }));
    expect(value).toHaveClass('line-clamp-3');
  });

  it('takes an amount that is no whole number of the unit it is stored in', async () => {
    editor([field('memory', 'number', { label: 'Memory', unit: 'MiB', integer: true })], {
      memory: 2048,
    });
    const control = screen.getByRole('textbox', { name: 'Memory' });
    fireEvent.change(control, { target: { value: '2.1' } });
    expect(control).toBeValid();
    chooseOption(screen.getByRole('combobox', { name: 'Unit of Memory' }), 'MiB');
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a whole number.');
  });
});

describe('a setting that the deployment has a value for', () => {
  const another = 'Change it there, or save another one here.';
  const inFile = `Set by this deployment's key file. ${another}`;
  const key = field('key', 'secret', {
    label: 'Private key',
    given: { value: 'From a file', source: inFile },
  });

  it('says where the secret is that is used, and lets another one be saved', () => {
    editor([key], { key: false });
    expect(screen.getByText('From a file')).toBeVisible();
    expect(screen.queryByText('Not set')).toBeNull();
    const replace = screen.getByRole('button', { name: 'Replace Private key' });
    expect(replace).toHaveAccessibleDescription(inFile);
    fireEvent.click(replace);
    fireEvent.change(screen.getByLabelText('Private key'), { target: { value: 'mine' } });
    expect(screen.getByText('Was from a file')).toBeVisible();
  });

  it('says of a saved secret what is used without it', async () => {
    editor([key], { key: true });
    expect(screen.getByText('Set')).toBeVisible();
    expect(screen.queryByText(inFile)).toBeNull();
    fireEvent.click(within(await about('Private key')).getByRole('button', { name: 'Remove' }));
    expect(screen.getByText('From a file')).toBeVisible();
    expect(screen.getByText('Was set')).toBeVisible();
  });

  it('says so of a text too', async () => {
    const source = `Set by this deployment's environment. ${another}`;
    const given = { value: 'service-node.example.org', source };
    editor([field('address', 'text', { label: 'SSH address', given })]);
    const input = screen.getByRole('textbox', { name: 'SSH address' });
    expect(input).toHaveValue('');
    expect(input).toHaveAttribute('placeholder', given.value);
    expect(input).toHaveAccessibleDescription(source);
    expect(await about('SSH address')).toHaveTextContent(`Default${given.value}`);
    fireEvent.change(input, { target: { value: 'other.example.org' } });
    expect(screen.getByText(`Was ${given.value}`)).toBeVisible();
  });
});

describe('a number that is not known here while there is none', () => {
  const turns = field('turns', 'number', {
    label: 'Turns at once',
    default: '',
    unset: 'The number from its installation',
    minimum: 2,
    maximum: 128,
  });
  const control = () => screen.getByRole('textbox', { name: 'Turns at once' });
  const type = (value: string) => fireEvent.change(control(), { target: { value } });

  it('leaves its field empty and says what it is', () => {
    editor([turns]);
    expect(control()).toHaveValue('');
    expect(control()).toHaveAccessibleDescription('The number from its installation');
    expect(control()).toBeValid();
    type('12');
    expect(screen.getByText('Was the number from its installation')).toBeVisible();
    type('');
    expect(screen.getByText('The number from its installation')).toBeVisible();
  });

  it('is given up by emptying the field, which says why it takes no other text', () => {
    editor([turns], { turns: 12 });
    expect(control()).not.toHaveAccessibleDescription();
    type('');
    expect(screen.getByText('Was 12')).toBeVisible();
    expect(control()).toBeValid();
    type('many');
    expect(control()).toBeInvalid();
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a number.');
    cleanup();
    editor([turns]);
    type('many');
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a number.');
  });

  it('is given up from its notes', async () => {
    const said = row(turns, { value: 12 });
    const notes = await about('Turns at once');
    expect(within(notes).getByText('Default').nextElementSibling).toHaveTextContent(
      'The number from its installation',
    );
    fireEvent.click(within(notes).getByRole('button', { name: 'Use default' }));
    expect(said.onChange).toHaveBeenCalledWith(turns, null);
    cleanup();
    row(turns);
    expect(
      within(await about('Turns at once')).queryByRole('button', { name: 'Use default' }),
    ).not.toBeInTheDocument();
  });
});

describe('a value that is no setting', () => {
  it('has neither key nor default, and goes back only to the value for all', async () => {
    const own = { ownOnly: true, maximumLength: 2000 };
    row(field('note', 'longText', { label: 'Note', ...own }), { value: 'Asked twice.' });
    const notes = await about('Note');
    expect(within(notes).getByText('Allowed')).toBeVisible();
    expect(within(notes).queryByText(/^(Default|Key)$/)).not.toBeInTheDocument();
    expect(within(notes).queryByRole('button')).not.toBeInTheDocument();
    cleanup();
    const cap = field('cap', 'number', { label: 'Cap', ...own });
    const said = row(cap, { value: 5, everyServer: 3, own: true });
    fireEvent.click(
      within(await about('Cap')).getByRole('button', { name: 'Use the value for every server' }),
    );
    expect(said.onChange).toHaveBeenCalledWith(cap, null);
  });
});

describe('a secret', () => {
  const password = field('password', 'secret', { label: 'Mail password' });

  it('says whether it is set, and opens its field on a press', () => {
    editor([password], { password: true });
    expect(screen.getByText('Set')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Replace Mail password' }));
    const input = screen.getByLabelText('Mail password');
    expect(input).toHaveFocus();
    expect(input).toHaveAttribute('type', 'password');
    expect(input).toHaveValue('');
    // Nothing is entered yet, so nothing is unsaved.
    expect(screen.queryByText(/^Was/)).not.toBeInTheDocument();
    fireEvent.change(input, { target: { value: 'new' } });
    expect(screen.getByText('Was set')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(input).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Replace Mail password' })).toHaveFocus();
  });

  it('is removed from its notes, and there is nothing to remove where none is set', async () => {
    const said = row(password, { value: true });
    fireEvent.click(within(await about('Mail password')).getByRole('button', { name: 'Remove' }));
    expect(said.onChange).toHaveBeenCalledWith(password, null);
    cleanup();
    row(password, { value: false });
    expect(screen.getByRole('button', { name: 'Add Mail password' })).toBeVisible();
    expect(
      within(await about('Mail password')).queryByRole('button', { name: 'Remove' }),
    ).not.toBeInTheDocument();
  });
});

describe('the line under a name', () => {
  const turns = field('turns', 'number', { label: 'Running turns', default: 4 });

  it('says one thing: what it was, why it is fixed, what is missing, or the default', () => {
    row(turns, { value: 6, draft: 8, missing: true });
    expect(screen.getByText('Was 6')).toBeVisible();
    expect(screen.queryByText('Not set up')).not.toBeInTheDocument();
    cleanup();
    row(turns, { value: 6, missing: true });
    expect(screen.getByText('Not set up')).toBeVisible();
    expect(screen.queryByText('Default 4')).not.toBeInTheDocument();
    cleanup();
    row(turns, { value: 6 });
    expect(screen.getByText('Default 4')).toBeVisible();
    cleanup();
    row(turns, { value: 4 });
    expect(screen.queryByText('Default 4')).not.toBeInTheDocument();
  });

  it('says what every server has where this one differs, and the way back to it', () => {
    const said = row(turns, { value: 6, everyServer: 5, own: true });
    expect(screen.getByText('Every server: 5')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Use here too' }));
    expect(said.onChange).toHaveBeenCalledWith(turns, null);
  });

  it('says what a 0 means in the control, and what every server has under the name', () => {
    const limit = { ...turns, zero: 'No limit' };
    row(limit, { value: 0, everyServer: 5, own: true });
    const control = screen.getByRole('textbox', { name: 'Running turns' });
    expect(control).toHaveAttribute('placeholder', 'No limit');
    expect(control).toHaveAccessibleDescription(/^Every server: 5/);
    cleanup();
    row(limit, { value: 6, everyServer: 0, own: true });
    expect(screen.getByText('Every server: no limit')).toBeVisible();
  });

  it('says nothing where a server has what every server has, not even the default', () => {
    row(turns, { value: 5, everyServer: 5 });
    expect(
      screen.getByRole('textbox', { name: 'Running turns' }),
    ).not.toHaveAccessibleDescription();
    cleanup();
    row(turns, { value: 5, everyServer: 5, draft: 7 });
    expect(screen.getByText('Was 5, as every server')).toBeVisible();
    cleanup();
    row(turns, { value: 6, everyServer: 5, own: true, draft: 7 });
    expect(screen.getByText('Was 6')).toBeVisible();
  });

  it('describes the control, with the warning and the refusal', () => {
    row({ ...turns, warn: () => 'That is many.' }, { value: 6, draft: 8, refusal: 'At most 7.' });
    const control = screen.getByRole('textbox', { name: 'Running turns' });
    expect(control).toHaveAccessibleDescription(/Was 6.*Undo.*That is many\. At most 7\./);
    expect(control).toBeInvalid();
    expect(screen.getByRole('alert')).toHaveTextContent('At most 7.');
  });
});

describe('the notes of a setting', () => {
  it('say what it does, what it may be, and its key', async () => {
    row(
      field('longest', 'number', {
        label: 'Longest turn',
        description: 'Longer turns are stopped.',
        unit: 'seconds',
        default: 7200,
        minimum: 60,
        maximum: 86_400,
        appliesTo: 'New turns',
      }),
      { value: 14_400, everyServer: 10_800, own: true },
    );
    const notes = await about('Longest turn');
    for (const said of [
      'Longer turns are stopped.',
      '2 hours',
      '3 hours',
      '1 minute to 1 day',
      'New turns',
      'longest',
    ]) {
      expect(within(notes).getByText(said)).toBeVisible();
    }
  });

  it('say what a server still uses until it has taken up the value', async () => {
    const memory = field('memory', 'number', { label: 'Memory', unit: 'MiB', default: 4096 });
    row(memory, { value: 8192, inUse: 4096 });
    const notes = await about('Memory');
    expect(within(notes).getByText('In use now').nextSibling).toHaveTextContent('4 GiB');
    cleanup();
    row(memory, { value: 8192 });
    expect(within(await about('Memory')).queryByText('In use now')).not.toBeInTheDocument();
  });

  it('offer the default, a link and nothing that does not work', async () => {
    const turns = field('turns', 'number', { label: 'Running turns', default: 4 });
    const said = row(turns, { value: 6, link: 'https://agent.example.org/admin/settings#one' });
    const notes = await about('Running turns');
    expect(within(notes).getByRole('button', { name: 'Copy link' })).toBeVisible();
    expect(within(notes).queryByRole('button', { name: 'History' })).not.toBeInTheDocument();
    fireEvent.click(within(notes).getByRole('button', { name: 'Use default' }));
    expect(said.onChange).toHaveBeenCalledWith(turns, null);
    expect(notes).not.toBeInTheDocument();
    cleanup();

    const onHistory = vi.fn();
    row(turns, { onHistory });
    fireEvent.click(within(await about('Running turns')).getByRole('button', { name: 'History' }));
    expect(onHistory).toHaveBeenCalledWith(turns);
    cleanup();

    row(turns);
    expect(within(await about('Running turns')).queryAllByRole('button')).toEqual([]);
  });

  describe('of one server', () => {
    const turns = field('turns', 'number', { label: 'Running turns', default: 4 });
    const actions = async (over: Partial<ComponentProps<typeof SettingRow>>) => {
      const onKeep = vi.fn();
      const said = row(turns, { value: 5, everyServer: 5, onKeep, ...over });
      const buttons = within(await about('Running turns')).queryAllByRole('button');
      return { ...said, onKeep, buttons, names: buttons.map((button) => button.textContent) };
    };

    it('offer to keep what every server has', async () => {
      const { names, buttons, onKeep } = await actions({});
      expect(names).toEqual(['Keep this value here']);
      fireEvent.click(buttons[0]);
      expect(onKeep).toHaveBeenCalledWith(turns);
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('offer the way back from a value of its own', async () => {
      const { names, buttons, onChange } = await actions({ value: 5, own: true });
      expect(names).toEqual(['Use the value for every server']);
      fireEvent.click(buttons[0]);
      expect(onChange).toHaveBeenCalledWith(turns, null);
    });

    it.each<[string, Partial<ComponentProps<typeof SettingRow>>]>([
      ['is entered and not saved', { draft: 7 }],
      ['has no editor that can keep it', { onKeep: undefined }],
    ])('offer nothing where the value %s', async (_, over) => {
      expect((await actions(over)).names).toEqual([]);
    });

    it('offer nothing where the value cannot be changed', async () => {
      row({ ...turns, readOnly: 'Set by auto-scaling' }, { everyServer: 5, onKeep: vi.fn() });
      expect(within(await about('Running turns')).queryAllByRole('button')).toEqual([]);
    });
  });

  it('asks when the setting was changed only once the notes are opened', async () => {
    const turns = field('turns', 'number', { label: 'Running turns', default: 4 });
    const read = vi.fn(() => 'Yesterday, 18:20');
    const LastChange = () => <>{read()}</>;
    row(turns, { lastChange: ({ key }) => <LastChange key={key} /> });
    expect(read).not.toHaveBeenCalled();
    const notes = await about('Running turns');
    expect(within(notes).getByText('Changed').nextElementSibling).toHaveTextContent(
      'Yesterday, 18:20',
    );
    cleanup();

    row(turns);
    expect(within(await about('Running turns')).queryByText('Changed')).not.toBeInTheDocument();
  });
});
