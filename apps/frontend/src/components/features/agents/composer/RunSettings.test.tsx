// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { RunSetting, RunSettings } from './RunSettings';
import { PickerList } from './PickerList';
import { SegmentedChoice } from './SegmentedChoice';

afterEach(cleanup);

function Settings({ models, unseen = false }: { models: string[]; unseen?: boolean }) {
  const [open, setOpen] = useState(false);
  const [agent, setAgent] = useState('codex');
  const [model, setModel] = useState('');
  return (
    <RunSettings
      open={open}
      onOpenChange={setOpen}
      unseen={unseen}
      summary={[agent, model || 'Choose model', '']}
    >
      <RunSetting name="agent" label="Agent">
        <SegmentedChoice
          name="agent"
          label="Agent"
          value={agent}
          options={['claude-code', 'codex']}
          onChange={setAgent}
        />
      </RunSetting>
      <RunSetting name="model">
        <PickerList
          id="models"
          label="Model"
          value={model}
          options={models}
          onChoose={setModel}
          focus="list"
          focusNow={false}
        />
      </RunSetting>
    </RunSettings>
  );
}

function chip() {
  return screen.getByRole('button', { name: 'Agent, model and reasoning' });
}

function openPanel() {
  fireEvent.click(chip());
  return screen.getByRole('dialog', { name: 'Agent, model and reasoning' });
}

describe('RunSettings', () => {
  it('opens on the model list, where a model is chosen with one more click', () => {
    render(<Settings models={['glm-5.4', 'kimi-k3']} />);
    const panel = openPanel();
    expect(screen.getByRole('listbox', { name: 'Model' })).toHaveFocus();
    // Nothing in the panel opens a menu of its own.
    expect(panel.querySelector('[aria-haspopup]')).toBeNull();
    fireEvent.click(screen.getByRole('option', { name: 'kimi-k3' }));
    expect(chip()).toHaveAccessibleDescription('codex · kimi-k3');
    // The panel stays open for the next choice.
    expect(screen.getByRole('option', { name: 'kimi-k3' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  // Leaving focus outside would let the next focus event close the panel
  // the owner was sent to.
  it('gives focus to the chosen agent when the model list has nothing to choose', () => {
    render(<Settings models={[]} />);
    const panel = openPanel();
    expect(screen.getByRole('radio', { name: 'codex' })).toHaveFocus();
    expect(panel).toBeInTheDocument();
  });

  it('chooses an agent with one click among its segments', () => {
    render(<Settings models={['glm-5.4']} />);
    openPanel();
    fireEvent.click(screen.getByRole('radio', { name: 'claude-code' }));
    expect(screen.getByRole('radio', { name: 'claude-code' })).toBeChecked();
    expect(chip()).toHaveAccessibleDescription('claude-code · Choose model');
  });

  it('closes on Escape and gives focus back to the chip', () => {
    render(<Settings models={['glm-5.4']} />);
    openPanel();
    fireEvent.keyDown(screen.getByRole('listbox', { name: 'Model' }), { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(chip()).toHaveFocus();
  });

  it('marks the chip with a dot that says new models are on offer', () => {
    const { container, rerender } = render(<Settings models={['glm-5.4']} unseen />);
    expect(chip()).toHaveAccessibleDescription('codex · Choose model New models available');
    expect(chip()).toHaveAttribute('title', expect.stringMatching(/· New models available$/));
    expect(container.querySelector('[data-new-models]')).not.toBeNull();
    rerender(<Settings models={['glm-5.4']} />);
    expect(container.querySelector('[data-new-models]')).toBeNull();
    expect(chip()).toHaveAccessibleDescription('codex · Choose model');
  });
});
