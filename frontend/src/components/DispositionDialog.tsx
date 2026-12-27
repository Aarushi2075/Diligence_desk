import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import type { Disposition, RunDetail } from "../api/types";
import { canClear } from "../lib/rules";
import { DECISION } from "../lib/wording";
import { Alert, Dialog, ErrorText, RadioList, ReasonField } from "./ui";

type Choice = Exclude<Disposition, "PENDING">;

export function DispositionDialog({ caseId, d, onClose, onSaved }: { caseId: string; d: RunDetail; onClose: () => void; onSaved: () => void }) {
  const qc = useQueryClient();
  const { run, reviews } = d;
  const [choice, setChoice] = useState<Choice>("REQUEST_EVIDENCE");
  const [reason, setReason] = useState("");
  const m = useMutation({
    mutationFn: () => api.disposition(caseId, run.run_id, choice, reason.trim(), run.version),
    onSuccess: (next) => {
      qc.setQueryData<RunDetail>(["run", caseId, run.run_id], (old) => old && { ...old, run: next });
      for (const key of ["audit", "runs"]) void qc.invalidateQueries({ queryKey: [key, caseId] });
      void qc.invalidateQueries({ queryKey: ["cases"] });
      onSaved();
    },
    onError: () => void qc.invalidateQueries({ queryKey: ["run", caseId, run.run_id] }),
  });
  const save = () => {
    if (!m.isPending) m.mutate();
  };
  return (
    <Dialog title="Your decision" onClose={onClose} onSubmit={save}>
      <p className="sub" style={{ margin: "4px 0 10px" }}>Automated result: {run.gate ?? "not set"}. Your decision doesn't change it.</p>
      <RadioList<Choice>
        label="Your decision" value={choice} onChange={setChoice}
        options={[
          { value: "REQUEST_EVIDENCE", label: DECISION.REQUEST_EVIDENCE.label },
          { value: "ESCALATE", label: DECISION.ESCALATE.label },
          { value: "DECLINE", label: DECISION.DECLINE.label },
          { value: "CLEAR_FOR_NEXT_STAGE", label: DECISION.CLEAR_FOR_NEXT_STAGE.label, off: canClear(run, reviews) },
        ]}
      />
      <ReasonField value={reason} onChange={setReason} />
      {m.error && <div style={{ marginTop: 12 }}><Alert tone="red" title="Your decision wasn't saved."><ErrorText error={m.error} /></Alert></div>}
      <div className="row" style={{ marginTop: 18 }}>
        <button type="submit" className="btn pri" disabled={m.isPending}>Save decision</button>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
      </div>
    </Dialog>
  );
}
