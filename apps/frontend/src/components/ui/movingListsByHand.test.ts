import ts from 'typescript';
import { describe, expect, it } from 'vitest';
import { read, sources } from '@/design/tests/colorTestSupport';

/**
 * Fails when a list whose rows can go, a section that opens in place, or what a table row opens is
 * drawn without the part that moves it: it would jump where the same thing slides elsewhere.
 */

const files = sources().map((path) => [path, read(path)] as const);

function filesWhere(found: (text: string) => boolean): string[] {
  expect(files.length).toBeGreaterThan(100);
  return files
    .filter(([, text]) => found(text))
    .map(([path]) => path)
    .sort();
}

/** Whether `node` draws a `.map(` itself, not in an element of its own such as a row's menu. */
function maps(node: ts.Node): boolean {
  if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node)) return false;
  const called = ts.isCallExpression(node) && node.expression;
  if (called && ts.isPropertyAccessExpression(called) && called.name.text === 'map') return true;
  return ts.forEachChild(node, maps) ?? false;
}

/** Whether a source draws a list as a `SettingsGroup`, by its tag or its rows, without `rows`. */
function hasUnnamedRows(source: string): boolean {
  if (!source.includes('<SettingsGroup')) return false;
  const visit = (node: ts.Node): boolean => {
    if (ts.isJsxElement(node) && node.openingElement.tagName.getText() === 'SettingsGroup') {
      const said = new Map(
        node.openingElement.attributes.properties
          .filter(ts.isJsxAttribute)
          .map((given) => [given.name.getText(), given.initializer?.getText()]),
      );
      const list = /^"[uo]l"$/.test(said.get('as') ?? '') || node.children.some(maps);
      if (list && !said.has('rows')) return true;
    }
    return ts.forEachChild(node, visit) ?? false;
  };
  return visit(
    ts.createSourceFile('page.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX),
  );
}

describe('lists and sections that move', () => {
  it('open the details of a table row with TableDetailRow', () => {
    expect(filesWhere((text) => /<td[^>]*\bcolSpan=/.test(text))).toEqual([
      // What went wrong for an agent, or is under way: nobody opens it.
      'app/(agents)/admin/agents/AgentTable.tsx',
      // One cell where two columns say the same.
      'app/(agents)/admin/users/ActionComparison.tsx',
      // Lines of a timetable that are always there.
      'components/features/agents/trajectory/SetupStepDetails.tsx',
      'components/ui/TableDetailRow.tsx',
    ]);
  });

  it('ask a question in place inside Disclosing, or in the details of a SettingsRow', () => {
    const asks = (text: string) =>
      /<ConfirmInline\b/.test(text) && !/<Disclosing|\bdetails=\{/.test(text);
    expect(filesWhere(asks)).toEqual([
      // Asked in the place of the buttons that raised it.
      'app/(agents)/admin/users/AccountActions.tsx',
    ]);
  });

  it('say which rows a group has, where they can come and go', () => {
    expect(filesWhere(hasUnnamedRows)).toEqual([
      // As many as there are providers, steps, shortcuts.
      'components/features/settings/GettingStartedSettings.tsx',
      'components/features/settings/IntegrationsView.tsx',
      'components/features/settings/KeyboardShortcutsSettings.tsx',
      // Nothing here adds or removes one: models an administrator chose, requests a team answers.
      'components/features/settings/ProvidedModelsCard.tsx',
      'components/features/teams/TeamsSettingsView.tsx',
    ]);
  });

  it('are found when a group does not say its rows, and only then', () => {
    const rows = '{items.map((item) => <SettingsRow key={item.id} />)}';
    const none = '{items.length === 0 ? <SettingsRow description="None" /> : null}';
    const found = (attributes: string, children: string) =>
      hasUnnamedRows(`const a = <SettingsGroup${attributes}>${children}</SettingsGroup>;`);
    expect(found('', rows)).toBe(true);
    expect(found('', none + rows)).toBe(true);
    expect(found('', `{items.length > 0 ? <>${rows}</> : null}`)).toBe(true);
    expect(found(' as="ul"', '<InvitationList invitations={items} />')).toBe(true);
    expect(found(' onClick={() => press()} as="ul"', none)).toBe(true);

    expect(found(' as="ul" rows={items.map((item) => item.id)}', none + rows)).toBe(false);
    expect(found('', none)).toBe(false);
    expect(found('', `<SettingsRow title="Model"><select>${rows}</select></SettingsRow>`)).toBe(
      false,
    );
  });
});
