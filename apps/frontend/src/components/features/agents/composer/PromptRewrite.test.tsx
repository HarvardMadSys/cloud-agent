// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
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
const OPTIMIZED = [
  'Build a dashboard for weekly revenue.',
  '',
  '## Requirements',
  '- Show revenue by week for the last 12 weeks.',
].join('\n');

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
  fireEvent.click(screen.getByRole('button', { name: 'Improve prompt' }));
}

async function ask() {
  rewrite.mockResolvedValueOnce(questions);
  fireEvent.click(screen.getByRole('checkbox', { name: 'Ask clarification questions first' }));
  await act(async () => start());
}

function preview() {
  return screen.queryByRole('region', { name: 'Improved prompt' });
}

/** The parent's draft, as a composer keeps it: `onApply` writes it. */
function Composer({
  onApply = () => {},
  onActiveChange,
  focusDraft,
  disabled = false,
  start: first = initial.value,
}: {
  onApply?: (prompt: string) => void;
  onActiveChange?: (active: boolean) => void;
  focusDraft?: () => void;
  disabled?: boolean;
  start?: string;
}) {
  const [value, setValue] = useState(first);
  return (
    <>
      <textarea aria-label="Draft" value={value} onChange={(e) => setValue(e.target.value)} />
      <PromptRewrite
        {...initial}
        value={value}
        disabled={disabled}
        onApply={(prompt) => {
          onApply(prompt);
          setValue(prompt);
        }}
        onActiveChange={onActiveChange}
        focusDraft={focusDraft}
      />
    </>
  );
}

function draft() {
  return screen.getByRole('textbox', { name: 'Draft' });
}

beforeEach(() => rewrite.mockReset());
afterEach(cleanup);

it('offers the improved prompt beside the unchanged draft, and only Use this puts it in the draft without submitting the composer', async () => {
  const onApply = vi.fn();
  const onSubmit = vi.fn((event) => event.preventDefault());
  const onActiveChange = vi.fn();
  const focusDraft = vi.fn(() => draft().focus());
  rewrite.mockResolvedValue({ kind: 'prompt', prompt: OPTIMIZED });
  render(
    <form onSubmit={onSubmit}>
      <Composer onApply={onApply} onActiveChange={onActiveChange} focusDraft={focusDraft} />
    </form>,
  );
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
  // The result waits beside the draft, whole, in a box of its own that the
  // keyboard can scroll; it took the focus the trigger gave up.
  expect(onApply).not.toHaveBeenCalled();
  expect(draft()).toHaveValue(initial.value);
  const region = preview()!;
  expect(region.textContent).toBe(OPTIMIZED);
  expect(region).toHaveAttribute('tabindex', '0');
  expect(region).toHaveAccessibleDescription('Your draft is unchanged until you choose Use this.');
  expect(region).toHaveFocus();
  expect(screen.getByRole('button', { name: 'Improve prompt' })).toBeDisabled();
  expect(onActiveChange.mock.calls.map(([active]) => active)).toEqual([false, true]);

  fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
  expect(onApply).toHaveBeenCalledExactlyOnceWith(OPTIMIZED);
  expect(draft()).toHaveValue(OPTIMIZED);
  expect(draft()).toHaveFocus();
  expect(onSubmit).not.toHaveBeenCalled();
  expect(preview()).not.toBeInTheDocument();
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
  expect(screen.getByRole('status')).toHaveTextContent(
    'Prompt improved. Review it before sending.',
  );
  expect(screen.getByRole('button', { name: 'Revert' })).toBeEnabled();
});

it('Keep mine sets the result aside and leaves the draft as it was', async () => {
  const onApply = vi.fn();
  const onActiveChange = vi.fn();
  const focusDraft = vi.fn(() => draft().focus());
  rewrite.mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
  render(<Composer onApply={onApply} onActiveChange={onActiveChange} focusDraft={focusDraft} />);
  await act(async () => start());
  expect(preview()).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Keep mine' }));
  expect(preview()).not.toBeInTheDocument();
  expect(onApply).not.toHaveBeenCalled();
  expect(draft()).toHaveValue(initial.value);
  expect(draft()).toHaveFocus();
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
  // Nothing was replaced, so there is nothing to revert.
  expect(screen.queryByRole('button', { name: 'Revert' })).not.toBeInTheDocument();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Improve prompt' })).toBeEnabled();
});

it('keeps the draft on Escape in the preview, and claims the key', async () => {
  rewrite.mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
  const onApply = vi.fn();
  render(<Composer onApply={onApply} focusDraft={() => draft().focus()} />);
  await act(async () => start());
  // Claimed: the options panel and the task page's Stop shortcut leave it alone.
  expect(
    fireEvent.keyDown(screen.getByRole('button', { name: 'Use this' }), { key: 'Escape' }),
  ).toBe(false);
  expect(preview()).not.toBeInTheDocument();
  expect(onApply).not.toHaveBeenCalled();
  expect(draft()).toHaveValue(initial.value);
  expect(draft()).toHaveFocus();
});

it('Revert puts the owner’s draft back, and is offered only until the improved prompt is edited', async () => {
  const onApply = vi.fn();
  const focusDraft = vi.fn(() => draft().focus());
  rewrite.mockResolvedValue({ kind: 'prompt', prompt: OPTIMIZED });
  render(<Composer onApply={onApply} focusDraft={focusDraft} />);
  await act(async () => start());
  fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
  expect(draft()).toHaveValue(OPTIMIZED);

  fireEvent.click(screen.getByRole('button', { name: 'Revert' }));
  expect(onApply).toHaveBeenLastCalledWith(initial.value);
  expect(draft()).toHaveValue(initial.value);
  expect(draft()).toHaveFocus();
  expect(screen.queryByRole('button', { name: 'Revert' })).not.toBeInTheDocument();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();

  // Used again and then edited: the edit is the owner's now, and Revert would
  // throw it away.
  await act(async () => start());
  fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
  expect(screen.getByRole('button', { name: 'Revert' })).toBeInTheDocument();
  fireEvent.change(draft(), { target: { value: `${OPTIMIZED} Edited.` } });
  expect(screen.queryByRole('button', { name: 'Revert' })).not.toBeInTheDocument();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(onApply).toHaveBeenCalledTimes(3);
});

it('reverts to the owner’s own draft after improving the improved prompt again', async () => {
  rewrite
    .mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED })
    .mockResolvedValueOnce({ kind: 'prompt', prompt: `${OPTIMIZED}\n- Weekly totals.` });
  render(<Composer />);
  await act(async () => start());
  fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
  await act(async () => start());
  expect(rewrite).toHaveBeenLastCalledWith(
    expect.objectContaining({ prompt: OPTIMIZED }),
    expect.any(AbortSignal),
  );
  // While the second result is on offer, the first one's Revert waits.
  expect(screen.queryByRole('button', { name: 'Revert' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
  expect(draft()).toHaveValue(`${OPTIMIZED}\n- Weekly totals.`);
  fireEvent.click(screen.getByRole('button', { name: 'Revert' }));
  expect(draft()).toHaveValue(initial.value);
});

it('leaves focus where the owner moved it while the result was on its way', async () => {
  const request = deferred();
  rewrite.mockReturnValueOnce(request.promise);
  render(
    <>
      <Composer />
      <input aria-label="Branch filter" />
    </>,
  );
  start();
  screen.getByRole('textbox', { name: 'Branch filter' }).focus();
  await act(async () => request.resolve({ kind: 'prompt', prompt: OPTIMIZED }));
  expect(preview()).toBeInTheDocument();
  expect(screen.getByRole('textbox', { name: 'Branch filter' })).toHaveFocus();
});

it('drops a rewrite in flight once the draft is sent, and never offers its late result', async () => {
  const request = deferred();
  const onApply = vi.fn();
  const onActiveChange = vi.fn();
  rewrite.mockReturnValueOnce(request.promise);
  const view = render(<Composer onApply={onApply} onActiveChange={onActiveChange} />);
  start();
  expect(screen.getByRole('status')).toHaveTextContent('Improving…');
  const signal = rewrite.mock.calls[0][1];
  // The composer disables its controls while it sends the draft as it is.
  view.rerender(<Composer onApply={onApply} onActiveChange={onActiveChange} disabled />);
  expect(signal?.aborted).toBe(true);
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
  await act(async () => request.resolve({ kind: 'prompt', prompt: 'Too late' }));
  view.rerender(<Composer onApply={onApply} onActiveChange={onActiveChange} />);
  expect(preview()).not.toBeInTheDocument();
  expect(onApply).not.toHaveBeenCalled();
  expect(draft()).toHaveValue(initial.value);
});

it('drops a result on offer once the draft is sent', async () => {
  rewrite.mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
  const onApply = vi.fn();
  const view = render(<Composer onApply={onApply} />);
  await act(async () => start());
  expect(preview()).toBeInTheDocument();
  view.rerender(<Composer onApply={onApply} disabled />);
  expect(preview()).not.toBeInTheDocument();
  view.rerender(<Composer onApply={onApply} />);
  expect(preview()).not.toBeInTheDocument();
  expect(onApply).not.toHaveBeenCalled();
});

it('collects every clarification answer before generating and offering a comprehensive prompt', async () => {
  const onApply = vi.fn();
  const onActiveChange = vi.fn();
  render(<Composer onApply={onApply} onActiveChange={onActiveChange} />);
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
  expect(screen.queryByRole('textbox', { name: 'Who will use it?' })).not.toBeInTheDocument();
  expect(preview()).toHaveTextContent('Detailed dashboard requirements');
  expect(onApply).not.toHaveBeenCalled();
  expect(onActiveChange).toHaveBeenLastCalledWith(true);
  fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
  expect(onApply).toHaveBeenCalledWith('Detailed dashboard requirements');
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
});

it('blocks repeated requests while pending and cancels without offering a late response', async () => {
  const request = deferred();
  rewrite.mockReturnValueOnce(request.promise);
  const onApply = vi.fn();
  const onActiveChange = vi.fn();
  render(<PromptRewrite {...initial} onApply={onApply} onActiveChange={onActiveChange} />);
  start();
  // While it works, the button is named by its progress.
  const working = screen.getByRole('button', { name: 'Improving…' });
  expect(working).toBeDisabled();
  expect(screen.getByRole('checkbox')).toBeDisabled();
  expect(screen.getByRole('status')).toHaveTextContent('Improving…');
  fireEvent.click(working);
  expect(rewrite).toHaveBeenCalledTimes(1);
  const signal = rewrite.mock.calls[0][1];
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(signal?.aborted).toBe(true);
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
  await act(async () => request.resolve({ kind: 'prompt', prompt: 'Obsolete rewrite' }));
  expect(preview()).not.toBeInTheDocument();
  expect(onApply).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Improve prompt' })).toBeEnabled();
});

// The progress used to be a line of its own beside the controls, which wrapped
// under them and moved the composer down while the request ran.
it('shows its progress inside the button, with Cancel beside it, and adds no line of its own', async () => {
  const request = deferred();
  rewrite.mockReturnValueOnce(request.promise);
  render(<Composer onApply={vi.fn()} />);
  const controls = screen.getByRole('button', { name: 'Improve prompt' }).parentElement!;
  const lines = controls.parentElement!.childElementCount;
  start();
  const working = screen.getByRole('button', { name: 'Improving…' });
  expect(working).toBeDisabled();
  expect(working).toHaveAttribute('aria-busy', 'true');
  expect(working).toHaveAccessibleName('Improving…');
  expect(screen.queryByRole('button', { name: 'Improve prompt' })).not.toBeInTheDocument();
  // Screen readers still hear it start, from a region only they see, kept in
  // the controls' own row.
  const status = screen.getByRole('status');
  expect(status).toHaveTextContent('Improving…');
  expect(status).toHaveClass('sr-only');
  expect(controls).toContainElement(status);
  expect(controls.parentElement!.childElementCount).toBe(lines);
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled();

  await act(async () => request.resolve({ kind: 'prompt', prompt: OPTIMIZED }));
  const idle = screen.getByRole('button', { name: 'Improve prompt' });
  expect(idle).toBe(working);
  expect(idle).not.toHaveAttribute('aria-busy');
  // What is left to say is the preview's own hint.
  expect(screen.getByRole('status')).toHaveTextContent(
    'Your draft is unchanged until you choose Use this.',
  );
  expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument();
});

it('says it is preparing questions in the button, then shows the work in Generate prompt', async () => {
  const asked = deferred();
  rewrite.mockReturnValueOnce(asked.promise);
  render(<Composer onApply={vi.fn()} />);
  fireEvent.click(screen.getByRole('checkbox', { name: 'Ask clarification questions first' }));
  start();
  const trigger = screen.getByRole('button', { name: 'Preparing questions…' });
  expect(trigger).toHaveAttribute('aria-busy', 'true');
  expect(screen.getByRole('status')).toHaveTextContent('Preparing questions…');
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled();

  await act(async () => asked.resolve(questions));
  expect(trigger).toHaveAccessibleName('Improve prompt');
  expect(trigger).not.toHaveAttribute('aria-busy');
  fireEvent.change(screen.getByRole('textbox', { name: 'Who will use it?' }), {
    target: { value: 'Managers' },
  });
  fireEvent.change(screen.getByRole('textbox', { name: 'Which metrics matter?' }), {
    target: { value: 'Revenue' },
  });
  const generated = deferred();
  rewrite.mockReturnValueOnce(generated.promise);
  fireEvent.click(screen.getByRole('button', { name: 'Generate prompt' }));
  // The work shows in the button that was pressed, and only there.
  const generating = screen.getByRole('button', { name: 'Improving…' });
  expect(generating).toBeDisabled();
  expect(generating).toHaveAttribute('aria-busy', 'true');
  expect(trigger).toHaveAccessibleName('Improve prompt');
  expect(trigger).not.toHaveAttribute('aria-busy');
  expect(screen.getByRole('status')).toHaveTextContent('Improving…');

  await act(async () => generated.resolve({ kind: 'prompt', prompt: OPTIMIZED }));
  expect(preview()).toHaveTextContent('Build a dashboard for weekly revenue.');
  expect(screen.getByRole('status')).toHaveTextContent(
    'Your draft is unchanged until you choose Use this.',
  );
});

// Use this and Generate prompt were filled accent buttons, which competed with
// Run (or Send) for the one action the composer is there for.
it('leaves Run and Send the only primary buttons: Generate prompt and Use this are secondary', async () => {
  const { container } = render(<Composer onApply={vi.fn()} />);
  await ask();
  const generate = screen.getByRole('button', { name: 'Generate prompt' });
  expect(generate).toHaveClass('ui-button-secondary');
  expect(container.querySelectorAll('.ui-button-primary')).toHaveLength(0);
  fireEvent.change(screen.getByRole('textbox', { name: 'Who will use it?' }), {
    target: { value: 'Managers' },
  });
  fireEvent.change(screen.getByRole('textbox', { name: 'Which metrics matter?' }), {
    target: { value: 'Revenue' },
  });
  rewrite.mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
  await act(async () => fireEvent.click(generate));

  expect(screen.getByRole('button', { name: 'Use this' })).toHaveClass('ui-button-secondary');
  expect(screen.getByRole('button', { name: 'Keep mine' })).toHaveClass('ui-button-ghost');
  expect(container.querySelectorAll('.ui-button-primary')).toHaveLength(0);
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
  expect(screen.getByRole('button', { name: 'Improve prompt' })).toHaveFocus();
});

// A response can land and the owner click Cancel before React draws it, most
// of all while a streaming turn keeps the page busy. Inside one `act` scope
// the response is not drawn before the click.
it.each([
  ['questions', (request: ReturnType<typeof deferred>) => request.resolve(questions)],
  ['an error', (request: ReturnType<typeof deferred>) => request.reject(new Error('Try later'))],
  [
    'an improved prompt',
    (request: ReturnType<typeof deferred>) =>
      request.resolve({ kind: 'prompt', prompt: OPTIMIZED }),
  ],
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
  expect(preview()).not.toBeInTheDocument();
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
  expect(screen.getByRole('button', { name: 'Improve prompt' })).toBeEnabled();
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
    expect(preview()).not.toBeInTheDocument();
    expect(onApply).not.toHaveBeenCalled();
  },
);

it('discards a result on offer once the draft is edited', async () => {
  rewrite.mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
  const onApply = vi.fn();
  render(<Composer onApply={onApply} />);
  await act(async () => start());
  fireEvent.change(draft(), { target: { value: 'Build a dashboard for sales' } });
  expect(preview()).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Use this' })).not.toBeInTheDocument();
  expect(onApply).not.toHaveBeenCalled();
});

it('clears clarification answers when the source draft changes', async () => {
  const onApply = vi.fn();
  const view = render(<PromptRewrite {...initial} onApply={onApply} />);
  await ask();
  view.rerender(<PromptRewrite {...initial} value="Edited dashboard" onApply={onApply} />);
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Improve prompt' })).toBeEnabled();
  expect(onApply).not.toHaveBeenCalled();
});

it('keeps the draft unchanged after an error and allows retrying', async () => {
  const onApply = vi.fn();
  const onActiveChange = vi.fn();
  // A proxy's error page: no words of its own, so the page says its own.
  rewrite.mockRejectedValueOnce(new APIError('SERVICE_UNAVAILABLE', 'HTTP 502: ', 502));
  render(<PromptRewrite {...initial} onApply={onApply} onActiveChange={onActiveChange} />);
  await act(async () => start());
  expect(screen.getByRole('alert')).toHaveTextContent('Could not improve your prompt.');
  expect(preview()).not.toBeInTheDocument();
  expect(onApply).not.toHaveBeenCalled();
  expect(onActiveChange).toHaveBeenLastCalledWith(false);
  rewrite.mockResolvedValueOnce({ kind: 'prompt', prompt: 'Retried prompt' });
  await act(async () => start());
  expect(preview()).toHaveTextContent('Retried prompt');
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
  expect(onApply).toHaveBeenCalledWith('Retried prompt');
});

it.each([
  [
    'the service’s refusal, which says what to do',
    new APIError(
      'rewrite_limit',
      'Too many prompt improvements in the last hour. Try again later.',
      429,
    ),
    'Too many prompt improvements in the last hour. Try again later.',
  ],
])('says why a rewrite failed: %s', async (_, cause, said) => {
  rewrite.mockRejectedValueOnce(cause);
  render(<PromptRewrite {...initial} onApply={vi.fn()} />);
  await act(async () => start());
  expect(screen.getByRole('alert')).toHaveTextContent(said);
  expect(screen.getByRole('alert')).not.toHaveTextContent('Could not improve your prompt.');
});

it('says an answer with nothing to apply was incomplete', async () => {
  const onApply = vi.fn();
  rewrite.mockResolvedValueOnce({ kind: 'prompt', prompt: '  ' });
  render(<PromptRewrite {...initial} onApply={onApply} />);
  await act(async () => start());
  expect(screen.getByRole('alert')).toHaveTextContent(
    "The model's answer was incomplete. Please try again.",
  );
  expect(preview()).not.toBeInTheDocument();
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
  expect(screen.getByRole('button', { name: 'Improve prompt' })).toBeDisabled();
  view.rerender(<PromptRewrite {...initial} model="" onApply={onApply} />);
  expect(screen.getByRole('button', { name: 'Improve prompt' })).toBeDisabled();
  view.rerender(<PromptRewrite {...initial} connectionId={null} onApply={onApply} />);
  expect(screen.getByRole('button', { name: 'Improve prompt' })).toBeDisabled();
  // An agent's own subscription is signed in only inside a chat's sandbox.
  view.rerender(<PromptRewrite {...initial} connectionId="sub_claude-code" onApply={onApply} />);
  expect(screen.getByRole('button', { name: 'Improve prompt' })).toBeDisabled();
  view.rerender(<PromptRewrite {...initial} disabled onApply={onApply} />);
  expect(screen.getByRole('button', { name: 'Improve prompt' })).toBeDisabled();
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
