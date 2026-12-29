import { About } from '@/components/ui/About';
import { UrlText } from '@/components/ui/UrlText';
import { LearnMore } from '@/components/features/admin/LearnMore';

export { guideUrl, LearnMore } from '@/components/features/admin/LearnMore';

/** The (i) beside a setting's label: what the setting does, and its guide. */
export function SettingAbout({
  name,
  text,
  guide,
}: {
  name: string;
  text: string;
  guide?: string;
}) {
  if (!text && !guide) return null;
  return (
    <About name={name}>
      {text && (
        <p>
          <UrlText>{text}</UrlText>
        </p>
      )}
      {guide && (
        <p>
          <LearnMore guide={guide} about={name} />
        </p>
      )}
    </About>
  );
}
