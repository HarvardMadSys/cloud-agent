// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { clearAgentGoal, pauseAgentGoal, resumeAgentGoal, setAgentGoal } from '@/lib/api/agents';
import { onPlatform } from '@/lib/platformTestSupport';
import { APIError } from '@/lib/utils/errors';
import { goalResponse } from '@/test/agentJobs';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';

import { GoalBar } from './GoalBar';
import { hasActiveGoal, hasLiveWork } from '@/components/features/agents/liveWork';
import type { AgentGoal } from '../types';

vi.mock('@/lib/api/agents', () => ({
  getAgentGoal: vi.fn(),
  setAgentGoal: vi.fn(),
  pauseAgentGoal: vi.fn(),
  resumeAgentGoal: vi.fn(),
  clearAgentGoal: vi.fn(),
}));

function goal(overrides: Partial<AgentGoal> = {}): AgentGoal {
  return {
    objective: 'make `pytest` pass',
    state: 'active',
    revision: 3,
    roundsUsed: 2,
    // No bound, which is what the product creates.
    maxRounds: null,
    ...overrides,
  };
}

const idle = { live: false };

beforeEach(() => {
  vi.mocked(pauseAgentGoal).mockReset();
  vi.mocked(resumeAgentGoal).mockReset();
  vi.mocked(clearAgentGoal).mockReset();
  vi.mocked(setAgentGoal).mockReset();
  vi.mocked(pauseAgentGoal).mockResolvedValue(goalResponse(4));
  vi.mocked(resumeAgentGoal).mockResolvedValue(goalResponse(4));
  vi.mocked(clearAgentGoal).mockResolvedValue(undefined);
  vi.mocked(setAgentGoal).mockResolvedValue(goalResponse(4));
});

afterEach(cleanup);

describe('GoalBar', () => {
  it('counts the rounds that ran, and names no total for a goal without one', () => {
    // "2/10" reported a limit nobody had set, and made "no limit" — the
    // ordinary case — impossible to say.
    render(<GoalBar threadId="thread_1" goal={goal()} state={idle} onChanged={() => {}} />);
    // Named, so it is not one of two anonymous status regions.
    expect(screen.getByRole('status', { name: 'Goal' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Waiting for next round');
    expect(screen.getByRole('status')).toHaveTextContent('2 rounds run');
    expect(screen.getByRole('status')).not.toHaveTextContent('/');
    expect(screen.getByRole('button', { name: 'Pause' })).toBeInTheDocument();
  });

  it('says one round in the singular', () => {
    render(
      <GoalBar
        threadId="thread_1"
        goal={goal({ roundsUsed: 1 })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('1 round run');
    expect(screen.getByRole('status')).not.toHaveTextContent('rounds');
  });

  it('names the total when, and only when, the owner set one', () => {
    render(
      <GoalBar
        threadId="thread_1"
        goal={goal({ maxRounds: 10 })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('Rounds: 2 of at most 10');
  });

  it('carries the reason a paused goal stopped, and the sentence behind it', () => {
    render(
      <GoalBar
        threadId="thread_1"
        goal={goal({
          state: 'paused',
          pauseReason: 'context_lost',
          pauseDetail: "the conversation's session is gone",
        })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent(
      "the sandbox context was lost · the conversation's session is gone",
    );
    expect(screen.getByRole('button', { name: 'Resume' })).toBeInTheDocument();
  });

  it('says only that it stopped for a reason this build does not know', () => {
    // `constructor` is not an entry of the table, and must not find Object.prototype's in its
    // place.
    render(
      <GoalBar
        threadId="thread_1"
        goal={goal({
          state: 'paused',
          pauseReason: 'constructor' as AgentGoal['pauseReason'],
          pauseDetail: 'a reason added after this build',
        })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent(
      'it stopped · a reason added after this build',
    );
  });

  it('says a fork will not continue on its own, whatever else it says', () => {
    // The owner needs the consequence: "paused" does not say that this one never resumes itself.
    render(
      <GoalBar
        threadId="thread_1"
        goal={goal({
          state: 'paused',
          pauseReason: 'fork',
          pauseDetail: 'copied from another conversation; resume it to start working',
        })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent(
      'Forked task — the goal will not continue on its own',
    );
    expect(screen.getByRole('status')).toHaveTextContent(
      'copied from another conversation; resume it to start working',
    );
  });

  it('separates reaching a stated bound from a report it could not read', () => {
    const { rerender } = render(
      <GoalBar
        threadId="thread_1"
        goal={goal({
          state: 'paused',
          pauseReason: 'round_limit',
          pauseDetail: 'the goal reached the round limit its owner set',
          roundsUsed: 10,
          maxRounds: 10,
        })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent(
      'all rounds used · the goal reached the round limit its owner set',
    );
    rerender(
      <GoalBar
        threadId="thread_1"
        goal={goal({
          state: 'paused',
          pauseReason: 'report_invalid',
          pauseDetail: 'the goal report could not be read (malformed_json)',
        })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent(
      'the completion report could not be read · the goal report could not be read (malformed_json)',
    );
  });

  it('says pausing leaves the round in flight alone, and points at Stop', () => {
    // The band has to say which Pause made: stop after this turn, not stop this turn.
    const paused = goal({
      state: 'paused',
      pauseReason: 'user',
      pauseDetail: 'paused by the user',
    });
    const { rerender } = render(
      <GoalBar threadId="thread_1" goal={paused} state={idle} onChanged={() => {}} />,
    );
    expect(screen.queryByText(/use Stop/)).not.toBeInTheDocument();

    rerender(
      <GoalBar threadId="thread_1" goal={paused} state={{ live: true }} onChanged={() => {}} />,
    );
    expect(
      screen.getByText('The round already running will finish; use Stop to end it now.'),
    ).toBeInTheDocument();
  });

  it('offers nothing but clearing once the goal is done', () => {
    render(
      <GoalBar
        threadId="thread_1"
        goal={goal({ state: 'complete', completionBasis: 'model_reported' })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('Reported complete by the agent.');
    fireEvent.click(screen.getByRole('button', { name: 'Goal options' }));
    expect(screen.getByRole('menuitem', { name: 'Clear goal' })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: 'Edit goal' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Pause' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Resume' })).not.toBeInTheDocument();
  });

  it('only clears or pauses a goal its agent does not take', () => {
    const bar = (state: AgentGoal['state']) => (
      <GoalBar
        threadId="thread_1"
        goal={goal({ state, roundsUsed: 10, maxRounds: 10 })}
        unsupported
        state={idle}
        onChanged={() => {}}
      />
    );
    const { rerender } = render(bar('paused'));
    expect(screen.queryByRole('button', { name: 'Resume' })).not.toBeInTheDocument();
    expect(screen.queryByText(/^Resuming/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Goal options' }));
    expect(screen.getByRole('menuitem', { name: 'Clear goal' })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: 'Edit goal' })).not.toBeInTheDocument();

    rerender(bar('active'));
    expect(screen.getByRole('button', { name: 'Pause' })).toBeInTheDocument();
  });

  it('claims no basis for a completion that did not record one', () => {
    render(
      <GoalBar
        threadId="thread_1"
        goal={goal({ state: 'complete' })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('Complete');
    expect(screen.getByRole('status')).toHaveTextContent('2 rounds run');
    expect(screen.getByRole('status')).not.toHaveTextContent('Reported complete by the agent.');
  });
});

describe('GoalBar controls', () => {
  it('keeps only Pause and the options trigger visible until the menu opens', () => {
    render(<GoalBar threadId="thread_1" goal={goal()} state={idle} onChanged={() => {}} />);
    expect(screen.getByRole('button', { name: 'Pause' })).toBeVisible();
    expect(screen.queryByRole('menuitem')).not.toBeInTheDocument();
    const trigger = screen.getByRole('button', { name: 'Goal options' });
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('menuitem', { name: 'Edit goal' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: 'Clear goal' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'Home' });
    expect(screen.getByRole('menuitem', { name: 'Edit goal' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    expect(clearAgentGoal).not.toHaveBeenCalled();
  });

  it('opens at the last menu item on ArrowUp and dismisses on an outside pointer', () => {
    render(<GoalBar threadId="thread_1" goal={goal()} state={idle} onChanged={() => {}} />);
    fireEvent.keyDown(screen.getByRole('button', { name: 'Goal options' }), { key: 'ArrowUp' });
    expect(screen.getByRole('menuitem', { name: 'Clear goal' })).toHaveFocus();
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(clearAgentGoal).not.toHaveBeenCalled();
  });

  it('keeps its question on an Escape that is an input method’s, and answers the next', () => {
    render(<GoalBar threadId="thread_1" goal={goal()} state={idle} onChanged={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Goal options' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Clear goal' }));
    const question = screen.getByRole('group', { name: /Clear/ });
    fireEvent.keyDown(question, { key: 'Escape', keyCode: 229 });
    expect(question).toBeInTheDocument();
    fireEvent.keyDown(question, { key: 'Escape' });
    expect(question).not.toBeInTheDocument();
  });

  it('names a pause that needs input separately from an ordinary user pause', () => {
    render(
      <GoalBar
        threadId="thread_1"
        goal={goal({ state: 'paused', pauseReason: 'needs_input', pauseDetail: 'Which branch?' })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('Needs your input');
    expect(screen.getByRole('status')).toHaveTextContent('Which branch?');
    expectReady(screen.getByRole('button', { name: 'Resume' }));
  });

  it('pauses the goal without stopping the round already running', async () => {
    const onChanged = vi.fn();
    render(
      <GoalBar threadId="thread_1" goal={goal()} state={{ live: true }} onChanged={onChanged} />,
    );
    // A round in flight is said, rather than looking idle.
    expect(screen.getByRole('status')).toHaveTextContent('In progress');
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(pauseAgentGoal).toHaveBeenCalledWith('thread_1'));
    expect(onChanged).toHaveBeenCalled();
  });

  it('edits a running goal in place, without opening anything', async () => {
    render(<GoalBar threadId="thread_1" goal={goal()} state={idle} onChanged={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Goal options' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Edit goal' }));
    // In place: the band grows an editor, and no modal appears over the chat.
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Objective'), {
      target: { value: 'ship the release notes' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    // The server reads an absent `max_rounds` as "leave the bound alone"; `null` would remove it.
    await waitFor(() =>
      expect(setAgentGoal).toHaveBeenCalledWith('thread_1', {
        goal: { objective: 'ship the release notes' },
        revision: 3,
      }),
    );
    expect(pauseAgentGoal).not.toHaveBeenCalled();
  });

  it('closes the editor on Cancel, abandons what was typed, and returns focus to the menu trigger', async () => {
    render(<GoalBar threadId="thread_1" goal={goal()} state={idle} onChanged={() => {}} />);
    const trigger = screen.getByRole('button', { name: 'Goal options' });
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Edit goal' }));
    expect(screen.getByLabelText('Objective')).toHaveFocus();
    fireEvent.change(screen.getByLabelText('Objective'), { target: { value: 'never mind' } });
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(trigger).toHaveFocus();
    expect(screen.queryByLabelText('Objective')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'make `pytest` pass' })).toBeInTheDocument();
    expect(setAgentGoal).not.toHaveBeenCalled();
  });

  it.each([
    ['MacIntel', { metaKey: true }, { ctrlKey: true }],
    ['Win32', { ctrlKey: true }, { metaKey: true }],
  ])(
    'saves on %s with %j+Enter, and leaves plain or %j+Enter alone',
    async (platform, primary, other) => {
      onPlatform(platform);
      render(<GoalBar threadId="thread_1" goal={goal()} state={idle} onChanged={() => {}} />);
      fireEvent.click(screen.getByRole('button', { name: 'Goal options' }));
      fireEvent.click(screen.getByRole('menuitem', { name: 'Edit goal' }));
      const field = screen.getByLabelText('Objective');
      fireEvent.change(field, { target: { value: 'ship the release notes' } });
      // Enter is a newline: an objective is prose and may run to several lines.
      fireEvent.keyDown(field, { key: 'Enter' });
      fireEvent.keyDown(field, { key: 'Enter', ...other });
      expect(setAgentGoal).not.toHaveBeenCalled();
      fireEvent.keyDown(field, { key: 'Enter', ...primary });
      await waitFor(() => expect(setAgentGoal).toHaveBeenCalledTimes(1));
    },
  );

  it('leaves a paused goal paused when its objective is edited', async () => {
    // Changing the words is not resuming it: the owner stopped this goal, and
    // only the owner starts it again.
    render(
      <GoalBar
        threadId="thread_1"
        goal={goal({ state: 'paused', pauseReason: 'user', pauseDetail: 'paused by the user' })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Goal options' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Edit goal' }));
    fireEvent.change(screen.getByLabelText('Objective'), {
      target: { value: 'ship the release notes' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(setAgentGoal).toHaveBeenCalledTimes(1));
    expect(resumeAgentGoal).not.toHaveBeenCalled();
  });

  it('clears a goal that is still running, and nothing else', async () => {
    render(
      <GoalBar threadId="thread_1" goal={goal()} state={{ live: true }} onChanged={() => {}} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Goal options' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Clear goal' }));
    fireEvent.click(screen.getByRole('button', { name: 'Clear goal' }));
    await waitFor(() => expect(clearAgentGoal).toHaveBeenCalledWith('thread_1', 3));
    expect(pauseAgentGoal).not.toHaveBeenCalled();
  });

  it('asks before clearing, and clears the goal revision it showed', async () => {
    const cleared = vi.fn();
    render(
      <GoalBar
        threadId="thread_1"
        goal={goal()}
        state={idle}
        onChanged={() => {}}
        onCleared={cleared}
      />,
    );
    const trigger = screen.getByRole('button', { name: 'Goal options' });
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Clear goal' }));
    const prompt = screen.getByRole('group', { name: /Clear this goal\?/ });
    expect(within(prompt).getByRole('button', { name: 'Cancel' })).toHaveFocus();
    expect(clearAgentGoal).not.toHaveBeenCalled();
    fireEvent.click(within(prompt).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('group', { name: /Clear this goal\?/ })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();

    // Escape answers the question. It must not travel on to the page, where
    // an unhandled Escape is the Stop shortcut.
    const page = vi.fn();
    window.addEventListener('keydown', page);
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Clear goal' }));
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    window.removeEventListener('keydown', page);
    expect(page).not.toHaveBeenCalled();
    expect(screen.queryByRole('group', { name: /Clear this goal\?/ })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    expect(clearAgentGoal).not.toHaveBeenCalled();

    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Clear goal' }));
    fireEvent.click(screen.getByRole('button', { name: 'Clear goal' }));
    await waitFor(() => expect(cleared).toHaveBeenCalledOnce());
    expect(clearAgentGoal).toHaveBeenCalledExactlyOnceWith('thread_1', 3);
  });

  it('resumes a goal whose stated bound is spent, and says what that does', async () => {
    // Nothing in the product edits the bound, so Resume is the way past it.
    render(
      <GoalBar
        threadId="thread_1"
        goal={goal({
          state: 'paused',
          pauseReason: 'round_limit',
          pauseDetail: 'the goal reached the round limit its owner set',
          roundsUsed: 10,
          maxRounds: 10,
        })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    const resume = screen.getByRole('button', { name: 'Resume' });
    expectReady(resume);
    expect(resume.getAttribute('title')).toMatch(/without the round limit/);
    expect(
      screen.getByText('Resuming continues without the 10-round limit you set for this goal.'),
    ).toBeInTheDocument();
    fireEvent.click(resume);
    await waitFor(() => expect(resumeAgentGoal).toHaveBeenCalledWith('thread_1'));
  });

  it('marks Resume busy while it is sent, and only held while the goal is cleared', async () => {
    const resumed = held<ReturnType<typeof goalResponse>>();
    const cleared = held<void>();
    vi.mocked(resumeAgentGoal).mockReturnValueOnce(resumed.promise);
    vi.mocked(clearAgentGoal).mockReturnValueOnce(cleared.promise);
    render(
      <GoalBar
        threadId="thread_1"
        goal={goal({ state: 'paused', pauseReason: 'user' })}
        state={idle}
        onChanged={() => {}}
      />,
    );
    const resume = screen.getByRole('button', { name: 'Resume' });
    press(resume);
    expectWaiting(resume, resumeAgentGoal);
    expect(resume).toHaveAttribute('aria-busy', 'true');
    await resumed.answer(goalResponse(4));
    expectReady(resume);

    fireEvent.click(screen.getByRole('button', { name: 'Goal options' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Clear goal' }));
    fireEvent.click(screen.getByRole('button', { name: 'Clear goal' }));
    expect(resume).toHaveAttribute('aria-disabled', 'true');
    expect(resume).toHaveAttribute('aria-busy', 'false');
    await cleared.answer();
  });

  it('keeps a refused write on screen and does not pretend it landed', async () => {
    const onChanged = vi.fn();
    vi.mocked(pauseAgentGoal).mockRejectedValue(new Error('goal service unavailable'));
    render(<GoalBar threadId="thread_1" goal={goal()} state={idle} onChanged={onChanged} />);
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('goal service unavailable');
    expect(onChanged).not.toHaveBeenCalled();
  });

  it('keeps the editor open, and the words in it, when an edit is refused', async () => {
    vi.mocked(setAgentGoal).mockRejectedValueOnce(new Error('goal service unavailable'));
    render(<GoalBar threadId="thread_1" goal={goal()} state={idle} onChanged={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Goal options' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Edit goal' }));
    fireEvent.change(screen.getByLabelText('Objective'), {
      target: { value: 'ship the release notes' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    // Still open, still holding what was typed, and saying why: closing on the
    // way out would throw away the retry.
    expect(await screen.findByRole('alert')).toHaveTextContent('goal service unavailable');
    expect(screen.getByLabelText('Objective')).toHaveValue('ship the release notes');

    vi.mocked(setAgentGoal).mockResolvedValue(goalResponse(5));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByLabelText('Objective')).not.toBeInTheDocument());
  });

  it('reads the goal back after a version conflict, and keeps the draft through the re-read', async () => {
    // The re-read moves the band's objective under the open editor, whose words are the retry.
    const onChanged = vi.fn();
    vi.mocked(setAgentGoal).mockRejectedValueOnce(
      new APIError('goal_revision_conflict', 'This goal changed while you were editing it.'),
    );
    const { rerender } = render(
      <GoalBar threadId="thread_1" goal={goal()} state={idle} onChanged={onChanged} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Goal options' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Edit goal' }));
    fireEvent.change(screen.getByLabelText('Objective'), {
      target: { value: 'ship the release notes' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(setAgentGoal).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This goal changed while you were editing it.',
    );

    // What the other tab wrote, arriving as the re-read the refusal caused.
    rerender(
      <GoalBar
        threadId="thread_1"
        goal={goal({ objective: 'the other tab’s objective', revision: 4 })}
        state={idle}
        onChanged={onChanged}
      />,
    );

    expect(screen.getByLabelText('Objective')).toHaveValue('ship the release notes');

    // And the retry goes out as written, against the revision the re-read brought.
    vi.mocked(setAgentGoal).mockResolvedValue(goalResponse(5));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(setAgentGoal).toHaveBeenLastCalledWith('thread_1', {
        goal: { objective: 'ship the release notes' },
        revision: 4,
      }),
    );
  });

  it('will not save an empty objective', () => {
    render(<GoalBar threadId="thread_1" goal={goal()} state={idle} onChanged={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Goal options' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Edit goal' }));
    fireEvent.change(screen.getByLabelText('Objective'), { target: { value: '   ' } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(setAgentGoal).not.toHaveBeenCalled();
  });

  it('shows the whole objective on demand, however long it is', () => {
    const objective =
      'make every unit test pass, then update the changelog, then open a draft pull request against dev and leave the tree clean';
    render(
      <GoalBar threadId="thread_1" goal={goal({ objective })} state={idle} onChanged={() => {}} />,
    );
    const shown = screen.getByRole('button', { name: objective });
    // Truncated on the band, whole in the tooltip and one click away.
    expect(shown.getAttribute('title')).toBe(objective);
    expect(shown).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(shown);
    expect(shown).toHaveAttribute('aria-expanded', 'true');
  });
});

describe('hasLiveWork', () => {
  it('counts a queued turn behind the one being viewed', () => {
    // The page can be showing a finished turn while a later one waits.
    expect(hasLiveWork({ state: 'done', conversationState: 'queued' })).toBe(true);
    expect(hasLiveWork({ state: 'done', conversationState: 'idle' })).toBe(false);
    expect(hasLiveWork({ state: 'running', conversationState: 'running' })).toBe(true);
  });
});

describe('hasActiveGoal', () => {
  it('keeps observing a goal that owes the conversation another round', () => {
    // The previous round settles and the next one is queued a moment later, so
    // an active goal is legitimately idle in between.
    expect(hasActiveGoal({ state: 'active' })).toBe(true);
    expect(hasActiveGoal({ state: 'paused' })).toBe(false);
    expect(hasActiveGoal({ state: 'complete' })).toBe(false);
    expect(hasActiveGoal(undefined)).toBe(false);
  });
});
