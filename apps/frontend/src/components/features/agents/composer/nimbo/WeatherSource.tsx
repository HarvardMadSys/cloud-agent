import { useT } from '@/components/providers';
import '@/lib/i18n/dictionaries/nimbo';

/** The credit that Open-Meteo asks for beside its data. */
export function WeatherSource() {
  const t = useT();
  return (
    <a
      href="https://open-meteo.com/"
      target="_blank"
      rel="noopener noreferrer"
      className="ui-focus-ring rounded ui-link"
    >
      {t('nimbo.weather.source')}
    </a>
  );
}
