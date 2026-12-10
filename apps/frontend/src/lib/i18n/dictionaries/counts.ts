// Counts that read differently for one: "1 variable", "3 variables". The
// translator has no plural rules, so each count has a string for one beside the
// string for any other number, and the caller picks by the count. Each pair is
// kept together here, so a new count gets its singular too.

export const countsEn = {
  'environment.variableCountOne': '1 variable',
  'environment.variableCount': '{count} variables',
  'environment.confirmImportOne': 'Import 1 variable',
  'environment.confirmImport': 'Import {count} variables',
  'teams.memberCountOne': '1 member',
  'teams.memberCount': '{count} members',
} as const;
