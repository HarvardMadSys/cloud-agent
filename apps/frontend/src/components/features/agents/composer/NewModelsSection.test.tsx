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

import { NewModelsJump, RunSetting, RunSettings } from './RunSettings';
import { ModelChoices } from './RunSettingsChoices';
import { useNewModels } from './useNewModels';

// The new models in the new task's run settings: a dot on the chip while some
// are unseen, and in the panel, above the model list, each marked New with an
// Add that does what Settings → Models' Add does, what adding costs under
// them, and a link to the same models in Settings. A model is seen once its
// row has been in view, its Add had focus, or it was added. The calls and
// IntersectionObserver are faked; the rest, the error vocabulary included, is
// real.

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
  const newModels = useNewModels(config, hidden);
  return (
    <>
      <RunSettings
        open={open}
        onOpenChange={setOpen}
        unseen={newModels.unseen}
        summary={['Codex', 'own-model', '']}
      >
        <RunSetting name="model" lead={<NewModelsJump unseen={newModels.unseen} />}>
          <ModelChoices
            agent="codex"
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
  return /new models? available$/.test(chip().getAttribute('title') ?? '');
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

/** IntersectionObserver as the browser gives it, driven by the test. */
const observers: { callback: IntersectionObserverCallback; targets: Element[] }[] = [];
class FakeIntersectionObserver {
  private record: (typeof observers)[number];
  constructor(callback: IntersectionObserverCallback) {
    this.record = { callback, targets: [] };
    observers.push(this.record);
  }
  observe(target: Element) {
    this.record.targets.push(target);
  }
  disconnect() {
    observers.splice(observers.indexOf(this.record), 1);
  }
  unobserve() {}
  takeRecords() {
    return [];
  }
}

/** Scroll a model's row that far into view (1 is whole). */
function inView(model: string, ratio = 1) {
  const add = screen.getByRole('button', { name: `Add ${model}` });
  act(() => {
    for (const { callback, targets } of [...observers]) {
      if (!targets.includes(add)) continue;
      const entry = { target: add, isIntersecting: ratio > 0, intersectionRatio: ratio };
      callback([entry as unknown as IntersectionObserverEntry], {} as IntersectionObserver);
    }
  });
}

beforeEach(() => {
  observers.length = 0;
  vi.stubGlobal('IntersectionObserver', FakeIntersectionObserver);
  localStorage.clear();
  vi.mocked(listKeptModels).mockReset().mockResolvedValue([OFFER]);
  vi.mocked(addConnectionModel).mockReset();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('new models in the run settings', () => {
  it('put a dot on the chip, and in the panel each is marked New with an Add, what adding costs and the way to Settings', async () => {
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/new models? available$/));
    expect(await hasDot()).toBe(true);
    // Nothing under the composer competes with the task box: the count is
    // the chip's own, for a screen reader.
    expect(screen.getByText(/^\d new models available$/)).toHaveClass('sr-only');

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
    // Under the models, in the list's own scrolling area; the models keep
    // focus, and the panel tells a screen reader that new models wait in it.
    const list = screen.getByRole('listbox', { name: 'Model' });
    expect(section.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
    expect(section.parentElement).toBe(list.parentElement);
    expect(list).toHaveFocus();
    expect(screen.getByRole('dialog')).toHaveAccessibleDescription(/^\d new models available$/);
    expect(addConnectionModel).not.toHaveBeenCalled();
  });

  it('are one press away from the top of the models, which says how many wait, until they are seen', async () => {
    render(<Composer />);
    const { panel, section } = await openPanel();
    const jump = within(panel).getByRole('button', { name: '3 new models available' });
    // Before the list: the first thing in the models' column.
    const list = screen.getByRole('listbox', { name: 'Model' });
    expect(jump.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(jump);
    // The first Add has focus, which counts its model as seen.
    expect(within(section).getByRole('button', { name: 'Add kept-b' })).toHaveFocus();
    await waitFor(() =>
      expect(within(panel).getByRole('button', { name: '2 new models available' })).toBeVisible(),
    );
    for (const model of ['kept-c', 'kept-d']) {
      act(() =>
        within(section)
          .getByRole('button', { name: `Add ${model}` })
          .focus(),
      );
    }
    await waitFor(() =>
      expect(within(panel).queryByRole('button', { name: /new models? available$/ })).toBeNull(),
    );
    // The models stay on offer under the list.
    expect(within(section).getAllByRole('listitem')).toHaveLength(3);
  });

  it('are not seen by opening the panel alone: a panel closed before they were in view leaves them new', async () => {
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/new models? available$/));
    await openPanel();
    // Half a row's Add is not enough.
    inView('kept-b', 0.3);
    fireEvent.keyDown(screen.getByRole('listbox', { name: 'Model' }), { key: 'Escape' });

    expect(seen()).toEqual([]);
    expect(await hasDot()).toBe(true);
  });

  it('are seen row by row as each comes into view or its Add has focus, and the panel keeps them for this visit', async () => {
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/new models? available$/));
    const { section } = await openPanel();

    inView('kept-b');
    expect(seen()).toEqual(['kept-b']);
    expect(await hasDot()).toBe(true);
    // A keyboard or a screen reader reaching an Add sees its model.
    act(() => within(section).getByRole('button', { name: 'Add kept-c' }).focus());
    expect(seen()).toEqual(['kept-b', 'kept-c']);
    expect(await hasDot()).toBe(true);
    inView('kept-d');
    expect(seen()).toEqual(OFFER.models);
    expect(await hasDot()).toBe(false);
    expect(chip()).toHaveAccessibleDescription('Codex · own-model');
    expect(screen.getByRole('dialog')).not.toHaveAccessibleDescription();

    fireEvent.keyDown(screen.getByRole('listbox', { name: 'Model' }), { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    const reopened = await openPanel();
    expect(within(reopened.section).getAllByRole('listitem')).toHaveLength(3);
    expect(within(reopened.section).getAllByText('New')).toHaveLength(3);
  });

  it('count every listed row as seen where IntersectionObserver is missing', async () => {
    vi.stubGlobal('IntersectionObserver', undefined);
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/new models? available$/));
    await openPanel();
    expect(seen()).toEqual(OFFER.models);
    expect(await hasDot()).toBe(false);
  });

  it('leave out the models seen in this browser before, and show no dot when all were', async () => {
    localStorage.setItem(DISMISSED_KEPT_MODELS, JSON.stringify(['kept-c']));
    const first = render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/new models? available$/));
    const { section } = await openPanel();
    expect(within(section).getByRole('button', { name: 'Add kept-b' })).toBeInTheDocument();
    expect(within(section).getByRole('button', { name: 'Add kept-d' })).toBeInTheDocument();
    expect(within(section).queryByRole('button', { name: 'Add kept-c' })).toBeNull();
    inView('kept-b');
    inView('kept-d');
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
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/new models? available$/));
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
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/new models? available$/));
    const { section } = await openPanel();

    press(within(section).getByRole('button', { name: 'Add kept-b' }));

    await waitFor(() => expect(screen.queryByRole('region', { name: 'New models' })).toBeNull());
    expect(screen.getByRole('listbox', { name: 'Model' })).toHaveFocus();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('are seen once added, whether or not their row was in view', async () => {
    vi.mocked(addConnectionModel).mockResolvedValue(saved);
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/new models? available$/));
    const { section } = await openPanel();

    fireEvent.click(within(section).getByRole('button', { name: 'Add kept-d' }));

    await waitFor(() => expect(seen()).toEqual(['kept-d']));
    expect(await hasDot()).toBe(true);
  });

  it('say why a model was not added, and still offer it', async () => {
    const adding = held<ModelConnection>();
    vi.mocked(addConnectionModel).mockReturnValueOnce(adding.promise);
    render(<Composer />);
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/new models? available$/));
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
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/new models? available$/));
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
    await waitFor(() => expect(chip()).toHaveAccessibleDescription(/new models? available$/));
    const { section } = await openPanel();

    expect(section).toHaveTextContent(
      'This connection lists as many models as it can. Remove one to add another.',
    );
    expect(within(section).getByRole('button', { name: 'Add kept-b' })).toBeDisabled();
  });
});
