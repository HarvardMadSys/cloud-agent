// A template's parameters can name a node type. The list of node types is then not used.

/** `parameters` as the JSON object it holds, or null while it is none. */
function objectIn(parameters: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(parameters);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

/** Whether `parameters` can be saved. */
export const isObject = (parameters: string) => objectIn(parameters) !== null;

/** The node type that `parameters` names in `parameter`, if they do. */
export function namedNodeType(parameters: string, parameter: string): string | null {
  const named = objectIn(parameters)?.[parameter];
  return typeof named === 'string' && named ? named : null;
}

/** `parameters` with `type` in `parameter`, so that every new server gets it. */
export const withNodeType = (parameters: string, parameter: string, type: string) =>
  JSON.stringify({ ...objectIn(parameters), [parameter]: type }, null, 2);

/** `parameters` without `parameter`, so that the list is used again. */
export function withoutNodeType(parameters: string, parameter: string): string {
  const { [parameter]: _, ...others } = objectIn(parameters) ?? {};
  return Object.keys(others).length ? JSON.stringify(others, null, 2) : '{}';
}
