'use client';

import { useEffect, useRef, useState } from 'react';
import type { AgentJobApi } from '@/lib/api/agents';
import type { SelectedSkillApi } from '@/lib/api/skills';
import type { Translator } from '@/lib/i18n/translate';
import { useAttachments } from '../attachments/useAttachments';
import { laterTurn } from '../conversationJob';
import { useThreadComposerMcp } from '../mcp/useThreadComposerMcp';
import { useThreadComposerSsh } from '../ssh/useComposerSsh';
import type { AgentJob } from '../types';
import type { FollowUpSubmission } from './runRecovery';
import { inheritedFrom, useJobComposerSettings } from './useJobComposerSettings';

/**
 * What the follow-up composer holds for the next message: the chosen skills,
 * the goal guidance, the box and its file reading, the model settings,
 * attachments, MCP and SSH choices, what is being sent and the guards that
 * keep two sends apart, the turn whose action message (Watch PR, Resume or
 * Retry) was accepted, and the last action's error. The turn the message
 * follows comes with it, since its skills, model and effort are what an
 * unchanged choice inherits.
 */
export function useFollowUpState({
  job,
  threadId,
  threadJobs,
  t,
}: {
  job: AgentJob;
  threadId: string;
  threadJobs: readonly AgentJobApi[];
  t: Translator;
}) {
  const [chosenSkills, setChosenSkills] = useState<SelectedSkillApi[] | null>(null);
  // What to say when `/goal` was typed with nothing after it. Guidance, not a
  // failure: nothing was created and nothing was sent.
  const [goalHint, setGoalHint] = useState<string | null>(null);
  const followUpBox = useRef<HTMLTextAreaElement | null>(null);
  const [readingFiles, setReadingFiles] = useState(false);
  // Follow-ups append to the thread's latest turn, even from an older URL, and
  // an omitted skill set, model (with its source) or effort is inherited from it.
  const parentTurn = laterTurn(threadJobs, job.turnNo);
  const inheritedSkills = parentTurn ? (parentTurn.skills ?? []) : (job.skills ?? []);
  const inherited = inheritedFrom(parentTurn, job);
  // Unsent choices (skills here; model and effort in the composer settings) belong
  // to the conversation, even when a PR action advances it without the draft.
  useEffect(() => setChosenSkills(null), [threadId]);
  // The same rule for the goal guidance. This component is deliberately not
  // remounted when the conversation moves to its next turn, so anything that
  // belongs to *one* message has to be reset explicitly when that turn does.
  useEffect(() => setGoalHint(null), [job.id]);
  const settings = useJobComposerSettings(job, inherited);
  const { config } = settings;
  const attachments = useAttachments(t, config?.attachment_limits);
  const mcp = useThreadComposerMcp(job.threadId);
  const ssh = useThreadComposerSsh(job.threadId);
  const selectedSkills = chosenSkills ?? inheritedSkills;
  const [submitting, setSubmitting] = useState<FollowUpSubmission | null>(null);
  const sendRequestedRef = useRef(false);
  const actionRequestedRef = useRef(false);
  const [actionAcceptedJobId, setActionAcceptedJobId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  return {
    /** The conversation's later turn the message follows, when the page shows an earlier one. */
    parentTurn,
    inherited,
    chosenSkills,
    setChosenSkills,
    selectedSkills,
    goalHint,
    setGoalHint,
    followUpBox,
    readingFiles,
    setReadingFiles,
    settings,
    attachments,
    mcp,
    ssh,
    submitting,
    setSubmitting,
    sendRequestedRef,
    actionRequestedRef,
    actionAcceptedJobId,
    setActionAcceptedJobId,
    actionError,
    setActionError,
  };
}

export type FollowUpState = ReturnType<typeof useFollowUpState>;
