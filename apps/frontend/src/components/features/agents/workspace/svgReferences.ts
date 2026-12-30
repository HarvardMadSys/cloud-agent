// Whether the references in an SVG draw so much that the page would stand still. Each draws what it
// names once more, so a few of them inside one another can stand for millions of elements, and a
// browser that gives the frame of a drawing no process of its own draws it on the page's thread.
// References are read in the forms that drawing tools write, so this does not stop a drawing that
// was made to get past it.

/** What references may add: some tens of thousands of elements take about a second. */
const MAX_ADDED = 50_000;
/** So many letters of a text take as long as one element, if each has a place of its own. */
const LETTERS = 3;
const TEXT = /^(?:text|tspan|textPath|a)$/;
/** So do so many characters of an attribute, such as a long list of positions. */
const CHARACTERS = 200;
/** A path and a picture are read faster. */
const CHARACTERS_OF = new Map([
  ['d', 500],
  ['href', 10_000],
  ['xlink:href', 10_000],
]);

/** What is counted has one of these in it, if only the `&` of a letter written as a code. */
const REFERENCE = /href|url\(|data:|&/i;
/** What an `href` or a `url()` names, after the property if that is for a line's end. */
const NAMED =
  /(marker-(?:start|end)[\s:=]*)?(?:href=\s*#([^]*)$|url\(\s*(?:"#([^"]*)|'#([^']*)|#([^\s"'()]*)))/gi;
/** An SVG inside an attribute, up to the end of its value. */
const EMBEDDED = /data:image\/svg\+xml([^,]{0,100}),([^]*)/i;

/** An element, or an SVG as the attribute that holds it. */
type Source = Element | string;

/** All that is in a source: as written, what references add, and its lines' points. */
interface Drawn {
  written: number;
  added: number;
  points: number;
}

const parse = (source: string) => new DOMParser().parseFromString(source, 'image/svg+xml');

/** A `%` that encodes nothing stays as it is. */
const decoded = (text: string) =>
  text.replace(/%([\da-f]{2})/gi, (_, code) => String.fromCharCode(parseInt(code, 16)));

/** A name with a `%` that encodes nothing is meant as written. */
function nameIn(reference: string): string {
  try {
    return decodeURIComponent(reference);
  } catch {
    return reference;
  }
}

function embeddedDrawing(attribute: string): Element {
  const [, type, data] = EMBEDDED.exec(attribute)!;
  const text = decoded(data);
  // The value may go on after the drawing, as in `url('…')`.
  const source = /;\s*base64/i.test(type)
    ? atob(/^[\w+/=\s]*/.exec(text)![0])
    : text.slice(0, text.lastIndexOf('>') + 1);
  return parse(source).documentElement;
}

/** What an element's attributes refer to: `inside` for every line or shape in it, the rest once. */
function referencesOf(element: Element) {
  const inside: { drawing: Element; atPoints: boolean }[] = [];
  const others: Source[] = [];
  let size = 0;
  for (const name of element.getAttributeNames()) {
    const attribute = `${name}=${element.getAttribute(name)}`;
    size += attribute.length / (CHARACTERS_OF.get(name) ?? CHARACTERS);
    // What a link leads to is not drawn in it.
    const leads = element.localName === 'a' && /^(?:xlink:)?href$/.test(name);
    if (leads || !REFERENCE.test(attribute)) continue;
    for (const [, atEnd, ...names] of attribute.matchAll(NAMED)) {
      const id = nameIn(names.join('').trim());
      const named = element.ownerDocument.getElementById(id);
      // Nothing is drawn inside itself, but a link or an animation may name what it is in.
      if (!named || named.contains(element)) continue;
      if (named.localName === 'marker') inside.push({ drawing: named, atPoints: !atEnd });
      else if (named.localName === 'pattern') inside.push({ drawing: named, atPoints: false });
      else others.push(named);
    }
    if (EMBEDDED.test(attribute)) others.push(attribute);
  }
  return { inside, others, size };
}

/** A path has at most as many points as numbers. Another element may be a `<line>` with two. */
const pointsOf = (element: Element) =>
  (element.getAttribute('d') ?? element.getAttribute('points'))?.match(/\d*\.?\d+/g)?.length ?? 2;

/** Counts each source once, and adds that wherever something refers to it. */
function drawnBy(source: Source, known: Map<Source, Drawn>): Drawn {
  const before = known.get(source);
  if (before) return before;
  // Until it is counted, a reference that leads back to it has no end.
  known.set(source, { written: 0, added: Infinity, points: 0 });
  const element = typeof source === 'string' ? embeddedDrawing(source) : source;
  const { inside, others, size } = referencesOf(element);
  const drawn = { written: 1 + size, added: 0, points: pointsOf(element) };
  for (let part = element.firstChild; part; part = part.nextSibling) {
    if (part instanceof Element) {
      const { written, added, points } = drawnBy(part, known);
      drawn.written += written;
      drawn.added += added;
      drawn.points += points;
    } else if (TEXT.test(element.localName)) {
      drawn.written += part.nodeValue!.trim().length / LETTERS;
    }
  }
  for (const other of others) {
    const { written, added, points } = drawnBy(other, known);
    drawn.added += written + added;
    drawn.points += points;
  }
  const shapes = drawn.written + drawn.added;
  for (const { drawing, atPoints } of inside) {
    const { written, added } = drawnBy(drawing, known);
    drawn.added += (written + added) * (atPoints ? drawn.points : shapes);
  }
  known.set(source, drawn);
  return drawn;
}

/** Also true for a drawing that cannot be counted, such as one nested deeper than the stack. */
export function drawsTooMuch(source: string): boolean {
  if (!REFERENCE.test(source)) return false;
  try {
    return !(drawnBy(parse(source).documentElement, new Map()).added <= MAX_ADDED);
  } catch {
    return true;
  }
}
