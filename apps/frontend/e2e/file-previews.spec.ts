import { noUnknownCalls } from './fixture';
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
  await expect
    .poll(() => plot.evaluate((image: HTMLImageElement) => image.naturalWidth))
    .toBeGreaterThan(0);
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
  expect((await picture.boundingBox())!.width).toBeLessThanOrEqual(390);
  await shot('notebook');
  expect(await page.title()).toBe(title);
});
