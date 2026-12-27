import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { RunDetail } from "../api/types";
import { runDetail } from "../test/fixtures";
import { jsonResponse, renderWithProviders } from "../test/utils";
import { RunPage } from "./RunPage";

afterEach(() => vi.unstubAllGlobals());

function stubApi(detail: RunDetail = runDetail()) {
  const f = vi.fn(async (url: string) => {
    if (url.includes("/evidence/Ebbbbbbbbbbbb")) {
      return jsonResponse({ evidence: detail.evidence[1], url: "http://blob.test/csv?sig=1", url_expires_in: 60, content_type: "text/csv", filename: "07.csv" });
    }
    if (url.startsWith("http://blob.test/csv")) return new Response("month,mrr\n2025-01,9\n2025-02,10\n", { status: 200 });
    if (url.endsWith("/runs/run_1")) return jsonResponse(detail);
    return jsonResponse({ error: { code: "NOT_FOUND", message: "nope", request_id: "r" } }, 404);
  });
  vi.stubGlobal("fetch", f);
  return f;
}

const route = { path: "/cases/:caseId/runs/:runId", route: "/cases/c1/runs/run_1" };
const tab = async (name: string | RegExp) => fireEvent.click(await screen.findByRole("button", { name }));
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));

describe("results page", () => {
  it("opens on a plain answer, with the technical details closed", async () => {
    stubApi();
    renderWithProviders(<RunPage />, route);
    expect(await screen.findByRole("heading", { name: "Some things need checking" })).toBeInTheDocument();
    expect(screen.getByText("This is a test run.")).toBeInTheDocument();
    expect(screen.getByTestId("gate")).toHaveTextContent("FLAG");
    expect(screen.getByText(/Out of 1 claim, 1 is fully backed up/)).toBeInTheDocument();
    const tech = screen.getByText("Technical details").closest("details")!;
    expect(tech.open).toBe(false);
    expect(within(tech).getByText(/Fixed rules in policy 1.0 decide this, not the AI/)).toBeInTheDocument();
    expect(within(tech).getByText("OPEN_REVIEW")).toBeInTheDocument();
  });

  it("shows missing figures as unknown", async () => {
    stubApi();
    renderWithProviders(<RunPage />, route);
    expect((await screen.findAllByText(/unknown/)).length).toBeGreaterThanOrEqual(4);
  });

  it("never hides that a check stopped early, on any tab, and doesn't present it as an answer", async () => {
    stubApi(runDetail({ status: "INCOMPLETE", abort_reason: "BUDGET_TOOL_CALLS" }));
    renderWithProviders(<RunPage />, route);
    expect(await screen.findByRole("heading", { name: "The check didn't finish" })).toBeInTheDocument();
    for (const name of [/^Results/, /^Issues/, "Decision and report"]) {
      await tab(name);
      expect(screen.getByText("This check stopped early, so the results are only partial.")).toBeInTheDocument();
      expect(screen.getByText(/the tool call limit was reached/)).toBeInTheDocument();
    }
  });

  it("opens a quote in a drawer with the cited CSV row highlighted, and Escape returns to the quote", async () => {
    const f = stubApi();
    renderWithProviders(<RunPage />, route);
    const claim = await screen.findByRole("button", { name: /Recurring revenue is 100/ });
    expect(claim).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(claim);
    const quote = within(screen.getByRole("group", { name: "Document 07" })).getByRole("button", { name: /Row 3/ });
    quote.focus();
    fireEvent.click(quote);
    const drawer = screen.getByRole("dialog", { name: "Source document" });
    expect(await within(drawer).findByTestId("cited-row")).toHaveTextContent("2025-0210");
    expect(within(drawer).getByText(/weaker proof/)).toBeInTheDocument();
    expect(f.mock.calls.some(([u]) => String(u).includes("/runs/run_1/evidence/Ebbbbbbbbbbbb"))).toBe(true);
    // The signed URL is used for the fetch but never rendered.
    expect(document.body.innerHTML).not.toContain("sig=1");
    fireEvent.keyDown(within(drawer).getByRole("button", { name: "Close" }), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(quote).toHaveFocus();
  });

  it("lists the quotes from one page on one card, with the claim's own page last", async () => {
    const d = runDetail();
    const page = d.evidence[0]!;
    d.evidence = [
      { ...page, eid: "claim", doc_id: "01", doc_ref: "DOC01", role: "ASSERTION", quote: "We earn 100" },
      ...["Jan 10", "Feb 11", "Mar 12", "Apr 13"].map((quote, i) => ({ ...page, eid: quote, quote: `(cid:127) ${quote}`, start: i * 20, end: i * 20 + 16 })),
    ];
    d.findings[0]!.evidence = d.evidence.map((e) => e.eid);
    stubApi(d);
    renderWithProviders(<RunPage />, route);
    fireEvent.click(await screen.findByRole("button", { name: /Recurring revenue is 100/ }));
    const cards = screen.getAllByRole("group", { name: /^(The claim itself: )?Document/ });
    expect(cards.map((c) => within(c).getAllByRole("button").length)).toEqual([3, 1]);
    expect(cards[0]).toHaveTextContent(/^Document 05, page 2“Jan 10”/);
    expect(cards[1]).toHaveTextContent(/^The claim itself: Document 01, page 2/);
    press("Show all 5 quotes");
    expect(within(cards[0]!).getAllByRole("button")).toHaveLength(4);
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
  });

  it("explains an issue in plain words and keeps a half-written answer when the analyst changes tab", async () => {
    stubApi();
    renderWithProviders(<RunPage />, route);
    await tab(/^Issues/);
    expect(screen.getByRole("heading", { name: "1 issue for you to answer" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /An agreement isn't signed by everyone/ })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Is there a copy signed by both sides?")).toBeInTheDocument();
    press("I disagree");
    const form = screen.getByRole("form", { name: "Your answer" });
    expect(within(form).getByRole("radio", { name: "I disagree" })).toBeChecked();
    fireEvent.change(within(form).getByLabelText("Why? (optional)"), { target: { value: "Half-written reason" } });
    await tab(/^Results/);
    await tab(/^Issues/);
    expect(screen.getByLabelText("Why? (optional)")).toHaveValue("Half-written reason");
  });

  it("locks the other tabs and names the current step while checking", async () => {
    stubApi(runDetail({ status: "RUNNING", gate: null, gate_detail: undefined, stages: [{ name: "investigate", status: "RUNNING", at: "2026-01-01T00:00:01Z" }] }));
    renderWithProviders(<RunPage />, route);
    expect((await screen.findAllByText("Opening documents to find proof")).length).toBeGreaterThan(0);
    expect(screen.getByText("Looking for proof").closest("li")).toHaveAttribute("aria-current", "step");
    expect(screen.getByRole("button", { name: "Issues" })).toBeDisabled();
    expect(screen.queryByTestId("gate")).toBeNull();
  });

  it("shows an error with retry guidance when the check cannot be loaded", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ error: { code: "NOT_FOUND", message: "Run not found", request_id: "r" } }, 404)));
    renderWithProviders(<RunPage />, route);
    await waitFor(() => expect(screen.getByText("This check could not load.")).toBeInTheDocument());
    expect(screen.getByText("Run not found")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});
