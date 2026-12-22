// A sign-in trip comes back to the deployment's web app URL. A trip started at another address the
// deployment answers on would come back to a page without the cookies and session storage it left,
// and fail, so the browser goes to that address first.

export function tripReturnOrigin(url: string): string | null {
  try {
    const params = new URL(url).searchParams;
    const back = params.get('redirect_uri') ?? params.get('callback_url');
    return back ? new URL(back).origin : null;
  } catch {
    return null;
  }
}

/** The trip or, when it would come back to another address, `page` at that address (`moved`). */
export function departure(
  url: string,
  page: Pick<Location, 'origin' | 'pathname' | 'search'> = window.location,
): { to: string; moved: boolean } {
  const origin = tripReturnOrigin(url);
  if (!origin || origin === page.origin) return { to: url, moved: false };
  return { to: `${origin}${page.pathname}${page.search}`, moved: true };
}
