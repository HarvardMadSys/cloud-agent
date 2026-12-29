import { notFound } from 'next/navigation';

import { serverTab } from '../tabs';

/** The layout draws the server and its tabs, and stays when the tab changes. */
export default async function AdminServerTabPage({
  params,
}: {
  params: Promise<{ tab?: string[] }>;
}) {
  if (serverTab((await params).tab) === null) notFound();
  return null;
}
