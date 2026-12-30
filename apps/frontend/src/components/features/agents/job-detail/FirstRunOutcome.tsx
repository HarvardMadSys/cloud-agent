'use client';

import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { GitHubMark } from '@/components/ui/icons';
import type { TranslationKey } from '@/lib/i18n/translate';
import { useFirstRun, useGuideOnPage } from '../composer/firstRun';
import { NimboArt } from '../composer/nimbo/NimboArt';
import { playTrick } from '../composer/nimbo/tricks';
import { GitHubStep, githubOffer, leavesForGitHub } from '../composer/GettingStartedSteps';

export interface FirstRunLeft {
  /** The turn opened a pull request. */
  pullRequest: boolean;
  /** View changes is under the card. */
  changes: boolean;
  /** It ran in Scratch, whose files leave as a download. */
  scratch: boolean;
  /** The page was open as the task ended. */
  watched: boolean;
}

/** The card has settled in its place by then. */
const HOPS_AFTER_MS = 240;

/** Nimbo is glad with the reader: a hop if they watched the task end, and then a still picture. */
function GladNimbo({ hops }: { hops: boolean }) {
  const figure = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!hops) return undefined;
    const timer = window.setTimeout(() => playTrick(figure.current!, 0), HOPS_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, [hops]);
  return (
    <span aria-hidden="true" data-mood="happy" className="ui-nimbo ui-nimbo-glad">
      <span ref={figure} className="block h-full w-full origin-bottom">
        <NimboArt mood="happy" />
      </span>
    </span>
  );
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
    <div className="mt-6 flex gap-3 rounded-xl border border-border bg-surface-muted px-4 py-3.5">
      <GladNimbo hops={left.watched} />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-foreground">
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
