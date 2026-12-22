/** `object` is `source`, counting in `reads` how often `key` is read: once or more per drawing. */
export function countReads<T extends object>(source: T, key: keyof T) {
  const counted = { reads: 0, object: { ...source } };
  Object.defineProperty(counted.object, key, {
    enumerable: true,
    get: () => {
      counted.reads += 1;
      return source[key];
    },
  });
  return counted;
}
