import type { ReactNode } from 'react';
import type { TranslationKey } from '@/lib/i18n/dictionaries/en';
import { GoalIcon } from '../goal/GoalIcon';

// A command is a *whole* first token: the composer types prose into the same box, and matching
// anywhere would eat messages that mention `/goal` in a sentence or a code block.

/** One command the composer offers above its box. */
export interface ComposerCommand {
  /** The token after the slash, and what the menu filters on. */
  name: string;
  labelKey: TranslationKey;
  /** The line beside the label, saying what the command does. */
  detailKey: TranslationKey;
  icon: ReactNode;
}

function CommandIcon({ children }: { children: ReactNode }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className="h-[17px] w-[17px] shrink-0"
    >
      {children}
    </svg>
  );
}

const COMPOSER_COMMANDS: readonly ComposerCommand[] = [
  {
    name: 'goal',
    labelKey: 'commands.goal',
    detailKey: 'commands.goalHint',
    icon: <GoalIcon />,
  },
  {
    name: 'context',
    labelKey: 'commands.context',
    detailKey: 'commands.contextHint',
    icon: (
      <CommandIcon>
        <path d="M10 3 3 6.5 10 10l7-3.5L10 3Z" />
        <path d="m3 10 7 3.5 7-3.5M3 13.5 10 17l7-3.5" />
      </CommandIcon>
    ),
  },
  // The commands that act on the task (`ACTION_COMMANDS`). Like `/context`, none is sent.
  {
    name: 'stop',
    labelKey: 'commands.stop',
    detailKey: 'commands.stopHint',
    icon: (
      <CommandIcon>
        <circle cx="10" cy="10" r="7" />
        <rect x="7.5" y="7.5" width="5" height="5" rx="0.75" />
      </CommandIcon>
    ),
  },
  {
    name: 'retry',
    labelKey: 'commands.retry',
    detailKey: 'commands.retryHint',
    icon: (
      <CommandIcon>
        <path d="M16 10a6 6 0 1 1-1.76-4.24" />
        <path d="M14.5 2.75v3.25h-3.25" />
      </CommandIcon>
    ),
  },
  {
    name: 'fork',
    labelKey: 'commands.fork',
    detailKey: 'commands.forkHint',
    icon: (
      <CommandIcon>
        <circle cx="5.5" cy="4.5" r="1.75" />
        <circle cx="14.5" cy="4.5" r="1.75" />
        <circle cx="5.5" cy="15.5" r="1.75" />
        <path d="M5.5 6.25v7.5M14.5 6.25v1.5a3 3 0 0 1-3 3h-6" />
      </CommandIcon>
    ),
  },
  {
    name: 'model',
    labelKey: 'commands.model',
    detailKey: 'commands.modelHint',
    icon: (
      <CommandIcon>
        <rect x="5" y="5" width="10" height="10" rx="2" />
        <path d="M8 2.5V5M12 2.5V5M8 15v2.5M12 15v2.5M2.5 8H5M2.5 12H5M15 8h2.5M15 12h2.5" />
      </CommandIcon>
    ),
  },
  {
    name: 'diff',
    labelKey: 'commands.diff',
    detailKey: 'commands.diffHint',
    icon: (
      <CommandIcon>
        <path d="M10 3.5v6M7 6.5h6M7 14.5h6" />
        <rect x="3.5" y="2.5" width="13" height="15" rx="2" />
      </CommandIcon>
    ),
  },
  {
    name: 'export',
    labelKey: 'commands.export',
    detailKey: 'commands.exportHint',
    icon: (
      <CommandIcon>
        <path d="M10 3v9M6.5 8.5 10 12l3.5-3.5" />
        <path d="M3.5 13.5v1.5a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2v-1.5" />
      </CommandIcon>
    ),
  },
];

/** The commands that act on the task. A composer offers each one it is given an action for. */
export const ACTION_COMMANDS = ['stop', 'retry', 'fork', 'model', 'diff', 'export'] as const;

export type ActionCommandName = (typeof ACTION_COMMANDS)[number];

/** `name` when it is a command that acts on the task. */
export function actionCommandName(name: string | undefined): ActionCommandName | undefined {
  return ACTION_COMMANDS.find((candidate) => candidate === name);
}

/** The partial name being typed, while the whole input is the slash and a name fragment. */
function composerCommandQuery(text: string): string | null {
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
 * The context command, when this input *is* one. Whatever follows the token is the owner's draft,
 * handed back to stay in the box.
 */
export function parseContextCommand(text: string): { rest: string } | null {
  const match = /^\s*\/context(?=\s|$)\s*([\s\S]*)$/i.exec(text);
  return match ? { rest: match[1] } : null;
}

/**
 * One of `names`, when this input *is* that command and nothing else. The names are common words,
 * so a draft that goes on after the token (`/diff is wrong`) is a message.
 */
export function parseActionCommand(
  text: string,
  names: readonly ActionCommandName[],
): ActionCommandName | null {
  const match = /^\s*\/([a-z]+)\s*$/i.exec(text);
  const name = actionCommandName(match?.[1].toLowerCase());
  return name && names.includes(name) ? name : null;
}

/** What a typed `/goal` holds: an objective, or nothing after the token. */
type GoalCommand = { kind: 'set'; objective: string } | { kind: 'empty' };

/**
 * The goal command, when this input *is* one. Everything after the token is the objective, which
 * may run to several lines. A bare `/goal` is `empty`: the composer asks for the rest of the
 * sentence.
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
 * The box's text once the plus menu's Goal row is chosen: what was typed, made the goal command.
 */
export function withGoalCommand(current: string): string {
  // Switching menus while typing a command completes its partial token.
  if (composerCommandMatches(current).some((entry) => entry.name === 'goal')) {
    return GOAL_COMMAND_PREFIX;
  }
  // Prefixing again would make `/goal /goal …` an objective nobody wrote.
  if (/^\s*\/goal(\s|$)/i.test(current)) return current;
  return current.trim() ? `${GOAL_COMMAND_PREFIX}${current}` : GOAL_COMMAND_PREFIX;
}
