import { crc32, deflateSync } from 'node:zlib';

import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// GFM puts footnotes under a visually hidden, absolutely positioned heading; placed against the
// full-screen pane instead of the document, it made the pane scroll its tab bar out of the window.

const DOCUMENT = [
  '# Notes',
  '',
  'Jump to [the end](#the-end).',
  '',
  ...Array.from({ length: 60 }, (_, line) => `Line ${line + 1} of the notes.\n`),
  '## The end',
  '',
  'A claim.[^why]',
  '',
  '[^why]: The reason for it.',
].join('\n');

function png(width: number, height: number) {
  const chunk = (type: string, data: Buffer) => {
    const typed = Buffer.concat([Buffer.from(type, 'latin1'), data]);
    const length = Buffer.alloc(4);
    length.writeUInt32BE(data.length);
    const check = Buffer.alloc(4);
    check.writeUInt32BE(crc32(typed));
    return Buffer.concat([length, typed, check]);
  };
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header.set([8, 2], 8); // Eight bits a channel, RGB; the rest are zero.
  const row = Buffer.alloc(1 + width * 3); // Each row starts with filter 0.
  for (let x = 0; x < width; x += 1) row.set([0x63, 0x66, 0xf1], 1 + x * 3);
  const bytes = Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', header),
    chunk('IDAT', deflateSync(Buffer.concat(Array.from({ length: height }, () => row)))),
    chunk('IEND', Buffer.alloc(0)),
  ]);
  return {
    content_base64: bytes.toString('base64'),
    media_type: 'image/png',
    size: bytes.length,
    binary: true,
  };
}

type File = { size: number; binary: boolean } & Record<string, unknown>;

async function openFiles(page: Page, files: Record<string, File>) {
  await page.route('**/api/v1/agent/jobs/source/files**', (route) => {
    const path = new URL(route.request().url()).searchParams.get('path') ?? '';
    const root = {
      source: 'workspace',
      path: '',
      kind: 'directory',
      entries: Object.entries(files).map(([name, { size }]) => ({
        name,
        path: name,
        kind: 'file',
        size,
      })),
    };
    const file = { source: 'workspace', path, kind: 'file', truncated: false, ...files[path] };
    return route.fulfill({ json: path ? file : root });
  });
  await page.goto('/source');
  await page.getByRole('button', { name: 'Open workspace' }).click();
  const workspace = page.getByRole('region', { name: 'Task workspace' });
  const views = workspace.getByRole('tablist', { name: 'Workspace views' });
  await views.getByRole('tab', { name: 'Files' }).click();
  return { workspace, views };
}

test.afterEach(noUnknownCalls);

test.use({ viewport: { width: 1280, height: 800 } });

test('full screen covers the window and keeps its tab bar while a document moves within itself', async ({
  page,
}) => {
  const { workspace, views } = await openFiles(page, {
    'NOTES.md': { content: DOCUMENT, size: DOCUMENT.length, binary: false },
  });
  await workspace.getByRole('button', { name: 'NOTES.md' }).click();
  await expect(workspace.getByRole('heading', { name: 'Notes', level: 1 })).toBeVisible();
  await workspace.getByRole('button', { name: 'Full screen' }).click();

  await expect(workspace).toHaveAttribute('data-full-screen', 'true');
  expect(await workspace.boundingBox()).toEqual({ x: 0, y: 0, width: 1280, height: 800 });
  const bar = await views.boundingBox();
  expect(bar?.y).toBe(0);

  // The document has too little below its last heading to bring it to the top.
  await workspace.getByRole('link', { name: 'the end' }).click();

  await expect(workspace.getByRole('heading', { name: 'The end', level: 2 })).toBeInViewport();
  expect(await workspace.evaluate((pane) => pane.scrollTop)).toBe(0);
  expect(await views.boundingBox()).toEqual(bar);
  await expect(workspace.getByRole('button', { name: 'Exit full screen' })).toBeInViewport();

  await views.getByRole('tab', { name: 'Files' }).focus();
  await page.keyboard.press('Escape');

  await expect(workspace).not.toHaveAttribute('data-full-screen');
  await expect(workspace.getByRole('button', { name: 'Full screen' })).toBeVisible();
  expect((await workspace.boundingBox())!.width).toBeLessThan(1280);
});

test('a picture fills the space below its details, keeping its shape and never outgrowing itself', async ({
  page,
}) => {
  const { workspace } = await openFiles(page, {
    'wide.png': png(1600, 1000),
    'icon.png': png(24, 24),
  });

  async function drawn(name: string) {
    await workspace.getByRole('button', { name }).click();
    const picture = workspace.getByRole('img', { name: `Preview of ${name}` });
    await expect
      .poll(() => picture.evaluate((image: HTMLImageElement) => image.naturalWidth))
      .toBeGreaterThan(0);
    return picture.evaluate((image: HTMLImageElement) => {
      const box = image.getBoundingClientRect();
      const space = image.parentElement!.getBoundingClientRect();
      const scale = Math.min(
        (space.width - 32) / image.naturalWidth,
        (space.height - 32) / image.naturalHeight,
        1,
      );
      return {
        width: box.width,
        height: box.height,
        fitted: { width: image.naturalWidth * scale, height: image.naturalHeight * scale },
        offCentre: [
          box.x + box.width / 2 - (space.x + space.width / 2),
          box.y + box.height / 2 - (space.y + space.height / 2),
        ],
      };
    });
  }

  function expectFitted(picture: Awaited<ReturnType<typeof drawn>>) {
    expect(picture.width).toBeCloseTo(picture.fitted.width, 0);
    expect(picture.height).toBeCloseTo(picture.fitted.height, 0);
    for (const offset of picture.offCentre) expect(Math.abs(offset)).toBeLessThanOrEqual(1);
  }

  const beside = await drawn('wide.png');
  expectFitted(beside);

  await workspace.getByRole('button', { name: 'Full screen' }).click();
  await expect(workspace).toHaveAttribute('data-full-screen', 'true');
  const full = await drawn('wide.png');
  expectFitted(full);
  expect(full.height).toBeGreaterThan(Math.max(beside.height, 448));

  const icon = await drawn('icon.png');
  expectFitted(icon);
  expect([icon.width, icon.height]).toEqual([24, 24]);
});
