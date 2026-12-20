// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { RunSetting, RunSettings, type RunSettingsFocus } from './RunSettings';

afterEach(cleanup);

function Settings({ focus, modelDisabled }: { focus: RunSettingsFocus; modelDisabled: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <RunSettings open={open} onOpenChange={setOpen} focus={focus} summary={['Codex', '', '']}>
      <RunSetting name="agent" label="Agent">
        <button type="button">Codex</button>
      </RunSetting>
      <RunSetting name="model" label="Model">
        <button type="button" disabled={modelDisabled}>
          Choose a model
        </button>
      </RunSetting>
    </RunSettings>
  );
}

function openPanel() {
  fireEvent.click(screen.getByRole('button', { name: 'Agent, model and reasoning' }));
  return screen.getByRole('dialog', { name: 'Agent, model and reasoning' });
}

describe('RunSettings focus on open', () => {
  it('puts focus on the Model control when asked to', () => {
    render(<Settings focus="model" modelDisabled={false} />);
    openPanel();
    expect(screen.getByRole('button', { name: 'Choose a model' })).toHaveFocus();
  });

  // A disabled control cannot take focus; leaving it outside would let the
  // next focus event close the panel the owner was sent to.
  it('falls back to the first control when the Model control is disabled', () => {
    render(<Settings focus="model" modelDisabled />);
    const panel = openPanel();
    expect(screen.getByRole('button', { name: 'Codex' })).toHaveFocus();
    expect(panel).toBeInTheDocument();
  });
});
