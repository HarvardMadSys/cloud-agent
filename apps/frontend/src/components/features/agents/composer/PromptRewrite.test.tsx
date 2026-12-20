// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { rewritePrompt, type RewritePromptResult } from '@/lib/api/promptRewrite';
import { APIError } from '@/lib/utils/errors';
import { PromptRewrite } from './PromptRewrite';

vi.mock('@/lib/api/promptRewrite', () => ({ rewritePrompt: vi.fn() }));
const rewrite = vi.mocked(rewritePrompt);
const CONNECTION = 'mconn_0123456789abcdef0123456789abcdef';
const initial = { value: 'Build a dashboard', model: 'model-a', connectionId: CONNECTION };
const questions: RewritePromptResult = {
  kind: 'questions',
  questions: ['Who will use it?', 'Which metrics matter?'],
};

function deferred() {
  let resolve!: (result: RewritePromptResult) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<RewritePromptResult>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

function start() {
  fireEvent.click(screen.getByRole('button', { name: 'Automatic prompt optimization' }));
}

async function ask() {
  rewrite.mockResolvedValueOnce(questions);
  fireEvent.click(screen.getByRole('checkbox', { name: 'Ask clarification questions first' }));
  await act(async () => start());
}

beforeEach(() => rewrite.mockReset());
afterEach(cleanup);

it('rewrites directly by default, applies the prompt without submitting the composer and keeps the success notice until the draft is edited', async () => {
  const onApply = vi.fn();
  const onSubmit = vi.fn((event) => event.preventDefault());
  const onActiveChange = vi.fn();
  const result = 'Build a dashboard for weekly revenue.';
  rewrite.mockResolvedValue({ kind: 'prompt', prompt: result });
  const composer = (value: string) => (
    <form onSubmit={onSubmit}>
      <PromptRewrite {...initial} value={value} onApply={onApply} onActiveChange={onActiveChange} />
    </form>
  );
  const view = render(composer(initial.value));
  expect(screen.getByRole('checkbox')).not.toBeChecked();
  await act(async () => start());
  expect(rewrite).toHaveBeenCalledWith(
    {
      prompt: initial.value,
      model: initial.model,
      model_connection_id: CONNECTION,
      clarify: false,
    },
    expect.any(AbortSignal),
  );
  expect(onApply).toHaveBeenCalledWith(result);
  expect(onSubmit).not.toHaveBeenCalled();
  expect(onActiveChange.mock.calls.map(([active]) => active)).toEqual([false, true, false]);
  // The parent applies the prompt: the notice stays until the draft is edited.
  view.rerender(composer(result));
  expect(screen.getByRole('status')).toHaveTextContent(
    'Prompt optimized. Review it before sending.',
  );
  view.rerender(composer(`${result} Edited.`));
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
});

it('collects every clarification answer before generating and applying a comprehensive prompt', async () => {
  const onApply = vi.fn();
  const onActiveChange = vi.fn();
  render(<PromptRewrite {...initial} onApply={onApply} onActiveChange={onActiveChange} />);
  await ask();
  expect(rewrite).toHaveBeenCalledWith(
    { prompt: initial.value, model: initial.model, model_connection_id: CONNECTION, clarify: true },
    expect.any(AbortSignal),
  );
  expect(screen.getByRole('textbox', { name: 'Who will use it?' })).toHaveFocus();
  expect(screen.getByRole('button', { name: 'Generate prompt' })).toBeDisabled();
  fireEvent.change(screen.getByRole('textbox', { name: 'Who will use it?' }), {
    target: { value: ' Product managers ' },
  });
  fireEvent.change(screen.getByRole('textbox', { name: 'Which metrics matter?' }), {
    target: { value: ' ' },
  });
  expect(screen.getByRole('button', { name: 'Generate prompt' })).toBeDisabled();
  fireEvent.change(screen.getByRole('textbox', { name: 'Which metrics matter?' }), {
    target: { value: 'Revenue and retention' },
  });
  rewrite.mockResolvedValueOnce({ kind: 'prompt', prompt: 'Detailed dashboard requirements' });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Generate prompt' }));
  });
  expect(rewrite).toHaveBeenLastCalledWith(
    {
      prompt: initial.value,
      model: initial.model,
      model_connection_id: CONNECTION,
      clarify: false,
      answers: [
        { question: 'Who will use it?', answer: 'Product managers' },
        { question: 'Which metrics matter?', answer: 'Revenue and retention' },
      ],
    },
    expect.any(AbortSignal),
  );
  expect(onApply).toHaveBeenCalledWith('Detailed dashboard requirements');
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
});

it('blocks repeated requests while pending and cancels without applying a late response', async () => {
  const request = deferred();
  rewrite.mockReturnValueOnce(request.promise);
  const onApply = vi.fn();
  const onActiveChange = vi.fn();
  render(<PromptRewrite {...initial} onApply={onApply} onActiveChange={onActiveChange} />);
  start();
  expect(screen.getByRole('button', { name: 'Automatic prompt optimization' })).toBeDisabled();
  expect(screen.getByRole('checkbox')).toBeDisabled();
  expect(screen.getByRole('status')).toHaveTextContent('Optimizing…');
  start();
  expect(rewrite).toHaveBeenCalledTimes(1);
  const signal = rewrite.mock.calls[0][1];
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(signal?.aborted).toBe(true);
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
  await act(async () => request.resolve({ kind: 'prompt', prompt: 'Obsolete rewrite' }));
  expect(onApply).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Automatic prompt optimization' })).toBeEnabled();
});

it('cancels clarification questions without changing the draft', async () => {
  const onApply = vi.fn();
  const onActiveChange = vi.fn();
  render(<PromptRewrite {...initial} onApply={onApply} onActiveChange={onActiveChange} />);
  await ask();
  expect(onActiveChange).toHaveBeenLastCalledWith(true);
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(onApply).not.toHaveBeenCalled();
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
  expect(screen.getByRole('button', { name: 'Automatic prompt optimization' })).toHaveFocus();
});

// A response can land and the owner click Cancel before React draws it, most
// of all while a streaming turn keeps the page busy. Inside one `act` scope
// the response is not drawn before the click.
it.each([
  ['questions', (request: ReturnType<typeof deferred>) => request.resolve(questions)],
  ['an error', (request: ReturnType<typeof deferred>) => request.reject(new Error('Try later'))],
])('cancels %s that landed just before Cancel was clicked', async (_, land) => {
  const request = deferred();
  rewrite.mockReturnValueOnce(request.promise);
  const onActiveChange = vi.fn();
  render(<PromptRewrite {...initial} onApply={vi.fn()} onActiveChange={onActiveChange} />);
  fireEvent.click(screen.getByRole('checkbox', { name: 'Ask clarification questions first' }));
  start();
  const cancel = screen.getByRole('button', { name: 'Cancel' });
  await act(async () => {
    land(request);
    await request.promise.catch(() => undefined);
    await Promise.resolve();
    fireEvent.click(cancel);
  });
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
  expect(screen.getByRole('button', { name: 'Automatic prompt optimization' })).toBeEnabled();
});

it.each([
  { ...initial, value: 'A new draft' },
  { ...initial, connectionId: 'oconn_0123456789abcdef0123456789abcdef' },
])(
  'discards an outstanding response after the draft, model or source changes: %j',
  async (next) => {
    const request = deferred();
    const onApply = vi.fn();
    const onActiveChange = vi.fn();
    rewrite.mockReturnValueOnce(request.promise);
    const view = render(
      <PromptRewrite {...initial} onApply={onApply} onActiveChange={onActiveChange} />,
    );
    start();
    const signal = rewrite.mock.calls[0][1];
    view.rerender(<PromptRewrite {...next} onApply={onApply} onActiveChange={onActiveChange} />);
    expect(signal?.aborted).toBe(true);
    expect(onActiveChange).toHaveBeenLastCalledWith(false);
    await act(async () => request.resolve({ kind: 'prompt', prompt: 'Old draft rewrite' }));
    expect(onApply).not.toHaveBeenCalled();
  },
);

it('clears clarification answers when the source draft changes', async () => {
  const onApply = vi.fn();
  const view = render(<PromptRewrite {...initial} onApply={onApply} />);
  await ask();
  view.rerender(<PromptRewrite {...initial} value="Edited dashboard" onApply={onApply} />);
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Automatic prompt optimization' })).toBeEnabled();
  expect(onApply).not.toHaveBeenCalled();
});

it('keeps the draft unchanged after an error and allows retrying', async () => {
  const onApply = vi.fn();
  const onActiveChange = vi.fn();
  // A proxy's error page: no words of its own, so the page says its own.
  rewrite.mockRejectedValueOnce(new APIError('SERVICE_UNAVAILABLE', 'HTTP 502: ', 502));
  render(<PromptRewrite {...initial} onApply={onApply} onActiveChange={onActiveChange} />);
  await act(async () => start());
  expect(screen.getByRole('alert')).toHaveTextContent('Could not optimize your prompt.');
  expect(onApply).not.toHaveBeenCalled();
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
  rewrite.mockResolvedValueOnce({ kind: 'prompt', prompt: 'Retried prompt' });
  await act(async () => start());
  expect(onApply).toHaveBeenCalledWith('Retried prompt');
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it.each([
  [
    'the service’s refusal, which says what to do',
    new APIError('rewrite_limit', 'Too many optimizations in the last hour. Try again later.', 429),
    'Too many optimizations in the last hour. Try again later.',
  ],
])('says why a rewrite failed: %s', async (_, cause, said) => {
  rewrite.mockRejectedValueOnce(cause);
  render(<PromptRewrite {...initial} onApply={vi.fn()} />);
  await act(async () => start());
  expect(screen.getByRole('alert')).toHaveTextContent(said);
  expect(screen.getByRole('alert')).not.toHaveTextContent('Could not optimize your prompt.');
});

it('says an answer with nothing to apply was incomplete', async () => {
  const onApply = vi.fn();
  rewrite.mockResolvedValueOnce({ kind: 'prompt', prompt: '  ' });
  render(<PromptRewrite {...initial} onApply={onApply} />);
  await act(async () => start());
  expect(screen.getByRole('alert')).toHaveTextContent(
    'The optimization response was incomplete. Please try again.',
  );
  expect(onApply).not.toHaveBeenCalled();
});

it('preserves clarification answers after generation fails', async () => {
  const onApply = vi.fn();
  const onActiveChange = vi.fn();
  render(<PromptRewrite {...initial} onApply={onApply} onActiveChange={onActiveChange} />);
  await ask();
  fireEvent.change(screen.getByRole('textbox', { name: 'Who will use it?' }), {
    target: { value: 'Managers' },
  });
  fireEvent.change(screen.getByRole('textbox', { name: 'Which metrics matter?' }), {
    target: { value: 'Revenue' },
  });
  rewrite.mockRejectedValueOnce(new Error('Try later'));
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Generate prompt' }));
  });
  expect(screen.getByRole('textbox', { name: 'Who will use it?' })).toHaveValue('Managers');
  expect(screen.getByRole('textbox', { name: 'Which metrics matter?' })).toHaveValue('Revenue');
  expect(onActiveChange).toHaveBeenLastCalledWith(true);
  expect(screen.getByRole('button', { name: 'Generate prompt' })).toBeEnabled();
  expect(onApply).not.toHaveBeenCalled();
});

it('aborts on unmount and ignores a completed response', async () => {
  const request = deferred();
  const onApply = vi.fn();
  const onActiveChange = vi.fn();
  rewrite.mockReturnValueOnce(request.promise);
  const view = render(
    <PromptRewrite {...initial} onApply={onApply} onActiveChange={onActiveChange} />,
  );
  start();
  const signal = rewrite.mock.calls[0][1];
  view.unmount();
  expect(signal?.aborted).toBe(true);
  await act(async () => request.resolve({ kind: 'prompt', prompt: 'Too late' }));
  expect(onApply).not.toHaveBeenCalled();
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
});

it('requires a draft, a model on a connection, and enabled controls to start rewriting', () => {
  const onApply = vi.fn();
  const view = render(<PromptRewrite {...initial} value="   " onApply={onApply} />);
  expect(screen.getByRole('button', { name: 'Automatic prompt optimization' })).toBeDisabled();
  view.rerender(<PromptRewrite {...initial} model="" onApply={onApply} />);
  expect(screen.getByRole('button', { name: 'Automatic prompt optimization' })).toBeDisabled();
  view.rerender(<PromptRewrite {...initial} connectionId={null} onApply={onApply} />);
  expect(screen.getByRole('button', { name: 'Automatic prompt optimization' })).toBeDisabled();
  // An agent's own subscription is signed in only inside a chat's sandbox.
  view.rerender(<PromptRewrite {...initial} connectionId="sub_claude-code" onApply={onApply} />);
  expect(screen.getByRole('button', { name: 'Automatic prompt optimization' })).toBeDisabled();
  view.rerender(<PromptRewrite {...initial} disabled onApply={onApply} />);
  expect(screen.getByRole('button', { name: 'Automatic prompt optimization' })).toBeDisabled();
  expect(screen.getByRole('checkbox')).toBeDisabled();
  expect(rewrite).not.toHaveBeenCalled();
});

// Nested in its label alone, the checkbox was read out by some assistive
// tools as its value, "on".
it('names the clarification checkbox by the label beside it, tied by id', () => {
  render(<PromptRewrite {...initial} onApply={vi.fn()} />);
  const box = screen.getByRole('checkbox', { name: 'Ask clarification questions first' });
  expect(box.id).not.toBe('');
  const label = [...document.querySelectorAll('label')].find((each) => each.htmlFor === box.id);
  expect(label).toHaveTextContent('Ask clarification questions first');
  expect(box).not.toHaveAccessibleName('on');
  fireEvent.click(label!);
  expect(box).toBeChecked();
});
