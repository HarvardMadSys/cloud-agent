'use client';

// The commands a settled turn started in the background with no end recorded. It never says a
// command still runs: the platform does not watch the process.

import { useMemo } from 'react';
import { useT } from '@/components/providers';
import { backgroundCommandsWithoutEnd } from '../adapt/backgroundCommands';
import type { AgentEvent, AgentJobState } from '../types';
import { hasSettledTurn } from './recordedTurnOutputs';

/** Commands listed by name; the rest are counted. */
const SHOWN = 3;

type BackgroundCommands = ReturnType<typeof backgroundCommandsWithoutEnd>;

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
  state: AgentJobState | undefined,
  events: readonly AgentEvent[],
): BackgroundCommands {
  const settled = hasSettledTurn(state);
  return useMemo(() => (settled ? backgroundCommandsWithoutEnd(events) : []), [settled, events]);
}

export function TurnBackgroundCommands({
  state,
  events,
  onOpenTerminal,
}: {
  state: AgentJobState | undefined;
  events: readonly AgentEvent[];
  onOpenTerminal: () => void;
}) {
  const commands = useBackgroundCommands(state, events);
  return <BackgroundCommandList commands={commands} look="box" onOpenTerminal={onOpenTerminal} />;
}

export function BackgroundCommandList({
  commands,
  look,
  onOpenTerminal,
}: {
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
          <svg
            aria-hidden="true"
            className="h-4 w-4 shrink-0 text-muted"
            fill="none"
            viewBox="0 0 24 24"
          >
            <rect
              x="3.5"
              y="4"
              width="17"
              height="16"
              rx="2"
              stroke="currentColor"
              strokeWidth="1.6"
            />
            <path
              d="m7 9 3 3-3 3m5 0h4"
              stroke="currentColor"
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth="1.6"
            />
          </svg>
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
        {t(one ? 'backgroundCommands.status.one' : 'backgroundCommands.status.other')}
        {anyOutputFile ? ` ${t('backgroundCommands.askAgent')}` : null}
      </p>
    </section>
  );
}
