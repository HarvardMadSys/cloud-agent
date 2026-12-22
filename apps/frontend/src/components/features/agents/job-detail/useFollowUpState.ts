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
 * What the follow-up composer holds for the next message, and the guards that keep two sends
 * apart.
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
  // What to say when `/goal` was typed with nothing after it.
  const [goalHint, setGoalHint] = useState<string | null>(null);
  const followUpBox = useRef<HTMLTextAreaElement | null>(null);
  const [readingFiles, setReadingFiles] = useState(false);
  // Follow-ups append to the thread's latest turn, even from an older URL, and inherit what they
  // omit from it.
  const parentTurn = laterTurn(threadJobs, job.turnNo);
  const inheritedSkills = parentTurn ? (parentTurn.skills ?? []) : (job.skills ?? []);
  const inherited = inheritedFrom(parentTurn, job);
  // Unsent choices belong to the conversation, even when a PR action advances it.
  useEffect(() => setChosenSkills(null), [threadId]);
  // The hint belongs to one message, and this component is not remounted when the conversation
  // moves to its next turn.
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
    /** The conversation's later turn, when the page shows an earlier one. */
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
