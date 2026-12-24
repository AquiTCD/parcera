const isTree = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

/**
 * Carries what changed between `before` and `after` into a form that started
 * from `before`. Where both sides changed the same value, the form's edit stays.
 */
export function mergeChanges<T>(before: unknown, after: unknown, form: T): T {
  if (sameSettings(form, before)) return after as T;
  if (sameSettings(after, before) || !isTree(before) || !isTree(after) || !isTree(form)) return form;
  const keys = new Set([...Object.keys(form), ...Object.keys(after)]);
  return Object.fromEntries(
    [...keys].map((key) => [key, mergeChanges(before[key], after[key], (form as Record<string, unknown>)[key])])
  ) as T;
}

/** Whether two settings trees hold the same values, whatever their key order. */
export function sameSettings(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (typeof a !== 'object' || typeof b !== 'object' || !a || !b) return false;
  const left = a as Record<string, unknown>;
  const right = b as Record<string, unknown>;
  return [...new Set([...Object.keys(left), ...Object.keys(right)])].every((key) =>
    sameSettings(left[key], right[key])
  );
}
