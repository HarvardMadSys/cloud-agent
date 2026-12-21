import { describe, expect, it } from 'vitest';
import { shellCommand, toolKind, toolNeedsAttention, toolSummary } from './toolSummary';
import type { AgentEvent } from '../types';

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;

function tool(tool: string, input?: unknown, extra: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return { kind: 'tool_use', tool, detail: '', input, ...extra };
}

describe('recorded tool summaries', () => {
  it('shows commands and descriptions without deriving an outcome', () => {
    expect(toolSummary(tool('Bash', { command: 'npm test', description: 'Run tests' }))).toBe(
      'Bash: npm test',
    );
    expect(
      toolSummary(tool('functions.exec_command', JSON.stringify({ cmd: 'rg tool src' }))),
    ).toBe('functions.exec_command: rg tool src');
    expect(toolSummary(tool('shell', { description: 'Inspect the repository' }))).toBe(
      'shell: Inspect the repository',
    );
    expect(toolSummary(tool('Bash', { command: 'false' }, { resultState: 'failed' }))).toBe(
      'Bash: false',
    );
  });

  it.each(['Read', 'Edit', 'Write'])('shows the recorded file path for %s', (name) => {
    expect(toolSummary(tool(name, { file_path: 'src/app.ts', content: 'A long file body' }))).toBe(
      `${name}: src/app.ts`,
    );
    expect(toolSummary(tool(`functions.${name.toLowerCase()}_file`, { path: 'README.md' }))).toBe(
      `functions.${name.toLowerCase()}_file: README.md`,
    );
  });

  it('includes search scope only when it was recorded', () => {
    expect(toolSummary(tool('Grep', { pattern: 'AgentEvent', path: 'src' }))).toBe(
      'Grep: AgentEvent in src',
    );
    expect(toolSummary(tool('Glob', { pattern: '**/*.tsx' }))).toBe('Glob: **/*.tsx');
    expect(toolSummary(tool('search', { query: 'composer', directory: 'apps/frontend' }))).toBe(
      'search: composer in apps/frontend',
    );
  });

  it('falls back to recorded detail or tool name for malformed and unknown arguments', () => {
    expect(toolSummary(tool('Read', '{broken', { detail: 'README.md' }))).toBe('Read: README.md');
    expect(
      toolSummary(tool('Mystery', { nested: { body: 'Do not dump JSON' } }, { detail: 'Inspect' })),
    ).toBe('Mystery: Inspect');
    expect(toolSummary(tool('Mystery', ['unexpected', 'array']))).toBe('Mystery');
    expect(toolSummary(tool('Mystery', { command: 'Do not guess tool semantics' }))).toBe(
      'Mystery',
    );
    expect(
      toolSummary(tool('Agent', { description: 'Review accessibility', prompt: 'Long prompt' })),
    ).toBe('Agent: Review accessibility');
  });

  it('keeps multiline and long recorded inputs compact', () => {
    expect(toolSummary(tool('Bash', { command: 'npm\n  test\t-- --run' }))).toBe(
      'Bash: npm test -- --run',
    );
    const summary = toolSummary(
      tool('Write', { path: `src/${'long-directory/'.repeat(30)}file.ts` }),
    );
    expect(summary.startsWith('Write: src/')).toBe(true);
    expect(summary.endsWith('…')).toBe(true);
    expect(summary.length).toBeLessThanOrEqual(180);
  });
});

describe("Codex's shell commands", () => {
  it('shows the command a recorded shell wrapper ran', () => {
    const recorded = '/bin/bash -lc "cat << \'EOF\' > /workspace/fizzbuzz.py"';
    const call = tool('Shell', recorded, { detail: recorded });
    expect(toolSummary(call)).toBe("Shell: cat << 'EOF' > /workspace/fizzbuzz.py");
    expect(toolKind(call)).toBe('command');
    expect(toolSummary(tool('Shell', "/bin/bash -lc 'python3 -m pytest -q'"))).toBe(
      'Shell: python3 -m pytest -q',
    );
  });

  it.each([
    ['/bin/bash -lc "echo \\"hi\\" \\$HOME \\\\"', 'echo "hi" $HOME \\'],
    ["/bin/bash -lc 'echo '\\''hi'\\'''", "echo 'hi'"],
    ["/bin/sh -c 'echo '\"'\"'hi'\"'\"''", "echo 'hi'"],
    ['/usr/bin/zsh -lc ls', 'ls'],
    ['  /bin/bash -c "ls -la"  ', 'ls -la'],
  ])('unquotes %s', (recorded, shown) => {
    expect(shellCommand(recorded)).toBe(shown);
  });

  it.each(['python3 /workspace/hello.py', 'bash -lc "ls"', '/bin/bash script.sh', '/bin/bash -lc'])(
    'leaves %s as recorded',
    (recorded) => {
      expect(shellCommand(recorded)).toBe(recorded);
    },
  );

  it('keeps a wrapped body that is not one quoted word, without the wrapper', () => {
    expect(shellCommand('/bin/bash -lc "a" && "b"')).toBe('"a" && "b"');
    expect(shellCommand("/bin/bash -lc 'a' 'b'")).toBe("'a' 'b'");
    expect(shellCommand('/bin/bash -lc "unclosed\\"')).toBe('"unclosed\\"');
  });
});

describe('summaries of web and task-list calls', () => {
  it('names the page a fetch read and the query a search ran', () => {
    expect(
      toolSummary(tool('WebFetch', { url: 'https://example.com/docs', prompt: 'Find it' })),
    ).toBe('WebFetch: https://example.com/docs');
    expect(toolSummary(tool('WebSearch', { query: 'next basePath' }))).toBe(
      'WebSearch: next basePath',
    );
  });

  it('names the task a list is working on, its only task, or how many of its tasks are done', () => {
    const todos = (...statuses: string[]) => ({
      todos: statuses.map((status, index) => ({ content: `Task ${index + 1}`, status })),
    });
    expect(toolSummary(tool('TodoWrite', todos('completed', 'in_progress', 'pending')))).toBe(
      'TodoWrite: Task 2',
    );
    expect(toolSummary(tool('TodoWrite', todos('pending')))).toBe('TodoWrite: Task 1');
    expect(toolSummary(tool('TodoWrite', todos('completed', 'completed', 'pending')))).toBe(
      'TodoWrite: 2/3',
    );
    expect(toolSummary(tool('update_plan', { plan: [] }))).toBe('update_plan');
  });

  it("does not show a call's arguments written out as its subject", () => {
    const detail = JSON.stringify({ title: 'Fix the chip key type', base: 'dev' });
    expect(toolSummary(tool('mcp__github__create_pull_request', undefined, { detail }))).toBe(
      'mcp__github__create_pull_request',
    );
    expect(toolSummary(tool('mcp__github__list', undefined, { detail: '["a", "b"]' }))).toBe(
      'mcp__github__list',
    );
    expect(toolSummary(tool('Mystery', undefined, { detail: 'Inspect {the} config' }))).toBe(
      'Mystery: Inspect {the} config',
    );
  });
});

describe('tool kinds', () => {
  it.each([
    ['Read', 'read'],
    ['functions.view_file', 'read'],
    ['Grep', 'search'],
    ['Glob', 'search'],
    ['Bash', 'command'],
    ['functions.exec_command', 'command'],
    ['Edit', 'edit'],
    ['apply_patch', 'edit'],
    ['web_search', 'web'],
    ['Mystery', 'other'],
  ] as const)('reads %s as a %s call', (name, kind) => {
    expect(toolKind(tool(name, {}))).toBe(kind);
  });

  it('reads delegation and task lists from their recorded activity, and MCP from its server', () => {
    expect(toolKind(tool('Agent', { description: 'Review', prompt: 'Review.' }))).toBe('subagent');
    expect(toolKind(tool('wait', { ids: ['thread_1'] }))).toBe('subagent');
    expect(toolKind(tool('TodoWrite', { todos: [{ content: 'Plan', status: 'pending' }] }))).toBe(
      'tasks',
    );
    // An MCP tool is one whatever it is named, even like a runtime's own tool.
    expect(toolKind(tool('mcp__tracker__task', { description: 'File it' }))).toBe('mcp');
    expect(toolKind(tool('read', { path: 'a' }, { mcpServer: 'files' }))).toBe('mcp');
  });
});

describe('tool attention from recorded result evidence', () => {
  it.each(['failed', 'waiting'] as const)(
    'preserves %s calls even when an output preview exists',
    (resultState) => {
      expect(toolNeedsAttention(tool('Read', {}, { resultState, output: ['A preview'] }))).toBe(
        true,
      );
    },
  );

  it('preserves recorded errors and calls missing result evidence', () => {
    expect(
      toolNeedsAttention(tool('Bash', {}, { resultState: 'received', outputIsError: true })),
    ).toBe(true);
    expect(toolNeedsAttention(tool('Bash', { command: 'echo success' }))).toBe(true);
  });

  it('accepts received states and recorded results including an empty result', () => {
    expect(toolNeedsAttention(tool('Read', {}, { resultState: 'received' }))).toBe(false);
    expect(toolNeedsAttention(tool('Read', {}, { output: ['file content'] }))).toBe(false);
    expect(toolNeedsAttention(tool('Read', {}, { output: [] }))).toBe(false);
  });
});
