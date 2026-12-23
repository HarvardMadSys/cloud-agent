'use client';

// The commands a settled turn started in the background with no end recorded, and what is known of
// them since. It never says a command still runs: the platform does not watch the process.

import { useMemo } from 'react';
import { useT } from '@/components/providers';
import { TerminalIcon } from '@/components/ui/icons';
import { backgroundCommandsWithoutEnd } from '../adapt/backgroundCommands';
import { commandsEndedBy } from '../conversationJob';
import type { AgentEvent, AgentJob } from '../types';
import { hasSettledTurn } from './recordedTurnOutputs';

/** Commands listed by name; the rest are counted. */
const SHOWN = 3;

type BackgroundCommands = ReturnType<typeof backgroundCommandsWithoutEnd>;
type TurnState = Parameters<typeof commandsEndedBy>[0];

/** What the note says of its commands, by `commandsEndedBy`. */
const STATUS = {
  stop: ['backgroundCommands.stopped.one', 'backgroundCommands.stopped.other'],
  sandbox: ['backgroundCommands.asleep.one', 'backgroundCommands.asleep.other'],
  archive: ['backgroundCommands.archived', 'backgroundCommands.archived'],
  none: ['backgroundCommands.status.one', 'backgroundCommands.status.other'],
} as const;

/** On its own under a turn, or as a part of the card that says why the turn ended. */
const LOOKS = {
  box: {
    section: 'mt-4 overflow-hidden rounded-xl border border-border bg-surface-raised',
    head: 'border-b border-border px-3 py-2',
    list: 'divide-y divide-border',
    row: 'px-3 py-2',
    more: 'px-3 pb-2',
    status: 'border-t border-border px-3 py-2',
  },
  part: {
    section: 'mt-3 border-t border-border pt-3',
    head: '',
    list: 'mt-2 space-y-2',
    row: '',
    more: 'mt-2',
    status: 'mt-2',
  },
} as const;

/** The commands a settled turn left with no end recorded. */
export function useBackgroundCommands(
  state: AgentJob['state'] | undefined,
  events: readonly AgentEvent[],
): BackgroundCommands {
  const settled = hasSettledTurn(state);
  return useMemo(() => (settled ? backgroundCommandsWithoutEnd(events) : []), [settled, events]);
}

export function TurnBackgroundCommands({
  job,
  events,
  onOpenTerminal,
}: {
  job: TurnState;
  events: readonly AgentEvent[];
  onOpenTerminal: () => void;
}) {
  const commands = useBackgroundCommands(job.state, events);
  return (
    <BackgroundCommandList
      job={job}
      commands={commands}
      look="box"
      onOpenTerminal={onOpenTerminal}
    />
  );
}

export function BackgroundCommandList({
  job,
  commands,
  look,
  onOpenTerminal,
}: {
  job: TurnState;
  commands: BackgroundCommands;
  look: keyof typeof LOOKS;
  /** Absent where the actions beside the list open the Terminal. */
  onOpenTerminal?: () => void;
}) {
  const t = useT();
  if (!commands.length) return null;
  const classes = LOOKS[look];
  const one = commands.length === 1;
  const anyOutputFile = commands.some((command) => command.outputPath);

  return (
    <section aria-label={t('backgroundCommands.region')} className={`min-w-0 ${classes.section}`}>
      <div className={`flex flex-wrap items-center justify-between gap-2 ${classes.head}`}>
        <span className="flex min-w-0 items-center gap-2 text-[13px] font-medium text-foreground">
          <TerminalIcon className="text-muted" />
          {one
            ? t('backgroundCommands.title.one')
            : t('backgroundCommands.title.other', { count: commands.length })}
        </span>
        {onOpenTerminal ? (
          <button
            type="button"
            onClick={onOpenTerminal}
            className="rounded-md px-1.5 py-0.5 text-xs font-medium ui-link focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus [@media(pointer:coarse)]:min-h-11"
          >
            {t('backgroundCommands.openTerminal')}
          </button>
        ) : null}
      </div>
      <ul className={classes.list}>
        {commands.slice(0, SHOWN).map((command) => (
          <li key={command.taskId} className={`min-w-0 ${classes.row}`}>
            <code
              className="block truncate font-mono text-xs text-foreground"
              title={command.command}
            >
              {command.command}
            </code>
            {command.outputPath ? (
              <p className="mt-1 break-all font-mono text-[12px] text-muted">
                {t('backgroundCommands.output', { path: command.outputPath })}
              </p>
            ) : null}
          </li>
        ))}
      </ul>
      {commands.length > SHOWN ? (
        <p className={`text-[12px] text-muted ${classes.more}`}>
          {t('backgroundCommands.more', { count: commands.length - SHOWN })}
        </p>
      ) : null}
      <p className={`text-xs leading-5 text-secondary ${classes.status}`}>
        {t(STATUS[commandsEndedBy(job) ?? 'none'][one ? 0 : 1])}
        {anyOutputFile ? ` ${t('backgroundCommands.askAgent')}` : null}
      </p>
    </section>
  );
}
