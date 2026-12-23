// Next 15 leaves the nonce out of the preload links of `next/dynamic`, so the
// Content-Security-Policy blocks them: the browser logs an error and fetches the code later. This
// webpack loader makes the change to `lazy-dynamic/preload-chunks.js` that Next 16 has. The nonce
// comes from the context `next/script` reads it from.
//
// The build stops here when an upgrade of Next changes the lines patched or passes a nonce itself.
// In the second case, remove this file, its test and its rule in `next.config.js`. The test also
// notices when the file has moved.

const CHANGES = [
  [
    'const _reactdom = require("react-dom");',
    'const _reactdom = require("react-dom");\n' +
      'const _react = require("react");\n' +
      'const _headmanagercontext = require("../head-manager-context.shared-runtime");',
  ],
  [
    'let { moduleIds } = param;',
    'let { moduleIds } = param;\n' +
      '    const { nonce } = (0, _react.useContext)(_headmanagercontext.HeadManagerContext);',
  ],
  ["fetchPriority: 'low'", "fetchPriority: 'low',\n                    nonce"],
];

module.exports = function addPreloadNonce(source) {
  if (source.includes('nonce')) {
    throw new Error(
      `${this.resourcePath} passes a nonce itself. Remove scripts/preload-nonce-loader.js.`,
    );
  }
  return CHANGES.reduce((text, [from, to]) => {
    if (text.split(from).length !== 2) {
      throw new Error(
        `${this.resourcePath} no longer has ${JSON.stringify(from)} once. ` +
          'See scripts/preload-nonce-loader.js.',
      );
    }
    return text.replace(from, to);
  }, source);
};
