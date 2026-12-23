/** A line that only says which file or address an image was copied from. */
function namesASource(line: string, images: File[]): boolean {
  const name = line.split(/[\\/]/).at(-1);
  return /^(https?|file):\S+$/i.test(line) || images.some((image) => image.name === name);
}

/**
 * Whether the clipboard holds text of its own. A spreadsheet, a slide or a document puts a picture
 * of the copied text beside it.
 */
function hasOwnText(clipboard: DataTransfer, images: File[]): boolean {
  const lines = (clipboard.getData?.('text/plain') ?? '').split(/\r?\n/).map((line) => line.trim());
  return lines.some((line) => line && !namesASource(line, images));
}

/**
 * The images to attach from a paste: none when they come with text, which goes in the box.
 * Synchronous: the paste event owns the files only while it runs.
 */
export function imagesFromClipboard(clipboard: DataTransfer): File[] {
  const items = Array.from(clipboard.items ?? [])
    .filter((item) => item.kind === 'file')
    .map((item) => item.getAsFile())
    .filter((file): file is File => file !== null && file.type.startsWith('image/'));
  const files = Array.from(clipboard.files ?? []).filter((file) => file.type.startsWith('image/'));
  // Two views of the same clipboard: keep the more complete one, without uploading files twice.
  const images = files.length >= items.length ? files : items;
  if (images.length === 0 || hasOwnText(clipboard, images)) return [];

  return images.map((file) => {
    const subtype = file.type.slice('image/'.length);
    const extension =
      file.name.match(/\.[a-z0-9]+$/i)?.[0] ??
      (subtype === 'jpeg'
        ? '.jpg'
        : subtype === 'svg+xml'
          ? '.svg'
          : /^[a-z0-9]+$/i.test(subtype)
            ? `.${subtype}`
            : '');
    // Screenshots all arrive as "image.png"; upload paths must be unique within a conversation.
    const id =
      globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    return new File([file], `pasted-image-${id}${extension}`, {
      type: file.type,
      lastModified: file.lastModified,
    });
  });
}
