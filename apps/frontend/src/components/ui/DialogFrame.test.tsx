// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { useState, type ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { pressOutsideDialog } from '@/test/dialogs';
import { DialogFrame, type DialogFrameProps } from './DialogFrame';
import { RowMenu } from './RowMenu';
import { Select } from './Select';

afterEach(cleanup);

function frame(props: Partial<DialogFrameProps> = {}) {
  const onClose = vi.fn();
  render(
    <DialogFrame title="Rename" closeLabel="Close" onClose={onClose} {...props}>
      {props.children ?? <p>What it says</p>}
    </DialogFrame>,
  );
  return { onClose, dialog: screen.getByRole('dialog', { name: 'Rename' }) };
}

describe('the dialog', () => {
  it('is named by its title, described by its description, and starts on Close', () => {
    const { dialog, onClose } = frame({ description: 'Shown in the task list.', lang: 'en' });
    expect(dialog).toHaveAccessibleDescription('Shown in the task list.');
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(dialog).toHaveAttribute('lang', 'en');
    const close = within(dialog).getByRole('button', { name: 'Close' });
    expect(close).toHaveFocus();
    fireEvent.click(close);
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('is described by its body when the body is what it says', () => {
    expect(frame({ bodyDescribes: true }).dialog).toHaveAccessibleDescription('What it says');
    cleanup();
    expect(frame().dialog).not.toHaveAttribute('aria-describedby');
  });

  it('gives focus back to what opened it', () => {
    function Opener() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button onClick={() => setOpen(true)}>Open</button>
          {open ? (
            <DialogFrame title="Rename" closeLabel="Close" onClose={() => setOpen(false)} />
          ) : null}
        </>
      );
    }
    render(<Opener />);
    const opener = screen.getByRole('button', { name: 'Open' });
    opener.focus();
    fireEvent.click(opener);
    expect(opener).not.toHaveFocus();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(opener).toHaveFocus();
  });

  it('makes the body and the footer one form', () => {
    const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault());
    const { dialog } = frame({
      onSubmit,
      children: <input aria-label="Name" />,
      footer: <button type="submit">Save</button>,
    });
    const save = within(dialog).getByRole('button', { name: 'Save' });
    expect(save.closest('form')).toBe(
      within(dialog).getByRole('textbox', { name: 'Name' }).closest('form'),
    );
    fireEvent.click(save);
    expect(onSubmit).toHaveBeenCalledOnce();
  });
});

describe('closing', () => {
  it('follows Escape and a press outside', () => {
    const { onClose } = frame();
    fireEvent.keyDown(window, { key: 'Escape' });
    pressOutsideDialog();
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it('waits for a running request', () => {
    const { dialog, onClose } = frame({ busy: true });
    expect(dialog).toHaveAttribute('aria-busy', 'true');
    expect(within(dialog).getByRole('button', { name: 'Close' })).toBeDisabled();
    fireEvent.keyDown(window, { key: 'Escape' });
    pressOutsideDialog();
    expect(onClose).not.toHaveBeenCalled();
  });

  it.each<[string, ReactNode]>([
    ['a text field', <input key="field" aria-label="Field" />],
    ['a password', <input key="field" type="password" aria-label="Field" />],
    ['a longer text', <textarea key="field" aria-label="Field" />],
  ])('ignores a press outside once %s was typed in', (_name, children) => {
    const { onClose } = frame({ children });
    fireEvent.change(screen.getByLabelText('Field'), { target: { value: 'mine' } });
    pressOutsideDialog();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('still follows a press outside after a tick box or a radio', () => {
    const { onClose } = frame({ children: <input type="checkbox" aria-label="Private" /> });
    fireEvent.click(screen.getByRole('checkbox'));
    pressOutsideDialog();
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('does what `closeOnScrim` says whatever was typed', () => {
    const asks = frame({ closeOnScrim: true, children: <input aria-label="Field" /> });
    fireEvent.change(screen.getByLabelText('Field'), { target: { value: 'mine' } });
    pressOutsideDialog();
    expect(asks.onClose).toHaveBeenCalledOnce();
    cleanup();
    const never = frame({ closeOnScrim: false });
    pressOutsideDialog();
    expect(never.onClose).not.toHaveBeenCalled();
  });
});

describe('a menu inside the dialog', () => {
  it('takes Escape and Tab first', () => {
    const { dialog, onClose } = frame({
      headerEnd: <RowMenu label="Actions" items={[{ label: 'Remove', onSelect: vi.fn() }]} />,
    });
    const trigger = within(dialog).getByRole('button', { name: 'Actions' });
    fireEvent.click(trigger);
    within(dialog).getByRole('menuitem', { name: 'Remove' }).focus();
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(within(dialog).queryByRole('menu')).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    expect(trigger).toHaveFocus();

    fireEvent.click(trigger);
    within(dialog).getByRole('menuitem', { name: 'Remove' }).focus();
    fireEvent.keyDown(document.activeElement!, { key: 'Tab' });
    expect(within(dialog).queryByRole('menu')).toBeNull();
    expect(trigger).toHaveFocus();

    fireEvent.keyDown(trigger, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('does not count its search as something typed in the dialog', () => {
    const { onClose } = frame({
      children: (
        <Select
          aria-label="Model"
          searchable
          value="a"
          onValueChange={vi.fn()}
          options={[
            { value: 'a', label: 'A' },
            { value: 'b', label: 'B' },
          ]}
        />
      ),
    });
    fireEvent.click(screen.getByRole('combobox', { name: 'Model' }));
    fireEvent.change(screen.getByPlaceholderText('Search…'), { target: { value: 'b' } });
    // The first press outside closes the list only.
    pressOutsideDialog();
    expect(screen.queryByPlaceholderText('Search…')).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    pressOutsideDialog();
    expect(onClose).toHaveBeenCalledOnce();
  });
});

/**
 * Every modal is a `DialogFrame`, or a `ModalLayer` with a look of its own, so all of them open,
 * close and keep focus alike.
 */
describe('the source', () => {
  const SOURCE = join(__dirname, '../..');
  const files = readdirSync(SOURCE, { recursive: true, encoding: 'utf8' }).filter(
    (name) => /\.tsx?$/.test(name) && !name.includes('.test.'),
  );
  const using = (pattern: RegExp) =>
    files
      .filter((name) => pattern.test(readFileSync(join(SOURCE, name), 'utf8')))
      .map((name) => relative('.', name))
      .sort();

  it('builds no modal by hand', () => {
    expect(files.length).toBeGreaterThan(100);
    expect(using(/(?<!function )\buseModalDialog\(/)).toEqual(['components/ui/DialogFrame.tsx']);
    expect(using(/<dialog\b(?!>`)/)).toEqual([]);
    // The side panel on a narrow screen, which is a sheet and not a dialog on wider ones.
    expect(using(/(?<!\[)\baria-modal(?!'\])/)).toEqual([
      'components/features/agents/job-detail/narrowSheet.tsx',
      'components/ui/DialogFrame.tsx',
    ]);
  });

  it('gives a look of their own to three modals and the drawer only', () => {
    expect(using(/<ModalLayer\b/)).toEqual([
      'components/features/admin/palette/PaletteFrame.tsx',
      'components/features/agents/conversation/TurnScreenshots.tsx',
      'components/features/auth/TermsConsent.tsx',
      'components/ui/DialogFrame.tsx',
      'components/ui/Drawer.tsx',
    ]);
  });
});
