'use client';

import { useEffect, useId, useLayoutEffect, useRef, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { MENU_POSITIONED, MENU_SURFACE } from '@/components/ui/menuStyles';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import type { AgentConfigApi, ModelEffortOfferApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { TOOLBAR_CONTROL } from './composerMenuStyles';
import { AUTO_EFFORT, effortLabel, type useOfferedEffort } from './effort';
import { ModelChoices, ReasoningChoice } from './RunSettingsChoices';
import { SegmentedChoice } from './SegmentedChoice';
import { PlanBadge } from './SubscriptionMode';
import type { ComposerModes } from './useComposerMode';
import type { useComposerModel } from './useComposerModel';
import { useNewModels } from './useNewModels';

/**
 * What the chip says, in the order a run uses them: the agent, the model (or
 * that one is still to be chosen), and the reasoning level while the model
 * offers that control.
 */
export function runSettingsSummary(
  t: Translator,
  agent: { value: string; labels: Record<string, string> },
  model: { value: string; optionLabels: Record<string, string> },
  effort: { value: string; offer: ModelEffortOfferApi | null },
): string[] {
  return [
    agent.labels[agent.value] ?? agent.value,
    model.value
      ? (model.optionLabels[model.value] ?? model.value)
      : t('composer.chooseModelPlaceholder'),
    effort.offer ? effortLabel(effort.value || AUTO_EFFORT, t) : '',
  ];
}

/**
 * Where focus goes as the panel opens: the model list, where a choice is most
 * often made, or its search field once it has one, while it has a choice to
 * make; else the chosen agent.
 */
function initialFocus(panel: HTMLElement | null): HTMLElement | null | undefined {
  const models = panel?.querySelector<HTMLElement>('[data-run-setting="model"]');
  const search = models?.querySelector<HTMLElement>('[role="combobox"]');
  if (search) return search;
  const list = models?.querySelector<HTMLElement>('[role="listbox"]');
  if (list?.querySelector('[role="option"]:not([aria-disabled="true"])')) return list;
  return (
    panel?.querySelector<HTMLElement>('input[type="radio"]:checked') ??
    panel?.querySelector<HTMLElement>('button:not(:disabled), input, [tabindex="0"]')
  );
}

/**
 * The new task's agent, model and reasoning level behind one chip that reads
 * like a sentence ("Claude Code · glm-5.4 · Auto"). The defaults run a task
 * as they are, so the first screen shows what they are without asking for
 * three decisions. On screen the agent leads and the model follows it,
 * quieter; the level shows once it is the owner's choice, and Auto stays in
 * the description and the title. While new models are on offer and unseen, a
 * dot on the chip says so (`useNewModels`), and the chip's and the panel's
 * descriptions say how many, for a screen reader.
 *
 * The chip opens one panel, a non-modal dialog drawn only while open: the
 * agent as segments at the top, any new models on offer, the models as a
 * list to search, and the reasoning level as segments at the bottom. Nothing
 * in it opens a menu of its own, so changing the model is two clicks, the
 * chip and the model, and a choice leaves the panel open for the next. The
 * model list, or its search field once it has one, takes focus; the arrow
 * keys move in the list. Escape, or a press or focus elsewhere, closes it;
 * Escape gives focus back to the chip.
 */
export function RunSettings({
  open,
  onOpenChange,
  summary,
  unseen = 0,
  quiet = false,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** What the chip says: the agent, the model (or what to do about it), the level. */
  summary: string[];
  /** How many new models are on offer that the owner has not seen. */
  unseen?: number;
  /** The level is the default, Auto: said, but not shown on the chip. */
  quiet?: boolean;
  /** One `RunSetting` per control. */
  children: ReactNode;
}) {
  const t = useT();
  const id = useId();
  const chip = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const label = t('composer.runSettings');
  const [agent, model, level] = summary;
  const shown = summary.filter(Boolean).join(' · ');
  const style = useAnchoredPopover(open, chip, panel, {
    gap: 6,
    width: 360,
    maxWidth: 400,
    preferredHeight: 360,
    maxHeight: 520,
  });
  const placed = style.visibility !== 'hidden';

  useLayoutEffect(() => {
    // A hidden panel cannot take focus, so wait until it is placed.
    if (open && placed) initialFocus(panel.current)?.focus();
  }, [open, placed]);

  useTopLayerEscape(open, () => onOpenChange(false), chip);

  // A press or focus anywhere else puts the panel away, leaving focus where it went.
  useEffect(() => {
    if (!open) return;
    function dismiss(event: Event) {
      const target = event.target as Node;
      if (panel.current?.contains(target) || chip.current?.contains(target)) return;
      onOpenChange(false);
    }
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('focusin', dismiss);
    return () => {
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('focusin', dismiss);
    };
  }, [open, onOpenChange]);

  const fresh = unseen
    ? t(`composer.newModels.${unseen === 1 ? 'one' : 'other'}`, { count: unseen })
    : '';
  return (
    <>
      <button
        ref={chip}
        type="button"
        aria-label={label}
        aria-describedby={unseen ? `${id}-value ${id}-new` : `${id}-value`}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        title={[`${label}: ${shown}`, fresh].filter(Boolean).join(' · ')}
        onClick={() => onOpenChange(!open)}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowDown' || open) return;
          event.preventDefault();
          onOpenChange(true);
        }}
        // Wide enough at rest to read: in a narrow box it takes the next row
        // with Run before it is cut down to a few letters.
        className={`ui-focus-ring inline-flex min-w-0 max-w-max grow basis-48 items-center rounded-lg text-foreground transition-colors hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11 ${TOOLBAR_CONTROL} ${
          open ? 'bg-surface-hover' : ''
        }`}
      >
        {/* The whole sentence describes the chip; what is drawn leaves Auto out. */}
        <span id={`${id}-value`} className="sr-only">
          {shown}
        </span>
        <span aria-hidden className="min-w-0 truncate font-medium">
          {agent}
          {model ? <span className="ml-[7px] font-normal text-muted">{model}</span> : null}
          {level && !quiet ? <span className="font-normal text-muted"> · {level}</span> : null}
        </span>
        {unseen ? (
          <>
            <span
              aria-hidden
              data-new-models=""
              className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent"
            />
            <span id={`${id}-new`} className="sr-only">
              {fresh}
            </span>
          </>
        ) : null}
        <svg
          aria-hidden
          viewBox="0 0 20 20"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.6}
          className={`h-3 w-3 shrink-0 text-muted transition-transform ${open ? 'rotate-180' : ''}`}
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="m6 8 4 4 4-4" />
        </svg>
      </button>
      {open ? (
        <div
          ref={panel}
          id={id}
          role="dialog"
          aria-label={label}
          // Says, as focus enters, that new models wait at the top of the panel.
          aria-describedby={unseen ? `${id}-new` : undefined}
          // A press on text in the panel, such as a segment's label, focuses
          // the panel rather than the page behind it, which would close it.
          tabIndex={-1}
          style={style}
          className={`${MENU_SURFACE} ${MENU_POSITIONED} py-1.5 outline-none`}
        >
          {children}
        </div>
      ) : null}
    </>
  );
}

/**
 * One part of the panel. The agent and the reasoning level are a row each,
 * their name beside their segments, for the eye only: the control names
 * itself. The model list has no label of its own, since its search field and
 * source labels say what it holds; it takes the height left between the two
 * rows and scrolls inside it, so they stay in view.
 */
export function RunSetting({
  name,
  label,
  children,
}: {
  name: 'agent' | 'model' | 'reasoning';
  /** Shown beside a row; the model list takes none. */
  label?: string;
  children: ReactNode;
}) {
  if (!label) {
    return (
      <div
        data-run-setting={name}
        className="my-1 flex min-h-0 min-w-0 flex-1 flex-col border-y border-border px-1.5 py-1"
      >
        {children}
      </div>
    );
  }
  return (
    <div data-run-setting={name} className="flex min-w-0 shrink-0 items-start gap-2 px-1.5 py-1">
      <span
        aria-hidden
        className="w-[5.5rem] shrink-0 truncate px-1.5 py-2 text-xs font-medium leading-4 text-muted"
      >
        {label}
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-1">{children}</div>
    </div>
  );
}

/**
 * The new task's chip and panel: the agent, the model, and the reasoning
 * level while the model offers one, with the new models on offer under the
 * model list. While the agent runs on the owner's own plan, the plan's badge
 * stays beside the chip, where it says so at a glance and offers the way back
 * (`PlanBadge`); leaving opens the panel, which then shows the connection's
 * models.
 */
export function TaskRunSettings({
  open,
  onOpenChange,
  config,
  modes,
  model,
  effort,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  config: AgentConfigApi | null;
  modes: ComposerModes;
  model: Pick<ReturnType<typeof useComposerModel>, 'picker'>;
  effort: {
    value: string;
    choice: ReturnType<typeof useOfferedEffort>;
    connectionId: string | null;
  };
}) {
  const t = useT();
  const id = useId();
  const { picker } = model;
  const newModels = useNewModels(config, modes.mode === 'subscription');
  return (
    <>
      <RunSettings
        open={open}
        onOpenChange={onOpenChange}
        unseen={newModels.unseen}
        quiet={!effort.value || effort.value === AUTO_EFFORT}
        summary={runSettingsSummary(
          t,
          { value: modes.runtime, labels: modes.agentLabels },
          picker,
          { value: effort.value, offer: effort.choice.offer },
        )}
      >
        <RunSetting name="agent" label={t('composer.agent')}>
          <SegmentedChoice
            name={`${id}-agent`}
            label={t('composer.agent')}
            value={modes.runtime}
            options={modes.agents}
            optionLabels={modes.agentLabels}
            optionNotes={modes.agentNotes}
            // Choosing an agent can move the composer onto a plan or drop a
            // level, so passing one with the arrow keys must not choose it.
            manual
            onChange={modes.chooseAgent}
          />
        </RunSetting>
        <RunSetting name="model">
          <ModelChoices picker={picker} newModels={newModels} />
        </RunSetting>
        {effort.choice.offer ? (
          <RunSetting name="reasoning" label={t('composer.reasoning')}>
            <ReasoningChoice
              name={`${id}-reasoning`}
              value={effort.value}
              offer={effort.choice.offer}
              connectionId={effort.connectionId}
              dropped={effort.choice.dropped}
              onChange={effort.choice.choose}
            />
          </RunSetting>
        ) : null}
      </RunSettings>
      <PlanBadge config={config} modes={modes} onLeft={() => onOpenChange(true)} />
    </>
  );
}
