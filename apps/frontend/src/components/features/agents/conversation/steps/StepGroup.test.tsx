// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { stepTitles } from '@/test/chatSteps';
import type { AgentEvent, ToolUseEvent } from '../../types';
import { EventList } from '../ChatMessages';
import type { TranscriptPresentation } from '../transcriptPresentation';
import { RowDisclosureProvider } from './rowDisclosure';

afterEach(cleanup);

function read(id: number, change: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Read',
    id: `call-${id}`,
    detail: `file-${id}.ts`,
    input: { file_path: `src/file-${id}.ts` },
    output: ['1\ta'],
    resultState: 'received',
    sourceEventId: id,
    ...change,
  };
}
const reads = (count: number, from = 1) =>
  Array.from({ length: count }, (_, index) => read(from + index));
const say = (id: number, text: string): AgentEvent => ({
  kind: 'message',
  text,
  sourceEventId: id,
});
const think = (id: number, text: string): AgentEvent => ({
  kind: 'thinking',
  text,
  sourceEventId: id,
});

const FAILED: Partial<ToolUseEvent> = {
  resultState: 'failed',
  outputIsError: true,
  output: ['No such file'],
};

function list(events: AgentEvent[], presentation: TranscriptPresentation = 'standard') {
  return (
    <RowDisclosureProvider>
      <EventList {...{ events, presentation }} jobId="job" />
    </RowDisclosureProvider>
  );
}

const groups = () =>
  [...document.querySelectorAll<HTMLElement>('[data-step-group]')].map((group) =>
    stepTitles(group),
  );
const titles = (count: number, from = 1) =>
  Array.from({ length: count }, (_, index) => `Read file-${from + index}.ts`);
const anchors = () =>
  [...document.querySelectorAll<HTMLElement>('[data-block-key]')].map(
    (place) => place.dataset.blockKey,
  );

describe('a run of steps', () => {
  it('is one group from one message to the next, at every level that draws rows', () => {
    const events = [
      ...reads(2),
      say(3, 'Two more.'),
      read(4),
      think(5, 'And the last one.'),
      read(6),
    ];
    const { rerender } = render(list(events));
    const drawn = [titles(2), ['Read file-4.ts', 'Read file-6.ts']];
    expect(groups()).toEqual(drawn);
    rerender(list(events, 'detailed'));
    expect(groups()).toEqual(drawn);
    expect(screen.getByLabelText('Agent reasoning').closest('[data-step-group]')).toBe(
      document.querySelectorAll('[data-step-group]')[1],
    );
  });

  it('has a ground of its own only once it holds a step', () => {
    const { rerender } = render(list([think(1, 'Where to start?')], 'detailed'));
    const group = document.querySelector('[data-step-group]')!;
    expect(group).not.toHaveClass('bg-surface-muted');
    rerender(list([think(1, 'Where to start?'), read(2)], 'detailed'));
    // The same element, so the reasoning is not drawn anew.
    expect(document.querySelector('[data-step-group]')).toBe(group);
    expect(group).toHaveClass('bg-surface-muted');
  });
});

describe('a long group', () => {
  it('ends in Standard with a line that opens the rest above it', () => {
    render(list(reads(9)));
    expect(stepTitles()).toEqual(titles(5));
    const line = screen.getByRole('button', { name: '4 more steps' });
    expect(line).toHaveAttribute('aria-expanded', 'false');
    const group = document.querySelector('[data-step-group]')!;
    expect(group.lastElementChild).toContainElement(line);

    fireEvent.click(line);
    expect(stepTitles()).toEqual(titles(9));
    // It is still the last of the group, and names the rows it closes.
    expect(line).toHaveTextContent('Show fewer steps');
    expect(line).toHaveAttribute('aria-expanded', 'true');
    expect(group.lastElementChild).toContainElement(line);
    const rest = document.getElementById(line.getAttribute('aria-controls')!)!;
    expect(stepTitles(rest)).toEqual(titles(4, 6));

    fireEvent.click(line);
    expect(stepTitles()).toEqual(titles(5));
  });

  it('draws a sixth row, whose room the line would take', () => {
    render(list(reads(6)));
    expect(stepTitles()).toEqual(titles(6));
    expect(screen.queryByRole('button', { name: /more step/ })).not.toBeInTheDocument();
  });

  it('counts the calls of the rows it folds, and says that some failed', () => {
    const edit = (id: number) =>
      read(id, {
        tool: 'Edit',
        input: { file_path: 'a.ts', old_string: 'a', new_string: `${id}` },
      });
    render(list([...reads(5), read(6, FAILED), edit(7), edit(8)]));
    expect(screen.getByRole('button', { name: /^3 more steps/ })).toHaveTextContent(
      '3 more steps · 1 failed',
    );
  });

  it('keeps one reading place for each event, folded or not', () => {
    render(list(reads(9)));
    const places = anchors();
    expect(places).toHaveLength(9);
    fireEvent.click(screen.getByRole('button', { name: '4 more steps' }));
    expect(anchors()).toEqual(places);
  });

  it('folds nothing in Detailed, nor where Compact was opened to it', () => {
    const { rerender } = render(list(reads(9), 'detailed'));
    expect(stepTitles()).toEqual(titles(9));
    rerender(list(reads(9), 'compact'));
    fireEvent.click(screen.getByRole('button', { name: '9 steps' }));
    expect(stepTitles()).toEqual(titles(9));
    expect(screen.queryByRole('button', { name: /more step/ })).not.toBeInTheDocument();
  });

  it('does not fold a row from under the reader as the run goes on', () => {
    const { rerender } = render(list(reads(6)));
    const sixth = screen.getByRole('button', { name: /file-6\.ts/ });
    act(() => sixth.focus());
    rerender(list(reads(7)));
    expect(stepTitles()).toEqual(titles(7));
    rerender(list(reads(9)));
    expect(stepTitles()).toEqual(titles(6));
    expect(sixth).toHaveFocus();

    // The line opens and closes what follows it.
    const line = screen.getByRole('button', { name: '3 more steps' });
    fireEvent.click(line);
    expect(stepTitles()).toEqual(titles(9));
    fireEvent.click(line);
    expect(stepTitles()).toEqual(titles(6));
    expect(sixth).toBeInTheDocument();
  });

  it('folds a row the reader was not in, or saw at another level', () => {
    const { rerender } = render(list(reads(6)));
    act(() => screen.getByRole('button', { name: /file-2\.ts/ }).focus());
    rerender(list(reads(9), 'detailed'));
    act(() => screen.getByRole('button', { name: /file-6\.ts/ }).focus());
    rerender(list(reads(9)));
    expect(stepTitles()).toEqual(titles(5));
  });

  it('stays open as the run adds to it, and when the level changes and comes back', () => {
    const { rerender } = render(list(reads(7)));
    fireEvent.click(screen.getByRole('button', { name: '2 more steps' }));
    rerender(list(reads(8)));
    expect(stepTitles()).toEqual(titles(8));
    rerender(list(reads(8), 'compact'));
    rerender(list(reads(8)));
    expect(stepTitles()).toEqual(titles(8));
  });
});
