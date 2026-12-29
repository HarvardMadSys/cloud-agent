/** Where the guides under `docs/developer` are published. */
const GUIDE_SITE = 'https://doc.agent.hybridinference.org/';

export function guideUrl(guide: string): string {
  const [page, section] = guide.split('#', 2);
  const html = page.replace(/\.md$/, '.html');
  return `${GUIDE_SITE}${html}${section ? `#${section}` : ''}`;
}

/**
 * In a new tab, so an unsaved edit stays put. The hidden words name the setting, since a page lists
 * many of these links.
 */
export function LearnMore({ guide, about }: { guide: string; about: string }) {
  return (
    <a
      href={guideUrl(guide)}
      target="_blank"
      rel="noopener noreferrer"
      hrefLang="en"
      className="ui-focus-ring whitespace-nowrap rounded font-medium text-accent underline underline-offset-2 hover:text-accent-hover"
    >
      Learn more <span className="sr-only">about {about} (opens in a new tab)</span>
    </a>
  );
}
