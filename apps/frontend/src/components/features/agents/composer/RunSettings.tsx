'use client';

import { useEffect, useId, useLayoutEffect, useRef, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { MENU_POSITIONED, MENU_SURFACE } from '@/components/ui/menuStyles';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import type { AgentConfigApi, ModelEffortOfferApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { USABLE_HEIGHT, useComposerPlacement } from './composerFrame';
import { TOOLBAR_CONTROL } from './composerMenuStyles';
import { ToolbarChevron } from './ToolbarChevron';
import { AUTO_EFFORT, effortLabel, type useOfferedEffort } from './effort';
import { NEW_MODELS_SECTION } from './NewModelsSection';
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

/** Wide enough for the agents' names beside a model's id, its tag and its figures. */
const PANEL_PLACEMENT = { width: 520, maxHeight: 480 } as const;

/** The room the models are owed where the agents are a row over them. */
const MODELS_ROOM = 180;
/** The reasoning row's height, and the agents' row's where they are one. */
const ROW_HEIGHT = 48;

/**
 * The room the panel asks for under the composer. Beside the agents, the
 * models need no more than any composer popover (`USABLE_HEIGHT`): the
 * reasoning row and a few models, the rest scrolling, so in a laptop's window
 * the panel stays under the box when a notice or a plan's text makes the box
 * taller. Where the agents are a row over the models (`RunSettingColumns`),
 * it asks for the models' room and both rows'. With less on both sides of the
 * composer, as in a phone's short window, the panel opens against the chip,
 * over the composer, where it has the room.
 */
function roomNeeded(): number {
  const stacked =
    typeof window.matchMedia === 'function' && !window.matchMedia('(min-width: 640px)').matches;
  return stacked ? MODELS_ROOM + ROW_HEIGHT * 2 : USABLE_HEIGHT;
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
 * The chip opens one panel, a non-modal dialog drawn only while open and
 * placed like every composer popover (`useComposerPlacement`), with room for
 * a few models (`roomNeeded`). It reads as two lists side by side and one row
 * under them: the agents on the left, a row each; the models on the right, a
 * list to search with any new models on offer under it; and the reasoning
 * level as segments along the bottom. Each list scrolls on its own in a short
 * window, and the reasoning row stays in view. On a phone the agents are one
 * row over the models, scrolling sideways, so a model's line of figures keeps
 * the panel's width. Nothing in it opens a menu of its own, so changing the model is
 * two clicks, the chip and the model, and a choice leaves the panel open for
 * the next. The model list, or its search field once it has one, takes
 * focus; the arrow keys move in the list. Escape, or a press or focus
 * elsewhere, closes it; Escape gives focus back to the chip.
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
  const style = useAnchoredPopover(
    open,
    chip,
    panel,
    useComposerPlacement({ ...PANEL_PLACEMENT, preferredHeight: open ? roomNeeded() : undefined }),
  );
  const placed = style.visibility !== 'hidden';

  useLayoutEffect(() => {
    // A hidden panel cannot take focus, so wait until it is placed.
    if (!open || !placed) return;
    initialFocus(panel.current)?.focus();
    // The chosen agent may be past the end of its list in a short panel.
    const chosen = panel.current
      ?.querySelector('[data-run-setting="agent"] input:checked')
      ?.closest('label');
    if (typeof chosen?.scrollIntoView === 'function') {
      chosen.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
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
        className={`ui-focus-ring inline-flex min-w-0 max-w-max grow basis-48 items-center text-foreground transition-colors hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11 ${TOOLBAR_CONTROL} ${
          open ? 'bg-surface-hover' : ''
        }`}
      >
        {/* The whole sentence describes the chip; what is drawn leaves Auto out. */}
        <span id={`${id}-value`} className="sr-only">
          {shown}
        </span>
        <span aria-hidden className="min-w-0 truncate font-medium">
          {agent}
          {model ? <span className="ml-[7px] font-normal text-secondary">{model}</span> : null}
          {level && !quiet ? <span className="font-normal text-secondary"> · {level}</span> : null}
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
        <ToolbarChevron open={open} />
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
          className={`${MENU_SURFACE} ${MENU_POSITIONED} outline-none`}
        >
          {children}
        </div>
      ) : null}
    </>
  );
}

/**
 * The way to the new models from the top of the models' column, while any are
 * unseen: it says how many, as the chip's dot does, and gives the first one's
 * Add focus, which brings their section into view under the models.
 */
export function NewModelsJump({ unseen }: { unseen: number }) {
  const t = useT();
  if (!unseen) return null;
  return (
    <button
      type="button"
      onClick={(event) =>
        event.currentTarget
          .closest('[data-run-setting]')
          ?.querySelector<HTMLElement>(`[${NEW_MODELS_SECTION}] [data-focus]`)
          ?.focus()
      }
      className="mx-3.5 mb-0.5 mt-2 min-w-0 shrink-0 self-end truncate rounded text-[12px] leading-4 ui-link focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus [@media(pointer:coarse)]:py-2"
    >
      {t(`composer.newModels.${unseen === 1 ? 'one' : 'other'}`, { count: unseen })}
    </button>
  );
}

/**
 * The agents and the models side by side, in the height the panel has left
 * over the reasoning row. Below the `sm` width the agents are a row over the
 * models instead: a column of them would leave a model's line of figures too
 * little width to stay on one line.
 */
export function RunSettingColumns({ children }: { children: ReactNode }) {
  return <div className="flex min-h-0 min-w-0 flex-1 flex-col sm:flex-row">{children}</div>;
}

/**
 * One part of the panel. The agents and the models are a column each
 * (`RunSettingColumns`), which scrolls on its own, and take no label: an
 * agent's name and a model's id say what they are, each control names itself
 * for assistive technology, and the room goes to the models. The reasoning
 * level is a row under both, its name beside its segments.
 */
export function RunSetting({
  name,
  label,
  lead,
  children,
}: {
  name: 'agent' | 'model' | 'reasoning';
  /** Shown beside the reasoning row's segments. */
  label?: string;
  /** Over the models, such as the way to the new ones. */
  lead?: ReactNode;
  children: ReactNode;
}) {
  if (name === 'reasoning') {
    return (
      <div
        data-run-setting={name}
        className="flex min-w-0 shrink-0 items-start gap-2 border-t border-border px-1.5 py-1.5"
      >
        <span
          aria-hidden
          className="shrink-0 truncate px-2 py-1.5 text-xs font-medium leading-4 text-secondary"
        >
          {label}
        </span>
        <div className="flex min-w-0 flex-1 flex-col gap-1">{children}</div>
      </div>
    );
  }
  if (name === 'agent') {
    return (
      <div
        data-run-setting={name}
        className="min-w-0 shrink-0 overflow-auto overscroll-contain border-b border-border p-1.5 sm:w-44 sm:border-b-0 sm:border-r"
      >
        {children}
      </div>
    );
  }
  return (
    <div data-run-setting={name} className="flex min-h-0 min-w-0 flex-1 flex-col">
      {lead}
      {children}
    </div>
  );
}

/**
 * The new task's chip and panel: the agent, the model, and the reasoning
 * level while the model offers one, with the new models on offer at the top
 * of the model list. While the agent runs on the owner's own plan, the plan's badge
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
        <RunSettingColumns>
          <RunSetting name="agent">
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
              layout="list"
              onChange={modes.chooseAgent}
            />
          </RunSetting>
          <RunSetting name="model" lead={<NewModelsJump unseen={newModels.unseen} />}>
            <ModelChoices picker={picker} newModels={newModels} />
          </RunSetting>
        </RunSettingColumns>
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
