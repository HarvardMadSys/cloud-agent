'use client';

import { useId, useState, type CSSProperties } from 'react';
import { useT } from '@/components/providers';
import { CheckIcon, GitHubMark, PlusIcon } from '@/components/ui/icons';
import '@/lib/i18n/dictionaries/starterTasks';

import { useFirstRun } from './firstRun';
import { GitHubStep, githubOffer, SkipButton, useSkip } from './GettingStartedSteps';
import type { Starter } from './suggestionStarter';

const SCRATCH = ['game', 'chart', 'script'] as const;
const REPOSITORY = ['explain', 'bug', 'test'] as const;
const ALL = [...SCRATCH, ...REPOSITORY] as const;

/** Where an example would run: Scratch, one repository by name, or one the reader has to choose. */
export type StarterPlace = 'scratch' | 'ownCode' | { repo: string };

/**
 * Under the task box on a first visit: whole tasks to begin with, which suit the place they would
 * run in, and the way to the reader's own code. A press puts the task in the box, where it is read
 * before it is run.
 */
export function StarterTasks({
  place,
  offersGitHub,
  task,
  onUse,
}: {
  place: StarterPlace;
  /** GitHub is not connected and could be. */
  offersGitHub: boolean;
  /** What the box holds. */
  task: string;
  onUse: (starter: Starter) => void;
}) {
  const t = useT();
  const headingId = useId();
  const { step } = useFirstRun();
  const { skipButton, onSkip, note } = useSkip('mt-5');
  const [open, setOpen] = useState(false);

  if (note) return note;
  if (!step) return null;

  const tasks = ALL.map((name) => t(`starterTasks.${name}.task`));
  const shown = place === 'scratch' ? SCRATCH : REPOSITORY;
  const added = tasks.includes(task.trim());
  return (
    <section
      aria-labelledby={headingId}
      style={{ '--ui-welcome-order': 2 } as CSSProperties}
      className="ui-welcome-enter mt-5"
    >
      <div className="flex items-center justify-between gap-3 pl-2.5 pr-1 text-[13px] text-secondary">
        <h2 id={headingId} className="min-w-0 [overflow-wrap:anywhere]">
          {typeof place === 'object'
            ? t('starterTasks.repository', { repo: place.repo })
            : t(`starterTasks.${place}`)}
        </h2>
        <SkipButton skipButton={skipButton} onSkip={onSkip} />
      </div>
      <ul className="mt-1.5 grid gap-2 sm:grid-cols-3">
        {shown.map((name) => {
          const text = t(`starterTasks.${name}.task`);
          const chosen = task.trim() === text;
          const Mark = chosen ? CheckIcon : PlusIcon;
          return (
            <li key={name}>
              <button
                type="button"
                onClick={() => onUse({ text, instead: tasks })}
                className={`ui-focus-ring ui-press-wide flex h-11 w-full items-center gap-2 rounded-xl border bg-surface px-3 text-left text-[13px] font-medium text-foreground hover:bg-surface-muted ${
                  chosen ? 'border-accent/50' : 'border-border hover:border-border-control'
                }`}
              >
                <Mark size={14} className="shrink-0 text-accent" />
                <span className="truncate">{t(`starterTasks.${name}.title`)}</span>
              </button>
            </li>
          );
        })}
      </ul>
      {/* Here before it has words, so that they are read out. */}
      <p role="status" className="sr-only">
        {added ? t('starterTasks.added') : null}
      </p>
      {offersGitHub ? (
        <div className="mt-2">
          <GitHubStep
            step="connect"
            open={open}
            onToggle={() => setOpen((shown) => !shown)}
            className="ui-focus-ring flex min-h-9 items-center gap-2 rounded-lg px-2.5 text-left text-[13px] text-secondary transition-colors hover:text-foreground [@media(pointer:coarse)]:min-h-11"
            panelClassName="max-w-lg pb-2 pl-[2.125rem] pr-2"
          >
            <GitHubMark className="shrink-0 text-muted" />
            <span className="min-w-0">{t(githubOffer('connect'))}</span>
          </GitHubStep>
        </div>
      ) : null}
    </section>
  );
}
