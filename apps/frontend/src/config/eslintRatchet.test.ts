// `eslint-ratchet.json` raises the complexity and size limits for files that
// were already over them (#771). ESLint ignores an entry that matches no file,
// so an entry left behind by a deleted or renamed file would quietly lend its
// higher limit to the next file created at that path.
//
// ESLint only fails a file that is over its entry. An entry above its file's
// value would leave room for the file to grow back, so each entry is also
// checked against its file: it must equal the file's value, and it is removed
// once the file is back within the default.

import { existsSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { relative, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const FRONTEND = resolve(__dirname, '../..');
const RULES = ['complexity', 'max-lines'] as const;

type Rule = (typeof RULES)[number];

/** The value in each rule's message, which a limit of 0 makes ESLint report. */
const VALUE_PATTERNS: Record<Rule, RegExp> = {
  complexity: /complexity of (\d+)/,
  'max-lines': /too many lines \((\d+)\)/,
};

interface Limits {
  complexity?: 'off' | ['error', number];
  'max-lines'?: 'off' | ['error', { max: number }];
}

interface Override {
  files: string[];
  rules: Limits;
}

interface LintResult {
  filePath: string;
  messages: Array<{ ruleId: string | null; message: string }>;
}

// ESLint 8 ships no type declarations, so this types the one class the test uses.
const { ESLint } = createRequire(resolve(FRONTEND, 'package.json'))('eslint') as {
  ESLint: new (options: object) => { lintFiles(files: string[]): Promise<LintResult[]> };
};

const ratchet = JSON.parse(readFileSync(resolve(FRONTEND, 'eslint-ratchet.json'), 'utf8')) as {
  rules: Limits;
  overrides: Override[];
};

function isGlob(pattern: string): boolean {
  return pattern.includes('*');
}

/** The files an entry names, without its globs. */
function namedFiles(override: Override): string[] {
  return (
    override.files
      .filter((pattern) => !isGlob(pattern))
      // A dynamic route segment is escaped in the glob: `\[threadId\]`.
      .map((pattern) => pattern.replace(/\\([[\]])/g, '$1'))
  );
}

function limit(limits: Limits, rule: Rule): number | undefined {
  const setting = limits[rule];
  if (setting === undefined || setting === 'off') {
    return undefined;
  }
  const [, option] = setting;
  return typeof option === 'number' ? option : option.max;
}

/**
 * Each file's highest function complexity and its line count, as ESLint
 * measures them. Only these two rules run, each with a limit of 0, so ESLint
 * reports every function and every file with its value. The parser and its
 * options are the ones `.eslintrc.json` sets.
 */
async function measure(files: string[]): Promise<Map<string, Record<Rule, number>>> {
  const eslintrc = JSON.parse(readFileSync(resolve(FRONTEND, '.eslintrc.json'), 'utf8')) as {
    parser: string;
    parserOptions: object;
  };
  const eslint = new ESLint({
    cwd: FRONTEND,
    useEslintrc: false,
    overrideConfig: {
      parser: eslintrc.parser,
      parserOptions: eslintrc.parserOptions,
      rules: { complexity: ['error', 0], 'max-lines': ['error', { max: 0 }] },
    },
  });
  const results = await eslint.lintFiles(files);
  return new Map(
    results.map(({ filePath, messages }) => {
      const name = relative(FRONTEND, filePath).replaceAll('\\', '/');
      const values: Record<Rule, number> = { complexity: 0, 'max-lines': 0 };
      for (const { ruleId, message } of messages) {
        if (ruleId === null) {
          // A parse error, or a file ESLint ignores.
          throw new Error(`${name}: ESLint did not measure it: ${message}`);
        }
        if (ruleId !== 'complexity' && ruleId !== 'max-lines') {
          continue;
        }
        const [, value] = VALUE_PATTERNS[ruleId].exec(message) ?? [];
        if (value === undefined) {
          // ESLint worded the message differently, for example after an upgrade.
          throw new Error(`${name}: no ${ruleId} value in ESLint's message: ${message}`);
        }
        values[ruleId] = Math.max(values[ruleId], Number(value));
      }
      return [name, values];
    }),
  );
}

describe('eslint-ratchet.json', () => {
  it('names only files that exist', () => {
    const named = ratchet.overrides.flatMap(namedFiles);

    expect(named.length).toBeGreaterThan(0);
    expect(named.filter((path) => !existsSync(resolve(FRONTEND, path)))).toEqual([]);
  });

  // The test below measures named files only. The test-file exemption may use a
  // glob because it turns complexity off.
  it('raises a limit only for files it names one by one', () => {
    const globLimits = ratchet.overrides.flatMap((override) =>
      RULES.flatMap((rule) => {
        const listed = limit(override.rules, rule);
        if (listed === undefined) {
          return [];
        }
        return override.files
          .filter(isGlob)
          .map(
            (pattern) =>
              `${pattern}: a glob sets ${rule} to ${listed}, which cannot be checked ` +
              'against a file. List the files by name.',
          );
      }),
    );

    expect(globLimits).toEqual([]);
  });

  // ESLint parses each listed file. That takes a few seconds, longer on a busy
  // CI host, so this test has more time than the suite's default.
  it('lists each file at its real value, and only while it is over the default', async () => {
    const entries = ratchet.overrides.flatMap((override) =>
      RULES.flatMap((rule) => {
        const listed = limit(override.rules, rule);
        if (listed === undefined) {
          return [];
        }
        // The test above reports a missing file.
        return namedFiles(override)
          .filter((file) => existsSync(resolve(FRONTEND, file)))
          .map((file) => ({ file, rule, listed }));
      }),
    );
    const measured = await measure([...new Set(entries.map(({ file }) => file))]);

    const loose = entries.flatMap(({ file, rule, listed }) => {
      const real = measured.get(file)?.[rule];
      const defaultLimit = limit(ratchet.rules, rule) ?? 0;
      if (real === undefined) {
        return [`${file}: ESLint returned no result for it.`];
      }
      if (real <= defaultLimit) {
        return [
          `${file}: ${rule} is listed at ${listed} and the file's real value is ${real}, ` +
            `within the default of ${defaultLimit}. Remove the entry.`,
        ];
      }
      if (real < listed) {
        return [
          `${file}: ${rule} is listed at ${listed} and the file's real value is ${real}. ` +
            `Lower the entry to ${real}.`,
        ];
      }
      return [];
    });

    expect(entries.length).toBeGreaterThan(0);
    expect(loose).toEqual([]);
  }, 60_000);
});
