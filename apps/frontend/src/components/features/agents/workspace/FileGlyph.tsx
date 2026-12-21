// One glyph per kind of file, the way an editor sidebar names things: a
// changelog is a clock, a lock file is a padlock. Monochrome on purpose —
// colour in this pane is reserved for the added/modified/deleted marks.
const GLYPHS = {
  info: { paths: ['M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16Z', 'M12 10.5v6'], dot: [12, 8] },
  clock: { paths: ['M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16Z', 'M12 8v4.5l3 2'] },
  key: {
    paths: [
      'M12 4.2a3.2 3.2 0 1 0 0 6.4 3.2 3.2 0 0 0 0-6.4Z',
      'M12 10.6V19.5',
      'M12 14h2.6',
      'M12 16.8h2',
    ],
  },
  gear: {
    paths: [
      'M12 8.6a3.4 3.4 0 1 0 0 6.8 3.4 3.4 0 0 0 0-6.8Z',
      'M12 4v2.2M12 17.8V20M5.1 8l1.9 1.1M17 14.9l1.9 1.1M5.1 16l1.9-1.1M17 9.1 18.9 8',
    ],
  },
  lock: { paths: ['M6.5 11h11v9h-11v-9Z', 'M9 11V8a3 3 0 0 1 6 0v3'] },
  sliders: { paths: ['M4.5 7.5h15', 'M4.5 12h10', 'M4.5 16.5h6'] },
  diamond: { paths: ['M12 3.2 20.8 12 12 20.8 3.2 12 12 3.2Z'] },
  code: { paths: ['m9 8-4 4 4 4', 'm15 8 4 4-4 4'] },
  braces: {
    paths: [
      'M9.5 4.5H8a2 2 0 0 0-2 2v3l-2 2.5 2 2.5v3a2 2 0 0 0 2 2h1.5',
      'M14.5 4.5H16a2 2 0 0 1 2 2v3l2 2.5-2 2.5v3a2 2 0 0 1-2 2h-1.5',
    ],
  },
  doc: { paths: ['M7 4.5h6.5L18 9v10.5H7V4.5Z', 'M13 4.5V9h5', 'M9.5 13h5', 'M9.5 16h5'] },
  terminal: { paths: ['M4.5 5h15v14h-15V5Z', 'm8 10 2 2-2 2', 'M12.5 14h4'] },
  image: { paths: ['M4.5 6h15v12h-15V6Z', 'm7 14.5 3-3 2.5 2.5 2-2 2.5 2.5'] },
  table: { paths: ['M4.5 6h15v12h-15V6Z', 'M4.5 10.5h15', 'M10 6v12'] },
  plain: { paths: ['M7 4.5h6.5L18 9v10.5H7V4.5Z', 'M13 4.5V9h5'] },
} as const;

type GlyphName = keyof typeof GLYPHS;

/** Whole-name matches, checked as prefixes so `README.zh.md` still counts. */
const GLYPH_BY_NAME: Array<[string, GlyphName]> = [
  ['readme', 'info'],
  ['changelog', 'clock'],
  ['history', 'clock'],
  ['license', 'key'],
  ['licence', 'key'],
  ['copying', 'key'],
  ['notice', 'key'],
  ['.env', 'sliders'],
  ['.gitignore', 'diamond'],
  ['.gitattributes', 'diamond'],
  ['.dockerignore', 'diamond'],
  ['.editorconfig', 'sliders'],
  ['dockerfile', 'terminal'],
  ['makefile', 'terminal'],
];

const GLYPH_BY_EXTENSION: Record<string, GlyphName> = {
  ts: 'code',
  tsx: 'code',
  js: 'code',
  jsx: 'code',
  mjs: 'code',
  cjs: 'code',
  py: 'code',
  go: 'code',
  rs: 'code',
  rb: 'code',
  java: 'code',
  kt: 'code',
  swift: 'code',
  c: 'code',
  h: 'code',
  cc: 'code',
  cpp: 'code',
  cs: 'code',
  php: 'code',
  css: 'code',
  scss: 'code',
  html: 'code',
  vue: 'code',
  json: 'braces',
  jsonc: 'braces',
  yaml: 'braces',
  yml: 'braces',
  toml: 'gear',
  ini: 'gear',
  cfg: 'gear',
  conf: 'gear',
  properties: 'gear',
  lock: 'lock',
  pem: 'lock',
  key: 'lock',
  crt: 'lock',
  md: 'doc',
  markdown: 'doc',
  mdx: 'doc',
  rst: 'doc',
  txt: 'doc',
  log: 'doc',
  sh: 'terminal',
  bash: 'terminal',
  zsh: 'terminal',
  fish: 'terminal',
  csv: 'table',
  tsv: 'table',
  parquet: 'table',
  sql: 'table',
  png: 'image',
  jpg: 'image',
  jpeg: 'image',
  gif: 'image',
  svg: 'image',
  webp: 'image',
  ico: 'image',
  pdf: 'image',
};

export function glyphFor(name: string): GlyphName {
  const lower = name.toLowerCase();
  const byName = GLYPH_BY_NAME.find(([prefix]) => lower.startsWith(prefix));
  if (byName) return byName[1];
  const dot = lower.lastIndexOf('.');
  const extension = dot > 0 ? lower.slice(dot + 1) : '';
  // Own entries only: `x.constructor` must not find Object.prototype's.
  return Object.hasOwn(GLYPH_BY_EXTENSION, extension) ? GLYPH_BY_EXTENSION[extension] : 'plain';
}

export function FileGlyph({ name }: { name: string }) {
  const glyph = GLYPHS[glyphFor(name)];
  const dot = 'dot' in glyph ? glyph.dot : undefined;
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      className="h-4 w-4 shrink-0 text-gray-500 dark:text-gray-400"
    >
      {glyph.paths.map((d) => (
        <path key={d} d={d} />
      ))}
      {dot ? <circle cx={dot[0]} cy={dot[1]} r={0.9} fill="currentColor" stroke="none" /> : null}
    </svg>
  );
}
