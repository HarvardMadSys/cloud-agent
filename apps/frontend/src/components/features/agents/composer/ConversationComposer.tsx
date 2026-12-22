'use client';
import { useRef, type Ref, type TextareaHTMLAttributes } from 'react';
import { useApplePlatform } from '@/components/features/settings/keyboardShortcutPreferences';
import { SwapFade } from '@/components/ui/SwapFade';
import { Tooltip } from '@/components/ui/Tooltip';
import { chordAriaLabel } from '@/lib/keyboardShortcuts';
import { isComposerSubmit } from './composerKeys';
import { effortOverride } from './effort';
import { modelOverride, type ModelChoice } from './modelSource';

/** The model, source and effort a follow-up inherits; a null or absent source cannot run. */
export interface InheritedModel {
  model: string;
  modelConnectionId?: string | null;
  reasoningEffort?: string;
}

/**
 * What differs from `parent`, the turn the message inherits from when a field
 * is omitted. The model is compared with its source: the same model name on
 * another source is a change, and is sent as one (see `modelOverride`). The
 * level is inherited too, so Auto under a parent that chose one is sent as
 * `"auto"` (see `effortOverride`); `effort` is `''` for Auto.
 */
export function composerOverrides(parent: InheritedModel, choice: ModelChoice, effort: string) {
  return {
    ...modelOverride(parent, choice),
    ...effortOverride(parent.reasoningEffort, effort),
  };
}
export function ComposerTextarea({
  onKeyDown,
  textareaRef,
  className,
  ...props
}: TextareaHTMLAttributes<HTMLTextAreaElement> & {
  /**
   * The box itself.
   *
   * A named prop rather than a forwarded `ref`: a slash command *writes into*
   * this box rather than opening anything, and clicking the menu row moves
   * focus to the row — so the composer that chose the command needs the
   * element back to put the caret where the next character goes.
   */
  textareaRef?: Ref<HTMLTextAreaElement>;
}) {
  return (
    <textarea
      {...props}
      ref={textareaRef}
      className={`${className ?? ''} [@media(pointer:coarse)]:text-base`}
      onKeyDown={(event) => {
        // A caller's handler runs first and has the last word: the command menu
        // consumes the keys it owns — including the Enter that would otherwise
        // submit the form — and says so by preventing the default.
        onKeyDown?.(event);
        if (event.defaultPrevented) return;
        if (!isComposerSubmit(event)) return;
        event.preventDefault();
        event.currentTarget.form?.requestSubmit();
      }}
    />
  );
}
export function ComposerSendButton({
  label,
  title,
  busy,
  disabled,
}: {
  label: string;
  /** Its tooltip, which describes the button when it says more than `label`. */
  title: string;
  busy: boolean;
  disabled: boolean;
}) {
  return (
    <Tooltip content={title}>
      <button
        type="submit"
        disabled={disabled}
        className="ui-icon-button ui-button-primary ml-auto rounded-xl"
        aria-busy={busy || undefined}
        aria-label={label}
      >
        {busy ? (
          <span
            aria-hidden="true"
            className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-accent-foreground/40 border-t-accent-foreground motion-reduce:animate-none"
          />
        ) : (
          <svg
            aria-hidden="true"
            className="h-4 w-4"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={2}
          >
            <path strokeLinecap="round" strokeLinejoin="round" d="M12 19V5m0 0-6 6m6-6 6 6" />
          </svg>
        )}
      </button>
    </Tooltip>
  );
}

/** A send's key, drawn small beside its name. */
function KeyHint({ keys }: { keys: string }) {
  return (
    // A touch screen has no Enter key, and a narrow composer gives the hint
    // way first (`ui-composer-controls`).
    <span
      aria-hidden="true"
      data-composer-optional
      className="font-mono text-[12px] opacity-70 [@media(pointer:coarse)]:hidden"
    >
      {keys}
    </span>
  );
}

/** Visible send modes; the parent offers steering only when this draft can use it. */
export function ComposerMessageActions({
  label,
  title,
  busy,
  disabled,
  steerLabel,
  steerTitle,
  onSteer,
  labelled = false,
}: {
  label: string;
  /** The send button's tooltip, which describes it. */
  title: string;
  busy: boolean;
  disabled: boolean;
  steerLabel?: string;
  /** What steering does, in a tooltip that describes the button. */
  steerTitle?: string;
  onSteer?: () => void;
  /**
   * Name both sends with their keys, as during a run, when Enter queues and
   * the chord steers: the choice is visible before the reader makes it.
   */
  labelled?: boolean;
}) {
  const apple = useApplePlatform();
  const buttons = useRef<HTMLDivElement>(null);
  const steers = Boolean(onSteer && steerLabel);
  // What changes the buttons' number or width; a round button's spinner does not.
  const drawn = [label, labelled, steers, labelled && busy].join();
  return (
    <div className="relative ml-auto shrink-0">
      <div ref={buttons} className="flex items-center gap-1.5">
        {onSteer && steerLabel ? (
          <Tooltip content={steerTitle ?? steerLabel}>
            <button
              type="button"
              onClick={onSteer}
              disabled={disabled || busy}
              aria-keyshortcuts={chordAriaLabel('Enter', apple)}
              className="ui-button ui-button-secondary min-h-8 rounded-full border-border px-3 py-1 text-xs [@media(pointer:coarse)]:min-h-11"
            >
              {steerLabel}
              {labelled ? <KeyHint keys={apple ? '⌘⏎' : 'Ctrl ⏎'} /> : null}
            </button>
          </Tooltip>
        ) : null}
        {/* A round arrow, or its name and key while a run is live; its name is
          the action it takes (Send or Queue). */}
        <Tooltip content={title}>
          <button
            type="submit"
            disabled={disabled || busy}
            aria-label={label}
            aria-busy={busy || undefined}
            className={`ui-focus-ring ui-press ui-button-primary inline-flex h-8 shrink-0 items-center justify-center rounded-full disabled:cursor-not-allowed [@media(pointer:coarse)]:h-11 ${
              labelled ? 'gap-1.5 px-3 text-xs font-medium' : 'w-8 [@media(pointer:coarse)]:w-11'
            }`}
          >
            {labelled && !busy ? (
              <>
                <span aria-hidden="true">{label}</span>
                <KeyHint keys="⏎" />
              </>
            ) : busy ? (
              <span
                aria-hidden="true"
                className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-accent-foreground/40 border-t-accent-foreground motion-reduce:animate-none"
              />
            ) : (
              <svg
                aria-hidden="true"
                className="h-4 w-4"
                fill="none"
                viewBox="0 0 24 24"
                stroke="currentColor"
                strokeWidth={2}
              >
                <path strokeLinecap="round" strokeLinejoin="round" d="M12 19V5m0 0-6 6m6-6 6 6" />
              </svg>
            )}
          </button>
        </Tooltip>
      </div>
      {/* One slot for both sets: they end at the same edge, and one fades into
          the other as a run starts and ends. */}
      <SwapFade on={drawn} target={buttons} align="end" />
    </div>
  );
}
