// A sign-in trip (Continue with the identity provider, linking it, model
// sign-in) comes back to the deployment's web app URL: the `redirect_uri` or
// `callback_url` its start URL names. A browser keeps cookies and session
// storage per address, so a trip started at another address the deployment
// also answers on (an old name, an alias) would come back to a page that
// holds none of what the trip left behind, and fail. Such a trip is not
// started: the browser goes to this same page at the address the trip
// returns to, and the person starts again there.

/** The origin a trip to `url` comes back to, when its start URL names one. */
export function tripReturnOrigin(url: string): string | null {
  try {
    const params = new URL(url).searchParams;
    const back = params.get('redirect_uri') ?? params.get('callback_url');
    return back ? new URL(back).origin : null;
  } catch {
    return null;
  }
}

/**
 * Where to send the browser for a trip to `url` from `page`: the trip, or, when
 * the trip would come back to another address, `page` at that address
 * (`moved`), where the trip can start and end.
 */
export function departure(
  url: string,
  page: Pick<Location, 'origin' | 'pathname' | 'search'> = window.location,
): { to: string; moved: boolean } {
  const origin = tripReturnOrigin(url);
  if (!origin || origin === page.origin) return { to: url, moved: false };
  return { to: `${origin}${page.pathname}${page.search}`, moved: true };
}
