'use client';

import { useEffect, useRef, useState } from 'react';
import type { AgentJobApi } from '@/lib/api/agents';
import type { SelectedSkillApi } from '@/lib/api/skills';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { failureText } from '@/lib/utils/errors';
import { useAttachments } from '../attachments/useAttachments';
import { alreadyArrivedText } from '../composer/messageChoices';
import { laterTurn } from '../conversationJob';
import { useThreadComposerMcp } from '../mcp/useThreadComposerMcp';
import { useThreadComposerSsh } from '../ssh/useComposerSsh';
import type { AgentJob } from '../types';
import type { FollowUpSubmission } from './runRecovery';
import { inheritedFrom, useJobComposerSettings } from './useJobComposerSettings';

const SEND_FAILED: Record<FollowUpSubmission, TranslationKey> = {
  draft: 'transcript.sendFailed',
  goal: 'goal.commandFailed',
  watchPr: 'watchPr.sendFailed',
  resume: 'outcome.resumeFailed',
  retry: 'outcome.retryFailed',
};

/** What the follow-up composer holds for the next message, and what it has out. */
export function useFollowUpState({
  job,
  threadJobs,
  t,
}: {
  job: AgentJob;
  threadJobs: readonly AgentJobApi[];
  t: Translator;
}) {
  // An unsent choice belongs to the conversation, even when a PR action advances it.
  const [chosenSkills, setChosenSkills] = useState<SelectedSkillApi[] | null>(null);
  // What to say when `/goal` was typed with nothing after it.
  const [goalHint, setGoalHint] = useState<string | null>(null);
  const followUpBox = useRef<HTMLTextAreaElement | null>(null);
  // Follow-ups append to the thread's latest turn, even from an older URL, and inherit what they
  // omit from it.
  const parentTurn = laterTurn(threadJobs, job.turnNo);
  const inheritedSkills = parentTurn ? (parentTurn.skills ?? []) : (job.skills ?? []);
  const inherited = inheritedFrom(parentTurn, job);
  // The hint belongs to one message, and this component is not remounted when the conversation
  // moves to its next turn.
  useEffect(() => setGoalHint(null), [job.id]);
  const settings = useJobComposerSettings(job, inherited);
  const { config } = settings;
  const attachments = useAttachments(t, config?.attachment_limits);
  const mcp = useThreadComposerMcp(job.threadId);
  const ssh = useThreadComposerSsh(job.threadId);
  const selectedSkills = chosenSkills ?? inheritedSkills;
  // `fail` takes what Stop, forks and the sign-in say, in words already.
  const action = useAction<FollowUpSubmission>((cause, name) =>
    name === true
      ? String(cause)
      : (alreadyArrivedText(cause, t) ?? failureText(cause, t(SEND_FAILED[name]))),
  );
  return {
    /** The conversation's later turn, when the page shows an earlier one. */
    parentTurn,
    inherited,
    chosenSkills,
    setChosenSkills,
    selectedSkills,
    goalHint,
    setGoalHint,
    followUpBox,
    settings,
    attachments,
    mcp,
    ssh,
    action,
    submitting: typeof action.busy === 'string' ? action.busy : null,
  };
}

export type FollowUpState = ReturnType<typeof useFollowUpState>;
