import type { Page } from '@playwright/test';

const REGISTRY = 'https://open-vsx.org/vscode';

/** Stands in for Open VSX, with one extension: `id`, made of `scripts`. */
export async function serveRegistry(page: Page, id: string, scripts: Record<string, string>) {
  const [publisher, name] = id.split('.');
  const headers = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' };
  const assets = `${REGISTRY}/asset/${publisher}/${name}/1.0.0`;
  const files = `${REGISTRY}/unpkg/${publisher}/${name}/1.0.0/extension`;
  const MANIFEST = 'Microsoft.VisualStudio.Code.Manifest';
  // VS Code offers no extension without one, and in a browser does not read it.
  const SIGNATURE = 'Microsoft.VisualStudio.Services.VsixSignature';
  const manifest = {
    name,
    publisher,
    displayName: 'Probe',
    version: '1.0.0',
    engines: { vscode: '^1.90.0' },
    browser: './web.js',
    activationEvents: ['onStartupFinished'],
  };
  const extension = {
    extensionId: '6f1c1f0e-0000-4000-8000-000000000001',
    extensionName: name,
    displayName: 'Probe',
    shortDescription: 'Says what it can reach',
    publisher: {
      displayName: 'Acme',
      publisherId: '6f1c1f0e-0000-4000-8000-000000000002',
      publisherName: publisher,
    },
    versions: [
      {
        version: '1.0.0',
        lastUpdated: '2026-12-01T00:00:00Z',
        assetUri: assets,
        fallbackAssetUri: assets,
        files: [MANIFEST, SIGNATURE].map((assetType) => ({
          assetType,
          source: `${assets}/${assetType}`,
        })),
        properties: [{ key: 'Microsoft.VisualStudio.Code.Engine', value: '^1.90.0' }],
      },
    ],
    statistics: [],
    tags: ['__web_extension'],
    categories: ['Other'],
    flags: 'validated, public',
    releaseDate: '2026-12-01T00:00:00Z',
    publishedDate: '2026-12-01T00:00:00Z',
    lastUpdated: '2026-12-01T00:00:00Z',
  };
  const total = [{ name: 'TotalCount', count: 1 }];
  const answer = {
    results: [
      {
        extensions: [extension],
        pagingToken: null,
        resultMetadata: [{ metadataType: 'ResultCount', metadataItems: total }],
      },
    ],
  };
  await page.route('https://open-vsx.org/**', (route) => {
    const [address] = route.request().url().split('?');
    if (address === `${REGISTRY}/gallery/extensionquery`) {
      return route.fulfill({ headers, json: answer });
    }
    if ([`${assets}/${MANIFEST}`, `${files}/package.json`].includes(address)) {
      return route.fulfill({ headers, json: manifest });
    }
    const script = scripts[address.replace(`${files}/`, '')];
    // Open VSX serves a script as plain text.
    if (script) return route.fulfill({ headers, contentType: 'text/plain', body: script });
    return route.fulfill({ status: 404, headers, body: '' });
  });
}
