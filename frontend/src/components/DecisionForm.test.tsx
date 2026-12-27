import { fireEvent, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EMPTY_DRAFT } from "../lib/rules";
import { runDetail } from "../test/fixtures";
import { jsonResponse, renderWithProviders } from "../test/utils";
import { DecisionForm } from "./DecisionForm";

afterEach(() => vi.unstubAllGlobals());

const review = runDetail().reviews[0]!;

function Host({ onClose }: { onClose: () => void }) {
  const [draft, setDraft] = useState(EMPTY_DRAFT);
  return <DecisionForm caseId="c1" review={review} draft={draft} onDraft={setDraft} onClose={onClose} />;
}
const save = () => fireEvent.click(screen.getByRole("button", { name: "Save answer" }));
const type = (value: string) => fireEvent.change(screen.getByLabelText("Why? (optional)"), { target: { value } });

describe("review decision", () => {
  it("saves without a reason, because it is optional", async () => {
    const f = vi.fn(async () => jsonResponse({ ...review, status: "CONFIRMED", version: 2 }));
    vi.stubGlobal("fetch", f);
    const onClose = vi.fn();
    renderWithProviders(<Host onClose={onClose} />);
    save();
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const [, init] = f.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({ action: "CONFIRM", reason: "", expected_version: 1 });
  });

  it("sends action, trimmed reason and expected version", async () => {
    const f = vi.fn(async () => jsonResponse({ ...review, status: "DISPUTED", version: 2 }));
    vi.stubGlobal("fetch", f);
    const onClose = vi.fn();
    renderWithProviders(<Host onClose={onClose} />);
    fireEvent.click(screen.getByLabelText("I disagree"));
    type("  Counterparty confirmed by email  ");
    save();
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain("/cases/c1/reviews/rev_1/decisions");
    expect(JSON.parse(init.body as string)).toEqual({ action: "DISPUTE", reason: "Counterparty confirmed by email", expected_version: 1 });
  });

  it("explains a version conflict and keeps the reason", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ error: { code: "VERSION_CONFLICT", message: "stale", request_id: "r" } }, 409)));
    renderWithProviders(<Host onClose={() => {}} />);
    type("A sufficiently long reason");
    save();
    expect(await screen.findByText("This was already answered while you were working.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save answer" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Reload" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Save answer" })).toBeEnabled());
    expect(screen.getByLabelText("Why? (optional)")).toHaveValue("A sufficiently long reason");
  });
});
