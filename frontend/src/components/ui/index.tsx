import { CircleCheck, Info, LoaderCircle, TriangleAlert, type LucideIcon } from "lucide-react";
import { useEffect, useId, useRef, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";

export function Ic({ icon: Icon, spin, className = "", size }: { icon: LucideIcon; spin?: boolean; className?: string; size?: number }) {
  return <Icon className={`ic ${spin ? "spin" : ""} ${className}`} style={size ? { width: size, height: size } : undefined} aria-hidden />;
}

export type AlertTone = "red" | "amber" | "blue" | "green";
const ALERT_ICON: Record<AlertTone, LucideIcon> = { red: TriangleAlert, amber: TriangleAlert, blue: Info, green: CircleCheck };

export function Alert({
  tone, icon, title, children, action, strip,
}: { tone: AlertTone; icon?: LucideIcon; title?: ReactNode; children?: ReactNode; action?: ReactNode; strip?: boolean }) {
  return (
    <div role={tone === "red" ? "alert" : "status"} className={`alert ${tone} ${strip ? "strip" : ""}`}>
      <Ic icon={icon ?? ALERT_ICON[tone]} />
      <div>
        {title && <strong>{title}</strong>}
        {title && children && <br />}
        {children}
      </div>
      {action}
    </div>
  );
}

export function ErrorText({ error }: { error: unknown }) {
  const e = error as { message?: string; requestId?: string | null };
  return (
    <>
      {e?.message ?? "Unexpected error."}
      {e?.requestId && <span className="mono"> request {e.requestId}</span>}
    </>
  );
}

export function Busy({ label }: { label: string }) {
  return <span role="status" className="st c-blue"><Ic icon={LoaderCircle} spin />{label}</span>;
}

export function Skeleton({ label }: { label: string }) {
  return (
    <div className="panel stack" role="status" style={{ padding: 20, gap: 26 }}>
      {[44, 30, 36].map((w) => <span key={w} className="sk" style={{ width: `${w}%` }} />)}
      <span className="sub">{label}</span>
    </div>
  );
}

const FOCUSABLE = "button, input, textarea, select, a[href]";

/** Modal form: focus moves in, stays in, and returns to the opener; Escape closes. */
export function Dialog({ title, onClose, onSubmit, children }: { title: string; onClose: () => void; onSubmit: () => void; children: ReactNode }) {
  const ref = useRef<HTMLFormElement>(null);
  const id = useId();
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const form = ref.current;
    (form?.querySelector<HTMLElement>("input:checked") ?? form?.querySelector<HTMLElement>("input, textarea, button"))?.focus();
    return () => opener?.focus();
  }, []);
  const onKeyDown = (e: KeyboardEvent<HTMLFormElement>) => {
    if (e.key === "Escape") {
      e.stopPropagation();
      onClose();
    }
    if (e.key !== "Tab") return;
    const all = [...e.currentTarget.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((x) => !x.hasAttribute("disabled"));
    const first = all[0];
    const last = all[all.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last?.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first?.focus();
    }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSubmit();
  };
  return createPortal(
    <div className="dd dd-layer">
      <div className="veil">
        <form ref={ref} className="dialog" role="dialog" aria-modal="true" aria-labelledby={id} onKeyDown={onKeyDown} onSubmit={submit} noValidate>
          <h2 id={id}>{title}</h2>
          {children}
        </form>
      </div>
    </div>,
    document.body,
  );
}

export interface Option<T extends string> { value: T; label: string; off?: string | null }

export function RadioList<T extends string>({ label, options, value, onChange }: { label: string; options: Option<T>[]; value: T; onChange: (v: T) => void }) {
  const name = useId();
  return (
    <div role="radiogroup" aria-label={label}>
      {options.map((o) => (
        <label key={o.value} className={`opt ${o.off ? "off" : ""}`}>
          <input type="radio" name={name} checked={value === o.value} disabled={!!o.off} onChange={() => onChange(o.value)} />
          <span>{o.label}{o.off && <><br /><span className="sub">{o.off}</span></>}</span>
        </label>
      ))}
    </div>
  );
}

export function ReasonField({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const id = useId();
  return (
    <div style={{ marginTop: 10 }}>
      <label className="lab" htmlFor={id}>Why? (optional)</label>
      <textarea id={id} className="in" rows={3} value={value} maxLength={2000} onChange={(e) => onChange(e.target.value)} />
    </div>
  );
}
