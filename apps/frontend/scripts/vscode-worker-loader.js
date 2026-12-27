// Lets an extension start a worker of its own, such as a language server. Open VSX serves a script
// as plain text, which a browser's `importScripts` refuses, so the worker reads the text itself.

const NATIVE = 'const nativeImportScripts = importScripts.bind(self);';
const BY_TEXT = `const load = importScripts.bind(self);
const nativeImportScripts = (...urls) => load(...urls.map((url) => {
  if (String(url).startsWith('blob:')) return url;
  const request = new XMLHttpRequest();
  request.open('GET', url, false);
  request.send();
  if (request.status !== 200) throw new Error(url + ' answered ' + request.status);
  return URL.createObjectURL(new Blob([request.responseText], { type: 'text/javascript' }));
}));`;

module.exports = function importScriptsAsText(source) {
  if (!source.includes(NATIVE)) {
    throw new Error(`${this.resourcePath} no longer starts workers as this loader expects.`);
  }
  return source.replace(NATIVE, () => BY_TEXT);
};
