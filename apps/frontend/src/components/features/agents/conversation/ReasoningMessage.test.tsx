// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { EventRow } from './ChatMessages';
import type { AgentEvent } from '../types';

// Every Markdown the transcript renders, by its text.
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

describe('reasoning in the transcript', () => {
  it('starts collapsed, renders Markdown, and keeps reply actions on the answer', () => {
    const onFork = vi.fn();
    render(
      <>
        <EventRow
          event={{ kind: 'thinking', text: 'Inspect **the parser** first.', sourceEventId: 1 }}
          blockKey="ajob_1:event:1"
          onFork={onFork}
        />
        <EventRow event={{ kind: 'message', text: 'The parser is fixed.' }} onFork={onFork} />
      </>,
    );

    const reasoning = screen.getByLabelText('Agent reasoning') as HTMLDetailsElement;
    expect(reasoning.tagName).toBe('DETAILS');
    expect(reasoning).toHaveAttribute('data-block-key', 'ajob_1:event:1');
    expect(reasoning).not.toHaveAttribute('open');
    // Folded, the text is kept as written: its Markdown is parsed once it opens.
    expect(within(reasoning).getByText('Inspect **the parser** first.')).not.toBeVisible();
    expect(reasoning.querySelector('strong')).toBeNull();
    expect(within(reasoning).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.getByText('The parser is fixed.')).toBeVisible();
    expect(screen.getAllByRole('button', { name: 'Copy message' })).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Fork from here' }));
    expect(onFork).toHaveBeenCalledTimes(1);

    reasoning.open = true;
    fireEvent(reasoning, new Event('toggle'));
    expect(within(reasoning).getByText('the parser').tagName).toBe('STRONG');
    expect(within(reasoning).getByText('the parser')).toBeVisible();
  });

  it('keeps streamed reasoning open as its content completes', () => {
    const view = render(
      <EventRow
        event={{ kind: 'thinking', text: 'Inspect the parser', sourceEventId: 1 }}
        blockKey="ajob_1:event:1"
      />,
    );
    const reasoning = screen.getByLabelText('Agent reasoning') as HTMLDetailsElement;
    reasoning.open = true;
    expect(screen.getByText('Inspect the parser')).toBeVisible();

    view.rerender(
      <EventRow
        event={{ kind: 'thinking', text: 'Inspect the parser first.', sourceEventId: 1 }}
        blockKey="ajob_1:event:1"
      />,
    );
    expect(screen.getByLabelText('Agent reasoning')).toBe(reasoning);
    expect(reasoning).toHaveAttribute('open');
    expect(screen.getByText('Inspect the parser first.')).toBeVisible();
  });

  it('separates a recorded summary from detailed reasoning', () => {
    render(
      <EventRow
        event={{
          kind: 'thinking',
          text: 'Inspect the parser.',
          reasoningBlocks: [
            { channel: 'summary', text: 'Inspect the parser.' },
            { channel: 'reasoning', text: 'Compare the token boundaries.' },
          ],
        }}
      />,
    );
    const reasoning = within(screen.getByLabelText('Agent reasoning'));
    expect(reasoning.getByText('Summary')).toBeInTheDocument();
    expect(reasoning.getByText('Detailed reasoning')).toBeInTheDocument();
    expect(reasoning.getAllByText('Inspect the parser.')).toHaveLength(1);
    expect(reasoning.getByText('Compare the token boundaries.')).toBeInTheDocument();
  });

  it('uses a compact status when no reasoning text is available', () => {
    render(<EventRow event={{ kind: 'thinking', text: '   ' }} />);
    expect(screen.getByLabelText('Agent reasoning')).toHaveTextContent('Agent is reasoning');
    expect(screen.queryByText('Reasoning')).not.toBeInTheDocument();
  });
});

describe('folded reasoning', () => {
  it('parses no Markdown while folded, and only its own once opened', () => {
    const thoughts: AgentEvent[] = Array.from({ length: 40 }, (_, index) => ({
      kind: 'thinking',
      text: `Check **file ${index}** next.`,
      sourceEventId: index + 1,
    }));
    render(
      <>
        {thoughts.map((event) => (
          <EventRow key={event.sourceEventId} event={event} blockKey={`b${event.sourceEventId}`} />
        ))}
      </>,
    );
    expect(parsed.texts).toEqual([]);
    // Folded, each keeps its words, which a search of the page can still find.
    expect(screen.getByText('Check **file 7** next.')).not.toBeVisible();

    const reasoning = screen.getAllByLabelText('Agent reasoning')[7] as HTMLDetailsElement;
    reasoning.open = true;
    fireEvent(reasoning, new Event('toggle'));
    expect(parsed.texts).toEqual(['Check **file 7** next.']);
    expect(within(reasoning).getByText('file 7').tagName).toBe('STRONG');
    expect(within(reasoning).getByText('file 7')).toBeVisible();
  });
});
