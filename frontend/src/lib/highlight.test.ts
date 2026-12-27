import { describe, expect, it } from "vitest";
import { locateQuote, type TextPiece } from "./highlight";

const piece = (text: string, x: number, top: number): TextPiece => ({ text, x, top, width: text.length * 5, height: 10 });
/** Drawn last column first and bottom row first, with the figures half a point lower than the months. */
const table = [
  piece("28,500", 260, 120.5), piece("29,500", 80, 120.5), piece("Apr", 230, 120), piece("Mar", 50, 120),
  piece("26,000", 260, 100.5), piece("25,000", 80, 100.5), piece("Feb", 230, 100), piece("Jan", 50, 100),
];

describe("finding a quote on a PDF page", () => {
  it("covers a whole table row whose cells were drawn out of order", () => {
    expect(locateQuote("Mar 29,500 Apr 28,500", 0, table)).toEqual([{ x0: 50, top: 120, x1: 290, bottom: 130.5 }]);
  });

  it("covers only the cells that are quoted", () => {
    expect(locateQuote("Apr 28,500", 0, table)).toEqual([{ x0: 230, top: 120, x1: 290, bottom: 130.5 }]);
  });

  it("gives one box per line when the quote runs over two lines", () => {
    const page = [piece("until the end of June.", 50, 212), piece("The lease runs", 50, 200)];
    expect(locateQuote("The lease runs\nuntil the end", 0, page).map((b) => b.top)).toEqual([200, 212]);
  });

  it("uses the quote's offset to choose between identical rows", () => {
    const page = [piece("12,000", 200, 240), piece("Deposit", 50, 240), piece("12,000", 200, 100), piece("Deposit", 50, 100)];
    expect(locateQuote("Deposit 12,000", 0, page)[0]?.top).toBe(100);
    expect(locateQuote("Deposit 12,000", 15, page)[0]?.top).toBe(240);
  });

  it("ignores bullets the reader couldn't decode, and differences in dashes and accents", () => {
    const page = [piece("•", 40, 50), piece("Café fees – monthly", 50, 50)];
    expect(locateQuote("(cid:127) Cafe\u0301 fees - monthly", 0, page)).toHaveLength(1);
  });

  it("finds nothing rather than guessing", () => {
    expect(locateQuote("May 31,000", 0, table)).toEqual([]);
    expect(locateQuote("(cid:127)", 0, table)).toEqual([]);
  });
});
