// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import type { ToldSpan } from '@/lib/trajectory/spans';
import { answer, attemptLog, text } from '@/test/trajectories';
import { stepsOf } from '@/test/trajectoryHarness';
import { AssistantStepDetails } from './AssistantStepDetails';

afterEach(cleanup);

function show(facts: ToldSpan['facts']) {
  const [step] = stepsOf([attemptLog(answer(1, [text('hello')], facts))]);
  render(<AssistantStepDetails {...{ step, tab: 'summary', tools: [], onSelectTab: vi.fn() }} />);
}

const fact = (name: string) => screen.getByText(name).nextElementSibling;

it('shows what the agent reported for a message, and says so', () => {
  show({ output_tokens: 1200, reasoning_tokens: 300 });
  expect(fact('Output tokens')).toHaveTextContent(/^1,200$/);
  expect(fact('Reasoning tokens')).toHaveTextContent(/^300$/);
  expect(screen.getByText('Runtime report')).toBeInTheDocument();
  // No provider request is ever read: there is nothing to time or price.
  expect(screen.queryByText('Request timing')).toBeNull();
  expect(screen.queryByText(/\$/)).toBeNull();
});

it('keeps a reported zero as a zero', () => {
  show({ output_tokens: 0 });
  expect(fact('Output tokens')).toHaveTextContent(/^0$/);
});
