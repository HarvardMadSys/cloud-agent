// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { useState } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { DISMISSED_KEPT_MODELS } from '@/components/features/settings/newModels';
import {
  addConnectionModel,
  CHECK_LIMIT,
  listKeptModels,
  type KeptModelOffer,
  type ModelConnection,
} from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { agentConfig } from '@/test/connectionConfig';

import { RunSetting, RunSettings } from './RunSettings';
import { ModelChoices } from './RunSettingsChoices';
import { useNewModels } from './useNewModels';

// The new models in the new task's run settings: a dot on the chip while some
// are unseen, and in the panel, under the model list, each marked New with an
// Add that does what Settings → Models' Add does, what adding costs beside
// them, and a link to the same models in Settings. The calls are mocked; the
// rest, the error vocabulary included, is real.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listKeptModels: vi.fn(),
  addConnectionModel: vi.fn(),
}));

const OFFER: KeptModelOffer = {
  connection_id: 'mconn_1',
  connection_name: 'Example Inference',
  models: ['kept-b', 'kept-c', 'kept-d'],
  room: 14,
};

const saved = { id: 'mconn_1' } as ModelConnection;

/** The chip and its panel, with one model of the owner's in the list. */
function Composer({
  hidden = false,
  onChoose = () => undefined,
}: {
  hidden?: boolean;
  onChoose?: (model: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const config = agentConfig({ model_connections_enabled: true, kept_models: true });
  const newModels = useNewModels(config, hidden, open);
  return (
    <>
      <RunSettings
        open={open}
        onOpenChange={setOpen}
        unseen={newModels.unseen}
        summary={['Codex', 'own-model', '']}
      >
        <RunSetting name="model">
          <ModelChoices
            picker={{
              value: 'own-model',
              options: ['own-model'],
              optionLabels: {},
              onChange: onChoose,
            }}
            newModels={newModels}
          />
        </RunSetting>
      </RunSettings>
      <button type="button">Elsewhere</button>
    </>
  );
}

const chip = () => screen.getByRole('button', { name: 'Agent, model and reasoning' });

/** Whether the chip shows its dot, and says so. */
async function hasDot() {
  await act(async () => undefined);
  return /New models available$/.test(chip().getAttribute('title') ?? '');
}

/** Opens the panel from the chip, as a click does, and finds its new models. */
async function openPanel() {
  fireEvent.click(chip());
  const panel = screen.getByRole('dialog', { name: 'Agent, model and reasoning' });
  return { panel, section: await within(panel).findByRole('region', { name: 'New models' }) };
}

/** Press as a keyboard user would: it has focus, and it is clicked. */
function press(control: HTMLElement) {
  act(() => control.focus());
  fireEvent.click(control);
}

/** A request held open until the test answers it. */
function held<T>() {
  let answer!: (value: T) => void;
  let refuse!: (cause: unknown) => void;
  const promise = new Promise<T>((resolve, reject) => {
    answer = resolve;
    refuse = reject;
  });
  return {
    promise,
    answer: (value: T) => act(async () => answer(value)),
    refuse: (cause: unknown) => act(async () => refuse(cause)),
  };
}

const seen = () => JSON.parse(localStorage.getItem(DISMISSED_KEPT_MODELS) ?? '[]') as string[];

beforeEach(() => {
  localStorage.clear();
  vi.mocked(listKeptModels).mockReset().mockResolvedValue([OFFER]);
  vi.mocked(addConnectionModel).mockReset();
});
afterEach(cleanup);

describe('new models in the run settings', () => {
  it('put a dot on the chip, and in the panel each is marked New with an Add, what adding costs and the way to Settings', async () => {
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/New models available$/));
    expect(await hasDot()).toBe(true);
    // Nothing under the composer competes with the task box.
    expect(screen.queryByText(/new models? available/)).toBeNull();

    const { section } = await openPanel();
    const rows = within(section).getAllByRole('listitem');
    expect(rows.map((row) => row.textContent)).toEqual([
      'kept-bNewAdd',
      'kept-cNewAdd',
      'kept-dNewAdd',
    ]);
    for (const model of OFFER.models) {
      expect(within(section).getByRole('button', { name: `Add ${model}` })).toHaveTextContent(
        /^Add$/,
      );
    }
    // What adding costs, beside the buttons.
    expect(within(section).getByRole('group', { name: 'Example Inference' })).toHaveTextContent(
      'Adding one first checks it with this connection’s key, which uses one of your hourly checks; your provider may bill those few requests.',
    );
    // One connection: the section's own title says what these are.
    expect(section).not.toHaveTextContent('Also available on');
    expect(within(section).getByRole('link', { name: 'Open Settings → Models' })).toHaveAttribute(
      'href',
      '/settings/models#settings-new-models',
    );
    // They are below the models that run now, which keep focus.
    expect(screen.getByRole('listbox', { name: 'Model' })).toHaveFocus();
    expect(addConnectionModel).not.toHaveBeenCalled();
  });

  it('are seen once the panel opens: the dot goes, and the panel keeps them for this visit', async () => {
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/New models available$/));
    await openPanel();

    expect(seen()).toEqual(OFFER.models);
    expect(await hasDot()).toBe(false);
    expect(chip()).toHaveAccessibleDescription('Codex · own-model');

    fireEvent.keyDown(screen.getByRole('listbox', { name: 'Model' }), { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    const { section } = await openPanel();
    expect(within(section).getAllByRole('listitem')).toHaveLength(3);
  });

  it('leave out the models seen in this browser before, and show no dot when all were', async () => {
    localStorage.setItem(DISMISSED_KEPT_MODELS, JSON.stringify(['kept-c']));
    const first = render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/New models available$/));
    const { section } = await openPanel();
    expect(within(section).getByRole('button', { name: 'Add kept-b' })).toBeInTheDocument();
    expect(within(section).getByRole('button', { name: 'Add kept-d' })).toBeInTheDocument();
    expect(within(section).queryByRole('button', { name: 'Add kept-c' })).toBeNull();
    first.unmount();

    // A later visit: every model has been seen.
    render(<Composer />);
    await waitFor(() => expect(listKeptModels).toHaveBeenCalledTimes(2));
    expect(await hasDot()).toBe(false);
    fireEvent.click(chip());
    expect(screen.queryByRole('region', { name: 'New models' })).toBeNull();
  });

  it('read nothing, and show no dot, while the agent runs on its owner’s own plan', async () => {
    render(<Composer hidden />);
    expect(await hasDot()).toBe(false);
    expect(listKeptModels).not.toHaveBeenCalled();
  });

  it('keep their own keys: Enter on an Add is the Add’s, not a pick in the list above', async () => {
    const onChoose = vi.fn();
    render(<Composer onChoose={onChoose} />);
    const { section } = await openPanel();
    const add = within(section).getByRole('button', { name: 'Add kept-b' });
    act(() => add.focus());
    // Not prevented, so the browser presses the button as it would anywhere.
    for (const key of ['Enter', ' ', 'ArrowDown', 'k']) {
      expect(fireEvent.keyDown(add, { key })).toBe(true);
    }
    const link = within(section).getByRole('link', { name: 'Open Settings → Models' });
    expect(fireEvent.keyDown(link, { key: 'Enter' })).toBe(true);
    expect(onChoose).not.toHaveBeenCalled();
    expect(add).toHaveFocus();
  });

  it('are added as Settings → Models adds them, focus staying while one is checked and then moving to the next', async () => {
    const adding = held<ModelConnection>();
    vi.mocked(addConnectionModel).mockReturnValueOnce(adding.promise);
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/New models available$/));
    const { section } = await openPanel();
    // Read again once the connection changes: the provider no longer offers it.
    vi.mocked(listKeptModels).mockResolvedValue([
      { ...OFFER, models: ['kept-c', 'kept-d'], room: 13 },
    ]);

    press(within(section).getByRole('button', { name: 'Add kept-b' }));

    expect(addConnectionModel).toHaveBeenCalledWith('mconn_1', 'kept-b');
    expect(within(section).getByRole('status')).toHaveTextContent('Checking kept-b with your key.');
    const busy = within(section).getByRole('button', { name: 'Adding kept-b…' });
    expect(busy).toHaveTextContent(/^Adding…$/);
    expect(busy).toHaveAttribute('aria-disabled', 'true');
    expect(busy).toHaveFocus();
    // Another press waits for this one.
    fireEvent.click(within(section).getByRole('button', { name: 'Add kept-c' }));
    expect(addConnectionModel).toHaveBeenCalledTimes(1);

    await adding.answer(saved);

    expect(within(section).queryByRole('button', { name: /kept-b/ })).toBeNull();
    expect(within(section).getByRole('button', { name: 'Add kept-c' })).toHaveFocus();
    // The composer reads the owner's connections again, and the panel stays open.
    await waitFor(() => expect(listKeptModels).toHaveBeenCalledTimes(2));
    expect(within(section).getByRole('button', { name: 'Add kept-c' })).toHaveFocus();
    expect(chip()).toHaveAttribute('aria-expanded', 'true');
  });

  it('give focus back to the model list once the last is added and the section goes', async () => {
    vi.mocked(listKeptModels).mockResolvedValue([{ ...OFFER, models: ['kept-b'] }]);
    vi.mocked(addConnectionModel).mockResolvedValue(saved);
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/New models available$/));
    const { section } = await openPanel();

    press(within(section).getByRole('button', { name: 'Add kept-b' }));

    await waitFor(() => expect(screen.queryByRole('region', { name: 'New models' })).toBeNull());
    expect(screen.getByRole('listbox', { name: 'Model' })).toHaveFocus();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('say why a model was not added, and still offer it', async () => {
    const adding = held<ModelConnection>();
    vi.mocked(addConnectionModel).mockReturnValueOnce(adding.promise);
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/New models available$/));
    const { section } = await openPanel();

    press(within(section).getByRole('button', { name: 'Add kept-b' }));
    await adding.refuse(new APIError(CHECK_LIMIT, 'Too many checks.', 429));

    expect(within(section).getByRole('alert')).toHaveTextContent(
      'Too many verifications in the last hour. Nothing was added; try again later.',
    );
    expect(within(section).getByRole('button', { name: 'Add kept-b' })).toHaveFocus();
  });

  it('name each connection when several offer models, and stay offered to the other after one adds it', async () => {
    vi.mocked(listKeptModels).mockResolvedValue([
      { ...OFFER, models: ['kept-b', 'kept-c'] },
      {
        ...OFFER,
        connection_id: 'mconn_2',
        connection_name: 'Second Inference',
        models: ['kept-b'],
      },
    ]);
    vi.mocked(addConnectionModel).mockResolvedValue(saved);
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/New models available$/));
    const { section } = await openPanel();

    const second = within(section).getByRole('group', { name: 'Second Inference' });
    expect(second).toHaveTextContent(/^Second Inference/);
    expect(within(section).getByRole('group', { name: 'Example Inference' })).toBeInTheDocument();

    press(within(second).getByRole('button', { name: 'Add kept-b' }));

    await waitFor(() => expect(addConnectionModel).toHaveBeenCalledWith('mconn_2', 'kept-b'));
    // Added to the second only: still offered for the first.
    await waitFor(() =>
      expect(within(section).queryByRole('group', { name: 'Second Inference' })).toBeNull(),
    );
    expect(
      within(within(section).getByRole('group', { name: 'Example Inference' })).getByRole(
        'button',
        { name: 'Add kept-b' },
      ),
    ).toBeInTheDocument();
  });

  it('cannot be added to a connection that lists all it can', async () => {
    vi.mocked(listKeptModels).mockResolvedValue([{ ...OFFER, room: 0 }]);
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/New models available$/));
    const { section } = await openPanel();

    expect(section).toHaveTextContent(
      'This connection lists as many models as it can. Remove one to add another.',
    );
    expect(within(section).getByRole('button', { name: 'Add kept-b' })).toBeDisabled();
  });
});
