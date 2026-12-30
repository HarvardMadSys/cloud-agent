'use client';

import { useState } from 'react';
import { useT } from '@/components/providers';
import { CheckIcon, GitHubMark } from '@/components/ui/icons';
import type { TranslationKey } from '@/lib/i18n/translate';
import { useFirstRun, useGuideOnPage } from '../composer/firstRun';
import { GitHubStep, githubOffer, leavesForGitHub } from '../composer/GettingStartedSteps';

export interface FirstRunLeft {
  /** The turn opened a pull request. */
  pullRequest: boolean;
  /** View changes is under the card. */
  changes: boolean;
  /** It ran in Scratch, whose files leave as a download. */
  scratch: boolean;
}

function whatNext({ pullRequest, changes, scratch }: FirstRunLeft): TranslationKey {
  if (pullRequest) return 'firstRun.doneBody';
  if (!changes) return 'firstRun.taskDoneReply';
  return scratch ? 'firstRun.taskDoneScratch' : 'firstRun.taskDoneRepository';
}

/**
 * How someone's first task ends: where its result is, that the conversation goes on and, after a
 * task without a repository, the way to their own code. The next message takes its place.
 */
export function FirstRunOutcome(left: FirstRunLeft) {
  const t = useT();
  const { step } = useFirstRun();
  const next = step && leavesForGitHub(step.next) ? step.next : null;
  useGuideOnPage(next !== null);
  const [open, setOpen] = useState(false);
  return (
    <div className="mt-6 flex gap-3 rounded-xl border border-gray-200 dark:border-white/10 bg-gray-50 dark:bg-gray-950 px-4 py-3.5">
      <span
        aria-hidden="true"
        className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-emerald-50 text-status-success ring-1 ring-inset ring-emerald-200 dark:bg-emerald-500/10 dark:ring-emerald-500/25"
      >
        <CheckIcon size={14} />
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-gray-900 dark:text-gray-50">
          {t(left.pullRequest ? 'firstRun.doneTitle' : 'firstRun.taskDoneTitle')}
        </p>
        <p className="mt-0.5 text-xs leading-relaxed text-secondary">{t(whatNext(left))}</p>
        {next ? (
          <div className="mt-2">
            <GitHubStep
              step={next}
              open={open}
              onToggle={() => setOpen((shown) => !shown)}
              className="ui-focus-ring -ml-1.5 flex min-h-8 items-center gap-2 rounded-lg px-1.5 text-left text-[13px] font-medium text-foreground transition-colors hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11"
              panelClassName="max-w-lg pb-1 pl-6 pt-1"
            >
              <GitHubMark className="shrink-0 text-muted" />
              <span className="min-w-0">{t(githubOffer(next))}</span>
            </GitHubStep>
          </div>
        ) : null}
      </div>
    </div>
  );
}
