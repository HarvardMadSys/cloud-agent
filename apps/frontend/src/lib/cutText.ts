/** At most the first `limit` UTF-16 units of `text`, one fewer where that would halve an emoji. */
export function cutText(text: string, limit: number): string {
  // Above U+FFFF, the character at the last unit kept is half outside.
  const halves = (text.codePointAt(limit - 1) ?? 0) > 0xffff;
  return text.slice(0, halves ? limit - 1 : limit);
}

/** What a task is called until it has a title: the start of its prompt's first line. */
export function promptTitle(prompt: string): string {
  return cutText(prompt.split('\n')[0], 80);
}
