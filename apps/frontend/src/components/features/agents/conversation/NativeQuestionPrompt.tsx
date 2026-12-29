'use client';

import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { SCROLL_AREA } from '@/components/ui/ScrollArea';
import { usePhone } from '@/lib/phoneScreen';
import { FormField } from '@/components/ui/FormField';
import { Markdown } from '@/components/ui/Markdown';

import { useEscape } from '@/components/ui/escapeLayers';
import { useId, useRef, useState, type FormEvent, type ReactNode } from 'react';
import type { AgentQuestionRequestApi } from '@/lib/api/questions';
import { QUESTION_GONE, useNativeQuestions } from './useNativeQuestions';
import { RetryNotice } from '@/components/ui/RetryNotice';

interface QuestionAnswer {
  selected: string[];
  custom: boolean;
  text: string;
}

/** A phone's half: the conversation the question is about stays in view above it. */
const CARD_HEIGHT =
  'max-h-[calc((100dvh-var(--ui-view-top)-var(--ui-view-bottom))*0.5)] has-[textarea:focus]:max-h-[calc((100dvh-var(--ui-view-top)-var(--ui-view-bottom))*0.7)]';

/** On its side a phone has no room for a title and buttons that stay: the whole card scrolls. */
const SIDEWAYS = {
  card: '[@media(max-height:479.98px)]:overflow-y-auto',
  form: '[@media(max-height:479.98px)]:shrink-0',
};

/**
 * On a phone the question stands over the message box and takes no focus, which would open the
 * keyboard. Its title folds it, but not while the answer is sent, whose failure it would hide.
 */
function QuestionCard({
  title,
  open,
  busy,
  onToggle,
  onSubmit,
  footer,
  children,
}: {
  title: string;
  open: boolean;
  busy: boolean;
  onToggle: () => void;
  onSubmit: (event: FormEvent) => void;
  footer: ReactNode;
  children: ReactNode;
}) {
  const t = useT();
  const id = useId();
  const card = useRef<HTMLElement>(null);
  const toggle = () => {
    if (!busy) onToggle();
  };
  useEscape(open, 'part', ({ target }) =>
    card.current?.contains(target as Node) ? toggle() : false,
  );
  return (
    <section
      ref={card}
      aria-labelledby={`${id}-title`}
      className={`ui-arrive group/card mb-2 flex flex-col overflow-hidden rounded-[22px] border border-border-strong bg-surface-raised text-foreground shadow-card ${CARD_HEIGHT} ${SIDEWAYS.card}`}
    >
      <p role="status" className="sr-only">
        {t('nativeQuestion.title')}
      </p>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? `${id}-body` : undefined}
        aria-disabled={busy || undefined}
        onClick={toggle}
        className="ui-focus-ring flex min-h-12 w-full shrink-0 items-center gap-2 rounded-[22px] py-2.5 pl-4 pr-3 text-left"
      >
        <span
          id={`${id}-title`}
          className={`min-w-0 flex-1 text-base font-semibold leading-[22px] ${open ? 'break-words group-has-[textarea:focus]/card:line-clamp-2' : 'truncate'}`}
        >
          {title}
        </span>
        <DisclosureChevron open={open} />
      </button>
      {open ? (
        <form
          id={`${id}-body`}
          onSubmit={onSubmit}
          className={`flex min-h-0 flex-col ${SIDEWAYS.form}`}
        >
          <div className={`min-h-0 flex-auto px-3 pb-1 ${SCROLL_AREA}`}>{children}</div>
          <div className="flex shrink-0 gap-2 p-3 [&>button]:min-h-11 [&>button]:flex-1">
            {footer}
          </div>
        </form>
      ) : null}
    </section>
  );
}

/** A question short enough to be the card's title, in place of a line that only announces it. */
function titleOf(request: AgentQuestionRequestApi): string | null {
  const [question, another] = request.questions;
  if (!question || another || question.kind === 'plan_approval') return null;
  return question.question.length <= 160 && !question.question.includes('\n')
    ? question.question
    : null;
}

function QuestionDialog({
  request,
  submitting,
  error,
  onAnswer,
  onDismiss,
  onReview,
  onRefresh,
  open,
}: {
  request: AgentQuestionRequestApi;
  submitting: boolean;
  error: string | null;
  onAnswer: (answers: Record<string, string[]>, reject?: boolean) => void;
  onDismiss: () => void;
  onReview: () => void;
  onRefresh: () => void;
  open: boolean;
}) {
  const t = useT();
  const phone = usePhone();
  const titleId = useId();
  const [answers, setAnswers] = useState<QuestionAnswer[]>(() =>
    request.questions.map((question) => ({
      selected: [],
      custom: !question.options.length,
      text: '',
    })),
  );

  function update(index: number, value: Partial<QuestionAnswer>) {
    setAnswers((previous) =>
      previous.map((answer, i) => (i === index ? { ...answer, ...value } : answer)),
    );
  }

  const values = answers.map((answer, index) => [
    ...answer.selected,
    ...(request.questions[index].allow_custom && answer.custom && answer.text.trim()
      ? [answer.text.trim()]
      : []),
  ]);
  const complete =
    values.length > 0 &&
    values.every((value) => value.length > 0 && value.length <= 20) &&
    answers.every((answer) => !answer.custom || Boolean(answer.text.trim()));

  function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting || !complete) return;
    onAnswer(
      Object.fromEntries(request.questions.map((question, index) => [question.id, values[index]])),
      request.questions.some(
        (question, index) => question.kind === 'plan_approval' && answers[index].custom,
      ),
    );
  }

  const asked = phone ? titleOf(request) : null;
  const look = asked
    ? { legend: 'sr-only', answers: 'space-y-2' }
    : { legend: 'text-sm font-semibold text-foreground', answers: 'mt-3 space-y-2' };
  const fields = (
    <>
      {request.questions.map((question, index) => {
        const answer = answers[index];
        const name = `${titleId}-question-${index}`;
        return (
          <fieldset key={question.id} disabled={submitting} className={index ? 'mt-6' : undefined}>
            <legend className={look.legend}>
              {question.kind === 'plan_approval' ? (
                question.header || t('nativeQuestion.planApproval')
              ) : (
                <>
                  {question.header ? <span className="mb-1 block">{question.header}</span> : null}
                  <span className="block whitespace-pre-wrap break-words">{question.question}</span>
                </>
              )}
            </legend>
            {question.kind === 'plan_approval' ? (
              <div className="mt-3 max-h-[50vh] overflow-y-auto rounded-lg border border-gray-200 px-4 py-3 text-foreground dark:border-white/10">
                <Markdown text={question.question} />
              </div>
            ) : null}
            {question.multiple && question.options.length ? (
              <p className="mt-1 text-xs text-secondary">{t('nativeQuestion.selectAll')}</p>
            ) : null}
            <div className={look.answers}>
              {question.options.map((option, optionIndex) => {
                const checked = answer.selected.includes(option.label);
                const descriptionId = `${name}-description-${optionIndex}`;
                return (
                  <label
                    key={optionIndex}
                    className="flex cursor-pointer items-start gap-3 rounded-lg border border-gray-200 px-3 py-2.5 text-sm text-foreground focus-within:ring-2 focus-within:ring-focus phone:min-h-12 phone:rounded-xl phone:text-base phone:leading-6 dark:border-white/10"
                  >
                    <input
                      type={question.multiple ? 'checkbox' : 'radio'}
                      name={name}
                      checked={checked}
                      disabled={
                        question.multiple &&
                        !checked &&
                        answer.selected.length + Number(answer.custom) >= 20
                      }
                      aria-label={option.label}
                      aria-describedby={option.description ? descriptionId : undefined}
                      className="mt-1 shrink-0"
                      onChange={() =>
                        update(index, {
                          selected: question.multiple
                            ? checked
                              ? answer.selected.filter((value) => value !== option.label)
                              : [...answer.selected, option.label]
                            : [option.label],
                          custom: question.multiple && answer.custom,
                        })
                      }
                    />
                    <span>
                      <span className="block font-medium">{option.label}</span>
                      {option.description ? (
                        <span
                          id={descriptionId}
                          className="mt-0.5 block text-xs text-secondary phone:text-sm"
                        >
                          {option.description}
                        </span>
                      ) : null}
                    </span>
                  </label>
                );
              })}
              {question.allow_custom && question.options.length ? (
                <label className="flex cursor-pointer items-center gap-3 rounded-lg border border-gray-200 px-3 py-2.5 text-sm text-foreground phone:min-h-12 phone:rounded-xl phone:text-base dark:border-white/10">
                  <input
                    type={question.multiple ? 'checkbox' : 'radio'}
                    name={name}
                    checked={answer.custom}
                    disabled={question.multiple && !answer.custom && answer.selected.length >= 20}
                    onChange={() =>
                      update(index, {
                        custom: !answer.custom,
                        selected: question.multiple ? answer.selected : [],
                      })
                    }
                  />
                  {t(
                    question.kind === 'plan_approval'
                      ? 'nativeQuestion.requestChanges'
                      : 'nativeQuestion.other',
                  )}
                </label>
              ) : null}
              {question.allow_custom && answer.custom ? (
                <FormField
                  label={t(
                    question.kind === 'plan_approval'
                      ? 'nativeQuestion.feedback'
                      : 'nativeQuestion.answer',
                  )}
                >
                  <textarea
                    value={answer.text}
                    onChange={(event) => update(index, { text: event.target.value })}
                    rows={3}
                    maxLength={10_000}
                    className="ui-input w-full"
                  />
                </FormField>
              ) : null}
            </div>
          </fieldset>
        );
      })}
      {error ? (
        <RetryNotice
          layout="inline"
          className="mt-4 text-sm"
          message={error}
          label={t('nativeQuestion.refresh')}
          busy={submitting}
          onRetry={onRefresh}
        />
      ) : null}
    </>
  );
  const skip = (
    <button
      type="button"
      aria-disabled={submitting}
      onClick={() => onAnswer({}, true)}
      className={`ui-button ui-button-held ${phone ? 'ui-button-secondary' : 'ui-button-ghost -ml-3 mr-auto'}`}
    >
      {t('nativeQuestion.skip')}
    </button>
  );
  const send = (
    <button
      type="submit"
      disabled={!complete}
      aria-disabled={submitting}
      aria-busy={submitting}
      className="ui-button ui-button-primary ui-button-held"
    >
      {t(submitting ? 'nativeQuestion.sending' : 'nativeQuestion.send')}
    </button>
  );
  if (phone)
    return (
      <QuestionCard
        title={asked ?? t('nativeQuestion.title')}
        open={open}
        busy={submitting}
        onToggle={open ? onDismiss : onReview}
        onSubmit={submit}
        footer={
          <>
            {skip}
            {send}
          </>
        }
      >
        {fields}
      </QuestionCard>
    );
  if (!open) return null;
  return (
    <DialogFrame
      title={t('nativeQuestion.title')}
      closeLabel={t('nativeQuestion.later')}
      closeButton={false}
      // It opens by itself, so a press meant for the page behind must not put it away.
      closeOnScrim={false}
      onClose={onDismiss}
      busy={submitting}
      initialFocus="input, textarea"
      onSubmit={submit}
      footer={
        <>
          {skip}
          <div className="flex gap-3">
            <button
              type="button"
              disabled={submitting}
              onClick={onDismiss}
              className="ui-button ui-button-ghost"
            >
              {t('nativeQuestion.later')}
            </button>
            {send}
          </div>
        </>
      }
    >
      {fields}
    </DialogFrame>
  );
}

export function NativeQuestionPrompt(props: {
  threadId: string;
  jobId: string;
  attemptId?: number | null;
  active: boolean;
}) {
  const t = useT();
  const { request, error, submitting, refresh, answer, scope } = useNativeQuestions(props);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const phone = usePhone();
  const key = request ? `${scope}:${request.request_id}` : null;
  if (!request) {
    return error ? (
      <RetryNotice
        layout="inline"
        tone="quiet"
        className="mb-3 text-xs"
        message={t('nativeQuestion.checkFailed')}
        onRetry={() => void refresh()}
      />
    ) : null;
  }
  return (
    <>
      {dismissed === key && !phone ? (
        <p role="status" className="mb-3 text-sm text-gray-600 dark:text-gray-400">
          {t('nativeQuestion.waiting')}
          <button
            type="button"
            onClick={() => setDismissed(null)}
            className="ml-2 font-medium underline"
          >
            {t('nativeQuestion.review')}
          </button>
        </p>
      ) : null}
      <QuestionDialog
        key={key}
        request={request}
        submitting={submitting}
        error={error === QUESTION_GONE ? t('nativeQuestion.gone') : error}
        onAnswer={(answers, reject) => void answer(request, answers, reject)}
        onDismiss={() => setDismissed(key)}
        onReview={() => setDismissed(null)}
        onRefresh={() => void refresh()}
        open={dismissed !== key}
      />
    </>
  );
}
