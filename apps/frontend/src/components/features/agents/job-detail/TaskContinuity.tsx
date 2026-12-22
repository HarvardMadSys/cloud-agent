'use client';

import Link from 'next/link';
import { useState } from 'react';
import { useSignedInAccount, useT } from '@/components/providers';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { carryIntoNewTask } from '../composer/newTaskDraft';
import { sandboxAsleep } from '../conversationJob';
import type { AgentJob } from '../types';

/**
 * The branch a new task continuing `job` starts from: the conversation's own only once its agent
 * opened a pull request from it, so it is on GitHub.
 */
function carriedBranch(job: AgentJob): string {
  return job.workspacePrUrl ? job.branch : (job.baseRef ?? '');
}

/**
 * In place of the message box of a task whose agent session was lost: a new task with this task's
 * repository, branch, agent and model.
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
        // A middle click opens the link in a new tab without a click event; that tab reads the
        // draft from local storage.
        onAuxClick={(event) => {
          if (event.button === 1) carry();
        }}
        className="ui-button ui-button-secondary shrink-0 text-[13px]"
      >
        {t('composer.continueInNewTask')}
      </Link>
    </div>
  );
}

/**
 * While the chat's sandbox is stopped for inactivity: says that sending starts it again. The words
 * are always the box's description. Once the reader starts writing they also show, in the dock's
 * bottom margin under the box, so they move neither the box nor the transcript.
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
  // A draft that empties is often one being rewritten, so the note stays.
  const [wrote, setWrote] = useState(writing);
  if (writing && !wrote) setWrote(true);
  if (job.archivedAt || !sandboxAsleep(job)) return null;
  return (
    <>
      <p id={id} className="sr-only">
        {t('composer.sandboxAsleep')}
      </p>
      {writing || wrote ? (
        <p
          aria-hidden="true"
          className="ui-sandbox-note ui-enter absolute inset-x-2 bottom-1 flex items-baseline gap-2 text-[12px] leading-4 text-secondary"
        >
          {/* The mark the task list gives a stopped task. */}
          <span className="h-1.5 w-1.5 shrink-0 -translate-y-px rounded-full ring-[1.5px] ring-inset ring-border-strong" />
          <span data-note-wide="" className="truncate">
            {t('composer.sandboxAsleep')}
          </span>
          <span data-note-narrow="" className="truncate">
            {t('composer.sandboxAsleepShort')}
          </span>
        </p>
      ) : null}
    </>
  );
}
