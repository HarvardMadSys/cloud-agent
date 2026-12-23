// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { RequestCompositionApi } from '@/lib/api/agents';
import { PartsTable, type OpenPart } from './PartsTable';
import type { PermissionsLink } from './PrefixRows';
import { requestLedger } from './requestLedger';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(Element.prototype, 'scrollIntoView');
});

const PREFIX = {
  system_chars: 4_000,
  system_tokens: 1_000,
  system_parts: 1,
  tool_count: 3,
  tool_tokens: 2_000,
  tools: [],
  tools_omitted: 0,
  other_prefixes: 0,
};

/** A request whose stored categories have these sizes, one item each. */
function composition(sizes: Record<string, number>, prefix = true): RequestCompositionApi {
  const parts = Object.entries(sizes);
  return {
    prefix: prefix ? PREFIX : null,
    reconstructed: {
      categories: parts.map(([key, tokens]) => ({
        key,
        tokens,
        entries: 1,
        chars: tokens * 4,
        truncated_entries: 0,
      })),
      entries: parts.map(([category, tokens], i) => ({
        category,
        label: `item ${category}`,
        event_id: 100 + i,
        job_id: 'j',
        turn_no: 1,
        chars: tokens * 4,
        tokens,
        preview: `words of ${category}`,
        truncated: false,
      })),
    },
  } as unknown as RequestCompositionApi;
}

function Harness({
  now,
  base = null,
  ask,
  permissions,
}: {
  /** Null while a request has nothing to show. */
  now: RequestCompositionApi | null;
  base?: RequestCompositionApi | null;
  /** The part the bar asks for. */
  ask?: string;
  permissions?: PermissionsLink;
}) {
  const [part, setPart] = useState<OpenPart>({ key: null, asked: 0 });
  return (
    <LocaleProvider>
      <button type="button" onClick={() => setPart({ key: ask ?? null, asked: part.asked + 1 })}>
        the bar
      </button>
      {now ? (
        <PartsTable
          composition={now}
          base={base}
          ledger={requestLedger(now)}
          jobId="j"
          part={part}
          onPart={(key) => setPart({ ...part, key })}
          permissions={permissions}
          onOpenPoint={vi.fn()}
          onOpenTurn={vi.fn()}
        />
      ) : null}
    </LocaleProvider>
  );
}

const NINE = {
  user_messages: 40,
  assistant: 500,
  reasoning: 900,
  tool_calls: 300,
  tool_results: 5_000,
  injected: 60,
  skills: 20,
};

const table = () => screen.getByRole('list', { name: 'Parts, estimated' });
const names = () =>
  [...table().children].map((row) => row.querySelector('.truncate > span')!.textContent);

describe('PartsTable', () => {
  it('lists the parts the largest first, with the smallest behind one line', () => {
    render(<Harness now={composition(NINE)} />);
    expect(names()).toEqual([
      'Tool results',
      'Tool schemas',
      'System prompt',
      'Reasoning',
      'Answers',
      'Tool calls',
    ]);
    const rest = screen.getByRole('button', { name: /3 smaller parts/ });
    // What the folded parts come to, so that the shares still add up.
    expect(rest).toHaveTextContent('120');
    fireEvent.click(rest);
    expect(names()).toHaveLength(9);
    expect(names().slice(6)).toEqual(['Injected context', 'User messages', 'Skills']);
    expect(rest).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(rest);
    expect(names()).toHaveLength(6);
  });

  it('folds nothing while the list is short', () => {
    render(<Harness now={composition({ user_messages: 40, tool_results: 500 })} />);
    expect(names()).toHaveLength(4);
    expect(screen.queryByRole('button', { name: /smaller parts/ })).not.toBeInTheDocument();
  });

  it('opens the part the bar asks for, even one that was folded away', () => {
    render(<Harness now={composition(NINE)} ask="skill" />);
    fireEvent.click(screen.getByRole('button', { name: 'the bar' }));
    const row = screen.getByRole('button', { name: /^Skills/ });
    expect(row).toHaveAttribute('aria-expanded', 'true');
    expect(within(table()).getByText('words of skills')).toBeInTheDocument();
    // Pressed again, the row closes, and with it the fold it had opened.
    fireEvent.click(row);
    expect(screen.queryByRole('button', { name: /^Skills/ })).not.toBeInTheDocument();
  });

  it('says how each part changed since the compared request, down as well as up', () => {
    const base = composition({ ...NINE, tool_results: 3_500, reasoning: 1_200 });
    render(<Harness now={composition(NINE)} base={base} />);
    expect(screen.getByRole('button', { name: /^Tool results/ })).toHaveTextContent('+1.5K');
    expect(screen.getByRole('button', { name: /^Reasoning/ })).toHaveTextContent('−300');
    expect(screen.getByRole('button', { name: /^System prompt/ })).not.toHaveTextContent(/[+−]/);
  });

  it('keeps what nothing measured in sight, last and without a number', () => {
    render(<Harness now={composition({ user_messages: 40, tool_results: 500 }, false)} />);
    expect(names()).toEqual(['Tool results', 'User messages', 'System prompt', 'Tool schemas']);
    expect(screen.getAllByText('not recorded')).toHaveLength(2);
  });

  it('folds no part that nothing measured, nor the one with the way to the permissions', () => {
    const { rerender } = render(<Harness now={composition(NINE, false)} />);
    // Seven measured parts: folding the last one would save no line.
    expect(names().slice(-2)).toEqual(['System prompt', 'Tool schemas']);
    expect(screen.queryByRole('button', { name: /smaller parts/ })).not.toBeInTheDocument();
    const many = { ...NINE, compaction_summary: 10 };
    rerender(<Harness now={composition(many, false)} />);
    expect(screen.getByRole('button', { name: /2 smaller parts/ })).toHaveTextContent('30');
    expect(names().slice(-2)).toEqual(['System prompt', 'Tool schemas']);

    const large = Object.fromEntries(Object.keys(many).map((key, i) => [key, 9_000 + i]));
    const permissions = { onOpen: vi.fn() } as unknown as PermissionsLink;
    rerender(<Harness now={composition(large)} permissions={permissions} />);
    expect(screen.getByRole('button', { name: /3 smaller parts/ })).toBeInTheDocument();
    expect(names().at(-1)).toBe('Tool schemas');
  });

  it('brings a part into view when the bar asks, and not again when the table comes back', () => {
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    const { rerender } = render(<Harness now={composition(NINE)} ask="user" />);
    fireEvent.click(screen.getByRole('button', { name: 'the bar' }));
    // With reduced motion it is there at once.
    expect(scrolled).toHaveBeenCalledExactlyOnceWith({ block: 'nearest', behavior: 'auto' });
    rerender(<Harness now={null} ask="user" />);
    rerender(<Harness now={composition(NINE)} ask="user" />);
    expect(names()).toContain('User messages');
    expect(scrolled).toHaveBeenCalledOnce();
  });
});
