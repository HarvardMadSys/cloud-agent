'use client';

import { createAgentJob } from '@/lib/api/agents';
import type { AgentJobApi, CreateAgentJobRequest, GoalInputApi } from '@/lib/api/agents';
import { failure, say, type Translator } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { useMountedRef } from '@/lib/useMountedRef';
import { APIError, worded } from '@/lib/utils/errors';
import { useAgentReads } from '../AgentReadProvider';
import type { useAttachments } from '../attachments/useAttachments';
import { clearReturnDraft } from '../githubReturn';
import { openCreatedTask } from '../taskOpening';
import { newTaskRequest, type NewTaskChoices } from './newTaskRequest';
import type { ComposerDraftStore } from './useComposerDraft';

/** The environment was edited, removed or taken away after New task read it. */
const ENVIRONMENT_REFUSALS = {
  environment_changed: 'composer.environmentChanged',
  environment_not_found: 'composer.environmentChanged',
} as const;

/** The page of the task takes this one away; until then the text in the box must not go again. */
const pageIsReplaced = () => new Promise<never>(() => {});

/**
 * What New task sends: the task, or a `/goal` objective, as one create request with exactly what
 * the controls show; then it opens the task created. Under the box, `error` is one line for all
 * of the page: `fail` puts there, in words, what else went wrong, or takes away what it says.
 */
export function useNewTaskSend({
  userId,
  task,
  draftStore,
  attachments,
  choices,
  branch,
  branchOptionsRepo,
  savedBranch,
  pluginsBlocked,
  pluginBlockedReason,
  setGoalHint,
  rereadEnvironments,
  moveTo,
  t,
}: {
  userId?: string;
  task: string;
  draftStore: ComposerDraftStore;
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
  /** Read the environments again, so that the next Run names their current versions. */
  rereadEnvironments: () => void;
  /** Opens the page of the task created. */
  moveTo: (task: AgentJobApi) => void;
  t: Translator;
}) {
  const reads = useAgentReads();
  const mounted = useMountedRef();
  const { busy, error, run, fail } = useAction<'task'>((cause, name) =>
    name === 'task' ? say(t, failure(cause, 'composer.startFailed')) : String(cause),
  );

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

  function create(prompt: string, goal?: GoalInputApi): Promise<AgentJobApi> {
    return attachments
      .whileSending(createAgentJob(requestBody(prompt, goal), { account: userId }))
      .catch((cause: unknown) => {
        if (cause instanceof APIError && cause.code in ENVIRONMENT_REFUSALS) rereadEnvironments();
        return worded(ENVIRONMENT_REFUSALS)(cause);
      });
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
    const job = await create(objective, { objective });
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
    moveTo(job);
  }

  /** Create the task the box holds. */
  async function sendTask() {
    await run(async () => {
      const snapshot = draftStore.capture();
      const job = await create(task.trim());
      draftStore.acknowledge(snapshot);
      openCreated(job, task.trim(), true);
      if (mounted.current) await pageIsReplaced();
    }, 'task');
  }

  return { applyGoalObjective, sendTask, submitting: busy !== false, error, fail };
}
