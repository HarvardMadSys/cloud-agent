import ts from 'typescript';
import { describe, expect, it } from 'vitest';
import { read, sources } from '@/styles/colorTestSupport';

/**
 * What a button sends goes through `useAction`: one request at a time, an error that follows the
 * language, and nothing written once the screen has gone. A flag raised before a request and
 * lowered in a `finally` is that hook written again.
 */

/** Files that keep a flag of their own, by the reason they do. */
const ALLOWED: Record<string, string[]> = {
  'the hook itself': ['lib/useAction.ts'],
  'leaving the page, or a later answer, ends the request, which has an abort signal': [
    'app/(agents)/admin/database/DatabaseBackup.tsx',
    'app/(agents)/admin/database/DatabaseExplorer.tsx',
    'app/(agents)/admin/database/PgAdminTools.tsx',
    'app/(agents)/admin/measurements/MeasurementControlPanel.tsx',
    'app/(agents)/admin/sandboxes/BatchSandboxManagement.tsx',
    'app/(agents)/admin/sandboxes/SandboxManagement.tsx',
    'app/(agents)/admin/sandboxes/[sandboxId]/deletionRequest.ts',
    'app/(agents)/admin/settings/ApplicationSettings.tsx',
    'components/features/agents/conversation/ThreadActions.tsx',
    'components/features/settings/MemoryScopePanel.tsx',
    'components/features/settings/ProfileSettings.tsx',
  ],
  'the answer counts only for the task, workspace, link or account it was asked for': [
    'components/features/agents/composer/usePromptRewrite.ts',
    'components/features/agents/conversation/useSideChatSend.ts',
    'components/features/agents/job-detail/useFollowUpSend.ts',
    'components/features/agents/mcp/useThreadComposerMcp.ts',
    'components/features/agents/ssh/useComposerSsh.ts',
    'components/features/agents/workspace/TerminalWorkspace.tsx',
    'components/features/settings/NotificationSettings.tsx',
    'components/features/teams/JoinTeamView.tsx',
  ],
  'several requests in turn, each with a failure of its own': [
    'app/(agents)/admin/hosts/AddComputeServer.tsx',
    'app/(agents)/admin/hosts/SavedConnections.tsx',
  ],
  'the outcome goes back to the part that asked, which shows it': [
    'app/(agents)/admin/settings/ReviewedEditing.tsx',
    'app/(agents)/admin/settings/page.tsx',
    'app/(agents)/admin/settings/useRuntimeUpgrades.ts',
    'components/features/agents/composer/usePendingMessages.ts',
  ],
  'several rows may be out at once': ['components/features/agents/sidebar/conversationActions.ts'],
  'its failure takes the place of the one the page read with': [
    'components/features/settings/IntegrationsView.tsx',
  ],
  'it goes on after the card has gone, and the page says how it went': [
    'components/features/settings/ModelConnectionCard.tsx',
    'components/features/settings/ModelConnectionForm.tsx',
  ],
  'typing sends it, not a button': ['components/features/agents/mcp/McpImportStep.tsx'],
};

/** A read says so in its flag's name; it is no press of a button. */
const READ = /Loading|Reading|LoadMode|Refreshing/;
const LOWERED = new Set(['false', 'null', 'undefined', "''"]);

/** The state `node` sets, up to a value that means something is out, or down again. */
function setters(node: ts.Node, down: boolean): Set<string> {
  const names = new Set<string>();
  const visit = (child: ts.Node) => {
    if (ts.isCallExpression(child) && ts.isIdentifier(child.expression)) {
      const { text } = child.expression;
      const [value] = child.arguments;
      if (/^set[A-Z]/.test(text) && value && LOWERED.has(value.getText()) === down) names.add(text);
    }
    ts.forEachChild(child, visit);
  };
  visit(node);
  return names;
}

/** The flags `source` lowers in a `finally` of the function that raised them. */
function flagsByHand(source: string): string[] {
  if (!/\bfinally\b/.test(source)) return [];
  const found = new Set<string>();
  const visit = (node: ts.Node, inside: ts.Node | null) => {
    const end = ts.isTryStatement(node)
      ? node.finallyBlock
      : ts.isCallExpression(node) &&
          ts.isPropertyAccessExpression(node.expression) &&
          node.expression.name.text === 'finally'
        ? node.arguments[0]
        : undefined;
    if (end && inside) {
      const raised = setters(inside, false);
      for (const name of setters(end, true)) {
        if (raised.has(name) && !READ.test(name)) found.add(name);
      }
    }
    ts.forEachChild(node, (child) => visit(child, ts.isFunctionLike(node) ? node : inside));
  };
  visit(
    ts.createSourceFile('page.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX),
    null,
  );
  return [...found];
}

describe('requests from a button', () => {
  it('go through useAction', () => {
    const files = sources();
    expect(files.length).toBeGreaterThan(100);
    const found = files.filter((path) => flagsByHand(read(path)).length > 0).sort();
    expect(found).toEqual(Object.values(ALLOWED).flat().sort());
  });

  it('are found when a function raises a flag and lowers it in the end', () => {
    const handler = (body: string) => `function Page() { const save = async () => { ${body} }; }`;
    expect(
      flagsByHand(handler('setBusy(true); try { await send(); } finally { setBusy(false); }')),
    ).toEqual(['setBusy']);
    expect(
      flagsByHand(handler('setBusy(row.id); void send().finally(() => setBusy(null));')),
    ).toEqual(['setBusy']);

    // A read, and a question taken away once it is answered.
    expect(
      flagsByHand(handler('setLoading(true); try { await get(); } finally { setLoading(false); }')),
    ).toEqual([]);
    expect(flagsByHand(handler('try { await send(); } finally { setConfirming(false); }'))).toEqual(
      [],
    );
  });
});
