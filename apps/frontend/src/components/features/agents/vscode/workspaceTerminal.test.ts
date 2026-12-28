import { beforeEach, expect, it, vi } from 'vitest';

import {
  deleteAgentTerminal,
  openAgentTerminal,
  resizeAgentTerminal,
  streamAgentTerminal,
  TerminalAttachError,
  writeAgentTerminalInput,
  type StreamAgentTerminalOptions,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';

import { WorkspaceTerminals } from './workspaceTerminal';

vi.mock('@/lib/api/agents', { spy: true });
// The package is VS Code's whole terminal view, style sheets included.
vi.mock('@codingame/monaco-vscode-terminal-service-override', () => ({
  SimpleTerminalBackend: class {},
  SimpleTerminalProcess: class {
    onProcessData: unknown;
    constructor(_id: number, _pid: number, _cwd: string, onData: unknown) {
      this.onProcessData = onData;
    }
  },
}));

let stream: StreamAgentTerminalOptions;
let end: () => void;

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(openAgentTerminal).mockResolvedValue({
    terminal: { id: 'term_1' },
    stream: {},
  } as Awaited<ReturnType<typeof openAgentTerminal>>);
  vi.mocked(streamAgentTerminal).mockImplementation((_job, _terminal, options) => {
    stream = options;
    return new Promise((resolve) => (end = resolve));
  });
  vi.mocked(writeAgentTerminalInput).mockResolvedValue();
  vi.mocked(resizeAgentTerminal).mockResolvedValue();
  vi.mocked(deleteAgentTerminal).mockResolvedValue();
});

async function opened(cols = 100, rows = 30) {
  const terminals = new WorkspaceTerminals('ajob_1');
  const terminal = await terminals.createProcess({}, '', cols, rows);
  const output: string[] = [];
  terminal.onProcessData((data) => output.push(String(data)));
  return { terminals, terminal, output };
}

it('opens one of the chat’s terminals at a size the API takes, and shows its output', async () => {
  const { terminal, output } = await opened(5, 900);
  expect(await terminal.start()).toBeUndefined();
  expect(openAgentTerminal).toHaveBeenCalledWith('ajob_1', { rows: 200, cols: 20 });

  // An é cut in two by the frames it came in.
  stream.onOutput({ seq: 1, data: btoa('caf\xc3') });
  stream.onOutput({ seq: 2, data: btoa('\xa9') });
  expect(output.join('')).toBe('café');

  const exits: unknown[] = [];
  terminal.onProcessExit((code) => exits.push(code));
  stream.onExit({ seq: 3, exit_code: 2 });
  end();
  await vi.waitFor(() => expect(exits).toEqual([2]));
});

it('sends what is typed one request at a time, in order', async () => {
  const { terminal } = await opened();
  await terminal.start();
  let sent!: () => void;
  vi.mocked(writeAgentTerminalInput).mockReturnValueOnce(
    new Promise((resolve) => (sent = resolve)),
  );
  for (const key of 'ls\r') terminal.input(key);
  expect(vi.mocked(writeAgentTerminalInput).mock.calls.map(([, , data]) => data)).toEqual(['l']);
  sent();
  await vi.waitFor(() =>
    expect(vi.mocked(writeAgentTerminalInput).mock.calls.map(([, , data]) => data)).toEqual([
      'l',
      's\r',
    ]),
  );
});

it('says why a terminal could not be opened', async () => {
  vi.mocked(openAgentTerminal).mockRejectedValue(new Error('workspace terminal limit reached'));
  const { terminal } = await opened();
  expect(await terminal.start()).toEqual({ message: 'workspace terminal limit reached' });
});

it('ends a shell that was started but could not be shown', async () => {
  vi.mocked(openAgentTerminal).mockRejectedValue(
    new TerminalAttachError(new APIError('SERVER_ERROR', 'attach failed'), 'term_2'),
  );
  const { terminal } = await opened();
  expect(await terminal.start()).toBeDefined();
  expect(deleteAgentTerminal).toHaveBeenCalledExactlyOnceWith('ajob_1', 'term_2');
});

it('ends the terminals that are still open with the page', async () => {
  const { terminals, terminal } = await opened();
  await terminal.start();
  terminals.closeAll();
  expect(stream.signal?.aborted).toBe(true);
  expect(deleteAgentTerminal).toHaveBeenCalledExactlyOnceWith('ajob_1', 'term_1');
  terminals.closeAll();
  expect(deleteAgentTerminal).toHaveBeenCalledOnce();
});

it('ends a terminal that was closed while it opened', async () => {
  let answer!: (opened: Awaited<ReturnType<typeof openAgentTerminal>>) => void;
  vi.mocked(openAgentTerminal).mockReturnValue(new Promise((resolve) => (answer = resolve)));
  const { terminal } = await opened();
  const started = terminal.start();
  terminal.shutdown(true);
  expect(deleteAgentTerminal).not.toHaveBeenCalled();

  const release = vi.fn();
  answer({ terminal: { id: 'term_1' }, stream: { release } } as unknown as Awaited<
    ReturnType<typeof openAgentTerminal>
  >);
  await started;
  expect(release).toHaveBeenCalledOnce();
  expect(streamAgentTerminal).not.toHaveBeenCalled();
  expect(deleteAgentTerminal).toHaveBeenCalledExactlyOnceWith('ajob_1', 'term_1');
});

it('sends the shell what was typed and the size the panel took while it opened', async () => {
  let answer!: (opened: Awaited<ReturnType<typeof openAgentTerminal>>) => void;
  vi.mocked(openAgentTerminal).mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
  const { terminal } = await opened();
  const started = terminal.start();
  terminal.input('ls');
  terminal.input('\r');
  terminal.resize(160, 50);
  expect(writeAgentTerminalInput).not.toHaveBeenCalled();

  answer({ terminal: { id: 'term_1' }, stream: {} } as Awaited<
    ReturnType<typeof openAgentTerminal>
  >);
  await started;
  expect(vi.mocked(writeAgentTerminalInput).mock.calls).toEqual([['ajob_1', 'term_1', 'ls\r']]);
  expect(vi.mocked(resizeAgentTerminal).mock.calls).toEqual([['ajob_1', 'term_1', 50, 160]]);
});

it('asks for no second size when the panel kept the one the shell opened with', async () => {
  const { terminal } = await opened();
  await terminal.start();
  expect(resizeAgentTerminal).not.toHaveBeenCalled();
  expect(writeAgentTerminalInput).not.toHaveBeenCalled();
});
