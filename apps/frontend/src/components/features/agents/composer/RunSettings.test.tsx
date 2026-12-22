// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { useState } from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { RunSetting, RunSettingColumns, RunSettings } from './RunSettings';
import { PickerList } from './PickerList';
import { SegmentedChoice } from './SegmentedChoice';

afterEach(cleanup);

function Settings({ models, unseen = 0 }: { models: string[]; unseen?: number }) {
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
      <RunSettingColumns>
        <RunSetting name="agent">
          <SegmentedChoice
            name="agent"
            label="Agent"
            value={agent}
            options={['claude-code', 'codex', 'pi']}
            manual
            layout="list"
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
            focusNow={false}
          />
        </RunSetting>
      </RunSettingColumns>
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

  it('lists the agents a row each beside the models, each named by its control alone', () => {
    render(<Settings models={['glm-5.4']} />);
    const panel = openPanel();
    expect(screen.getByRole('radiogroup', { name: 'Agent' })).toBeInTheDocument();
    expect(screen.getAllByRole('radio').map((radio) => radio.getAttribute('value'))).toEqual([
      'claude-code',
      'codex',
      'pi',
    ]);
    // The agents come first, then the models, in one row of two columns.
    const [agent, model] = [...panel.querySelectorAll('[data-run-setting]')];
    expect(agent).toHaveAttribute('data-run-setting', 'agent');
    expect(model).toHaveAttribute('data-run-setting', 'model');
    expect(agent.parentElement).toBe(model.parentElement);
    // Neither column spends a line on its name: the room is the models'.
    expect(agent).not.toHaveTextContent('Agent');
    expect(model).not.toHaveTextContent('Model');
    // The chosen agent is checked for the eye too.
    const chosen = screen.getByRole('radio', { name: 'codex' }).closest('label')!;
    expect(chosen.querySelector('svg')).not.toBeNull();
    expect(panel.querySelectorAll('[data-run-setting="agent"] svg')).toHaveLength(1);
  });

  it('chooses an agent with one click in its list', () => {
    render(<Settings models={['glm-5.4']} />);
    openPanel();
    fireEvent.click(screen.getByRole('radio', { name: 'claude-code' }));
    expect(screen.getByRole('radio', { name: 'claude-code' })).toBeChecked();
    expect(chip()).toHaveAccessibleDescription('claude-code · Choose model');
  });

  it('opens a long model list on its search field, which alone carries the highlight', () => {
    const models = ['m-1', 'm-2', 'm-3', 'm-4', 'm-5', 'm-6', 'm-7', 'm-8'];
    render(<Settings models={models} />);
    openPanel();
    const search = screen.getByRole('combobox', { name: 'Search…' });
    const list = screen.getByRole('listbox', { name: 'Model' });
    expect(search).toHaveFocus();
    expect(search).toHaveAttribute('aria-activedescendant', screen.getAllByRole('option')[0].id);
    // The list takes no focus of its own while the field speaks for it.
    expect(list).not.toHaveAttribute('aria-activedescendant');
    expect(list).not.toHaveAttribute('tabindex');
    fireEvent.keyDown(search, { key: 'ArrowDown' });
    fireEvent.keyDown(search, { key: 'Enter' });
    expect(chip()).toHaveAccessibleDescription('codex · m-2');
  });

  it('moves between agents with the arrow keys without choosing, and chooses on Enter', () => {
    render(<Settings models={['glm-5.4']} />);
    openPanel();
    const codex = screen.getByRole('radio', { name: 'codex' });
    act(() => codex.focus());
    // Passing an agent does not choose it: choosing one can change more than the agent.
    expect(fireEvent.keyDown(codex, { key: 'ArrowDown' })).toBe(false);
    const pi = screen.getByRole('radio', { name: 'pi' });
    expect(pi).toHaveFocus();
    expect(fireEvent.keyDown(pi, { key: 'ArrowDown' })).toBe(false);
    expect(screen.getByRole('radio', { name: 'claude-code' })).toHaveFocus();
    expect(codex).toBeChecked();
    expect(chip()).toHaveAccessibleDescription('codex · Choose model');
    fireEvent.keyDown(screen.getByRole('radio', { name: 'claude-code' }), { key: 'Enter' });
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
    const { container, rerender } = render(<Settings models={['glm-5.4']} unseen={3} />);
    expect(chip()).toHaveAccessibleDescription('codex · Choose model 3 new models available');
    expect(chip()).toHaveAttribute('title', expect.stringMatching(/· 3 new models available$/));
    expect(container.querySelector('[data-new-models]')).not.toBeNull();
    // The panel says so too, as focus enters it.
    expect(openPanel()).toHaveAccessibleDescription('3 new models available');
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    rerender(<Settings models={['glm-5.4']} unseen={1} />);
    expect(chip()).toHaveAccessibleDescription('codex · Choose model 1 new model available');
    openPanel();
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    rerender(<Settings models={['glm-5.4']} />);
    expect(container.querySelector('[data-new-models]')).toBeNull();
    expect(chip()).toHaveAccessibleDescription('codex · Choose model');
  });

  // The chip draws the agent and the model; Auto, the default level, is for
  // the description and the title, and a chosen level is drawn after them.
  it('leaves Auto off the chip’s face and keeps it in its description', () => {
    const settings = (level: string, quiet: boolean) => (
      <RunSettings
        open={false}
        onOpenChange={() => {}}
        summary={['Codex', 'glm-5.4', level]}
        quiet={quiet}
      >
        {null}
      </RunSettings>
    );
    const { rerender } = render(settings('Auto', true));
    const face = () => chip().querySelector('[aria-hidden]:not(svg)');
    expect(chip()).toHaveAccessibleDescription('Codex · glm-5.4 · Auto');
    expect(chip()).toHaveAttribute('title', 'Agent, model and reasoning: Codex · glm-5.4 · Auto');
    expect(face()).toHaveTextContent(/^Codexglm-5\.4$/);
    rerender(settings('High', false));
    expect(chip()).toHaveAccessibleDescription('Codex · glm-5.4 · High');
    expect(face()).toHaveTextContent(/^Codexglm-5\.4 · High$/);
  });
});
