import { fileURLToPath } from 'node:url';
import { ESLint } from 'eslint';
import { describe, expect, it } from 'vitest';

// The guard is a `no-restricted-syntax` selector in .eslintrc.json. It reads the class strings in
// the element's own `className`; it cannot see one held in a constant or passed as a prop, or text
// that is not literal.
const eslint = new ESLint({ cwd: fileURLToPath(new URL('..', import.meta.url)) });

const MESSAGE =
  'Text of more than six words is a sentence or a description: set it in text-secondary. The muted ink (text-muted, or text-gray-500 or text-zinc-500) is for timestamps, counts, keyboard hints and placeholders.';

async function lint(lines) {
  const code = [
    'export function Example({ on }: { on: boolean }) {',
    '  return (',
    '    <div>',
    ...lines.map((line) => `      ${line}`),
    '    </div>',
    '  );',
    '}',
    '',
  ].join('\n');
  const [result] = await eslint.lintText(code, { filePath: 'src/components/Example.tsx' });
  return result.messages.filter((message) => message.ruleId === 'no-restricted-syntax');
}

const SENTENCE = 'Suggestions will appear when your activity provides enough context.';

describe('tertiary ink lint guard', () => {
  it('rejects a sentence set in the muted ink', async () => {
    const messages = await lint([`<p className="text-sm text-muted">${SENTENCE}</p>`]);
    expect(messages).toEqual([
      expect.objectContaining({
        ruleId: 'no-restricted-syntax',
        severity: 2,
        line: 4,
        message: MESSAGE,
      }),
    ]);
  });

  it('reads the muted ink in cn(), a template literal and its older spellings', async () => {
    const messages = await lint([
      `<p className={cn('text-xs', on && 'text-muted')}>${SENTENCE}</p>`,
      `<p className={\`text-xs \${on ? 'text-muted' : ''}\`}>${SENTENCE}</p>`,
      `<p className="text-xs text-gray-500 dark:text-gray-400">${SENTENCE}</p>`,
      `<p className="text-xs text-zinc-500 dark:text-zinc-400">${SENTENCE}</p>`,
      `<p className="text-muted"><b>Note:</b> ${SENTENCE}</p>`,
    ]);
    expect(messages.map(({ line, message }) => ({ line, message }))).toEqual(
      [4, 5, 6, 7, 8].map((line) => ({ line, message: MESSAGE })),
    );
  });

  it('accepts meta in the muted ink and sentences in the secondary ink', async () => {
    const messages = await lint([
      '<span className="text-xs text-muted">Updated three minutes ago</span>',
      '<kbd className="text-muted">Shift Enter</kbd>',
      `<p className="text-sm text-secondary">${SENTENCE}</p>`,
      `<p className="hover:text-muted">${SENTENCE}</p>`,
      '<p className="text-muted">{t(\'home.suggestions.empty\')}</p>',
    ]);
    expect(messages).toEqual([]);
  });

  it('cannot see a class list in a constant or a prop', async () => {
    // Its limits: a sentence in the muted ink that it lets through.
    const messages = await lint([
      `<p className={MUTED_NOTE}>${SENTENCE}</p>`,
      `<p className={className}>${SENTENCE}</p>`,
    ]);
    expect(messages).toEqual([]);
  });
});
