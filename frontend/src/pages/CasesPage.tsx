import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { Layout } from "../components/Layout";
import { ResultText } from "../components/StatusBadge";
import { Alert, Dialog, ErrorText, Ic, Skeleton } from "../components/ui";
import { TERMINAL, useDocumentHidden } from "../hooks/usePolling";
import { formatDate } from "../lib/utils";
import { DECISION, resultKind } from "../lib/wording";

const MAX_NAME = 120;

function CreateCase({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: () => api.createCase(name.trim()),
    onSuccess: (c) => {
      void qc.invalidateQueries({ queryKey: ["cases"] });
      nav(`/cases/${c.case_id}`);
    },
  });
  return (
    <Dialog title="Add a company" onClose={onClose} onSubmit={() => name.trim() && !create.isPending && create.mutate()}>
      <label className="lab" htmlFor="case-name" style={{ marginTop: 16 }}>Company name</label>
      <input id="case-name" className="in" maxLength={MAX_NAME} value={name} autoComplete="off" aria-describedby="case-name-help" onChange={(e) => setName(e.target.value)} />
      <p id="case-name-help" className="sub" style={{ margin: "4px 0 20px" }}>{name.length} of {MAX_NAME} characters</p>
      {create.error && <div style={{ marginBottom: 16 }}><Alert tone="red" title="The company wasn't added."><ErrorText error={create.error} /></Alert></div>}
      <div className="row">
        <button type="submit" className="btn pri" disabled={!name.trim() || create.isPending}>Add company</button>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
      </div>
    </Dialog>
  );
}

export function CasesPage() {
  const qc = useQueryClient();
  const hidden = useDocumentHidden();
  const [creating, setCreating] = useState(false);
  const cases = useQuery({
    queryKey: ["cases"],
    queryFn: api.listCases,
    refetchInterval: (q) => (!hidden && q.state.data?.some((c) => c.latest_status && !TERMINAL.has(c.latest_status)) ? 5_000 : false),
  });
  const warm = (id: string) => void qc.prefetchQuery({ queryKey: ["documents", id], queryFn: () => api.documents(id) });
  const open = () => setCreating(true);
  return (
    <Layout title="Companies">
      <main id="main" tabIndex={-1} className="page">
        <div className="row between" style={{ marginBottom: 20 }}>
          <h1 style={{ fontSize: 26 }}>Companies</h1>
          <button type="button" className="btn pri" onClick={open}><Ic icon={Plus} />Add a company</button>
        </div>
        {cases.isPending && <Skeleton label="Loading your companies" />}
        {cases.isError && (
          <div style={{ marginBottom: 16 }}>
            <Alert tone="red" title="Your companies could not load." action={<button type="button" className="btn" onClick={() => void cases.refetch()}>Try again</button>}>
              Nothing has been lost. <ErrorText error={cases.error} />
            </Alert>
          </div>
        )}
        {cases.data?.length === 0 && (
          <div className="panel center" style={{ minHeight: 320 }}>
            <h2>No companies yet</h2>
            <p style={{ maxWidth: "32em" }}>Add the startup you're looking at, then upload its documents.</p>
          </div>
        )}
        {!!cases.data?.length && (
          <table className="t">
            <thead><tr><th scope="col" style={{ width: "36%" }}>Company</th><th scope="col" style={{ width: "34%" }}>Result</th><th scope="col" style={{ width: "30%" }}>Your decision</th></tr></thead>
            <tbody>
              {cases.data.map((c) => (
                <tr key={c.case_id}>
                  <th scope="row">
                    <Link className="link" style={{ fontSize: 15 }} to={c.latest_run_id ? `/cases/${c.case_id}/runs/${c.latest_run_id}` : `/cases/${c.case_id}`} onPointerEnter={() => warm(c.case_id)} onFocus={() => warm(c.case_id)}>{c.name}</Link>
                    <br /><span className="sub">Added {formatDate(c.created_at)}</span>
                  </th>
                  <td data-l="Result"><ResultText kind={resultKind(c.latest_status, c.latest_gate)} /></td>
                  <td data-l="Your decision">{DECISION[c.latest_disposition ?? "PENDING"].label}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {creating && <CreateCase onClose={() => setCreating(false)} />}
      </main>
    </Layout>
  );
}
