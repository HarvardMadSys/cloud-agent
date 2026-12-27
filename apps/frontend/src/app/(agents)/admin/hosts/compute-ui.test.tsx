// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ComputeField, ComputeOperation } from '@/lib/api/compute';
import { operationFields } from '@/test/compute';

import {
  elapsedSince,
  initialFields,
  OperationDetails,
  Panel,
  parseFields,
  ProviderFields,
} from './compute-ui';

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

  it('shows when an operation in progress started, and nothing once it is done', () => {
    const started = new Date(Date.now() - 6 * 60_000).toISOString();
    const acquire: ComputeOperation = {
      ...operationFields,
      id: 'op-a',
      request_id: 'request-a',
      kind: 'acquire',
      allocation_id: 'resource-a',
      state: 'waiting',
      step: 'waiting_for_resource',
      message: 'Waiting for CloudLab to boot the node. This usually takes 10 to 15 minutes.',
      created_at: started,
      updated_at: started,
      allowed_actions: [],
      blocked_reasons: [],
    };
    const { rerender } = render(<OperationDetails operation={acquire} />);
    expect(screen.getByText(/^Started 6 min ago/)).toBeInTheDocument();
    expect(screen.getByText(/usually takes 10 to 15 minutes/)).toBeInTheDocument();
    rerender(<OperationDetails operation={{ ...acquire, state: 'succeeded' }} />);
    expect(screen.queryByText(/^Started/)).not.toBeInTheDocument();
  });
});

it('says a reason once when it is also what the operation last said', () => {
  const refusal = 'CloudLab rejected the request';
  render(
    <OperationDetails
      operation={{
        ...operationFields,
        id: 'op-a',
        request_id: 'renew:resource-a:1798336500:1',
        kind: 'extend',
        allocation_id: 'resource-a',
        state: 'blocked',
        step: 'extension_rejected',
        message: refusal,
        created_at: '2026-12-26T01:11:00Z',
        updated_at: '2026-12-26T01:11:00Z',
        allowed_actions: ['retry'],
        blocked_reasons: [
          { code: 'request_rejected', message: refusal },
          { code: 'storage_offline', message: 'The server storage is offline.' },
        ],
      }}
    />,
  );
  expect(screen.getAllByText(refusal)).toHaveLength(1);
  expect(screen.getByText('The server storage is offline.')).toBeInTheDocument();
});
