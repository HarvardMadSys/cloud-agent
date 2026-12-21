/**
 * A setting's help: a one-line summary, and a "Learn more" link to the guide
 * section that explains the rest.
 *
 * The backend names the section as `page.md#section` under `docs/developer`,
 * the source of the published guides; the link opens the page built from it.
 */

/** Where the guides under `docs/developer` are published, in English at the root. */
export const GUIDE_SITE = 'https://doc.agent.hybridinference.org/';

/** The published address of a guide section given as `page.md#section`. */
export function guideUrl(guide: string): string {
  const [page, section] = guide.split('#', 2);
  const html = page.replace(/\.md$/, '.html');
  return `${GUIDE_SITE}${html}${section ? `#${section}` : ''}`;
}

/**
 * "Learn more" about one setting, in a new tab so an unsaved edit stays put.
 * The hidden words name the setting, since a page lists many of these links;
 * the visible two stay on one line.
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

/**
 * The summary, with `id` on it alone so a field described by it is not also
 * described by the link, then the link when a guide explains the setting.
 * Nothing when there is neither.
 */
export function SettingHelp({
  id,
  text,
  guide,
  about,
  className,
}: {
  id: string;
  text: string;
  guide?: string;
  about: string;
  className: string;
}) {
  if (!text && !guide) return null;
  return (
    <p className={className}>
      {text && <span id={id}>{text}</span>}
      {text && guide && ' '}
      {guide && <LearnMore guide={guide} about={about} />}
    </p>
  );
}
