/**
 * A list's first `count` pages, each read from the cursor the one before it gave. Fewer when the
 * list ends sooner, or when there is nothing to read.
 */
export async function readPages<P>(
  count: () => number,
  read: (cursor: string | null) => Promise<P | null>,
  nextCursor: (page: P) => string | null,
): Promise<P[]> {
  const pages: P[] = [];
  let cursor: string | null = null;
  do {
    const page = await read(cursor);
    if (!page) break;
    pages.push(page);
    cursor = nextCursor(page);
  } while (cursor && pages.length < count());
  return pages;
}
