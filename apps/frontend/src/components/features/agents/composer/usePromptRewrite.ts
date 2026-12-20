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
  /** Stops a new request and locks the answers; what is shown stays. */
  disabled: boolean;
  /** Set while the draft is sent: what a rewrite still had to offer is dropped. */
  sending: boolean;
  hidden: boolean;
  /** Puts text in the draft: the optimized prompt, or the draft it replaced. */
  onApply: (prompt: string) => void;
  onActiveChange?: (active: boolean) => void;
  /** Moves focus to the draft after a choice has replaced or kept it. */
  focusDraft?: () => void;
}

/** An optimized prompt and the draft it was made from. */
interface Swap {
  prompt: string;
  original: string;
}

/** The questions of an answer that asked for them, or `null` when it is not usable. */
function askedQuestions(result: RewritePromptResult, expected: boolean): string[] | null {
  if (result.kind !== 'questions' || !expected) return null;
  const { questions } = result;
  if (questions.length < 2 || questions.length > 4) return null;
  return questions.every((question) => question.trim()) ? questions : null;
}

/** Whether focus is where the owner left it to wait, not on a control they moved on to. */
function waitingHere(container: HTMLElement | null): boolean {
  const focused = document.activeElement;
  return !focused || focused === document.body || Boolean(container?.contains(focused));
}

/**
 * One draft's rewrite: the request in flight, the questions it asked, the
 * answers typed so far, and the optimized prompt offered beside the draft.
 *
 * The draft changes only when its owner chooses Use this, so Run and Send
 * keep sending the draft as it is. An edit, a send, or a change of model or
 * source starts a different draft, and nothing an older request answers is
 * offered for it. After Use this, Revert puts the owner's draft back until
 * the prompt is edited or sent.
 */
export function usePromptRewrite(source: RewriteSource) {
  const { value, model, connectionId, hidden, disabled, sending, onApply } = source;
  const [clarify, setClarify] = useState(false);
  const [pending, setPending] = useState(false);
  const [questions, setQuestions] = useState<string[]>([]);
  const [answers, setAnswers] = useState<string[]>([]);
  // Why the last rewrite failed. The service's own refusal says what to do
  // (choose another model, wait for the hourly limit), so it is kept as said.
  const [error, setError] = useState<Message | null>(null);
  // The result waiting for Use this or Keep mine; the draft is unchanged meanwhile.
  const [proposal, setProposal] = useState<Swap | null>(null);
  // The result in the draft, with the draft it replaced, for Revert.
  const [swap, setSwap] = useState<Swap | null>(null);
  const generation = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const latest = useRef({ value, model, connectionId });
  latest.current = { value, model, connectionId };
  const onActiveChange = useRef(source.onActiveChange);
  onActiveChange.current = source.onActiveChange;
  const focusDraft = useRef(source.focusDraft);
  focusDraft.current = source.focusDraft;
  const reportedActivity = useRef<boolean | null>(null);
  const container = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const firstAnswer = useRef<HTMLTextAreaElement>(null);
  const preview = useRef<HTMLDivElement>(null);
  const focusNext = useRef<'trigger' | 'draft' | null>(null);
  const active = pending || questions.length > 0 || proposal !== null;
  const shown = useRef({ pending, questions, answers, error, proposal, swap });
  shown.current = { pending, questions, answers, error, proposal, swap };

  const reportActivity = useCallback((next: boolean) => {
    if (reportedActivity.current === next) return;
    reportedActivity.current = next;
    onActiveChange.current?.(next);
  }, []);

  const reset = useCallback((always = false) => {
    generation.current += 1;
    controller.current?.abort();
    controller.current = null;
    // Clear only what is set. Every keystroke runs this, and an update here
    // would draw the composer a second time after each one (see
    // `useComposerDraftValue`). `shown` is the last render, which the effects
    // below run after. A click can come before a response that has landed is
    // drawn, so `cancel` and a send pass `always` and clear everything.
    const now = shown.current;
    if (always || now.pending) setPending(false);
    if (always || now.questions.length) setQuestions([]);
    if (always || now.answers.length) setAnswers([]);
    if (always || now.error) setError(null);
    if (always || now.proposal) setProposal(null);
  }, []);

  // Even an API that does not honor abort must never offer an older response
  // for the new draft. Revert stays while the draft is the prompt it undoes.
  useEffect(() => {
    reset();
    const swapped = shown.current.swap;
    if (swapped !== null && swapped.prompt !== value) setSwap(null);
  }, [value, model, connectionId, hidden, reset]);

  // A send takes the draft as it is; a result still to come is not for it.
  useEffect(() => {
    if (sending) reset(true);
  }, [sending, reset]);

  useEffect(() => reportActivity(active), [active, reportActivity]);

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
    if (proposal && waitingHere(container.current)) preview.current?.focus();
  }, [proposal]);

  // Runs after the render that removed the control focus was on.
  useEffect(() => {
    const next = focusNext.current;
    if (!next) return;
    focusNext.current = null;
    if (next === 'draft' && focusDraft.current) focusDraft.current();
    else trigger.current?.focus();
  });

  function cancel() {
    reset(true);
    focusNext.current = 'trigger';
  }

  /** Whether the answer is usable; a prompt is offered, questions are shown. */
  function adopt(result: RewritePromptResult, asked: boolean, draft: string): boolean {
    if (result.kind === 'prompt') {
      if (!result.prompt.trim()) return false;
      setQuestions([]);
      setAnswers([]);
      setProposal({ prompt: result.prompt, original: draft });
      return true;
    }
    const next = askedQuestions(result, asked);
    if (!next) return false;
    setQuestions(next);
    setAnswers(next.map(() => ''));
    return true;
  }

  function accept() {
    if (!proposal) return;
    // Optimizing an optimized prompt again still reverts to the owner's own
    // draft, not to the first result.
    const original = swap?.prompt === proposal.original ? swap.original : proposal.original;
    setSwap({ prompt: proposal.prompt, original });
    setProposal(null);
    focusNext.current = 'draft';
    onApply(proposal.prompt);
  }

  function keepMine() {
    setProposal(null);
    focusNext.current = 'draft';
  }

  function revert() {
    if (!swap || disabled) return;
    setSwap(null);
    focusNext.current = 'draft';
    onApply(swap.original);
  }

  // A subscription is the owner's own sign-in, held only inside a chat's
  // sandbox: the server has nothing to rewrite a prompt with.
  const ready =
    !hidden &&
    !disabled &&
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
      if (current() && !adopt(result, asked, sent.value)) {
        setError({ key: 'rewrite.invalidResponse' });
      }
    } catch (cause) {
      if (current()) setError(failure(cause, 'rewrite.error'));
    } finally {
      if (current()) {
        controller.current = null;
        setPending(false);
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
    proposal: proposal?.prompt ?? null,
    applied: swap?.prompt === value && !active,
    active,
    ready,
    container,
    trigger,
    firstAnswer,
    preview,
    cancel,
    accept,
    keepMine,
    revert,
    rewrite,
    generate: () =>
      rewrite(questions.map((question, index) => ({ question, answer: answers[index].trim() }))),
  };
}
