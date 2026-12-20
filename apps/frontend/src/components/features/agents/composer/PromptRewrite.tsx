'use client';

import { useId } from 'react';
import { useT } from '@/components/providers';
import { say } from '@/lib/i18n/translate';
import { usePromptRewrite, type RewriteSource } from './usePromptRewrite';

type Rewrite = ReturnType<typeof usePromptRewrite>;

interface PromptRewriteProps extends Pick<
  RewriteSource,
  'value' | 'model' | 'connectionId' | 'onApply' | 'onActiveChange'
> {
  disabled?: boolean;
  hidden?: boolean;
}

/**
 * Rewrite the draft with the selected model, optionally after a few
 * clarification questions. The result replaces the draft for its owner to
 * review; nothing is sent to an agent.
 */
export function PromptRewrite({ disabled = false, hidden = false, ...source }: PromptRewriteProps) {
  const t = useT();
  const rewrite = usePromptRewrite({ ...source, disabled, hidden });
  if (hidden) return null;
  return (
    <div className="space-y-2 px-3 pb-1">
      <RewriteControls rewrite={rewrite} disabled={disabled} />
      {rewrite.questions.length ? <RewriteQuestions rewrite={rewrite} disabled={disabled} /> : null}
      {rewrite.error ? (
        <p role="alert" className="text-xs text-status-error">
          {say(t, rewrite.error)}
        </p>
      ) : null}
      {rewrite.applied ? (
        <p role="status" className="text-xs text-muted">
          {t('rewrite.applied')}
        </p>
      ) : null}
    </div>
  );
}

function RewriteControls({ rewrite, disabled }: { rewrite: Rewrite; disabled: boolean }) {
  const t = useT();
  const clarifyId = useId();
  const asking = rewrite.pending && !rewrite.questions.length;
  return (
    <div className="flex max-w-full flex-wrap items-center gap-x-3 gap-y-1">
      <button
        ref={rewrite.trigger}
        type="button"
        disabled={!rewrite.ready || rewrite.active}
        title={t('rewrite.hint')}
        onClick={() => void rewrite.rewrite()}
        className="ui-focus-ring inline-flex min-h-7 items-center gap-1.5 rounded-lg px-2 py-1 text-xs font-medium text-muted transition-colors hover:bg-surface-hover hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50 [@media(pointer:coarse)]:min-h-11"
      >
        <svg
          viewBox="0 0 20 20"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.5}
          aria-hidden="true"
          className="h-3.5 w-3.5"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="m4 16 9-9 3-3-2-2-3 3-9 9v2h2Zm6-10 2 2M5 2v4M3 4h4M15 12v5M12.5 14.5h5"
          />
        </svg>
        {t('rewrite.button')}
      </button>
      {/* Tied to its label by id, not only by nesting, so every reader
          names it by its words rather than by its value, "on". */}
      <span className="flex min-h-7 items-center gap-2 text-xs text-muted [@media(pointer:coarse)]:min-h-11">
        <input
          id={clarifyId}
          type="checkbox"
          checked={rewrite.clarify}
          disabled={disabled || rewrite.active}
          onChange={(event) => rewrite.setClarify(event.target.checked)}
          className="cursor-pointer accent-accent disabled:cursor-not-allowed"
        />
        <label htmlFor={clarifyId} className="cursor-pointer">
          {t('rewrite.clarify')}
        </label>
      </span>
      {rewrite.pending ? (
        <span role="status" className="text-xs text-muted">
          {t(rewrite.clarify && asking ? 'rewrite.asking' : 'rewrite.generating')}
        </span>
      ) : null}
      {asking ? (
        <button
          type="button"
          onClick={rewrite.cancel}
          className="ui-button ui-button-ghost text-xs"
        >
          {t('rewrite.cancel')}
        </button>
      ) : null}
    </div>
  );
}

function RewriteQuestions({ rewrite, disabled }: { rewrite: Rewrite; disabled: boolean }) {
  const t = useT();
  const id = useId();
  const locked = disabled || rewrite.pending;
  const complete = rewrite.answers.every((answer) => answer.trim());
  return (
    <section
      aria-labelledby={`${id}-heading`}
      aria-busy={rewrite.pending}
      className="space-y-3 rounded-xl border border-border bg-surface-muted p-4"
      onKeyDown={(event) => {
        // The enclosing composer owns submit and stop shortcuts. These
        // textareas collect answers and never submit the task itself.
        event.stopPropagation();
        if (event.key === 'Escape') {
          event.preventDefault();
          rewrite.cancel();
        }
      }}
    >
      <div>
        <h3 id={`${id}-heading`} className="text-sm font-medium text-foreground">
          {t('rewrite.questionsTitle')}
        </h3>
        <p className="mt-1 text-xs text-muted">{t('rewrite.questionsHint')}</p>
      </div>
      {rewrite.questions.map((question, index) => (
        <label key={`${index}-${question}`} className="block text-xs font-medium text-foreground">
          {question}
          <textarea
            ref={index === 0 ? rewrite.firstAnswer : undefined}
            value={rewrite.answers[index]}
            disabled={locked}
            rows={2}
            maxLength={5_000}
            onChange={(event) => rewrite.setAnswer(index, event.target.value)}
            className="mt-1.5 block w-full resize-y rounded-lg border border-border bg-surface px-3 py-2 text-sm font-normal text-foreground focus:border-accent/40 focus:outline-none focus:ring-2 focus:ring-accent/20 disabled:opacity-50 [@media(pointer:coarse)]:text-base"
          />
        </label>
      ))}
      <div className="flex items-center justify-end gap-3">
        <button
          type="button"
          onClick={rewrite.cancel}
          className="ui-button ui-button-ghost text-xs"
        >
          {t('rewrite.cancel')}
        </button>
        <button
          type="button"
          disabled={locked || !complete}
          onClick={() => void rewrite.generate()}
          className="ui-button ui-button-primary rounded-lg px-3 text-xs"
        >
          {t(rewrite.pending ? 'rewrite.generating' : 'rewrite.generate')}
        </button>
      </div>
    </section>
  );
}
