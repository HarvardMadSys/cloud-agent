'use client';

import { useRouter } from 'next/navigation';
import { createAgentJob } from '@/lib/api/agents';
import type { AgentJobApi, CreateAgentJobRequest, GoalInputApi } from '@/lib/api/agents';
import { failure, say, type Translator } from '@/lib/i18n/translate';
import { useAgentReads } from '../AgentReadProvider';
import type { useAttachments } from '../attachments/useAttachments';
import { clearReturnDraft } from '../githubReturn';
import { openCreatedTask } from '../taskOpening';
import { newTaskRequest, type NewTaskChoices } from './newTaskRequest';
import type { ComposerDraftStore } from './useComposerDraft';

/**
 * What New task sends: the task, or a `/goal` objective, as one create request with exactly what
 * the controls show; then it opens the task created.
 */
export function useNewTaskSend({
  userId,
  task,
  draftStore,
  mounted,
  attachments,
  choices,
  branch,
  branchOptionsRepo,
  savedBranch,
  pluginsBlocked,
  pluginBlockedReason,
  setGoalHint,
  setSubmitting,
  setError,
  t,
}: {
  userId?: string;
  task: string;
  draftStore: ComposerDraftStore;
  mounted: { readonly current: boolean };
  attachments: ReturnType<typeof useAttachments>;
  choices: Omit<NewTaskChoices, 'attachments' | 'branch'>;
  /** The branch picked from the list, which is read for `branchOptionsRepo`. */
  branch: string;
  branchOptionsRepo: string | null;
  /** The draft's own branch pick. */
  savedBranch: string;
  pluginsBlocked: boolean;
  pluginBlockedReason: string | undefined;
  setGoalHint: (hint: string | null) => void;
  setSubmitting: (submitting: boolean) => void;
  setError: (error: string | null) => void;
  t: Translator;
}) {
  const router = useRouter();
  const reads = useAgentReads();

  function requestBody(prompt: string, goal?: GoalInputApi): CreateAgentJobRequest {
    return newTaskRequest(
      {
        ...choices,
        attachments,
        // `branch` is empty until the list is read; the owner's own pick need not wait for it. A
        // temporary workspace has no branch, though a draft carried from one may name it.
        branch: choices.temporary || branchOptionsRepo === choices.repo ? branch : savedBranch,
      },
      prompt,
      goal,
    );
  }

  /**
   * `/goal <objective>` on a task that does not exist yet: one request, so a failure leaves no task
   * behind. A refused creation is thrown; the command reports it and keeps the text. No
   * `max_rounds`: an absent bound is what "unlimited" means.
   */
  async function applyGoalObjective(objective: string): Promise<void> {
    if (pluginsBlocked) throw new Error(pluginBlockedReason);
    const snapshot = draftStore.capture();
    setGoalHint(null);
    const job = await attachments.whileSending(
      createAgentJob(requestBody(objective, { objective }), { account: userId }),
    );
    draftStore.acknowledge(snapshot);
    openCreated(job, objective);
  }

  /**
   * Go to the task just created from `sent`, which its page shows until the conversation has
   * loaded.
   */
  function openCreated(job: AgentJobApi, sent: string, firstMessage = false) {
    // Its text can still wait there for a trip to GitHub that failed or that Back ended.
    clearReturnDraft(userId);
    if (!mounted.current) return;
    reads.prefetch(job.id, { opening: true });
    openCreatedTask(job, sent, { firstMessage });
    router.push(`/${job.id}`);
  }

  /** Create the task the box holds. */
  async function sendTask() {
    setSubmitting(true);
    setError(null);
    try {
      const snapshot = draftStore.capture();
      const job = await attachments.whileSending(
        createAgentJob(requestBody(task.trim()), { account: userId }),
      );
      draftStore.acknowledge(snapshot);
      openCreated(job, task.trim(), true);
    } catch (cause: unknown) {
      setError(say(t, failure(cause, 'composer.startFailed')));
      setSubmitting(false);
    }
  }

  return { applyGoalObjective, sendTask };
}
