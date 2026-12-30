import type { Locator, Page } from '@playwright/test';
import { noUnknownCalls, openWorkspace } from './fixture';
import { expect, test } from './network-change';
import { openFiles } from './workspaceFiles';

// What an analysis leaves behind, read on a phone: its table, its plot and its notebook.

const text = (content: string) => ({ content, size: content.length, binary: false });

const TABLE = [
  ['model', 'accuracy', 'loss', 'seconds', 'note'].join(','),
  ...Array.from({ length: 120 }, (_, row) =>
    [`run-${row}`, (row * 37) % 101, 0.5 + row / 1000, 1200 + row, 'a note of some length'].join(
      ',',
    ),
  ),
].join('\n');

const PLOT =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">' +
  '<script>document.title = "ran"</script><path d="M0 100 L200 0" stroke="black"/></svg>';

const NOTEBOOK = JSON.stringify({
  nbformat: 4,
  metadata: { language_info: { name: 'python' } },
  cells: [
    { cell_type: 'markdown', source: '# Results\n\nThe second run is better.' },
    {
      cell_type: 'code',
      execution_count: 12,
      source: `import pandas as pd\nframe = pd.read_csv("${'long/'.repeat(30)}rows.csv")`,
      outputs: [
        { output_type: 'stream', name: 'stdout', text: `${'column  '.repeat(30)}\n1  2  3` },
        { output_type: 'display_data', data: { 'image/svg+xml': PLOT } },
        {
          output_type: 'display_data',
          data: { 'text/html': '<img src=x onerror="document.title = `ran`">' },
        },
      ],
    },
  ],
});

/** The width of a picture's own: an SVG is in a frame. */
async function drawnWidth(picture: Locator): Promise<number> {
  const framed = await picture.evaluate((node) => node.tagName === 'IFRAME');
  const image = framed ? picture.contentFrame().locator('img') : picture;
  return image.evaluate((node: HTMLImageElement) => node.naturalWidth);
}

test.afterEach(noUnknownCalls);

test.use({ viewport: { width: 390, height: 844 } });

test('a table scrolls under its headings, a plot fits, and a notebook reads down', async ({
  page,
}, info) => {
  const { workspace } = await openFiles(page, {
    'rows.csv': text(TABLE),
    'plot.svg': text(PLOT),
    'work.ipynb': text(NOTEBOOK),
  });
  const title = await page.title();
  const shot = (name: string) => page.screenshot({ path: info.outputPath(`${name}.png`) });
  const back = () => workspace.getByRole('button', { name: 'Back to file list' }).click();

  await workspace.getByRole('button', { name: 'rows.csv' }).click();
  const rows = workspace.getByRole('region', { name: 'Rows of rows.csv' });
  await rows.getByRole('columnheader', { name: 'accuracy' }).getByRole('button').click();
  await expect(rows.getByRole('row').nth(1)).toContainText('run-0');
  const heading = rows.getByRole('columnheader', { name: 'model' });
  const before = await heading.boundingBox();
  await rows.evaluate((box) => box.scrollTo({ top: 1500 }));
  expect(await rows.evaluate((box) => box.scrollTop)).toBe(1500);
  expect(await heading.boundingBox()).toEqual(before);
  // Its columns pass sideways in the table alone.
  expect(await rows.evaluate((box) => box.scrollWidth > box.clientWidth)).toBe(true);
  await expect(workspace.getByRole('link', { name: 'Download file' })).toBeInViewport();
  await shot('table');
  await back();

  await workspace.getByRole('button', { name: 'plot.svg' }).click();
  const plot = workspace.getByRole('img', { name: 'Preview of plot.svg' });
  await expect.poll(() => drawnWidth(plot)).toBeGreaterThan(0);
  await expect(plot).toBeInViewport({ ratio: 1 });
  expect((await plot.boundingBox())!.width).toBeGreaterThan(300);
  await shot('plot');
  await back();

  await workspace.getByRole('button', { name: 'work.ipynb' }).click();
  await expect(workspace.getByRole('heading', { name: 'Results' })).toBeVisible();
  await expect(workspace.getByText('HTML output, not shown')).toBeVisible();
  const pane = workspace.getByRole('region', { name: 'Preview of work.ipynb' });
  expect(await pane.evaluate((box) => box.scrollWidth - box.clientWidth)).toBe(0);
  const picture = workspace.getByRole('img', { name: 'Output image' });
  await expect.poll(() => drawnWidth(picture)).toBeGreaterThan(0);
  const box = (await picture.boundingBox())!;
  expect(box.width).toBeLessThanOrEqual(390);
  // As tall as the drawing, which is half as tall as it is wide.
  expect(box.height).toBeCloseTo(box.width / 2, 0);
  await shot('notebook');
  expect(await page.title()).toBe(title);
});

/** Two pages: common fonts the file does not hold, Chinese by a named map, and a script. */
function pdf(): Buffer {
  const stream = (body: string) => `<< /Length ${body.length} >>\nstream\n${body}\nendstream`;
  const page = (contents: number) =>
    `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 500] /Contents ${contents} 0 R ` +
    '/Resources << /Font << /F1 7 0 R /F2 8 0 R >> >> >>';
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R /OpenAction << /S /JavaScript /JS (app.alert\\("ran"\\)) >> >>',
    '<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>',
    page(5),
    page(6),
    stream('BT /F1 60 Tf 40 250 Td (Results) Tj /F2 60 Tf 0 -100 Td <7ED3679C> Tj ET'),
    stream('0 0 400 500 re f'),
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    '<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UCS2-H ' +
      '/DescendantFonts [9 0 R] >>',
    '<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light /FontDescriptor 10 0 R ' +
      '/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 2 >> >>',
    '<< /Type /FontDescriptor /FontName /STSong-Light /Flags 4 /FontBBox [0 -200 1000 900] ' +
      '/ItalicAngle 0 /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 >>',
  ];
  let body = '%PDF-1.7\n%\x00\xff\n';
  const offsets = objects.map((object, index) => {
    const at = body.length;
    body += `${index + 1} 0 obj\n${object}\nendobj\n`;
    return at;
  });
  const start = body.length;
  body += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  body += offsets.map((at) => `${String(at).padStart(10, '0')} 00000 n \n`).join('');
  body += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${start}\n%%EOF\n`;
  return Buffer.from(body, 'latin1');
}

/** How much of a drawn page is not white, and whether anything is drawn at all. */
const inked = (canvas: HTMLCanvasElement) => {
  if (!canvas.width) return 0;
  const { data } = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height);
  let dark = 0;
  for (let at = 0; at < data.length; at += 4) if (data[at + 3] > 128 && data[at] < 128) dark += 1;
  return dark / (data.length / 4);
};

test('a PDF shows its pages with their fonts, and one past the limit is read whole', async ({
  page,
}, info) => {
  const bytes = pdf();
  const failures: string[] = [];
  const loaded: string[] = [];
  page.on('dialog', (dialog) => {
    failures.push(`dialog: ${dialog.message()}`);
    void dialog.dismiss();
  });
  page.on('console', (message) => {
    if (message.type() === 'error') failures.push(message.text());
  });
  page.on('response', (response) => loaded.push(new URL(response.url()).pathname));
  const { workspace } = await openFiles(page, {
    'fig.pdf': { content_base64: bytes.toString('base64'), size: bytes.length, binary: true },
    'paper.pdf': { content: null, size: 2_000_000, binary: false, truncated: true },
  });
  await page.route('**/api/v1/agent/jobs/source/files/download**', (route) =>
    route.fulfill({ body: bytes, contentType: 'application/octet-stream' }),
  );
  expect(loaded.filter((path) => path.includes('pdf.worker'))).toEqual([]);

  await workspace.getByRole('button', { name: 'fig.pdf' }).click();
  const first = workspace.getByRole('img', { name: 'Page 1' });
  await expect.poll(() => first.evaluate(inked)).toBeGreaterThan(0.01);
  expect((await first.boundingBox())!.width).toBeLessThanOrEqual(390);
  await expect(workspace.getByText('Page 1 of 2')).toBeVisible();
  expect(loaded.filter((path) => path.includes('pdf.worker'))).not.toEqual([]);
  // The map the Chinese text names, which the file does not hold.
  expect(loaded.filter((path) => path.endsWith('.bcmap'))).not.toEqual([]);
  await page.screenshot({ path: info.outputPath('pdf.png') });

  const pages = workspace.getByRole('region', { name: 'Pages of fig.pdf' });
  await pages.evaluate((box) => box.scrollTo({ top: box.scrollHeight }));
  await expect(workspace.getByText('Page 2 of 2')).toBeVisible();
  await expect
    .poll(() => workspace.getByRole('img', { name: 'Page 2' }).evaluate(inked))
    .toBeGreaterThan(0.95);
  await workspace.getByRole('button', { name: 'Zoom in' }).click();
  await expect(workspace.getByText('Page 2 of 2')).toBeVisible();
  expect(await pages.evaluate((box) => box.scrollWidth > box.clientWidth)).toBe(true);

  await workspace.getByRole('button', { name: 'Back to file list' }).click();
  await workspace.getByRole('button', { name: 'paper.pdf' }).click();
  await expect
    .poll(() => workspace.getByRole('img', { name: 'Page 1' }).evaluate(inked))
    .toBeGreaterThan(0.01);
  expect(failures).toEqual([]);
});

/** Answers Git's reads with `patch`, and each picture with an old and a new one. */
async function changePictures(page: Page, paths: string[], patch: string) {
  const changes = paths.map((path) => ({ code: ' M', path }));
  await page.route(/\/jobs\/source\/git(\/metadata)?(\?|$)/, (route) =>
    route.fulfill({
      json: {
        available: true,
        revision: 'b'.repeat(64),
        branch: 'main',
        changes,
        change_count: changes.length,
        patch,
        commits: [],
      },
    }),
  );
  const image = Buffer.from(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
    'base64',
  );
  const old = PLOT.replace('viewBox="0 0 200 100"', 'width="40" height="30"');
  const file = (url: URL) => {
    if (url.searchParams.get('path') !== 'loss.svg') return image;
    return url.pathname.endsWith('/git/file') ? old : PLOT;
  };
  for (const pattern of [
    '**/jobs/source/git/file?*',
    '**/jobs/source/files/download?*',
    '**/jobs/source/files/image?*',
  ])
    await page.route(pattern, (route) =>
      route.fulfill({
        body: file(new URL(route.request().url())),
        contentType: pattern.includes('image') ? 'image/png' : 'application/octet-stream',
      }),
    );
}

test('a changed plot shows before and after in Diff, one above the other on a phone', async ({
  page,
}, info) => {
  const { workspace } = await openFiles(page, {});
  const title = await page.title();
  const changed = [
    'diff --git a/plot.png b/plot.png',
    'index 1111111..2222222 100644',
    'GIT binary patch',
    'literal 70',
    'zcmeAS@N?(olHy`uVBq!ia0vp^j3CUx0wlM}@Gt=>Zci7-kP61+7cw2;s;>Yx',
    '',
    'diff --git a/loss.svg b/loss.svg',
    'index 1111111..2222222 100644',
    '--- a/loss.svg',
    '+++ b/loss.svg',
    '@@ -1 +1 @@',
    '-<svg>old</svg>',
    '+<svg>new</svg>',
  ].join('\n');
  await changePictures(page, ['plot.png', 'loss.svg'], changed);
  await openWorkspace(page, 'Changes');
  const git = workspace.getByLabel('Git workspace');
  await git.getByRole('button', { name: 'Refresh' }).click();
  for (const path of ['plot.png', 'loss.svg']) {
    const before = git.getByRole('img', { name: `${path} before the change` });
    const after = git.getByRole('img', { name: `${path} after the change` });
    for (const side of [before, after])
      await expect.poll(() => drawnWidth(side)).toBeGreaterThan(0);
    const [above, below] = [(await before.boundingBox())!, (await after.boundingBox())!];
    expect(below.y).toBeGreaterThan(above.y + above.height);
    expect(below.x + below.width).toBeLessThanOrEqual(390);
  }
  const width = (side: string) =>
    drawnWidth(git.getByRole('img', { name: `loss.svg ${side} the change` }));
  expect(await width('before')).toBe(40);
  expect(await width('after')).not.toBe(40);
  await expect(git.getByRole('region', { name: 'Diff for loss.svg' })).toContainText('new');
  await expect(git.getByText('Binary files have no line diff.')).toHaveCount(0);
  await git.getByRole('img', { name: 'loss.svg before the change' }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath('diff.png') });
  expect(await page.title()).toBe(title);
});

test('a jump past plots that are not drawn yet lands on its file, and lets go of it', async ({
  page,
}) => {
  const { workspace } = await openFiles(page, {});
  const plots = Array.from({ length: 6 }, (_, index) => `plot-${index}.png`);
  const patch = [
    ...plots.flatMap((path) => [
      `diff --git a/${path} b/${path}`,
      'index 1111111..2222222 100644',
      `Binary files a/${path} and b/${path} differ`,
    ]),
    'diff --git a/notes.txt b/notes.txt',
    'new file mode 100644',
    '@@ -0,0 +1,90 @@',
    ...Array.from({ length: 90 }, (_, line) => `+line ${line}`),
  ].join('\n');
  await changePictures(page, [...plots, 'notes.txt'], patch);
  await openWorkspace(page, 'Changes');
  const git = workspace.getByLabel('Git workspace');
  await git.getByRole('button', { name: 'Refresh' }).click();
  await git.getByRole('combobox', { name: 'Jump to a file' }).click();
  await page.getByRole('option', { name: /^notes\.txt / }).click();

  const heading = git.getByRole('heading', { name: 'notes.txt' });
  await expect(heading).toBeFocused();
  await expect(git.getByRole('img', { name: 'plot-5.png after the change' })).toBeAttached();
  const picker = (await git.locator('.agent-git-file-picker').boundingBox())!;
  const section = git.locator('[data-changed-file="notes.txt"]');
  const off = async () => (await section.boundingBox())!.y - (picker.y + picker.height);
  await expect.poll(async () => Math.abs(await off())).toBeLessThan(2);

  await section.hover();
  await page.mouse.wheel(0, 300);
  await expect.poll(off).toBeLessThan(-250);
});
