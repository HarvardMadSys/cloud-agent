// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { VariableEditor, variableEdits } from './VariableEditor';
import type { EnvironmentVariable, VariableEdit } from '@/lib/api/environments';
import { chooseOption } from '@/components/ui/__tests__/select';

vi.mock('@/components/providers', () => ({ useT: () => (key: string) => key }));
afterEach(cleanup);

function harness(saved: EnvironmentVariable[]) {
  const latest: { edits: VariableEdit[] } = { edits: variableEdits(saved) };
  function Harness() {
    const [edits, setEdits] = useState(latest.edits);
    return (
      <VariableEditor
        values={edits}
        onChange={(next) => {
          latest.edits = next;
          setEdits(next);
        }}
      />
    );
  }
  render(<Harness />);
  return latest;
}

const secret = { name: 'API_KEY', secret: true, phase: 'both' as const, value: null };
const ordinary = { name: 'LOG_LEVEL', secret: false, phase: 'both' as const, value: 'debug' };

describe('a saved variable the owner returns to its saved state', () => {
  it('keeps a Secret switched to Ordinary and back, instead of saving it empty', () => {
    const latest = harness([secret]);
    const type = screen.getByLabelText('environment.type API_KEY');
    chooseOption(type, 'environment.ordinary');
    expect(latest.edits[0]).toMatchObject({ operation: 'replace', value: '' });
    chooseOption(type, 'environment.secret');
    expect(latest.edits[0]).toMatchObject({ secret: true, operation: 'keep' });
    expect(latest.edits[0].value).toBeUndefined();
  });

  it('keeps a Secret whose field was typed in and cleared again', () => {
    const latest = harness([secret]);
    const field = screen.getByLabelText('environment.value API_KEY');
    fireEvent.change(field, { target: { value: 'x' } });
    expect(latest.edits[0]).toMatchObject({ operation: 'replace', value: 'x' });
    fireEvent.change(field, { target: { value: '' } });
    expect(latest.edits[0]).toMatchObject({ operation: 'keep' });
    expect(latest.edits[0].value).toBeUndefined();
  });

  it('keeps an ordinary value marked Secret and then Ordinary again', () => {
    const latest = harness([ordinary]);
    const type = screen.getByLabelText('environment.type LOG_LEVEL');
    chooseOption(type, 'environment.secret');
    chooseOption(type, 'environment.ordinary');
    expect(latest.edits[0]).toMatchObject({ secret: false, operation: 'keep', value: 'debug' });
  });

  it('still clears a typed Secret rather than show it in a plain field', () => {
    const latest = harness([]);
    fireEvent.click(screen.getByText('environment.addVariable'));
    fireEvent.change(screen.getByLabelText('environment.value'), {
      target: { value: 'typed-secret-value' },
    });
    chooseOption(screen.getByLabelText('environment.type'), 'environment.ordinary');
    expect(latest.edits[0]).toMatchObject({ secret: false, operation: 'replace', value: '' });
  });
});

describe('a Secret saved without a value', () => {
  it('says so, and one with a value says that it is set', () => {
    harness([
      { ...secret, is_set: true },
      { ...secret, name: 'EMPTY', is_set: false },
    ]);
    const field = (name: string) => screen.getByLabelText(`environment.value ${name}`);
    expect(field('API_KEY')).toHaveAttribute('placeholder', 'environment.secretSet');
    expect(field('EMPTY')).toHaveAttribute('placeholder', 'environment.secretEmpty');
    fireEvent.change(field('EMPTY'), { target: { value: 'x' } });
    fireEvent.change(field('EMPTY'), { target: { value: '' } });
    expect(field('EMPTY')).toHaveAttribute('placeholder', 'environment.secretEmpty');
  });

  it('is not drawn as a hidden value among the personal global ones', () => {
    const inherited = [
      { ...secret, is_set: true },
      { ...secret, name: 'EMPTY', is_set: false },
    ];
    render(<VariableEditor values={[]} onChange={() => {}} inherited={inherited} />);
    expect(screen.getByText('API_KEY').parentElement).toHaveTextContent('••••••');
    expect(screen.getByText('EMPTY').parentElement).toHaveTextContent('environment.emptyValue');
  });
});

describe('a value of several lines', () => {
  const key = '-----BEGIN KEY-----\nline1\nline2\n-----END KEY-----\n';
  const field = (name = '') =>
    screen.getByLabelText<HTMLInputElement>(['environment.value', name].join(' ').trim());
  /** Whether the browser pastes, which drops the line breaks in a field of one line. */
  const paste = (into: HTMLElement, text: string) =>
    fireEvent.paste(into, { clipboardData: { getData: () => text } });
  const add = () => fireEvent.click(screen.getByText('environment.addVariable'));

  it.each([
    ['pasted', 'paste', 'clipboardData', key],
    ['pasted from Windows', 'paste', 'clipboardData', key.replaceAll('\n', '\r\n')],
    ['dropped', 'drop', 'dataTransfer', key],
  ] as const)('keeps every line of a Secret that is %s, and hides it', (_, event, holder, text) => {
    const latest = harness([]);
    add();
    expect(fireEvent[event](field(), { [holder]: { getData: () => text } })).toBe(false);
    expect(latest.edits[0]).toMatchObject({ secret: true, operation: 'replace', value: key });
    expect(field()).toHaveAttribute('type', 'password');
    expect(document.body).not.toHaveTextContent('line1');
    expect(screen.getByRole('status')).toHaveTextContent('environment.secretLineBreaks');
  });

  it('puts the lines where the selection of a typed Secret is', () => {
    const latest = harness([secret]);
    fireEvent.change(field('API_KEY'), { target: { value: 'start-old-end' } });
    field('API_KEY').setSelectionRange(6, 9);
    paste(field('API_KEY'), 'a\nb');
    expect(latest.edits[0].value).toBe('start-a\nb-end');
  });

  it('leaves a paste of one line to the browser', () => {
    harness([]);
    add();
    expect(paste(field(), 'one-line-secret')).toBe(true);
  });

  it('takes no typing into a Secret of several lines, which would run them together', () => {
    const latest = harness([secret]);
    paste(field('API_KEY'), key);
    expect(field('API_KEY')).toHaveAttribute('readonly');
    expect(paste(field('API_KEY'), 'more\nlines')).toBe(true);
    expect(latest.edits[0].value).toBe(key);
    fireEvent.click(screen.getByRole('button', { name: 'environment.clearValueOf' }));
    expect(latest.edits[0]).toMatchObject({ operation: 'keep' });
    expect(field('API_KEY')).toHaveFocus();
    expect(field('API_KEY')).not.toHaveAttribute('readonly');
    expect(field('API_KEY')).toHaveAttribute('placeholder', 'environment.secretSet');
  });

  it('keeps them when the field is left, which says again what it shows', () => {
    const latest = harness([secret]);
    fireEvent.change(field('API_KEY'), { target: { value: 'typed' } });
    paste(field('API_KEY'), key);
    fireEvent(field('API_KEY'), new Event('change', { bubbles: true }));
    expect(latest.edits[0].value).toContain(key);
    expect(field('API_KEY')).toHaveAttribute('readonly');
  });

  it('shows the lines of a plain value, and keeps them through an edit', () => {
    const latest = harness([{ ...ordinary, value: 'a1\nb2\nc3' }]);
    expect(field('LOG_LEVEL')).toHaveValue('a1\nb2\nc3');
    expect(field('LOG_LEVEL')).toHaveAttribute('rows', '3');
    fireEvent.change(field('LOG_LEVEL'), {
      target: { value: `${field('LOG_LEVEL').value}X` },
    });
    expect(latest.edits[0]).toMatchObject({ operation: 'replace', value: 'a1\nb2\nc3X' });
  });

  it('keeps the lines of a plain value that is made a Secret', () => {
    const latest = harness([{ ...ordinary, value: 'line one\nline two' }]);
    chooseOption(screen.getByLabelText('environment.type LOG_LEVEL'), 'environment.secret');
    expect(field('LOG_LEVEL')).toHaveAttribute('type', 'password');
    expect(field('LOG_LEVEL')).toHaveAttribute('readonly');
    expect(latest.edits[0]).toMatchObject({ secret: true, value: 'line one\nline two' });
  });

  it.each([
    ['at the end', 'a\r\nb\rc\nd', ['a\nb\nc\ndX'], 'a\r\nb\rc\ndX'],
    ['between', 'a\r\nb\r\nc', ['a\nbX\nc'], 'a\r\nbX\r\nc'],
    ['over a line break', 'a\r\nb\r\nc', ['ab\nc'], 'ab\r\nc'],
    ['back to what is saved', 'a\r\nb', ['a\nbX', 'a\nb'], 'a\r\nb'],
    ['to nothing', 'a\r\nb', [''], ''],
  ])('keeps line breaks saved in another form through an edit %s', (_, saved, typed, kept) => {
    const latest = harness([{ ...ordinary, value: saved }]);
    for (const value of typed) fireEvent.change(field('LOG_LEVEL'), { target: { value } });
    expect(latest.edits[0].value).toBe(kept);
  });
});
