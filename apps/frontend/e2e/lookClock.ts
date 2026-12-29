// Imported before the fixtures, some of which date their records as they load.

/** The time it is in every picture: the end of the Usage fixture's week. */
export const NOW = Date.UTC(2026, 11, 16, 18);

Date.now = () => NOW;
