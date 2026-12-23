// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { StrictMode } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { loadDictionary } from '@/lib/i18n/translate';
import { LanguageMenu } from '@/test/locale';
import {
  openAgentTerminal,
  deleteAgentTerminal,
  listAgentTerminals,
  resizeAgentTerminal,
  streamAgentTerminal,
  writeAgentTerminalInput,
  type AgentTerminalListApi,
  type OpenedAgentTerminal,
} from '@/lib/api/agents';

import { TERMINAL_INPUT_LIMIT, terminal, terminalListing, openedTerminal } from '@/test/terminals';

import { TerminalWorkspace } from './TerminalWorkspace';
import { held, press } from '@/test/heldRequest';
import { resetXterm, xterm } from '@/test/xterm';

vi.mock('@xterm/xterm', () => import('@/test/xterm'));

vi.mock('@xterm/addon-fit', () => import('@/test/xterm'));

vi.mock('@/lib/api/agents', () => ({
  openAgentTerminal: vi.fn(),
  deleteAgentTerminal: vi.fn(),
  listAgentTerminals: vi.fn(),
  resizeAgentTerminal: vi.fn(),
  streamAgentTerminal: vi.fn(),
  writeAgentTerminalInput: vi.fn(),
}));

function rect(left: number, right: number): DOMRect {
  return {
    bottom: 20,
    height: 20,
    left,
    right,
    top: 0,
    width: right - left,
    x: left,
    y: 0,
    toJSON: () => ({}),
  } as DOMRect;
}

describe('TerminalWorkspace', () => {
  beforeEach(() => {
    resetXterm();
    vi.mocked(openAgentTerminal).mockReset();
    vi.mocked(deleteAgentTerminal).mockReset();
    vi.mocked(listAgentTerminals).mockReset();
    vi.mocked(resizeAgentTerminal).mockReset().mockResolvedValue();
    vi.mocked(writeAgentTerminalInput).mockReset().mockResolvedValue();
    vi.mocked(streamAgentTerminal)
      .mockReset()
      .mockImplementation(async (_job, _terminal, opts) => {
        opts.onAttached({ seq: 0 });
        opts.onOutput({ seq: 1, data: 'aGk=' });
      });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('resets the advertised session limit when switching workspaces', async () => {
    vi.mocked(listAgentTerminals)
      .mockResolvedValueOnce(terminalListing([terminal('term-1')], { max_sessions: 1 }))
      .mockResolvedValueOnce(terminalListing([terminal('term-2')]));
    const view = render(<TerminalWorkspace jobId="job-1" active />);
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    expect(screen.getByRole('button', { name: 'New terminal' })).toBeDisabled();
    view.rerender(<TerminalWorkspace jobId="job-2" active />);
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    await waitFor(() => expect(screen.getByRole('button', { name: 'New terminal' })).toBeEnabled());
  });

  it('creates, switches, splits, and kills real terminal sessions', async () => {
    const first = terminal('term-1');
    const second = terminal('term-2', 'bash');
    const third = terminal('term-3');
    const fourth = terminal('term-4');
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([]));
    vi.mocked(openAgentTerminal)
      .mockResolvedValueOnce(openedTerminal(first))
      .mockResolvedValueOnce(openedTerminal(second))
      .mockResolvedValueOnce(openedTerminal(third))
      .mockResolvedValueOnce(openedTerminal(fourth));
    vi.mocked(deleteAgentTerminal).mockResolvedValue();

    render(<TerminalWorkspace jobId="job-1" active />);
    const emptyNew = await screen.findByRole('button', { name: 'New terminal' });
    press(emptyNew);

    expect(
      await screen.findByRole('application', { name: 'Terminal 1 terminal' }),
    ).toBeInTheDocument();
    expect(screen.queryByText('pytest -q')).not.toBeInTheDocument();
    await waitFor(() => expect(xterm.instances).toHaveLength(1));
    expect(xterm.instances[0].focus).toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'New terminal' }));
    await waitFor(() => expect(openAgentTerminal).toHaveBeenCalledTimes(2));
    expect(screen.getByRole('application', { name: 'Terminal 2 terminal' })).toBeInTheDocument();
    const tablist = screen.getByRole('tablist', { name: 'Terminals in pane 1' });
    expect(within(tablist).getAllByRole('tab')).toHaveLength(2);
    expect(within(tablist).getByRole('tab', { name: 'Terminal 1 · zsh' })).toHaveAttribute(
      'aria-selected',
      'false',
    );
    expect(within(tablist).getByRole('tab', { name: 'Terminal 2 · bash' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    fireEvent.click(within(tablist).getByRole('tab', { name: 'Terminal 1 · zsh' }));
    expect(
      await screen.findByRole('application', { name: 'Terminal 1 terminal' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Terminal 1 · zsh' })).toHaveAttribute(
      'aria-selected',
      'true',
    );

    fireEvent.click(screen.getByRole('button', { name: 'Split terminal' }));
    await waitFor(() => expect(openAgentTerminal).toHaveBeenCalledTimes(3));
    expect(screen.getAllByRole('application')).toHaveLength(2);

    const firstPane = screen.getByRole('region', { name: 'Terminal 1 pane' });
    fireEvent.click(within(firstPane).getByRole('button', { name: 'New terminal' }));
    await waitFor(() => expect(openAgentTerminal).toHaveBeenCalledTimes(4));
    expect(screen.getAllByRole('application')).toHaveLength(2);
    expect(screen.getByRole('application', { name: 'Terminal 4 terminal' })).toBeInTheDocument();
    expect(screen.getByRole('application', { name: 'Terminal 3 terminal' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Kill Terminal 4' }));
    await waitFor(() => expect(deleteAgentTerminal).toHaveBeenCalledWith('job-1', fourth.id));
    expect(screen.getAllByRole('application')).toHaveLength(1);
  });

  it('navigates terminal tabs with the keyboard without moving focus into a shell', async () => {
    vi.mocked(listAgentTerminals).mockResolvedValue(
      terminalListing([terminal('term-1'), terminal('term-2', 'bash'), terminal('term-3')]),
    );
    render(<TerminalWorkspace jobId="job-1" active />);
    await waitFor(() => expect(xterm.instances).toHaveLength(1));

    const tablist = screen.getByRole('tablist', { name: 'Terminals in pane 1' });
    const first = within(tablist).getByRole('tab', { name: 'Terminal 1 · zsh' });
    const tabs = within(tablist).getAllByRole('tab');
    expect(tabs.map((tab) => tab.tabIndex)).toEqual([0, -1, -1]);
    for (const tab of tabs) {
      const panel = document.getElementById(tab.getAttribute('aria-controls')!);
      expect(panel).toHaveAttribute('role', 'tabpanel');
      expect(panel).toHaveAttribute('aria-labelledby', tab.id);
      expect(panel?.hidden).toBe(tab !== first);
    }
    first.focus();
    xterm.instances[0].focus.mockClear();
    // Alt and an arrow are the browser's Back and Forward.
    expect(fireEvent.keyDown(first, { key: 'ArrowLeft', altKey: true })).toBe(true);
    expect(first).toHaveFocus();

    let mountedTerminals = 1;
    for (const [key, label] of [
      ['ArrowRight', 'Terminal 2 · bash'],
      ['End', 'Terminal 3 · zsh'],
      ['ArrowRight', 'Terminal 1 · zsh'],
      ['ArrowLeft', 'Terminal 3 · zsh'],
      ['Home', 'Terminal 1 · zsh'],
    ]) {
      fireEvent.keyDown(document.activeElement!, { key });
      const selected = screen.getByRole('tab', { name: label });
      expect(selected).toHaveFocus();
      expect(selected).toHaveAttribute('aria-selected', 'true');
      expect(selected).toHaveAttribute('tabindex', '0');
      const panel = document.getElementById(selected.getAttribute('aria-controls')!);
      expect(panel).toBeVisible();
      mountedTerminals += 1;
      await waitFor(() => expect(xterm.instances).toHaveLength(mountedTerminals));
    }
    expect(xterm.instances.every((shown) => shown.focus.mock.calls.length === 0)).toBe(true);
    expect(writeAgentTerminalInput).not.toHaveBeenCalled();
  });

  it('keeps keyboard focus in its pane when selecting a shell visible in the other pane', async () => {
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([terminal('term-1')]));
    vi.mocked(openAgentTerminal).mockResolvedValue(openedTerminal(terminal('term-2', 'bash')));
    render(<TerminalWorkspace jobId="job-1" active />);
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    fireEvent.click(screen.getByRole('button', { name: 'Split terminal' }));
    await waitFor(() => expect(screen.getAllByRole('application')).toHaveLength(2));
    await waitFor(() => expect(xterm.instances).toHaveLength(2));
    for (const shown of xterm.instances) shown.focus.mockClear();

    const firstPaneTabs = screen.getByRole('tablist', { name: 'Terminals in pane 1' });
    const selected = within(firstPaneTabs).getByRole('tab', { name: 'Terminal 1 · zsh' });
    selected.focus();
    fireEvent.keyDown(selected, { key: 'ArrowRight' });

    const firstPane = screen.getByRole('tablist', { name: 'Terminals in pane 1' });
    const secondPane = screen.getByRole('tablist', { name: 'Terminals in pane 2' });
    expect(within(firstPane).getByRole('tab', { name: 'Terminal 2 · bash' })).toHaveFocus();
    expect(within(secondPane).getByRole('tab', { name: 'Terminal 1 · zsh' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    const panelIds = screen.getAllByRole('tab').map((tab) => tab.getAttribute('aria-controls'));
    expect(new Set(panelIds).size).toBe(panelIds.length);
    await waitFor(() => expect(xterm.instances).toHaveLength(4));
    expect(xterm.instances.every((shown) => shown.focus.mock.calls.length === 0)).toBe(true);
  });

  it('focuses the shell when selecting a terminal with the pointer', async () => {
    vi.mocked(listAgentTerminals).mockResolvedValue(
      terminalListing([terminal('term-1'), terminal('term-2', 'bash')]),
    );
    render(<TerminalWorkspace jobId="job-1" active />);
    await waitFor(() => expect(xterm.instances).toHaveLength(1));
    const second = screen.getByRole('tab', { name: 'Terminal 2 · bash' });
    second.focus();
    fireEvent.click(second, { detail: 1 });
    await waitFor(() => expect(xterm.instances).toHaveLength(2));
    expect(xterm.instances[1].focus).toHaveBeenCalled();
  });

  it('removes the last terminal when cleanup finishes after delete reports an error', async () => {
    const only = terminal('term-only');
    vi.mocked(listAgentTerminals)
      .mockResolvedValueOnce(terminalListing([only]))
      .mockResolvedValueOnce(terminalListing([]));
    vi.mocked(deleteAgentTerminal).mockRejectedValue(
      new Error('terminal cleanup could not be confirmed; retry kill'),
    );

    render(<TerminalWorkspace jobId="job-1" active />);
    fireEvent.click(await screen.findByRole('button', { name: 'Kill Terminal 1' }));

    await waitFor(() => expect(listAgentTerminals).toHaveBeenCalledTimes(2));
    expect(deleteAgentTerminal).toHaveBeenCalledWith('job-1', only.id);
    expect(screen.queryByRole('application')).not.toBeInTheDocument();
    expect(screen.getByText('No open terminals')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says a failed listing again when the language changes, without listing again', async () => {
    await loadDictionary('zh-CN');
    vi.mocked(listAgentTerminals).mockRejectedValue('offline');
    try {
      render(
        <LocaleProvider>
          <LanguageMenu />
          <TerminalWorkspace jobId="job-1" active />
        </LocaleProvider>,
      );
      expect(await screen.findByRole('alert')).toHaveTextContent('Could not load terminals');

      fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

      expect(screen.getByRole('alert')).toHaveTextContent('无法加载终端');
      expect(screen.getByRole('button', { name: '重试' })).toBeInTheDocument();
      expect(listAgentTerminals).toHaveBeenCalledTimes(1);
    } finally {
      localStorage.clear();
    }
  });

  it('finishes its initial terminal load under React Strict Mode', async () => {
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([]));

    render(
      <StrictMode>
        <TerminalWorkspace jobId="job-1" active />
      </StrictMode>,
    );

    expect(await screen.findByRole('button', { name: 'New terminal' })).toBeEnabled();
    expect(screen.queryByText('Loading terminals…')).not.toBeInTheDocument();
  });

  it('keeps the selected tab visible when the tab strip resizes', async () => {
    const first = terminal('term-1');
    const second = terminal('term-2', 'bash');
    const third = terminal('term-3');
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([first, second, third]));
    let paneWidth = 300;
    let resizeTabList: (() => void) | undefined;

    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(private readonly callback: ResizeObserverCallback) {}
        observe(target: Element) {
          if (target.getAttribute('role') === 'tablist') {
            resizeTabList = () => this.callback([], this as unknown as ResizeObserver);
          }
        }
        disconnect() {}
        unobserve() {}
      },
    );
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (
      this: Element,
    ) {
      if (this.getAttribute('role') === 'tablist') return rect(0, paneWidth);
      if (this.textContent?.includes('Terminal 3')) return rect(220, 300);
      return rect(0, 80);
    });

    render(<TerminalWorkspace jobId="job-1" active />);
    fireEvent.click(await screen.findByRole('tab', { name: 'Terminal 3 · zsh' }));

    const tablist = screen.getByRole('tablist', { name: 'Terminals in pane 1' });
    expect(tablist.scrollLeft).toBe(0);
    await waitFor(() => expect(resizeTabList).toBeTypeOf('function'));

    paneWidth = 100;
    resizeTabList?.();

    expect(tablist.scrollLeft).toBe(200);
  });

  it('writes streamed bytes, sends xterm input, fits and resizes, then cleans up', async () => {
    const first = terminal('term-1');
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([first]));
    const streamSignal = { current: undefined as AbortSignal | undefined };
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, _terminal, opts) => {
      streamSignal.current = opts.signal;
      opts.onReset({ seq: 1 });
      opts.onOutput({ seq: 1, data: 'aGk=' });
    });

    const view = render(<TerminalWorkspace jobId="job-1" active />);
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    await waitFor(() => expect(xterm.instances).toHaveLength(1));
    const shown = xterm.instances[0];

    // The reset is written in-band (RIS), so it cannot overtake output xterm
    // has queued but not yet drawn, as a synchronous `reset()` would.
    expect(shown.write.mock.calls[0][0]).toBe('\x1bc\x1b[90m[Earlier output truncated]\x1b[0m\r\n');
    expect(Array.from(shown.write.mock.calls[1][0] as Uint8Array)).toEqual([104, 105]);
    expect(xterm.fits[0].fit).toHaveBeenCalled();
    expect(resizeAgentTerminal).toHaveBeenCalledWith('job-1', first.id, 24, 80);

    shown.emitData('ls\r');
    await waitFor(() =>
      expect(writeAgentTerminalInput).toHaveBeenCalledWith(
        'job-1',
        first.id,
        'ls\r',
        TERMINAL_INPUT_LIMIT,
      ),
    );

    view.unmount();
    expect(streamSignal.current?.aborted).toBe(true);
    expect(shown.dispose).toHaveBeenCalled();
  });

  it('disables input when the terminal process is not running', async () => {
    const first = { ...terminal('term-1'), state: 'closed' as const };
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([first]));

    render(<TerminalWorkspace jobId="job-1" active />);
    await screen.findByRole('region', { name: 'Terminal 1 pane' });
    expect(listAgentTerminals).toHaveBeenCalledWith('job-1');
    await waitFor(() => expect(xterm.instances).toHaveLength(1));
    expect(xterm.instances[0].options.disableStdin).toBe(true);
    xterm.instances[0].emitData('pwd\r');
    expect(writeAgentTerminalInput).not.toHaveBeenCalled();
  });

  it('pauses an existing terminal during retry preparation and resumes it automatically', async () => {
    const first = terminal('term-1');
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([first]));

    const view = render(<TerminalWorkspace jobId="job-1" active ready />);
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    await waitFor(() => expect(xterm.instances).toHaveLength(1));
    const shown = xterm.instances[0];

    view.rerender(<TerminalWorkspace jobId="job-1" active ready={false} />);
    expect(shown.options.disableStdin).toBe(true);
    shown.emitData('blocked');
    expect(writeAgentTerminalInput).not.toHaveBeenCalled();

    view.rerender(<TerminalWorkspace jobId="job-1" active ready />);
    expect(shown.options.disableStdin).toBe(false);
    shown.emitData('resumed');
    await waitFor(() =>
      expect(writeAgentTerminalInput).toHaveBeenCalledWith(
        'job-1',
        first.id,
        'resumed',
        TERMINAL_INPUT_LIMIT,
      ),
    );
  });

  it('hands each new terminal its opened stream, and releases only one no pane took', async () => {
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([]));
    const first = openedTerminal(terminal('term-1'));
    const second = openedTerminal(terminal('term-2', 'bash'));
    const taken = vi.spyOn(first.stream, 'take');
    const released = [vi.spyOn(first.stream, 'release'), vi.spyOn(second.stream, 'release')];
    vi.mocked(openAgentTerminal).mockResolvedValueOnce(first).mockResolvedValueOnce(second);
    vi.mocked(deleteAgentTerminal).mockResolvedValue();
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, id, opts) => {
      if (id === 'term-1') opts.opened?.take();
    });

    const view = render(<TerminalWorkspace jobId="job-1" active />);
    fireEvent.click(await screen.findByRole('button', { name: 'New terminal' }));
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    fireEvent.click(screen.getByRole('button', { name: 'Split terminal' }));
    await screen.findByRole('application', { name: 'Terminal 2 terminal' });
    await waitFor(() => expect(streamAgentTerminal).toHaveBeenCalledTimes(2));
    expect(taken).toHaveBeenCalledOnce();

    // Neither closing its terminal nor closing the panel releases a stream a pane took.
    fireEvent.click(screen.getByRole('button', { name: 'Kill Terminal 1' }));
    await waitFor(() => expect(screen.getAllByRole('application')).toHaveLength(1));
    view.unmount();
    expect(released[0]).not.toHaveBeenCalled();
    expect(released[1]).toHaveBeenCalledOnce();
  });

  it('cleans up a terminal created after navigating to another job', async () => {
    const stale = terminal('term-stale');
    const opened = openedTerminal(stale);
    const release = vi.spyOn(opened.stream, 'release');
    const resolveCreate = held<OpenedAgentTerminal>();
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([]));
    vi.mocked(openAgentTerminal).mockReturnValue(resolveCreate.promise);
    vi.mocked(deleteAgentTerminal).mockResolvedValue();

    const view = render(<TerminalWorkspace jobId="job-a" active />);
    fireEvent.click(await screen.findByRole('button', { name: 'New terminal' }));
    view.rerender(<TerminalWorkspace jobId="job-b" active />);
    await waitFor(() => expect(listAgentTerminals).toHaveBeenCalledWith('job-b'));

    resolveCreate.resolve(opened);
    await waitFor(() => expect(deleteAgentTerminal).toHaveBeenCalledWith('job-a', stale.id));
    expect(release).toHaveBeenCalledOnce();
    expect(screen.queryByRole('application')).not.toBeInTheDocument();
  });

  it('cleans up a terminal whose creation finishes after unmount', async () => {
    const stale = terminal('term-stale');
    const opened = openedTerminal(stale);
    const release = vi.spyOn(opened.stream, 'release');
    const resolveCreate = held<OpenedAgentTerminal>();
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([]));
    vi.mocked(openAgentTerminal).mockReturnValue(resolveCreate.promise);
    vi.mocked(deleteAgentTerminal).mockResolvedValue();

    const view = render(<TerminalWorkspace jobId="job-a" active />);
    fireEvent.click(await screen.findByRole('button', { name: 'New terminal' }));
    view.unmount();
    resolveCreate.resolve(opened);

    await waitFor(() => expect(deleteAgentTerminal).toHaveBeenCalledWith('job-a', stale.id));
    expect(release).toHaveBeenCalledOnce();
  });

  it('shows a load error and retries before allowing new sessions', async () => {
    const existing = terminal('term-existing');
    vi.mocked(listAgentTerminals)
      .mockRejectedValueOnce(new Error('Workspace is unavailable'))
      .mockResolvedValueOnce(terminalListing([existing]));

    render(<TerminalWorkspace jobId="job-1" active />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Workspace is unavailable');
    expect(screen.getByText('No open terminals')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New terminal' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(
      await screen.findByRole('application', { name: 'Terminal 1 terminal' }),
    ).toBeInTheDocument();
    expect(listAgentTerminals).toHaveBeenCalledTimes(2);
  });

  it('offers a retry when the listing fails after a terminal was opened', async () => {
    // The empty state is where Retry lives, and a terminal opened while the listing was out hides
    // it.
    let failListing: (cause: Error) => void = () => undefined;
    vi.mocked(listAgentTerminals)
      .mockReturnValueOnce(
        new Promise<AgentTerminalListApi>((_resolve, reject) => {
          failListing = reject;
        }),
      )
      .mockResolvedValueOnce(terminalListing([terminal('term-existing')]));
    vi.mocked(openAgentTerminal).mockResolvedValue(openedTerminal(terminal('term-1')));

    render(<TerminalWorkspace jobId="job-1" active />);
    fireEvent.click(await screen.findByRole('button', { name: 'New terminal' }));
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    failListing(new Error('Workspace is unavailable'));

    expect(await screen.findByRole('alert')).toHaveTextContent('Workspace is unavailable');
    expect(screen.getByRole('button', { name: 'New terminal' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));

    await waitFor(() => expect(screen.getByRole('button', { name: 'New terminal' })).toBeEnabled());
    expect(listAgentTerminals).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Terminal 2 · zsh' })).toBeInTheDocument();
  });

  it('does not update UI when a kill finishes after the job changes', async () => {
    const oldTerminal = terminal('term-old');
    const newTerminal = terminal('term-new');
    const resolveKill = held<void>();
    vi.mocked(listAgentTerminals).mockImplementation(async (jobId) =>
      terminalListing(jobId === 'job-a' ? [oldTerminal] : [newTerminal]),
    );
    vi.mocked(deleteAgentTerminal).mockReturnValue(resolveKill.promise);

    const view = render(<TerminalWorkspace jobId="job-a" active />);
    fireEvent.click(await screen.findByRole('button', { name: 'Kill Terminal 1' }));
    expect(screen.getByRole('tab', { name: 'Terminal 1 · zsh' })).toBeDisabled();
    view.rerender(<TerminalWorkspace jobId="job-b" active />);
    const selectedTab = await screen.findByRole('tab', { name: 'Terminal 1 · zsh' });
    expect(selectedTab).toHaveAttribute('aria-selected', 'true');
    expect(selectedTab).toBeEnabled();

    resolveKill.resolve();
    await waitFor(() => expect(deleteAgentTerminal).toHaveBeenCalledWith('job-a', oldTerminal.id));
    expect(selectedTab).toHaveAttribute('aria-selected', 'true');
  });

  it('keeps a kill that failed in the workspace left behind out of the next one', async () => {
    // A refused kill lists the terminals again; the owner can move on meanwhile.
    let failListing: (cause: Error) => void = () => undefined;
    vi.mocked(listAgentTerminals)
      .mockResolvedValueOnce(terminalListing([terminal('term-a')]))
      .mockReturnValueOnce(
        new Promise<AgentTerminalListApi>((_resolve, reject) => {
          failListing = reject;
        }),
      )
      .mockResolvedValue(terminalListing([terminal('term-b')]));
    vi.mocked(deleteAgentTerminal).mockRejectedValue(new Error('Could not kill term-a'));
    const view = render(<TerminalWorkspace jobId="job-a" active />);
    fireEvent.click(await screen.findByRole('button', { name: 'Kill Terminal 1' }));
    await waitFor(() => expect(listAgentTerminals).toHaveBeenCalledTimes(2));
    view.rerender(<TerminalWorkspace jobId="job-b" active />);
    await waitFor(() => expect(listAgentTerminals).toHaveBeenLastCalledWith('job-b'));
    await act(async () => failListing(new Error('Workspace is unavailable')));
    expect(await screen.findByRole('tab', { name: 'Terminal 1 · zsh' })).toBeEnabled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('batches input under the advertised limit, in byte order across an in-flight write', async () => {
    const first = terminal('term-1');
    vi.mocked(listAgentTerminals).mockResolvedValue(
      terminalListing([first], { max_input_bytes: 1024 }),
    );
    let releaseFirst!: () => void;
    vi.mocked(writeAgentTerminalInput)
      .mockImplementationOnce(
        () =>
          new Promise<void>((resolve) => {
            releaseFirst = resolve;
          }),
      )
      .mockResolvedValueOnce();

    render(<TerminalWorkspace jobId="job-1" active />);
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    await waitFor(() => expect(xterm.instances).toHaveLength(1));

    xterm.instances[0].emitData('a');
    xterm.instances[0].emitData('b');
    await waitFor(() => expect(writeAgentTerminalInput).toHaveBeenCalledTimes(1));
    expect(writeAgentTerminalInput).toHaveBeenNthCalledWith(1, 'job-1', first.id, 'ab', 1024);

    xterm.instances[0].emitData('c');
    xterm.instances[0].emitData('d');
    releaseFirst();
    await waitFor(() => expect(writeAgentTerminalInput).toHaveBeenCalledTimes(2));
    expect(writeAgentTerminalInput).toHaveBeenNthCalledWith(2, 'job-1', first.id, 'cd', 1024);
    expect(xterm.instances).toHaveLength(1);
  });

  it('keeps a terminal created while the listing was still in flight', async () => {
    // The listing was issued before that terminal existed, so its answer lacks it.
    let settleListing: (listing: AgentTerminalListApi) => void = () => undefined;
    vi.mocked(listAgentTerminals).mockReturnValue(
      new Promise<AgentTerminalListApi>((resolve) => {
        settleListing = resolve;
      }),
    );
    vi.mocked(openAgentTerminal).mockResolvedValue(openedTerminal(terminal('term-1')));

    render(<TerminalWorkspace jobId="job-1" active />);
    fireEvent.click(await screen.findByRole('button', { name: 'New terminal' }));
    expect(
      await screen.findByRole('application', { name: 'Terminal 1 terminal' }),
    ).toBeInTheDocument();

    settleListing(terminalListing([]));

    await waitFor(() => expect(listAgentTerminals).toHaveBeenCalledTimes(1));
    expect(screen.getByRole('application', { name: 'Terminal 1 terminal' })).toBeInTheDocument();
  });

  it('asks the sandbox manager for a size it measured rather than a fixed 24x80', async () => {
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([]));
    vi.mocked(openAgentTerminal).mockResolvedValue(openedTerminal(terminal('term-1')));
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1200);
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(600);

    render(<TerminalWorkspace jobId="job-1" active />);
    fireEvent.click(await screen.findByRole('button', { name: 'New terminal' }));

    await waitFor(() => expect(openAgentTerminal).toHaveBeenCalledTimes(1));
    const size = vi.mocked(openAgentTerminal).mock.calls[0][1];
    expect(size).toBeDefined();
    expect(size!.cols).toBeGreaterThan(80);
    expect(size!.rows).toBeGreaterThan(24);
  });

  it('cannot create a terminal before the workspace is ready', async () => {
    // The listing is not a precondition; workspace readiness is: no container can open a PTY until
    // the job reports `workspace_ready`.
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([]));
    vi.mocked(openAgentTerminal).mockResolvedValue(openedTerminal(terminal('term-1')));

    const view = render(<TerminalWorkspace jobId="job-1" active ready={false} />);

    const button = await screen.findByRole('button', { name: 'New terminal' });
    expect(button).toBeDisabled();
    expect(screen.getByText('Loading terminals…')).toBeInTheDocument();

    fireEvent.click(button);
    await waitFor(() => expect(openAgentTerminal).not.toHaveBeenCalled());
    expect(listAgentTerminals).not.toHaveBeenCalled();

    view.rerender(<TerminalWorkspace jobId="job-1" active ready />);
    await waitFor(() => expect(screen.getByRole('button', { name: 'New terminal' })).toBeEnabled());
  });

  it('keeps its terminals open across turns of the same chat', async () => {
    const first = terminal('term-1');
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([first]));
    const view = render(<TerminalWorkspace jobId="job-1" workspaceKey="thread-1" active />);
    await screen.findByRole('application', { name: 'Terminal 1 terminal' });
    await waitFor(() => expect(xterm.instances).toHaveLength(1));

    view.rerender(<TerminalWorkspace jobId="job-2" workspaceKey="thread-1" active ready={false} />);
    expect(screen.getByRole('application', { name: 'Terminal 1 terminal' })).toBeInTheDocument();
    view.rerender(<TerminalWorkspace jobId="job-2" workspaceKey="thread-1" active ready />);

    xterm.instances[0].emitData('pwd\r');
    await waitFor(() =>
      expect(writeAgentTerminalInput).toHaveBeenCalledWith(
        'job-2',
        first.id,
        'pwd\r',
        TERMINAL_INPUT_LIMIT,
      ),
    );
    expect(xterm.instances).toHaveLength(1);
    expect(streamAgentTerminal).toHaveBeenCalledTimes(1);
    expect(listAgentTerminals).toHaveBeenCalledTimes(1);
  });

  it('closes a terminal whose shell exits cleanly', async () => {
    const first = terminal('term-1');
    const second = terminal('term-2', 'bash');
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([first, second]));
    vi.mocked(deleteAgentTerminal).mockResolvedValue();
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, terminalId, opts) => {
      if (terminalId === first.id) opts.onExit({ seq: 1, exit_code: 0 });
    });

    render(<TerminalWorkspace jobId="job-1" active />);

    await waitFor(() => expect(deleteAgentTerminal).toHaveBeenCalledWith('job-1', first.id));
    const tab = await screen.findByRole('tab', { name: 'Terminal 1 · bash' });
    expect(tab).toHaveAttribute('aria-selected', 'true');
    expect(screen.getAllByRole('tab')).toHaveLength(1);
  });

  it('keeps a failed shell readable but gives its slot back', async () => {
    const first = terminal('term-1');
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([first], { max_sessions: 1 }));
    vi.mocked(openAgentTerminal).mockResolvedValue(openedTerminal(terminal('term-2', 'bash')));
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, terminalId, opts) => {
      if (terminalId === first.id) opts.onExit({ seq: 3, exit_code: 2 });
    });

    render(<TerminalWorkspace jobId="job-1" active />);

    expect(await screen.findByRole('tab', { name: 'Terminal 1 · exited' })).toBeInTheDocument();
    expect(xterm.instances[0].write).toHaveBeenCalledWith(
      '\r\n\x1b[90m[process exited with code 2]\x1b[0m\r\n',
    );
    expect(deleteAgentTerminal).not.toHaveBeenCalled();

    const create = screen.getByRole('button', { name: 'New terminal' });
    expect(create).toBeEnabled();
    fireEvent.click(create);
    expect(await screen.findByRole('tab', { name: 'Terminal 1 · bash' })).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: /exited/ })).not.toBeInTheDocument();
  });

  it('keeps an ended shell read-only when the workspace unlocks again', async () => {
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([terminal('term-1')]));
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, _terminal, opts) => {
      opts.onExit({ seq: 1, exit_code: 1 });
    });

    const view = render(<TerminalWorkspace jobId="job-1" active />);
    await waitFor(() => expect(xterm.instances).toHaveLength(1));
    const shown = xterm.instances[0];
    await waitFor(() => expect(shown.options.disableStdin).toBe(true));

    view.rerender(<TerminalWorkspace jobId="job-1" active ready={false} />);
    view.rerender(<TerminalWorkspace jobId="job-1" active ready />);

    expect(shown.options.disableStdin).toBe(true);
    shown.emitData('ls\r');
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(writeAgentTerminalInput).not.toHaveBeenCalled();
  });

  it('does not take focus from the chat when the workspace unlocks', async () => {
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([terminal('term-1')]));
    const composer = document.createElement('textarea');
    document.body.appendChild(composer);
    try {
      const view = render(<TerminalWorkspace jobId="job-1" active />);
      await waitFor(() => expect(xterm.instances).toHaveLength(1));
      const shown = xterm.instances[0];
      composer.focus();
      shown.focus.mockClear();

      view.rerender(<TerminalWorkspace jobId="job-1" active ready={false} />);
      view.rerender(<TerminalWorkspace jobId="job-1" active ready />);

      expect(shown.focus).not.toHaveBeenCalled();
      expect(document.activeElement).toBe(composer);
    } finally {
      composer.remove();
    }
  });

  it('does not open the first terminal over text being typed elsewhere', async () => {
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([terminal('term-1')]));
    const composer = document.createElement('textarea');
    document.body.appendChild(composer);
    composer.focus();
    try {
      render(<TerminalWorkspace jobId="job-1" active />);
      await waitFor(() => expect(xterm.instances).toHaveLength(1));
      expect(xterm.instances[0].focus).not.toHaveBeenCalled();
      expect(document.activeElement).toBe(composer);
    } finally {
      composer.remove();
    }
  });

  it("does not send xterm's answers to queries replayed from history", async () => {
    const first = terminal('term-1');
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([first]));
    let live: ((seq: number) => void) | undefined;
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, _terminal, opts) => {
      opts.onAttached({ seq: 2 });
      opts.onOutput({ seq: 1, data: btoa('\x1b[6n') });
      opts.onOutput({ seq: 2, data: btoa('$ ') });
      live = (seq) => opts.onOutput({ seq, data: btoa('\x1b[c') });
    });
    xterm.heldWrites = [];

    render(<TerminalWorkspace jobId="job-1" active />);
    await waitFor(() => expect(live).toBeTypeOf('function'));
    const shown = xterm.instances[0];

    // While xterm parses the history, a reply it sends answers that history:
    // a cursor report for a program that asked before this screen existed.
    // Keys typed meanwhile still reach the shell.
    shown.emitData('\x1b[24;1R');
    shown.emitData('ls\r');
    await waitFor(() =>
      expect(writeAgentTerminalInput).toHaveBeenCalledWith(
        'job-1',
        first.id,
        'ls\r',
        TERMINAL_INPUT_LIMIT,
      ),
    );
    const replayed = xterm.heldWrites.splice(0);
    expect(replayed).toHaveLength(2);
    replayed.forEach((parsed) => parsed());
    xterm.heldWrites = null;

    live!(3);
    shown.emitData('\x1b[?1;2c');
    await waitFor(() =>
      expect(writeAgentTerminalInput).toHaveBeenCalledWith(
        'job-1',
        first.id,
        '\x1b[?1;2c',
        TERMINAL_INPUT_LIMIT,
      ),
    );
    expect(writeAgentTerminalInput).toHaveBeenCalledTimes(2);
  });

  it('answers queries that arrived while the stream was reconnecting', async () => {
    const first = terminal('term-1');
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([first]));
    let reconnect: (() => void) | undefined;
    vi.mocked(streamAgentTerminal).mockImplementation(async (_job, _terminal, opts) => {
      opts.onAttached({ seq: 1 });
      opts.onOutput({ seq: 1, data: btoa('$ ') });
      // After a dropped connection the sandbox manager announces its newest event
      // again; what was produced meanwhile is late, not history.
      reconnect = () => {
        opts.onAttached({ seq: 3 });
        opts.onOutput({ seq: 2, data: btoa('\x1b[6n') });
        opts.onOutput({ seq: 3, data: btoa('?') });
      };
    });

    render(<TerminalWorkspace jobId="job-1" active />);
    await waitFor(() => expect(reconnect).toBeTypeOf('function'));
    const shown = xterm.instances[0];
    xterm.heldWrites = [];
    reconnect!();

    expect(xterm.heldWrites).toHaveLength(0);
    xterm.heldWrites = null;
    shown.emitData('\x1b[5;1R');
    await waitFor(() =>
      expect(writeAgentTerminalInput).toHaveBeenCalledWith(
        'job-1',
        first.id,
        '\x1b[5;1R',
        TERMINAL_INPUT_LIMIT,
      ),
    );
  });

  it('sends binary input, such as an old-style mouse report, as bytes', async () => {
    const first = terminal('term-1');
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([first]));

    render(<TerminalWorkspace jobId="job-1" active />);
    await waitFor(() => expect(xterm.instances).toHaveLength(1));
    xterm.instances[0].emitData('a');
    xterm.instances[0].emitBinary('\x1b[M \xa1\xbb');

    await waitFor(() => expect(writeAgentTerminalInput).toHaveBeenCalledTimes(2));
    expect(writeAgentTerminalInput).toHaveBeenNthCalledWith(
      1,
      'job-1',
      first.id,
      'a',
      TERMINAL_INPUT_LIMIT,
    );
    const bytes = vi.mocked(writeAgentTerminalInput).mock.calls[1][2] as Uint8Array;
    expect(Array.from(bytes)).toEqual([0x1b, 0x5b, 0x4d, 0x20, 0xa1, 0xbb]);
  });

  it('sends each new size once, inside the bounds the API accepts', async () => {
    const first = terminal('term-1');
    vi.mocked(listAgentTerminals).mockResolvedValue(terminalListing([first]));
    let resizePane: (() => void) | undefined;
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(private readonly callback: ResizeObserverCallback) {}
        observe(target: Element) {
          if (target.getAttribute('role') !== 'tablist') {
            resizePane = () => this.callback([], this as unknown as ResizeObserver);
          }
        }
        disconnect() {}
        unobserve() {}
      },
    );

    render(<TerminalWorkspace jobId="job-1" active />);
    await waitFor(() =>
      expect(resizeAgentTerminal).toHaveBeenCalledWith('job-1', first.id, 24, 80),
    );
    await waitFor(() => expect(resizePane).toBeTypeOf('function'));

    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    resizePane!();
    await act(() => vi.advanceTimersByTimeAsync(120));
    expect(resizeAgentTerminal).toHaveBeenCalledTimes(1);
    vi.useRealTimers();

    const shown = xterm.instances[0];
    shown.rows = 1;
    shown.cols = 9;
    resizePane!();
    await waitFor(() =>
      expect(resizeAgentTerminal).toHaveBeenLastCalledWith('job-1', first.id, 2, 20),
    );
  });
});
