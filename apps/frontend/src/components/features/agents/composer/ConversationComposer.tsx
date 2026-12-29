'use client';
import { Spinner } from '@/components/ui/Spinner';
import { useRef, type Ref, type TextareaHTMLAttributes } from 'react';
import { useApplePlatform } from '@/lib/keyboardShortcutPreferences';
import { SwapFade } from '@/components/ui/SwapFade';
import { Tooltip } from '@/components/ui/Tooltip';
import { chordAriaLabel } from '@/lib/keyboardShortcuts';
import { isComposerSubmit } from './composerKeys';
import { effortOverride } from '@/components/features/agents/models/effort';
import { modelOverride, type ModelChoice } from './modelSource';

/** The model, source, effort and skills a follow-up inherits; without a source it cannot run. */
export interface InheritedModel {
  model: string;
  modelConnectionId?: string | null;
  reasoningEffort?: string;
  skillIds?: number[];
}

/**
 * What differs from `parent`, the turn a message inherits from when a field is omitted: enough for
 * an idle-only action, which names the turn it follows. `effort` is `''` for Auto.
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
  textareaRef?: Ref<HTMLTextAreaElement>;
}) {
  return (
    <textarea
      {...props}
      ref={textareaRef}
      className={`${className ?? ''} [@media(pointer:coarse)]:text-base`}
      onKeyDown={(event) => {
        // A caller's handler runs first: the command menu consumes the keys it owns, Enter
        // included.
        onKeyDown?.(event);
        if (event.defaultPrevented) return;
        if (!isComposerSubmit(event)) return;
        event.preventDefault();
        event.currentTarget.form?.requestSubmit();
      }}
    />
  );
}
function SendMark({ busy }: { busy: boolean }) {
  return busy ? (
    <Spinner />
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
  );
}

export function ComposerSendButton({
  label,
  title,
  busy,
  disabled,
}: {
  label: string;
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
        <SendMark busy={busy} />
      </button>
    </Tooltip>
  );
}

function KeyHint({ keys }: { keys: string }) {
  return (
    // Enter breaks the line on a touch screen, and a narrow composer gives the hint way first.
    <span
      aria-hidden="true"
      data-composer-optional
      className="font-mono text-[12px] opacity-70 [@media(pointer:coarse)]:hidden"
    >
      {keys}
    </span>
  );
}

/** The send button, and a steer button while the parent passes `onSteer`. */
export function ComposerMessageActions({
  label,
  title,
  busy,
  disabled,
  steerLabel,
  steerTitle,
  onSteer,
  labelled,
}: {
  label: string;
  title: string;
  busy: boolean;
  disabled: boolean;
  steerLabel: string;
  steerTitle: string;
  onSteer?: () => void;
  /** Name both sends with their keys, as during a run, when Enter queues and the chord steers. */
  labelled: boolean;
}) {
  const apple = useApplePlatform();
  const buttons = useRef<HTMLDivElement>(null);
  // What changes the buttons' number or width; a round button's spinner does not.
  const drawn = [label, labelled, Boolean(onSteer), labelled && busy].join();
  return (
    <div className="relative ml-auto shrink-0">
      <div ref={buttons} className="flex items-center gap-1.5">
        {onSteer ? (
          <Tooltip content={steerTitle}>
            <button
              type="button"
              onClick={onSteer}
              disabled={disabled || busy}
              aria-keyshortcuts={chordAriaLabel('Enter', apple)}
              className="ui-button ui-button-secondary rounded-full border-border px-3 py-1 text-xs"
            >
              {steerLabel}
              {labelled ? <KeyHint keys={apple ? '⌘⏎' : 'Ctrl ⏎'} /> : null}
            </button>
          </Tooltip>
        ) : null}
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
            ) : (
              <SendMark busy={busy} />
            )}
          </button>
        </Tooltip>
      </div>
      {/* One slot for both sets, which end at the same edge, as a run starts and ends. */}
      <SwapFade on={drawn} target={buttons} align="end" />
    </div>
  );
}
