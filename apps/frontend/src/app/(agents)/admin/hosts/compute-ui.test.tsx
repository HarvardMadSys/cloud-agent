// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ComputeField } from '@/lib/api/compute';

import { elapsedSince, initialFields, Panel, parseFields, ProviderFields } from './compute-ui';

const fields: ComputeField[] = [
  {
    key: 'node_types',
    label: 'Preferred node types (top to bottom)',
    type: 'string_list',
    default: ['r6615', 'c6620', 'r650'],
  },
];

function ProviderForm({ onSave }: { onSave: (configuration: Record<string, unknown>) => void }) {
  const [values, setValues] = useState(initialFields(fields));
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        onSave(parseFields(fields, values));
      }}
    >
      <ProviderFields fields={fields} values={values} onChange={setValues} />
      <button type="submit">Save</button>
    </form>
  );
}

afterEach(() => cleanup());

function PanelOpener() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Server setup
      </button>
      {open && (
        <Panel title="Server setup" onClose={() => setOpen(false)}>
          <p>Panel body</p>
        </Panel>
      )}
    </>
  );
}

describe('panels', () => {
  it('give focus back to what opened them when they close', () => {
    render(<PanelOpener />);
    const opener = screen.getByRole('button', { name: 'Server setup' });
    opener.focus();
    fireEvent.click(opener);

    const close = screen.getByRole('button', { name: 'Close panel' });
    close.focus();
    fireEvent.click(close);

    expect(screen.queryByText('Panel body')).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });
});

describe('ordered provider string lists', () => {
  it('shows catalog defaults one per line and submits their order', () => {
    const save = vi.fn();
    render(<ProviderForm onSave={save} />);

    const preferences = screen.getByLabelText('Preferred node types (top to bottom)');
    expect(preferences.tagName).toBe('TEXTAREA');
    expect(preferences).toHaveValue('r6615\nc6620\nr650');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(save).toHaveBeenCalledWith({ node_types: ['r6615', 'c6620', 'r650'] });
  });

  it('accepts comma or newline entries and keeps the first occurrence in order', () => {
    const save = vi.fn();
    render(<ProviderForm onSave={save} />);

    fireEvent.change(screen.getByLabelText('Preferred node types (top to bottom)'), {
      target: { value: ' r650, r6615\nc6620\n\nr650, c6620 ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(save).toHaveBeenCalledWith({ node_types: ['r650', 'r6615', 'c6620'] });
  });

  it('submits an explicit empty list when the preferred field is cleared', () => {
    const save = vi.fn();
    render(<ProviderForm onSave={save} />);

    fireEvent.change(screen.getByLabelText('Preferred node types (top to bottom)'), {
      target: { value: ' \n ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(save).toHaveBeenCalledWith({ node_types: [] });
  });
});

describe('a server being created', () => {
  const now = Date.parse('2026-12-20T05:10:00Z');

  it('counts its wait in whole minutes, then hours', () => {
    expect(elapsedSince('2026-12-20T05:09:30Z', now)).toBe('less than a minute');
    expect(elapsedSince('2026-12-20T05:04:00Z', now)).toBe('6 min');
    expect(elapsedSince('2026-12-20T04:05:00Z', now)).toBe('1h 5m');
  });
});
