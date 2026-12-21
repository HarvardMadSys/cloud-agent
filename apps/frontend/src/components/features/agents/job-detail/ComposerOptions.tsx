'use client';

import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react';
import { useT } from '@/components/providers';
import { useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { MENU_POSITIONED } from '@/components/ui/menuStyles';
import { Tooltip, type TooltipSide } from '@/components/ui/Tooltip';
import { iconButtonSize } from '../composer/composerMenuStyles';

/**
 * Secondary prompt controls (rewrite, clarification) behind one toolbar
 * button, so the toolbar keeps to attach, model and send.
 *
 * The panel stays mounted while closed: what it holds — a rewrite in
 * flight, its questions, the clarification choice — must survive a toggle.
 * It also stays open while that work is `active`, so its questions and
 * progress are never hidden.
 */
export function useComposerOptions(active: boolean) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const [chosen, setChosen] = useState(false);
  // A press elsewhere puts the panel away and leaves focus where it went.
  const dismiss = useCallback(() => setChosen(false), []);
  return {
    id,
    trigger,
    open: chosen || active,
    forced: active,
    toggle: () => setChosen((open) => !open),
    close: () => {
      if (active) return;
      setChosen(false);
      trigger.current?.focus();
    },
    dismiss,
  };
}

type ComposerOptions = ReturnType<typeof useComposerOptions>;

export function ComposerOptionsButton({
  options,
  tooltipSide,
  toolbar,
}: {
  options: ComposerOptions;
  tooltipSide?: TooltipSide;
  /** In the new task's toolbar, at its controls' height. */
  toolbar?: boolean;
}) {
  const t = useT();
  return (
    <Tooltip content={t('composer.options')} side={tooltipSide}>
      <button
        ref={options.trigger}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={options.open}
        aria-controls={options.id}
        aria-label={t('composer.options')}
        // Active work keeps the panel open; the button says so rather than
        // appearing to do nothing.
        disabled={options.forced}
        onClick={options.toggle}
        // Opening leaves focus here, outside the panel that closes on Escape.
        // Claim the key here too: on a task page an unclaimed Escape stops the
        // run, so the press meant to put the options away cancelled the turn.
        onKeyDown={(event) => {
          if (event.key !== 'Escape' || event.defaultPrevented || !options.open) return;
          event.preventDefault();
          options.close();
        }}
        className={`ui-focus-ring inline-flex shrink-0 items-center justify-center transition-colors disabled:cursor-default ${iconButtonSize(toolbar)} ${
          options.open
            ? 'bg-surface-hover text-foreground'
            : 'text-muted hover:bg-surface-hover hover:text-foreground'
        }`}
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 20 20"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.5}
          className="h-[17px] w-[17px]"
        >
          <path strokeLinecap="round" d="M3.5 6h7m4 0h2M3.5 14h2m4 0h7M12.5 4v4M7.5 12v4" />
        </svg>
      </button>
    </Tooltip>
  );
}

/**
 * The panel, a non-modal popover under or over its button. It opens beside
 * the composer box (`keepClear`) rather than over it, so the draft stays in
 * view next to an improved prompt, and the page under it does not move.
 * Rendered right after its button, so Tab goes from the button into it.
 */
export function ComposerOptionsPanel({
  options,
  keepClear,
  children,
}: {
  options: ComposerOptions;
  /** The composer box the button sits in. */
  keepClear?: RefObject<HTMLElement | null>;
  children: ReactNode;
}) {
  const t = useT();
  const panel = useRef<HTMLDivElement>(null);
  const style = useAnchoredPopover(options.open, options.trigger, panel, {
    gap: 8,
    width: 384,
    maxHeight: 440,
    keepClear,
  });
  const { open, forced, trigger, dismiss } = options;

  useEffect(() => {
    // Work in progress keeps it open; otherwise a press outside puts it away.
    if (!open || forced) return;
    function onPointerDown(event: PointerEvent) {
      const target = event.target as Node;
      if (panel.current?.contains(target) || trigger.current?.contains(target)) return;
      dismiss();
    }
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [open, forced, trigger, dismiss]);

  return (
    <div
      ref={panel}
      id={options.id}
      role="dialog"
      aria-label={t('composer.options')}
      hidden={!open}
      style={style}
      // Nested handlers (a rewrite's own questions) claim Escape first.
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || event.defaultPrevented) return;
        event.preventDefault();
        options.close();
      }}
      // Block, not flex, so `hidden` hides it.
      className={`${MENU_POSITIONED} overflow-y-auto overscroll-contain rounded-xl border border-border bg-surface-raised py-2 text-foreground shadow-card`}
    >
      {children}
    </div>
  );
}
