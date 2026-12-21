import { fireEvent, screen, within } from '@testing-library/react';

/** A control in the new task's run settings panel, by its name. */
type RunSettingName = 'Agent' | 'Model' | 'Reasoning';

/** The new task's chip that holds the agent, model and reasoning level. */
export function runSettingsChip(): HTMLElement {
  return screen.getByRole('button', { name: 'Agent, model and reasoning' });
}

/** The chip's panel, opened first when it is closed. */
export function runSettingsPanel(): HTMLElement {
  const chip = runSettingsChip();
  if (chip.getAttribute('aria-expanded') !== 'true') fireEvent.click(chip);
  return screen.getByRole('dialog', { name: 'Agent, model and reasoning' });
}

/**
 * A control in the panel by its name, reached as a person reaches it: the
 * chip opens the panel first when it is closed. The agent and the reasoning
 * level are radio groups, and the model is a list. A choice inside leaves
 * the panel open.
 */
export function composerControl(label: RunSettingName): HTMLElement {
  const role = label === 'Model' ? 'listbox' : 'radiogroup';
  return within(runSettingsPanel()).getByRole(role, { name: label });
}

/** The control's choices: the model's options, or the radio buttons of the others. */
export function composerChoices(label: RunSettingName): HTMLElement[] {
  return within(composerControl(label)).queryAllByRole(label === 'Model' ? 'option' : 'radio');
}

/** What each choice reads: an option's text, or a segment's label. */
export function choiceNames(label: RunSettingName): string[] {
  return composerChoices(label).map((choice) =>
    choice instanceof HTMLInputElement
      ? (choice.labels?.[0]?.querySelector('span')?.textContent ?? '')
      : (choice.textContent ?? ''),
  );
}

/** What the control holds: its selected option or its checked radio button, if any. */
export function chosen(label: RunSettingName): HTMLElement | null {
  return (
    composerChoices(label).find(
      (choice) =>
        choice.getAttribute('aria-selected') === 'true' ||
        (choice instanceof HTMLInputElement && choice.checked),
    ) ?? null
  );
}

/** Choose in the panel by the choice's name, as a click does. */
export function chooseIn(label: RunSettingName, name: string | RegExp) {
  const role = label === 'Model' ? 'option' : 'radio';
  fireEvent.click(within(composerControl(label)).getByRole(role, { name }));
}
