'use client';

import { useId, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { say, type TranslationKey } from '@/lib/i18n/translate';
import { usePromptRewrite, type RewriteSource } from './usePromptRewrite';
import { ErrorText } from '@/components/ui/ErrorText';

type Rewrite = ReturnType<typeof usePromptRewrite>;

interface PromptRewriteProps extends Pick<
  RewriteSource,
  'value' | 'model' | 'connectionId' | 'onApply' | 'onActiveChange' | 'focusDraft'
> {
  disabled?: boolean;
  /** Defaults to `disabled`, for a composer that disables its controls only to send. */
  sending?: boolean;
  hidden?: boolean;
}

/**
 * Improve prompt: rewrite the draft with the selected model, optionally after
 * a few clarification questions. The result is shown beside the draft for its
 * owner to use or set aside; nothing is sent to an agent, and the composer can
 * send the draft as it is at any time.
 */
export function PromptRewrite({
  disabled = false,
  sending = disabled,
  hidden = false,
  ...source
}: PromptRewriteProps) {
  const t = useT();
  const rewrite = usePromptRewrite({ ...source, disabled, sending, hidden });
  if (hidden) return null;
  return (
    <div ref={rewrite.container} className="space-y-2 px-3 pb-1">
      <RewriteControls rewrite={rewrite} disabled={disabled} />
      {rewrite.questions.length ? <RewriteQuestions rewrite={rewrite} disabled={disabled} /> : null}
      {rewrite.proposal !== null ? <RewritePreview rewrite={rewrite} /> : null}
      {rewrite.error ? (
        <ErrorText role="alert" className="text-xs">
          {say(t, rewrite.error)}
        </ErrorText>
      ) : null}
      {rewrite.applied ? (
        <div className="flex flex-wrap items-center gap-x-2 text-xs">
          <p role="status" className="text-secondary">
            {t('rewrite.applied')}
          </p>
          <button
            type="button"
            disabled={disabled}
            title={t('rewrite.revertHint')}
            onClick={rewrite.revert}
            className="ui-focus-ring rounded font-medium ui-link disabled:cursor-not-allowed disabled:opacity-50 [@media(pointer:coarse)]:min-h-11"
          >
            {t('rewrite.revert')}
          </button>
        </div>
      ) : null}
    </div>
  );
}

function RewriteControls({ rewrite, disabled }: { rewrite: Rewrite; disabled: boolean }) {
  const t = useT();
  const clarifyId = useId();
  // The trigger's own request, before any questions are on screen. Once they
  // are, Generate prompt shows the work instead.
  const asking = rewrite.pending && !rewrite.questions.length;
  const working = rewrite.clarify && asking ? 'rewrite.asking' : 'rewrite.generating';
  return (
    <div className="flex max-w-full flex-wrap items-center gap-x-3 gap-y-1">
      {/* The button shows its own progress. A status line of its own wrapped
          under the controls and moved the composer while a request ran. */}
      <button
        ref={rewrite.trigger}
        type="button"
        disabled={!rewrite.ready || rewrite.active}
        aria-busy={asking || undefined}
        title={t('rewrite.hint')}
        onClick={() => void rewrite.rewrite()}
        className="ui-focus-ring inline-flex min-h-7 items-center rounded-lg px-2 py-1 text-xs font-medium text-secondary transition-colors hover:bg-surface-hover hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50 aria-busy:cursor-wait aria-busy:opacity-100 [@media(pointer:coarse)]:min-h-11"
      >
        <Faces
          shown={asking ? working : 'rewrite.button'}
          faces={[
            { key: 'rewrite.button', mark: <ImproveIcon /> },
            { key: 'rewrite.generating', mark: <Spinner /> },
            { key: 'rewrite.asking', mark: <Spinner /> },
          ]}
        />
      </button>
      {/* Tied to its label by id, not only by nesting, so every reader
          names it by its words rather than by its value, "on". */}
      <span className="flex min-h-7 items-center gap-2 text-xs text-secondary max-[480px]:order-last max-[480px]:basis-full [@media(pointer:coarse)]:min-h-11">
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
      {/* A screen reader hears the work start, wherever focus is. */}
      {rewrite.pending ? (
        <span role="status" className="sr-only">
          {t(working)}
        </span>
      ) : null}
      {/* Always in the row, hidden until a request runs: its place is reserved
          from the start, so the row cannot change however wide the text is.
          Hidden by visibility, it is not focusable or read out meanwhile. */}
      <button
        type="button"
        aria-hidden={asking ? undefined : true}
        onClick={rewrite.cancel}
        className={`ui-button ui-button-ghost min-h-7 py-0 text-xs [@media(pointer:coarse)]:min-h-11 ${asking ? '' : 'invisible'}`}
      >
        {t('rewrite.cancel')}
      </button>
    </div>
  );
}

/** One look of a button: its words, after a mark such as an icon or a spinner. */
interface Face {
  key: TranslationKey;
  mark?: ReactNode;
}

/**
 * Every face a button can show, stacked in one place: the button keeps the
 * width of the widest, so nothing beside it moves when its face changes.
 * Only the face shown names the button.
 */
function Faces({ faces, shown }: { faces: readonly Face[]; shown: TranslationKey }) {
  const t = useT();
  return (
    <span className="inline-grid">
      {faces.map(({ key, mark }) => (
        <span
          key={key}
          aria-hidden={key === shown ? undefined : true}
          className={`inline-flex items-center gap-1.5 [grid-area:1/1] ${key === shown ? '' : 'invisible'}`}
        >
          {mark}
          {t(key)}
        </span>
      ))}
    </span>
  );
}

function Spinner() {
  return (
    <span
      aria-hidden="true"
      className="h-3 w-3 shrink-0 animate-spin rounded-full border-[1.5px] border-muted/60 border-t-transparent motion-reduce:animate-none"
    />
  );
}

function ImproveIcon() {
  return (
    <svg
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      aria-hidden="true"
      className="h-3.5 w-3.5 shrink-0"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="m4 16 9-9 3-3-2-2-3 3-9 9v2h2Zm6-10 2 2M5 2v4M3 4h4M15 12v5M12.5 14.5h5"
      />
    </svg>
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
        <p className="mt-1 text-xs text-secondary">{t('rewrite.questionsHint')}</p>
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
            className="mt-1.5 block w-full resize-y rounded-lg border border-border bg-surface px-3 py-2 text-sm font-normal text-foreground focus:border-focus focus:outline-none focus:ring-1 focus:ring-focus disabled:opacity-50 [@media(pointer:coarse)]:text-base"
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
        {/* Secondary: Run or Send stays the one primary button on screen. */}
        <button
          type="button"
          disabled={locked || !complete}
          aria-busy={rewrite.pending || undefined}
          onClick={() => void rewrite.generate()}
          className="ui-button ui-button-secondary rounded-lg px-3 text-xs aria-busy:cursor-wait aria-busy:opacity-100"
        >
          <Faces
            shown={rewrite.pending ? 'rewrite.generating' : 'rewrite.generate'}
            faces={[{ key: 'rewrite.generate' }, { key: 'rewrite.generating', mark: <Spinner /> }]}
          />
        </button>
      </div>
    </section>
  );
}

/**
 * The improved prompt beside the unchanged draft, at its full length in a
 * box of its own, until its owner uses it or keeps the draft.
 */
function RewritePreview({ rewrite }: { rewrite: Rewrite }) {
  const t = useT();
  const id = useId();
  return (
    <div
      // An open step inspector listens for Escape before React does, and
      // leaves it to an element marked so.
      data-keeps-escape
      className="space-y-3 rounded-xl border border-border bg-surface-muted p-4"
      onKeyDown={(event) => {
        // Claimed, so neither the options panel nor the task page's Stop
        // shortcut takes it.
        if (event.key !== 'Escape' || event.defaultPrevented) return;
        event.preventDefault();
        rewrite.keepMine();
      }}
    >
      <div>
        <h3 id={`${id}-heading`} className="text-sm font-medium text-foreground">
          {t('rewrite.previewTitle')}
        </h3>
        <p id={`${id}-hint`} role="status" className="mt-1 text-xs text-secondary">
          {t('rewrite.previewHint')}
        </p>
      </div>
      <div
        ref={rewrite.preview}
        role="region"
        tabIndex={0}
        aria-labelledby={`${id}-heading`}
        aria-describedby={`${id}-hint`}
        className="ui-focus-ring max-h-[40vh] overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-surface px-3 py-2 text-sm leading-6 text-foreground"
      >
        {rewrite.proposal}
      </div>
      <div className="flex flex-wrap items-center justify-end gap-3">
        <button
          type="button"
          onClick={rewrite.keepMine}
          className="ui-button ui-button-ghost text-xs"
        >
          {t('rewrite.keep')}
        </button>
        {/* Secondary: Run or Send stays the one primary button on screen. */}
        <button
          type="button"
          onClick={rewrite.accept}
          className="ui-button ui-button-secondary rounded-lg px-3 text-xs"
        >
          {t('rewrite.use')}
        </button>
      </div>
    </div>
  );
}
