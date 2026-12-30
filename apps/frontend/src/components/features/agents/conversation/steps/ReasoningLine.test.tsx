// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ReasoningLine } from './ReasoningLine';
import { RowDisclosureProvider } from './rowDisclosure';
import type { ReasoningChatRow } from './types';

const parsed = vi.hoisted(() => ({ texts: [] as string[] }));
vi.mock('@/components/ui/Markdown', async (importOriginal) => {
  const original = await importOriginal<typeof import('@/components/ui/Markdown')>();
  return {
    ...original,
    Markdown: (props: Parameters<typeof original.Markdown>[0]) => {
      parsed.texts.push(props.text);
      return original.Markdown(props);
    },
  };
});

beforeEach(() => {
  parsed.texts = [];
});
afterEach(cleanup);

function row(...texts: string[]): ReasoningChatRow {
  return {
    kind: 'reasoning',
    key: 'reasoning:1',
    anchors: ['k1', 'k2'],
    events: texts.map((text) => ({ kind: 'thinking', text })),
  };
}

const details = () =>
  screen.getByLabelText<HTMLDetailsElement>('Agent reasoning', { selector: 'details' });
const summary = () => details().querySelector('summary') as HTMLElement;

describe('ReasoningLine', () => {
  it('shows the first line, and opens in full in place', () => {
    const { container } = render(
      <ReasoningLine row={row('\n**Inspect the parser**\n\nThen `run` it.', 'Now *test*.')} />,
    );
    expect(details()).not.toHaveAttribute('open');
    expect(summary()).toHaveTextContent(/^Inspect the parser$/);
    expect(summary()).toHaveAttribute('aria-label', 'Agent reasoning: Inspect the parser');
    expect(within(summary()).getByText('Inspect the parser')).toHaveClass('truncate', 'italic');
    // The mark says what the line is. It is recorded, so it is at rest.
    expect(summary().firstElementChild).toHaveAttribute('data-reasoning-mark', 'rest');
    // Folded, the whole text is there for a search of the page, and no Markdown is parsed.
    expect(parsed.texts).toEqual([]);
    expect(screen.getByText('Now *test*.')).not.toBeVisible();

    fireEvent.click(summary());
    expect(details()).toHaveAttribute('open');
    expect(summary()).toHaveTextContent(/^Reasoning$/);
    expect(screen.getByText('Inspect the parser').tagName).toBe('STRONG');
    expect(screen.getByText('test').tagName).toBe('EM');
    expect(container.querySelector('.ui-arrive')).not.toBeNull();

    fireEvent.click(summary());
    expect(details()).not.toHaveAttribute('open');
    expect(summary()).toHaveTextContent(/^Inspect the parser$/);
  });

  it.each([
    ['## Plan the *next* step ##', 'Plan the next step'],
    ['> - [ ] Read [the guide](https://a.example/b) and `a_b*c*`', 'Read the guide and a_b*c*'],
    ['---\n```py\nprint(1)', 'print(1)'],
    ['**Fix `foo` first** and __bar__', 'Fix foo first and bar'],
    ['**Bold that goes\non**', 'Bold that goes'],
    ['Set snake_case_name to 2 * 3 * 4', 'Set snake_case_name to 2 * 3 * 4'],
    ['Match *.py and *.ts', 'Match *.py and *.ts'],
    ['1. Read ~~all~~ some \\*files\\*', '1. Read all some *files*'],
    ['---', 'Reasoning'],
  ])('reads %j as %j', (text, line) => {
    render(<ReasoningLine row={row(text)} />);
    expect(summary().textContent).toBe(line);
  });

  it('cuts a first line that runs on', () => {
    render(<ReasoningLine row={row('word '.repeat(500))} />);
    expect(summary().textContent).toHaveLength(301);
    expect(summary().textContent).toMatch(/…$/);
  });

  it('separates a recorded summary from detailed reasoning', () => {
    const events = [
      { kind: 'thinking' as const, text: 'Inspect the parser.', summary: true },
      { kind: 'thinking' as const, text: 'Compare the token boundaries.' },
    ];
    render(<ReasoningLine row={{ ...row(), events }} />);
    expect(summary()).toHaveTextContent('Inspect the parser.');
    fireEvent.click(summary());
    expect(screen.getByText('Summary')).toBeVisible();
    expect(screen.getByText('Detailed reasoning')).toBeVisible();
    expect(screen.getByText('Compare the token boundaries.')).toBeVisible();
  });

  it('names no block where there is one, or where the runtime does not tell them apart', () => {
    const summed = { kind: 'thinking' as const, text: 'Inspect the parser.', summary: true };
    const { rerender } = render(<ReasoningLine row={{ ...row(), events: [summed] }} />);
    fireEvent.click(summary());
    expect(screen.queryByText('Summary')).toBeNull();
    rerender(<ReasoningLine row={row('Look first.', 'Then test.')} />);
    expect(screen.queryByText('Detailed reasoning')).toBeNull();
  });

  it('holds the anchor of each of its events', () => {
    const { container } = render(<ReasoningLine row={row('Look first.')} />);
    expect(
      [...container.querySelectorAll('[data-block-key]')].map((one) => [
        one.getAttribute('data-block-key'),
        one.getAttribute('aria-hidden'),
      ]),
    ).toEqual([
      ['k1', null],
      ['k2', 'true'],
    ]);
  });

  it('remembers the reader’s choice, and one made by finding a word in the page', () => {
    const view = (shown: boolean) => (
      <RowDisclosureProvider>
        {shown ? <ReasoningLine row={row('Look first.')} /> : null}
      </RowDisclosureProvider>
    );
    const { container, rerender } = render(view(true));
    details().open = true;
    fireEvent(details(), new Event('toggle'));
    expect(parsed.texts).toEqual(['Look first.']);
    rerender(view(false));
    rerender(view(true));
    expect(details()).toHaveAttribute('open');
    expect(container.querySelector('.ui-arrive')).toBeNull();
  });
});
