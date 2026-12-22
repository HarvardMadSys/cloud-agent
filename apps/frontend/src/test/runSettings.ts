import { fireEvent, screen, within } from '@testing-library/react';

type RunSettingName = 'Agent' | 'Model' | 'Reasoning';

export function runSettingsChip(): HTMLElement {
  return screen.getByRole('button', { name: 'Agent, model and reasoning' });
}

function runSettingsPanel(): HTMLElement {
  const chip = runSettingsChip();
  if (chip.getAttribute('aria-expanded') !== 'true') fireEvent.click(chip);
  return screen.getByRole('dialog', { name: 'Agent, model and reasoning' });
}

/** The agent and the reasoning level are radio groups, and the model is a list. */
export function composerControl(label: RunSettingName): HTMLElement {
  const role = label === 'Model' ? 'listbox' : 'radiogroup';
  return within(runSettingsPanel()).getByRole(role, { name: label });
}

export function composerChoices(label: RunSettingName): HTMLElement[] {
  return within(composerControl(label)).queryAllByRole(label === 'Model' ? 'option' : 'radio');
}

export function choiceNames(label: RunSettingName): string[] {
  return composerChoices(label).map((choice) =>
    choice instanceof HTMLInputElement
      ? (choice.labels?.[0]?.querySelector('span')?.textContent ?? '')
      : (choice.textContent ?? ''),
  );
}

export function chosen(label: RunSettingName): HTMLElement | null {
  return (
    composerChoices(label).find(
      (choice) =>
        choice.getAttribute('aria-selected') === 'true' ||
        (choice instanceof HTMLInputElement && choice.checked),
    ) ?? null
  );
}

export function chooseIn(label: RunSettingName, name: string | RegExp) {
  const role = label === 'Model' ? 'option' : 'radio';
  fireEvent.click(within(composerControl(label)).getByRole(role, { name }));
}
