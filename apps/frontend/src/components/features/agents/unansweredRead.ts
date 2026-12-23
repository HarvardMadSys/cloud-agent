/**
 * How long a read may go without an answer before the next one due replaces it. The API client sets
 * no time limit, so a read whose connection was lost would otherwise hold back every later one.
 */
export const UNANSWERED_READ_MS = 30_000;
