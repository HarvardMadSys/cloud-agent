// Gives VS Code's modules the `fetch` of `editorNetwork.ts` in place of the browser's, which would
// send the owner's session to any address an extension names. See that file.

const NAMES = ['fetch', 'XMLHttpRequest', 'WebSocket'];
const NETWORK = require.resolve('../src/components/features/agents/vscode/editorNetwork.ts');

module.exports = function limitNetwork(source) {
  const used = NAMES.filter((name) => new RegExp(`(?<![.\\w$])${name}\\b`).test(source));
  if (!used.length) return source;
  if (!/^\s*(import|export)\b/m.test(source)) {
    throw new Error(`${this.resourcePath} uses ${used.join(', ')} and is not an ES module.`);
  }
  const from = JSON.stringify(this.utils.contextify(this.context, NETWORK));
  return `import { ${used.join(', ')} } from ${from};${source}`;
};
