'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  rewritePrompt,
  type PromptClarificationAnswer,
  type RewritePromptResult,
} from '@/lib/api/promptRewrite';
import { failure, type Message } from '@/lib/i18n/translate';
import { isSubscriptionId } from './providedModels';

export interface RewriteSource {
  value: string;
  /** The model the composer has selected; empty disables rewriting. */
  model: string;
  /** The connection `model` is on. The rewrite is called there and nowhere else. */
  connectionId: string | null;
  disabled: boolean;
  hidden: boolean;
  onApply: (prompt: string) => void;
  onActiveChange?: (active: boolean) => void;
}

/** The questions of an answer that asked for them, or `null` when it is not usable. */
function askedQuestions(result: RewritePromptResult, expected: boolean): string[] | null {
  if (result.kind !== 'questions' || !expected) return null;
  const { questions } = result;
  if (questions.length < 2 || questions.length > 4) return null;
  return questions.every((question) => question.trim()) ? questions : null;
}

/**
 * One draft's rewrite: the request in flight, the questions it asked and the
 * answers typed so far. An edit, or a change of model or source, starts a
 * different draft, and nothing an older request answers is applied to it.
 */
export function usePromptRewrite(source: RewriteSource) {
  const { value, model, connectionId, hidden, onApply } = source;
  const [clarify, setClarify] = useState(false);
  const [pending, setPending] = useState(false);
  const [questions, setQuestions] = useState<string[]>([]);
  const [answers, setAnswers] = useState<string[]>([]);
  // Why the last rewrite failed. The service's own refusal says what to do
  // (choose another model, wait for the hourly limit), so it is kept as said.
  const [error, setError] = useState<Message | null>(null);
  const [appliedPrompt, setAppliedPrompt] = useState<string | null>(null);
  const generation = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const latest = useRef({ value, model, connectionId });
  latest.current = { value, model, connectionId };
  const onActiveChange = useRef(source.onActiveChange);
  onActiveChange.current = source.onActiveChange;
  const reportedActivity = useRef<boolean | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const firstAnswer = useRef<HTMLTextAreaElement>(null);
  const restoreFocus = useRef(false);
  const active = pending || questions.length > 0;
  const shown = useRef({ pending, questions, answers, error, appliedPrompt });
  shown.current = { pending, questions, answers, error, appliedPrompt };

  const reportActivity = useCallback((next: boolean) => {
    if (reportedActivity.current === next) return;
    reportedActivity.current = next;
    onActiveChange.current?.(next);
  }, []);

  const reset = useCallback(
    (always = false) => {
      generation.current += 1;
      controller.current?.abort();
      controller.current = null;
      // Clear only what is set. Every keystroke runs this, and an update here
      // would draw the composer a second time after each one (see
      // `useComposerDraftValue`). `shown` is the last render, which the effect
      // below runs after. A click can come before a response that has landed
      // is drawn, so `cancel` passes `always` and clears everything.
      const now = shown.current;
      if (always || now.pending) setPending(false);
      if (always || now.questions.length) setQuestions([]);
      if (always || now.answers.length) setAnswers([]);
      if (always || now.error) setError(null);
      reportActivity(false);
    },
    [reportActivity],
  );

  // Even an API that does not honor abort must never replace the new draft
  // with an older response.
  useEffect(() => {
    reset();
    const applied = shown.current.appliedPrompt;
    if (applied !== null && applied !== value) setAppliedPrompt(null);
  }, [value, model, connectionId, hidden, reset]);

  useEffect(
    () => () => {
      generation.current += 1;
      controller.current?.abort();
      reportActivity(false);
    },
    [reportActivity],
  );

  useEffect(() => {
    if (questions.length) firstAnswer.current?.focus();
  }, [questions]);

  useEffect(() => {
    if (!active && restoreFocus.current) {
      restoreFocus.current = false;
      trigger.current?.focus();
    }
  }, [active]);

  function cancel() {
    reset(true);
    restoreFocus.current = true;
  }

  /** Whether the answer is usable; a prompt is applied, questions are shown. */
  function adopt(result: RewritePromptResult, asked: boolean): boolean {
    if (result.kind === 'prompt') {
      if (!result.prompt.trim()) return false;
      setQuestions([]);
      setAnswers([]);
      setAppliedPrompt(result.prompt);
      onApply(result.prompt);
      return true;
    }
    const next = askedQuestions(result, asked);
    if (!next) return false;
    setQuestions(next);
    setAnswers(next.map(() => ''));
    return true;
  }

  // A subscription is the owner's own sign-in, held only inside a chat's
  // sandbox: the server has nothing to rewrite a prompt with.
  const ready =
    !hidden &&
    !source.disabled &&
    Boolean(value.trim() && model && connectionId) &&
    !isSubscriptionId(connectionId);

  async function rewrite(clarifications?: PromptClarificationAnswer[]) {
    if (!ready || !connectionId || controller.current) return;
    const requestId = ++generation.current;
    const sent = { value, model, connectionId };
    const abort = new AbortController();
    controller.current = abort;
    setPending(true);
    setError(null);
    setAppliedPrompt(null);
    reportActivity(true);
    let waitingForAnswers = questions.length > 0;
    const asked = !clarifications && clarify;
    const current = () =>
      requestId === generation.current &&
      latest.current.value === sent.value &&
      latest.current.model === sent.model &&
      latest.current.connectionId === sent.connectionId;
    try {
      const result = await rewritePrompt(
        {
          prompt: sent.value,
          model: sent.model,
          model_connection_id: sent.connectionId,
          clarify: asked,
          ...(clarifications ? { answers: clarifications } : {}),
        },
        abort.signal,
      );
      if (!current()) return;
      if (adopt(result, asked)) waitingForAnswers = result.kind === 'questions';
      else setError({ key: 'rewrite.invalidResponse' });
    } catch (cause) {
      if (current()) setError(failure(cause, 'rewrite.error'));
    } finally {
      if (current()) {
        controller.current = null;
        setPending(false);
        reportActivity(waitingForAnswers);
      }
    }
  }

  return {
    clarify,
    setClarify,
    pending,
    questions,
    answers,
    setAnswer: (index: number, answer: string) =>
      setAnswers((previous) => previous.map((old, at) => (at === index ? answer : old))),
    error,
    applied: appliedPrompt === value,
    active,
    ready,
    trigger,
    firstAnswer,
    cancel,
    rewrite,
    generate: () =>
      rewrite(questions.map((question, index) => ({ question, answer: answers[index].trim() }))),
  };
}
