import { fireEvent, screen } from '@testing-library/react';

/** The controls the new task's chip holds, by their names. */
const BEHIND_CHIP = ['Agent', 'Model', 'Reasoning'];

/** The new task's chip that holds the agent, model and reasoning level. */
export function runSettingsChip(): HTMLElement {
  return screen.getByRole('button', { name: 'Agent, model and reasoning' });
}

/**
 * A composer control by its name, reached as a person reaches it: the agent,
 * model and reasoning controls open the chip's panel first when it is closed.
 * A choice inside leaves the panel open.
 */
export function composerControl(label: string): HTMLElement {
  if (BEHIND_CHIP.includes(label)) {
    const chip = runSettingsChip();
    if (chip.getAttribute('aria-expanded') !== 'true') fireEvent.click(chip);
  }
  return screen.getByLabelText(label);
}
