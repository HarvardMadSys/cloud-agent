// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  resizeAgentTerminal,
  streamAgentTerminal,
  writeAgentTerminalInput,
} from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { terminal } from '@/test/terminals';

import { TerminalPane } from './TerminalPane';
import { loadTerminalRuntime } from './terminalRuntime';

// What a terminal writes itself, around the shell's own output, is in the
// reader's language: here, Chinese.

const xterms = vi.hoisted(
  () =>
    [] as Array<{
      write: ReturnType<typeof vi.fn>;
      writeln: ReturnType<typeof vi.fn>;
      emitData: (data: string) => void;
    }>,
);

vi.mock('@xterm/xterm', () => ({
  Terminal: class MockTerminal {
    options: Record<string, unknown>;
    rows = 24;
    cols = 80;
    write = vi.fn((_data: unknown, callback?: () => void) => callback?.());
    writeln = vi.fn();
    focus = vi.fn();
    dispose = vi.fn();
    private dataHandler: (data: string) => void = () => undefined;
    constructor(options: Record<string, unknown>) {
      this.options = options;
      xterms.push(this);
    }
    loadAddon() {}
    open() {}
    onData(handler: (data: string) => void) {
      this.dataHandler = handler;
      return { dispose: vi.fn() };
    }
    onBinary() {
      return { dispose: vi.fn() };
    }
    emitData(data: string) {
      this.dataHandler(data);
    }
  },
}));
vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class MockFitAddon {
    fit = vi.fn();
  },
}));
vi.mock('@/lib/api/agents', () => ({
  resizeAgentTerminal: vi.fn(),
  streamAgentTerminal: vi.fn(),
  writeAgentTerminalInput: vi.fn(),
}));
vi.mock('./terminalRuntime', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./terminalRuntime')>();
  return { loadTerminalRuntime: vi.fn(actual.loadTerminalRuntime) };
});

const SHELL = terminal('term-1');

function view() {
  return render(
    <LocaleProvider>
      <TerminalPane
        jobId="job-1"
        terminal={SHELL}
        sessions={[SHELL]}
        paneIndex={0}
        idPrefix="pane"
        ready
        canCreate
        canSplit
        busy={false}
        onSelect={vi.fn()}
        onNew={vi.fn()}
        onSplit={vi.fn()}
        onKill={vi.fn()}
      />
    </LocaleProvider>,
  );
}

async function opened() {
  await waitFor(() => expect(xterms).toHaveLength(1));
  return xterms[0];
}

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  xterms.length = 0;
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  vi.mocked(streamAgentTerminal)
    .mockReset()
    .mockImplementation(async (_job, _terminal, opts) => {
      opts.onAttached({ seq: 0 });
    });
  vi.mocked(writeAgentTerminalInput).mockReset().mockResolvedValue();
  vi.mocked(resizeAgentTerminal).mockReset().mockResolvedValue();
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

it('notes truncated output and the exit code in Chinese', async () => {
  vi.mocked(streamAgentTerminal).mockImplementation(async (_job, _terminal, opts) => {
    opts.onReset({ seq: 1, reason: 'output_truncated' });
    opts.onExit({ seq: 2, exit_code: 2 });
  });
  view();
  const xterm = await opened();
  await waitFor(() => expect(xterm.write).toHaveBeenCalledTimes(2));
  expect(xterm.write.mock.calls[0][0]).toBe('\x1bc\x1b[90m[更早的输出已截断]\x1b[0m\r\n');
  expect(xterm.write.mock.calls[1][0]).toBe('\r\n\x1b[90m[进程已退出，退出码 2]\x1b[0m\r\n');
});

it('says in Chinese that the stream was lost', async () => {
  // A proxy's error page: no words of the service's own to show.
  vi.mocked(streamAgentTerminal).mockRejectedValue(
    new APIError('SERVICE_UNAVAILABLE', 'HTTP 502: ', 502),
  );
  view();
  const xterm = await opened();
  await waitFor(() =>
    expect(xterm.writeln).toHaveBeenCalledWith('\r\n\x1b[31m终端连接已断开\x1b[0m'),
  );
});

it('says in Chinese that input could not be sent', async () => {
  vi.mocked(writeAgentTerminalInput).mockRejectedValue(
    new APIError('TIMEOUT_ERROR', 'HTTP 504: ', 504),
  );
  view();
  const xterm = await opened();
  xterm.emitData('ls\r');
  await waitFor(() =>
    expect(xterm.writeln).toHaveBeenCalledWith('\r\n\x1b[31m无法发送终端输入\x1b[0m'),
  );
});

it('says in Chinese that the terminal could not load, not the browser’s words for it', async () => {
  vi.mocked(loadTerminalRuntime).mockRejectedValueOnce(new Error('Loading chunk 4512 failed.'));
  view();
  const box = screen.getByRole('application');
  await waitFor(() => expect(box).toHaveTextContent('终端组件加载失败'));
  expect(box).not.toHaveTextContent('chunk');
  expect(xterms).toHaveLength(0);
});
