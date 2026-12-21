'use client';

// The commands a settled turn started in the background with no end
// recorded, shown under the turn. It says what the records prove (started,
// and no end recorded), never that a command still runs: the platform does
// not watch the process. The Terminal is where to look further.

import { useMemo } from 'react';
import { useT } from '@/components/providers';
import { backgroundCommandsWithoutEnd } from '../adapt/backgroundCommands';
import type { AgentEvent, AgentJobState } from '../types';
import { hasSettledTurn } from './recordedTurnOutputs';

/** Commands listed by name; the rest are counted. */
const SHOWN = 3;

interface TurnBackgroundCommandsProps {
  state: AgentJobState | undefined;
  /** The turn's rows, as the transcript draws them. */
  events: readonly AgentEvent[];
  onOpenTerminal: () => void;
}

export function TurnBackgroundCommands({
  state,
  events,
  onOpenTerminal,
}: TurnBackgroundCommandsProps) {
  const t = useT();
  const settled = hasSettledTurn(state);
  const commands = useMemo(
    () => (settled ? backgroundCommandsWithoutEnd(events) : []),
    [settled, events],
  );
  if (!commands.length) return null;
  const one = commands.length === 1;
  const anyOutputFile = commands.some((command) => command.outputPath);

  return (
    <section
      aria-label={t('backgroundCommands.region')}
      className="mt-4 min-w-0 overflow-hidden rounded-xl border border-border bg-surface-raised"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3 py-2">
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
        <button
          type="button"
          onClick={onOpenTerminal}
          className="rounded-md px-1.5 py-0.5 text-xs font-medium text-accent hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus [@media(pointer:coarse)]:min-h-11"
        >
          {t('backgroundCommands.openTerminal')}
        </button>
      </div>
      <ul className="divide-y divide-border">
        {commands.slice(0, SHOWN).map((command) => (
          <li key={command.taskId} className="min-w-0 px-3 py-2">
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
        <p className="px-3 pb-2 text-[12px] text-muted">
          {t('backgroundCommands.more', { count: commands.length - SHOWN })}
        </p>
      ) : null}
      {/* What the records prove, and why the output path is the agent's to read. The
          Open terminal button above is where to look further. */}
      <p className="border-t border-border px-3 py-2 text-xs leading-5 text-muted">
        {t(one ? 'backgroundCommands.status.one' : 'backgroundCommands.status.other')}
        {anyOutputFile ? ` ${t('backgroundCommands.askAgent')}` : null}
      </p>
    </section>
  );
}
