const SAID = ['aria-label', 'placeholder', 'title', 'alt'];

/**
 * The words in Latin letters that `root` shows or says to a screen reader, without `kept`: names,
 * code and what the reader wrote. Empty for a screen that is all in Chinese.
 */
export function englishLeft(root: Element, kept: readonly string[]): string[] {
  const texts: string[] = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) texts.push(walker.currentNode.nodeValue ?? '');
  for (const element of root.querySelectorAll('*')) {
    for (const name of SAID) texts.push(element.getAttribute(name) ?? '');
  }
  const longest = [...kept].sort((a, b) => b.length - a.length);
  return texts
    .map((text) => longest.reduce((left, word) => left.replaceAll(word, ' '), text).trim())
    .filter((text) => /[A-Za-z]{2}/.test(text));
}
