// A read of the server is declared once, with `keptRead` (`adminKept` in the admin console), and
// shown with `useRead`. So a function of `lib/api` whose name says that it reads (`getX`, `listX`
// or `searchX`) is called only in such a declaration. reads.json lists the modules that called one
// elsewhere when the rule was made, so the list only gets shorter. Some of them stay: the session,
// a terminal and the event log of a turn are read in ways of their own.

import ts from 'typescript';
import { describe, expect, it } from 'vitest';
import { read, sources } from '@/design/tests/colorTestSupport';
import exceptions from './reads.json';

const READS = /^(get|list|search)[A-Z]/;
const DECLARES = new Set(['keptRead', 'adminKept']);
const TEST_SUPPORT = /^test\/|\/__tests__\/|Test(?:Support|Fixtures|Helpers)\.tsx?$/;

/** The read functions that `source` imports and calls, or passes on, outside a declaration. */
function readsElsewhere(source: string): string[] {
  const tree = ts.createSourceFile('a.tsx', source, ts.ScriptTarget.Latest, true);
  const imported = new Set<string>();
  const found = new Set<string>();
  const visit = (node: ts.Node) => {
    if (ts.isImportDeclaration(node)) {
      const names = node.importClause?.namedBindings;
      const from = (node.moduleSpecifier as ts.StringLiteral).text;
      if (!/(^|\/)lib\/api(\/|$)/.test(from) || !names) return;
      // Through `import * as api` a read could not be told from the rest.
      if (ts.isNamespaceImport(names)) found.add(names.name.text);
      else
        for (const { name, propertyName } of names.elements) {
          if (READS.test((propertyName ?? name).text)) imported.add(name.text);
        }
      return;
    }
    if (ts.isTypeNode(node)) return;
    if (ts.isCallExpression(node) && DECLARES.has(node.expression.getText())) return;
    if (ts.isIdentifier(node) && imported.has(node.text)) found.add(node.text);
    ts.forEachChild(node, visit);
  };
  visit(tree);
  return [...found];
}

describe('reads of the server', () => {
  it('are declared once, but for the modules listed', () => {
    const modules = sources().filter(
      (path) => !path.startsWith('lib/api/') && !TEST_SUPPORT.test(path),
    );
    expect(modules.length).toBeGreaterThan(100);
    expect(
      modules.filter((path) => readsElsewhere(read(path)).length > 0).sort(),
      'Declare a new read with keptRead and show it with useRead. Remove a module from reads.json ' +
        'once it no longer reads by itself.',
    ).toEqual(exceptions);
  });

  it('are found by the name of the function', () => {
    const from = (names: string, code: string, path = '@/lib/api/teams') =>
      readsElsewhere(`import { ${names} } from '${path}';\n${code}`);
    expect(from('listTeams', 'const teams = await listTeams();')).toEqual(['listTeams']);
    expect(from('listTeams as teamsOf', 'const load = teamsOf;')).toEqual(['teamsOf']);
    expect(readsElsewhere("import * as teams from '@/lib/api/teams';")).toEqual(['teams']);

    expect(from('listTeams', "export const teams = keptRead('teams', () => listTeams());")).toEqual(
      [],
    );
    expect(from('deleteTeam', 'await deleteTeam(id);')).toEqual([]);
    expect(from('listTeams', 'type Teams = ReturnType<typeof listTeams>;')).toEqual([]);
    expect(from('getErrorMessage', 'getErrorMessage(cause);', '@/lib/utils/errors')).toEqual([]);
  });
});
