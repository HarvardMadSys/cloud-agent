'use client';

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import type { Dispatch, KeyboardEvent, SetStateAction } from 'react';
import { useT } from '@/components/providers';
import { failure, say } from '@/lib/i18n/translate';
import { isComposerSubmit } from '../composer/composerKeys';
import {
  ACTION_COMMANDS,
  actionCommandName,
  composerCommandMatches,
  GOAL_COMMAND_PREFIX,
  parseActionCommand,
  parseContextCommand,
  parseGoalCommand,
  withGoalCommand,
  type ActionCommandName,
  type ComposerCommand,
} from '../composer/composerCommands';
import { isComposingText } from '@/lib/keyboardShortcuts';
import { useAction } from '@/lib/useAction';
import { stepTarget } from '@/components/ui/listKeys';

export interface ComposerAction {
  run: () => void;
  /** Why it cannot act now, or nothing when it can. The menu still lists it and says why. */
  blocked?: string | null;
}

/** A command without an action is not offered. */
export type ComposerActions = Partial<Record<ActionCommandName, ComposerAction>>;

export interface OfferedCommand extends ComposerCommand {
  unavailable?: string;
}

interface GoalCommandWiring {
  value: string;
  /**
   * The updater form too: a command cleared after its write lands must look at what the box holds
   * then.
   */
  setValue: Dispatch<SetStateAction<string>>;
  focusComposer: () => void;
  /** Shows the hint under the box (the box held `/goal` and nothing else), or clears it. */
  setHint: (hint: string | null) => void;
  /** False if it was not sent after all: the text stays, and nothing is said. */
  onApply: (objective: string) => Promise<boolean | void>;
  onError: (message: string) => void;
  /** False when the agent takes no goal: `/goal` is not offered, and one typed says why. */
  goals: boolean;
  /** Runs `/context`; without it the command is not offered. */
  onContext?: () => void;
  /**
   * Commands that act on the task, each only when it is the whole draft (`parseActionCommand`).
   */
  actions?: ComposerActions;
  onUnavailable?: (name: ActionCommandName, reason: string) => void;
}

export interface GoalCommandControls {
  entries: OfferedCommand[];
  open: boolean;
  /** The id the box's `aria-activedescendant` prefixes. */
  menuId: string;
  activeIndex: number;
  activeId: string | undefined;
  onHighlight: (index: number) => void;
  onChoose: (index: number) => void;
  dismiss: () => void;
  busy: boolean;
  onKeyDown: (event: KeyboardEvent<HTMLTextAreaElement>) => boolean;
  /** Run the command the box holds. True when the box was a command at all. */
  submit: () => Promise<boolean>;
  /**
   * The plus menu's Goal row: make what was typed the goal command and return to the box. Absent
   * when the agent takes no goal.
   */
  insert?: () => void;
}

/**
 * The composer's commands. Choosing Goal leaves `/goal ` in the box with the caret after it;
 * `/context` and the task's `actions` run at once. None is sent as a message.
 */
export function useGoalCommand({
  value,
  setValue,
  focusComposer,
  setHint,
  onApply,
  onError,
  goals,
  onContext,
  actions,
  onUnavailable,
}: GoalCommandWiring): GoalCommandControls {
  const t = useT();
  const menuId = useId();
  const [activeIndex, setActiveIndex] = useState(0);
  const [dismissed, setDismissed] = useState(false);
  const { busy, run } = useAction();
  const actionNames = ACTION_COMMANDS.filter((name) => actions?.[name]);
  // A string, so a new `actions` object with the same commands keeps the rows.
  const offered = [
    ...(goals ? ['goal'] : []),
    ...(onContext ? ['context'] : []),
    ...actionNames,
  ].join(' ');
  const matches = useMemo(
    () => composerCommandMatches(value, offered.split(' ')),
    [value, offered],
  );
  const open = matches.length > 0 && !dismissed;
  const entries: OfferedCommand[] = open
    ? matches.map((command) => withAvailability(command, actions))
    : [];

  // Escape hides the menu until the next keystroke. Only a hidden menu is updated: an update on
  // every keystroke would draw the composer twice (see `useComposerDraftValue`).
  const dismissedNow = useRef(dismissed);
  dismissedNow.current = dismissed;
  useEffect(() => {
    if (dismissedNow.current) setDismissed(false);
  }, [value]);
  useEffect(() => setActiveIndex(0), [matches.length]);

  const act = useCallback(
    (name: ActionCommandName) => {
      const action = actions?.[name];
      if (action?.blocked) onUnavailable?.(name, action.blocked);
      else action?.run();
    },
    [actions, onUnavailable],
  );

  // The menu only shows while the box holds nothing but the token, so running a command clears it.
  const choose = useCallback(
    (index: number) => {
      const command = matches[index];
      if (!command) return;
      setDismissed(true);
      if (command.name === 'goal') {
        setValue(GOAL_COMMAND_PREFIX);
        focusComposer();
        return;
      }
      setValue((current) => (composerCommandMatches(current).length > 0 ? '' : current));
      const action = actionCommandName(command.name);
      if (action) act(action);
      else onContext?.();
    },
    [act, focusComposer, matches, onContext, setValue],
  );

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>): boolean {
    if (!open || isComposingText(event.nativeEvent)) return false;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      setActiveIndex((index) => stepTarget(event, index, matches.length, { wrap: true }) ?? index);
      return true;
    }
    if (event.key === 'Escape') {
      // Not left to bubble: the job page stops the run on Escape.
      event.preventDefault();
      event.stopPropagation();
      setDismissed(true);
      return true;
    }
    if (isComposerSubmit(event)) {
      event.preventDefault();
      choose(activeIndex);
      return true;
    }
    return false;
  }

  async function submit(): Promise<boolean> {
    if (busy) return true;
    // A menu still showing means no command has been chosen yet: `/go` is not a request.
    if (open) {
      choose(activeIndex);
      return true;
    }
    const context = onContext ? parseContextCommand(value) : null;
    if (context && onContext) {
      // What followed the token stays as the draft.
      setValue(context.rest);
      onContext();
      return true;
    }
    const action = parseActionCommand(value, actionNames);
    if (action) {
      setValue('');
      act(action);
      return true;
    }
    const command = parseGoalCommand(value);
    if (!command) return false;
    if (!goals) {
      setHint(t('goal.agentUnsupported'));
      return true;
    }
    if (command.kind === 'empty') {
      // Not cleared: the token begins the sentence the owner is about to finish.
      setHint(t('goal.needsObjective'));
      return true;
    }
    const submitted = value;
    await run(async () => {
      try {
        if ((await onApply(command.objective)) === false) return;
        // Only if the box still holds that command: the owner may have started the next message
        // during the write. On failure the text stays as the retry.
        setValue((current) => (current === submitted ? '' : current));
      } catch (cause) {
        onError(say(t, failure(cause, 'goal.commandFailed')));
      }
    });
    return true;
  }

  function insert() {
    setHint(null);
    setValue(withGoalCommand);
    focusComposer();
  }

  return {
    entries,
    open,
    menuId,
    activeIndex,
    activeId: open && matches[activeIndex] ? `${menuId}-${matches[activeIndex].name}` : undefined,
    onHighlight: setActiveIndex,
    onChoose: choose,
    dismiss: () => setDismissed(true),
    busy,
    onKeyDown,
    submit,
    insert: goals ? insert : undefined,
  };
}

function withAvailability(command: ComposerCommand, actions?: ComposerActions): OfferedCommand {
  const name = actionCommandName(command.name);
  const blocked = name ? actions?.[name]?.blocked : null;
  return blocked ? { ...command, unavailable: blocked } : command;
}
