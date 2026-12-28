import {
  SimpleTerminalBackend,
  SimpleTerminalProcess,
  type ITerminalChildProcess,
} from '@codingame/monaco-vscode-terminal-service-override';
import { Emitter } from '@codingame/monaco-vscode-api/vscode/vs/base/common/event';

import {
  deleteAgentTerminal,
  openAgentTerminal,
  resizeAgentTerminal,
  streamAgentTerminal,
  TerminalAttachError,
  writeAgentTerminalInput,
} from '@/lib/api/agents';
import { getErrorMessage } from '@/lib/utils/errors';

import { WORKSPACE_ROOT } from './workspaceFileSystem';

/** The sizes the API takes. */
const size = (rows: number, cols: number) => ({
  rows: Math.min(200, Math.max(2, rows)),
  cols: Math.min(500, Math.max(20, cols)),
});

/** One of the chat's terminals, as the Terminal tab opens them. */
class WorkspaceTerminal extends SimpleTerminalProcess {
  private readonly output: Emitter<string>;
  private readonly exited = new Emitter<number | undefined>();
  override readonly onProcessExit = this.exited.event;
  private readonly connection = new AbortController();
  private readonly closed: () => void;
  private terminalId: string | null = null;
  private typed = '';
  private sending = false;

  constructor(
    id: number,
    private readonly jobId: string,
    private initial: { rows: number; cols: number },
    onClosed: (terminal: WorkspaceTerminal) => void,
  ) {
    const output = new Emitter<string>();
    super(id, id, WORKSPACE_ROOT, output.event);
    this.output = output;
    this.closed = () => onClosed(this);
  }

  async start() {
    try {
      const asked = this.initial;
      const { terminal, stream } = await openAgentTerminal(this.jobId, asked);
      this.terminalId = terminal.id;
      if (this.connection.signal.aborted) {
        // It was closed while it opened.
        stream.release();
        this.shutdown();
        return undefined;
      }
      void this.follow(terminal.id, stream);
      // What was typed and how the panel changed while it opened.
      if (this.initial !== asked) this.resize(this.initial.cols, this.initial.rows);
      void this.send();
      return undefined;
    } catch (cause) {
      // Its shell was started all the same.
      if (cause instanceof TerminalAttachError) this.terminalId = cause.terminalId;
      this.shutdown();
      return { message: getErrorMessage(cause) };
    }
  }

  private async follow(
    terminalId: string,
    opened: Awaited<ReturnType<typeof openAgentTerminal>>['stream'],
  ) {
    const decoder = new TextDecoder();
    let code: number | undefined;
    try {
      await streamAgentTerminal(this.jobId, terminalId, {
        opened,
        signal: this.connection.signal,
        onAttached: () => {},
        onOutput: ({ data }) => {
          const bytes = Uint8Array.from(atob(data), (character) => character.charCodeAt(0));
          this.output.fire(decoder.decode(bytes, { stream: true }));
        },
        // The server dropped output that this page missed: start from a clear screen.
        onReset: () => this.output.fire('\x1bc'),
        onExit: ({ exit_code }) => {
          code = exit_code;
        },
      });
    } catch (cause) {
      this.output.fire(`\r\n${getErrorMessage(cause)}\r\n`);
    }
    this.closed();
    this.exited.fire(code);
  }

  input(data: string): void {
    this.typed += data;
    void this.send();
  }

  /** One request at a time, so that keys arrive in the order they were typed. */
  private async send() {
    if (this.sending || !this.terminalId) return;
    this.sending = true;
    try {
      while (this.typed) {
        const data = this.typed;
        this.typed = '';
        await writeAgentTerminalInput(this.jobId, this.terminalId, data);
      }
    } catch (cause) {
      this.typed = '';
      this.output.fire(`\r\n${getErrorMessage(cause)}\r\n`);
    } finally {
      this.sending = false;
    }
  }

  resize(cols: number, rows: number): void {
    const next = size(rows, cols);
    if (!this.terminalId) this.initial = next;
    else {
      resizeAgentTerminal(this.jobId, this.terminalId, next.rows, next.cols).catch(() => {
        // The shell keeps its size until the next one.
      });
    }
  }

  shutdown(): void {
    this.connection.abort();
    this.closed();
    if (!this.terminalId) return;
    deleteAgentTerminal(this.jobId, this.terminalId).catch(() => {
      // The Terminal tab still lists it, and it ends when idle.
    });
  }

  sendSignal(): void {}

  clearBuffer(): void {}
}

export class WorkspaceTerminals extends SimpleTerminalBackend {
  private readonly open = new Set<WorkspaceTerminal>();
  private lastId = 0;

  constructor(private readonly jobId: string) {
    super();
  }

  override getDefaultSystemShell = async () => '/bin/sh';

  override createProcess = async (
    _config: unknown,
    _cwd: string,
    cols: number,
    rows: number,
  ): Promise<ITerminalChildProcess> => {
    const terminal = new WorkspaceTerminal(
      ++this.lastId,
      this.jobId,
      size(rows, cols),
      (closed) => {
        this.open.delete(closed);
      },
    );
    this.open.add(terminal);
    return terminal;
  };

  /** A chat has few terminals, and a page that is gone cannot show its own again. */
  closeAll(): void {
    for (const terminal of [...this.open]) terminal.shutdown();
  }
}
