/**
 * Finds a quote on a PDF page. A table's cells are separate pieces of text, drawn in any order and often slightly out of
 * line with each other, so the printed lines are rebuilt from the positions before the quote is looked for.
 */
import { readable } from "./wording";

/** Positions are in PDF points from the top left of the page. */
export interface TextPiece { text: string; x: number; top: number; width: number; height: number }
export interface Box { x0: number; top: number; x1: number; bottom: number }

/** The backend reads pieces within this many points of each other as one line, and its quotes follow those lines. */
const SAME_LINE = 3;

function printedLines(pieces: TextPiece[]): TextPiece[][] {
  const lines: TextPiece[][] = [];
  let previous = -Infinity;
  for (const p of [...pieces].sort((a, b) => a.top - b.top)) {
    if (p.top - previous > SAME_LINE) lines.push([]);
    lines[lines.length - 1]!.push(p);
    previous = p.top;
  }
  return lines.map((line) => line.sort((a, b) => a.x - b.x));
}

/** Two PDF readers agree on letters and digits, but not on spaces, bullets, dashes or accents. */
const letters = (s: string): string => s.normalize("NFKD").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");

function boxAround(pieces: TextPiece[]): Box {
  return {
    x0: Math.min(...pieces.map((p) => p.x)),
    top: Math.min(...pieces.map((p) => p.top)),
    x1: Math.max(...pieces.map((p) => p.x + p.width)),
    bottom: Math.max(...pieces.map((p) => p.top + p.height)),
  };
}

/** One box per printed line of the quote. `start` is its offset in the page's text: it picks between identical lines. */
export function locateQuote(quote: string, start: number, pieces: TextPiece[]): Box[] {
  const wanted = letters(readable(quote));
  if (!wanted) return [];
  let text = "";
  let offset = 0;
  const at: { piece: TextPiece; line: number; offset: number }[] = []; // one entry per character of `text`
  printedLines(pieces).forEach((line, n) => {
    for (const piece of line) {
      for (const c of piece.text) {
        const kept = letters(c);
        text += kept;
        for (let i = 0; i < kept.length; i++) at.push({ piece, line: n, offset });
        offset += c.length;
      }
      offset += 1; // the space or line break between two pieces
    }
  });

  const distance = (i: number) => Math.abs(at[i]!.offset - start);
  let best = text.indexOf(wanted);
  if (best < 0) return [];
  for (let i = best; i >= 0; i = text.indexOf(wanted, i + 1)) if (distance(i) < distance(best)) best = i;

  const cited = at.slice(best, best + wanted.length);
  return [...new Set(cited.map((c) => c.line))].map((n) => boxAround(cited.filter((c) => c.line === n).map((c) => c.piece)));
}
