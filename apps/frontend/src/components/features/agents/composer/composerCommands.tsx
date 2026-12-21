import type { ReactNode } from 'react';
import type { TranslationKey } from '@/lib/i18n/dictionaries/en';
import { GoalIcon } from '../goal/GoalIcon';
import {
  DiffCommandIcon,
  ExportCommandIcon,
  ForkCommandIcon,
  ModelCommandIcon,
  RetryCommandIcon,
  StopCommandIcon,
} from './commandIcons';

// Slash commands, and the one rule that decides what is one.
//
// A command is a *whole* first token, not a word that happens to appear: the
// composer types prose into the same box, and a rule that matched anywhere
// would silently eat messages that mention `/goal` in a sentence or show one
// in a code block. Everything here is pure so the rule can be tested without a
// browser, because that rule is the feature's sharpest edge.

/**
 * One command the composer offers above its box.
 *
 * A table rather than a single branch: the menu is drawn from it, so a second
 * command is a second row and not a second thing that knows what a command is.
 */
export interface ComposerCommand {
  /** The token after the slash, and what the menu filters on. */
  name: string;
  /** The row's label. */
  labelKey: TranslationKey;
  /** The line beside it, saying what the command does. */
  detailKey: TranslationKey;
  /** The row's own mark, so the table is still the only place a command lives. */
  icon: ReactNode;
}

/** Stacked layers: what the conversation's context holds. */
function ContextIcon({ className }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinejoin="round"
      className={className}
    >
      <path d="M10 3 3 6.5 10 10l7-3.5L10 3Z" />
      <path d="m3 10 7 3.5 7-3.5M3 13.5 10 17l7-3.5" strokeLinecap="round" />
    </svg>
  );
}

const COMPOSER_COMMANDS: readonly ComposerCommand[] = [
  {
    name: 'goal',
    labelKey: 'commands.goal',
    detailKey: 'commands.goalHint',
    icon: <GoalIcon className="h-[17px] w-[17px] shrink-0" />,
  },
  {
    // An app command: it opens the conversation's context and is never sent,
    // so it costs no turn and no model request.
    name: 'context',
    labelKey: 'commands.context',
    detailKey: 'commands.contextHint',
    icon: <ContextIcon className="h-[17px] w-[17px] shrink-0" />,
  },
  // The commands that act on the task (`ACTION_COMMANDS`). Like `/context`,
  // none is sent: each does what a control on the page does.
  {
    name: 'stop',
    labelKey: 'commands.stop',
    detailKey: 'commands.stopHint',
    icon: <StopCommandIcon className="h-[17px] w-[17px] shrink-0" />,
  },
  {
    name: 'retry',
    labelKey: 'commands.retry',
    detailKey: 'commands.retryHint',
    icon: <RetryCommandIcon className="h-[17px] w-[17px] shrink-0" />,
  },
  {
    name: 'fork',
    labelKey: 'commands.fork',
    detailKey: 'commands.forkHint',
    icon: <ForkCommandIcon className="h-[17px] w-[17px] shrink-0" />,
  },
  {
    name: 'model',
    labelKey: 'commands.model',
    detailKey: 'commands.modelHint',
    icon: <ModelCommandIcon className="h-[17px] w-[17px] shrink-0" />,
  },
  {
    name: 'diff',
    labelKey: 'commands.diff',
    detailKey: 'commands.diffHint',
    icon: <DiffCommandIcon className="h-[17px] w-[17px] shrink-0" />,
  },
  {
    name: 'export',
    labelKey: 'commands.export',
    detailKey: 'commands.exportHint',
    icon: <ExportCommandIcon className="h-[17px] w-[17px] shrink-0" />,
  },
];

/**
 * The commands that act on the task: stop its run, send its last message
 * again, fork it, choose the next message's model, open its Changes and
 * download its log. A composer offers each one it is given an action for.
 */
export const ACTION_COMMANDS = ['stop', 'retry', 'fork', 'model', 'diff', 'export'] as const;

export type ActionCommandName = (typeof ACTION_COMMANDS)[number];

/** `name` when it is a command that acts on the task. */
export function actionCommandName(name: string | undefined): ActionCommandName | undefined {
  return ACTION_COMMANDS.find((candidate) => candidate === name);
}

/**
 * The partial name being typed, while a command is still being chosen.
 *
 * Only while the whole input is the slash and a name fragment. The moment a
 * space lands the choice is made and the rest of the line is its argument, so
 * the menu stands down and the box is prose again. `/goals` is a name no
 * command has and matches nothing — which is what keeps a sentence that merely
 * starts with a slash out of the menu.
 */
export function composerCommandQuery(text: string): string | null {
  const match = /^\s*\/([^\s/]*)$/.exec(text);
  return match ? match[1].toLowerCase() : null;
}

/** The command rows the menu offers for what has been typed so far. */
export function composerCommandMatches(
  text: string,
  offered: readonly string[] = COMPOSER_COMMANDS.map((command) => command.name),
): ComposerCommand[] {
  const query = composerCommandQuery(text);
  if (query === null) return [];
  return COMPOSER_COMMANDS.filter(
    (command) => offered.includes(command.name) && command.name.startsWith(query),
  );
}

/**
 * The context command, when this input *is* one: what is left of the draft.
 *
 * The same rule as `/goal`: only at the very start, only as a whole token.
 * Whatever follows the token is the owner's draft, not part of the command,
 * so it is handed back to stay in the box: opening the context never eats a
 * message, and never sends one.
 */
export function parseContextCommand(text: string): { rest: string } | null {
  const match = /^\s*\/context(?=\s|$)\s*([\s\S]*)$/i.exec(text);
  return match ? { rest: match[1] } : null;
}

/**
 * One of `names`, when this input *is* that command: which, and what is left
 * of the draft.
 *
 * The rule `/context` follows: only at the very start, only as a whole token,
 * and whatever follows the token stays in the box. Running a command never
 * eats a message and never sends one.
 */
export function parseActionCommand(
  text: string,
  names: readonly ActionCommandName[],
): { name: ActionCommandName; rest: string } | null {
  const match = /^\s*\/([a-z]+)(?=\s|$)\s*([\s\S]*)$/i.exec(text);
  const name = actionCommandName(match?.[1].toLowerCase());
  return match && name && names.includes(name) ? { name, rest: match[2] } : null;
}

/** What a typed `/goal` holds: an objective, or nothing after the token. */
type GoalCommand = { kind: 'set'; objective: string } | { kind: 'empty' };

/**
 * The goal command, when this input *is* one.
 *
 * Only at the very start and only as a whole token. `/goals`, `run /goal`, a
 * line inside a fenced block, and `/goal` with anything but whitespace glued to
 * it are all ordinary text, and are left for the model. Everything after the
 * token is the objective, because an objective is prose and may run to several
 * lines.
 *
 * A bare `/goal` is `empty`, and that is not an objective: the composer asks
 * for the rest of the sentence rather than creating a goal with no content or
 * sending the token to the model as prose.
 */
export function parseGoalCommand(text: string): GoalCommand | null {
  const match = /^\s*\/goal(?=\s|$)([\s\S]*)$/i.exec(text);
  if (!match) return null;
  const objective = match[1].trim();
  return objective ? { kind: 'set', objective } : { kind: 'empty' };
}

/** The text a chosen Goal row leaves in the box, ready for the objective. */
export const GOAL_COMMAND_PREFIX = '/goal ';

/**
 * The box's text once the plus menu's Goal row is chosen: what was typed,
 * made the goal command.
 */
export function withGoalCommand(current: string): string {
  // Switching menus while typing a command completes its partial token.
  if (composerCommandMatches(current).some((entry) => entry.name === 'goal')) {
    return GOAL_COMMAND_PREFIX;
  }
  // Already the command: nothing to add, and prefixing again would make
  // `/goal /goal …` an objective nobody wrote.
  if (/^\s*\/goal(\s|$)/i.test(current)) return current;
  // Anything already typed *is* the objective — the row means "make this
  // message a goal", and an objective is a whole sentence.
  return current.trim() ? `${GOAL_COMMAND_PREFIX}${current}` : GOAL_COMMAND_PREFIX;
}
