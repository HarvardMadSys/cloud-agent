// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AgentJobUsageApi } from '@/lib/api/agents';
import { RunUsageTab } from './RunUsageTab';

afterEach(cleanup);

function usage(runtime: Partial<AgentJobUsageApi['runtime']>): AgentJobUsageApi {
  return {
    runtime: {
      source: 'runtime',
      input_tokens: null,
      output_tokens: 900,
      cache_read_tokens: null,
      ...runtime,
    },
  } as AgentJobUsageApi;
}

function show(snapshot: AgentJobUsageApi) {
  render(
    <LocaleProvider>
      <dl>
        <RunUsageTab turnNo={1} usage={snapshot} loaded error={null} />
      </dl>
    </LocaleProvider>,
  );
}

function value(label: string): string | null {
  return screen.getByText(label).nextElementSibling!.textContent;
}

describe('RunUsageTab', () => {
  it('shows input tokens with the cache, as Context’s run usage does, and the cache as parts of it', () => {
    show(
      usage({
        input_tokens: 36_100,
        cache_read_tokens: 332_800,
        cache_write_tokens: 2_000,
        normalized_input_tokens: 370_900,
      }),
    );
    expect(value('Input tokens')).toBe('370,900');
    expect(screen.getByText('Input tokens')).toHaveAttribute(
      'title',
      expect.stringContaining('cache reads and cache writes included'),
    );
    expect(value('Cache read')).toBe('332,800');
    expect(screen.getByText('Cache read')).toHaveAttribute(
      'title',
      expect.stringContaining('part of the input tokens, not added to them'),
    );
    expect(value('Cache write')).toBe('2,000');
    // The agent's uncached counter is not shown as the input.
    expect(screen.queryByText('36,100')).not.toBeInTheDocument();
  });

  it('names an agent’s own input count apart when it may leave the cache out', () => {
    show(usage({ input_tokens: 1000 }));
    expect(screen.queryByText('Input tokens')).not.toBeInTheDocument();
    expect(value('Input, as the agent counted it')).toBe('1,000');
    expect(screen.getByText('Input, as the agent counted it')).toHaveAttribute(
      'title',
      expect.stringContaining('do not say whether its input includes cache reads'),
    );
    // The cache rows are not called parts of a count that may leave them out.
    for (const label of ['Cache read', 'Cache write']) {
      expect(screen.getByText(label)).toHaveAttribute(
        'title',
        expect.stringContaining('do not say whether its input count includes this'),
      );
    }
    // Every agent gets the same rows; a count not reported says so, never 0.
    expect(value('Cache write')).toBe('Not recorded');
  });
});
