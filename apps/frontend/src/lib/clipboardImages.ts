/** Synchronous: the paste event owns the files only while it runs. */
export function imagesFromClipboard(clipboard: DataTransfer): File[] {
  const items = Array.from(clipboard.items ?? [])
    .filter((item) => item.kind === 'file')
    .map((item) => item.getAsFile())
    .filter((file): file is File => file !== null && file.type.startsWith('image/'));
  const files = Array.from(clipboard.files ?? []).filter((file) => file.type.startsWith('image/'));
  // Two views of the same clipboard: keep the more complete one, without uploading files twice.
  const images = files.length >= items.length ? files : items;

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
