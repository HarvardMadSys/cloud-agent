'use client';

import Link from 'next/link';
import { useState } from 'react';
import { useSignedInAccount, useT } from '@/components/providers';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { carryIntoNewTask } from '../composer/newTaskDraft';
import { sandboxAsleep } from '../conversationJob';
import type { AgentJob } from '../types';

/**
 * The branch a new task continuing `job` starts from: the conversation's own
 * once its agent opened a pull request from it, so it is on GitHub, and the
 * branch the task started from otherwise. New task falls back to the
 * repository's default when the branch is no longer there.
 */
function carriedBranch(job: AgentJob): string {
  return job.workspacePrUrl ? job.branch : (job.baseRef ?? '');
}

/**
 * In place of the message box of a task whose agent session was lost: one
 * way on, a new task with this task's repository, branch, agent and model.
 * The conversation and the files in this sandbox stay here; nothing carries
 * them into the new task, and the text says so.
 */
export function ContinueInNewTask({ job }: { job: AgentJob }) {
  const t = useT();
  const userId = useSignedInAccount();
  const scratch = isTemporaryWorkspace(job.repo);
  function carry() {
    if (!userId) return;
    carryIntoNewTask(userId, {
      repo: job.repo,
      runtime: job.runtime,
      chosenModel: job.model,
      chosenModelConnectionId: job.modelConnectionId ?? '',
      effort: job.reasoningEffort ?? '',
      branch: carriedBranch(job),
    });
  }
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 rounded-xl border border-gray-200 bg-white p-4 dark:border-white/10 dark:bg-gray-900">
      <p className="min-w-0 flex-1 basis-64 text-xs leading-relaxed text-secondary">
        {t(scratch ? 'composer.continueScratch' : 'composer.continueRepository')}
      </p>
      <Link
        href={`/?repo=${encodeURIComponent(job.repo)}`}
        onClick={carry}
        // A middle click opens the link in a new tab without a click event;
        // the draft is in local storage, so that tab reads it too.
        onAuxClick={(event) => {
          if (event.button === 1) carry();
        }}
        className="ui-focus-ring shrink-0 rounded-lg bg-gray-900 px-3 py-2 text-xs font-medium text-white transition-colors hover:bg-gray-700 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-white"
      >
        {t('composer.continueInNewTask')}
      </Link>
    </div>
  );
}

/**
 * While the chat's sandbox is stopped for inactivity: says that sending starts
 * it again, with its files and the agent's session. Gone once a turn is queued
 * or running. It shows above the message box once the reader starts writing,
 * when it bears on what they are about to send, and stays for the visit; until
 * then it takes no room and is only the box's description, read out with it.
 */
export function SandboxAsleepNote({
  job,
  id,
  writing,
}: {
  job: AgentJob;
  id: string;
  /** Whether the message box holds a draft with more than spaces in it. */
  writing: boolean;
}) {
  const t = useT();
  // Once shown, the note stays for the rest of the visit: hiding it again when
  // the draft empties would move the transcript each time the owner clears it.
  const [wrote, setWrote] = useState(writing);
  if (writing && !wrote) setWrote(true);
  if (job.archivedAt || !sandboxAsleep(job)) return null;
  const shown = writing || wrote;
  return (
    <p
      id={id}
      className={
        shown
          ? 'mb-2 flex items-baseline gap-2 px-1 text-[12px] leading-4 text-secondary'
          : 'sr-only'
      }
    >
      {/* The mark the task list gives a stopped task. */}
      {shown ? (
        <span
          aria-hidden="true"
          className="h-1.5 w-1.5 shrink-0 -translate-y-px rounded-full ring-[1.5px] ring-inset ring-border-strong"
        />
      ) : null}
      {t('composer.sandboxAsleep')}
    </p>
  );
}
