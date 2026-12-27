import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRightLeft } from "lucide-react";
import { useEffect, useRef } from "react";
import { api, ApiError } from "../api/client";
import type { Review, ReviewAction, RunDetail } from "../api/types";
import { ACTIONS } from "../lib/wording";
import type { Draft } from "../lib/rules";
import { Alert, ErrorText, RadioList, ReasonField } from "./ui";

/** The draft lives in the parent, so switching tabs or reloading a changed review never loses the answer. */
export function DecisionForm({
  caseId, review, draft, onDraft, onClose,
}: { caseId: string; review: Review; draft: Draft; onDraft: (d: Draft) => void; onClose: () => void }) {
  const qc = useQueryClient();
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    form.current?.scrollIntoView?.({ block: "nearest" });
  }, []);
  const runKey = ["run", caseId, review.run_id];
  const m = useMutation({
    mutationFn: () => api.decide(caseId, review.review_id, draft.action, draft.reason.trim(), review.version),
    onSuccess: (next) => {
      qc.setQueryData<RunDetail>(runKey, (old) => old && { ...old, reviews: old.reviews.map((r) => (r.review_id === next.review_id ? next : r)) });
      void qc.invalidateQueries({ queryKey: ["audit", caseId] });
      onClose();
    },
  });
  const conflict = m.error instanceof ApiError && m.error.status === 409;
  const reload = async () => {
    await qc.invalidateQueries({ queryKey: runKey });
    m.reset();
  };
  const save = () => {
    if (!m.isPending) m.mutate();
  };
  return (
    <form ref={form} className="form" aria-label="Your answer" noValidate onSubmit={(e) => { e.preventDefault(); save(); }}>
      <RadioList<ReviewAction>
        label="Your answer" value={draft.action} onChange={(action) => onDraft({ ...draft, action })} options={ACTIONS}
      />
      <ReasonField value={draft.reason} onChange={(reason) => onDraft({ ...draft, reason })} />
      <p className="sub" style={{ margin: "12px 0" }}>Your answer is saved in the history and the report. It does not change the automated result.</p>
      {conflict && (
        <div style={{ marginBottom: 12 }}>
          <Alert
            tone="amber" icon={ArrowRightLeft} title="This was already answered while you were working."
            action={<button type="button" className="btn" onClick={() => void reload()}>Reload</button>}
          >
            Your answer wasn't saved. Reload to see the other one. Your text stays in the box.
          </Alert>
        </div>
      )}
      {m.error && !conflict && <div style={{ marginBottom: 12 }}><Alert tone="red" title="Your answer wasn't saved."><ErrorText error={m.error} /></Alert></div>}
      <div className="row">
        <button type="submit" className="btn pri" disabled={conflict || m.isPending}>Save answer</button>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
      </div>
    </form>
  );
}
