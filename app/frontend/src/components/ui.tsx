import { ReactNode, useCallback, useEffect, useState } from "react";
import { friendlyError } from "../api";

export function Card({
  title,
  actions,
  children,
  className = "",
}: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <header className="card-head">
          <h2>{title}</h2>
          <div className="row gap">{actions}</div>
        </header>
      )}
      {children}
    </section>
  );
}

export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: string;
  subtitle?: string;
  actions?: ReactNode;
}) {
  return (
    <div className="page-header">
      <div>
        <h1>{title}</h1>
        {subtitle && <p className="muted">{subtitle}</p>}
      </div>
      <div className="row gap wrap">{actions}</div>
    </div>
  );
}

export function Badge({
  children,
  tone = "neutral",
}: {
  children: ReactNode;
  tone?: "neutral" | "good" | "warn" | "bad" | "info";
}) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

export function statusTone(status: string): "neutral" | "good" | "warn" | "bad" | "info" {
  if (["approved", "submitted", "sent", "offer", "strong_match", "verified"].includes(status)) return "good";
  if (["draft", "possible_match", "needs_review", "awaiting_review", "shortlisted"].includes(status))
    return "info";
  if (["rejected_by_user", "rejected_by_employer", "withdrawn", "poor_match", "closed", "failed"].includes(status))
    return "bad";
  if (["needs_human", "unverified", "warning", "discovered", "captcha_pending"].includes(status)) return "warn";
  return "neutral";
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  return <div className="error-box">{friendlyError(error)}</div>;
}

export function Notice({ children, tone = "info" }: { children: ReactNode; tone?: "info" | "warn" }) {
  return <div className={`notice notice-${tone}`}>{children}</div>;
}

export function Spinner({ label = "Loading…" }: { label?: string }) {
  return <div className="spinner">{label}</div>;
}

export function Score({ value }: { value: number | null }) {
  if (value === null || value === undefined) return <span className="muted">—</span>;
  const tone = value >= 75 ? "good" : value >= 50 ? "warn" : "bad";
  return <span className={`score score-${tone}`}>{value}</span>;
}

export function Field({
  label,
  hint,
  children,
  className = "",
}: {
  label: string;
  hint?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <label className={`field ${className}`}>
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  );
}

export function Tags({ items, tone = "neutral" }: { items: string[]; tone?: "neutral" | "info" }) {
  if (!items?.length) return <span className="muted">None</span>;
  return (
    <div className="tags">
      {items.map((item) => (
        <span key={item} className={`tag tag-${tone}`}>
          {item}
        </span>
      ))}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children && <div className="muted">{children}</div>}
    </div>
  );
}

export function useLoad<T>(loader: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const reload = useCallback(() => {
    setLoading(true);
    setError(null);
    loader()
      .then((value) => setData(value))
      .catch((err) => setError(err))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(() => {
    reload();
  }, [reload]);
  return { data, setData, error, loading, reload };
}

export function LinesEditor({
  values,
  onChange,
  placeholder = "One item per line",
  rows = 3,
}: {
  values: string[];
  onChange: (next: string[]) => void;
  placeholder?: string;
  rows?: number;
}) {
  return (
    <textarea
      rows={rows}
      value={values.join("\n")}
      placeholder={placeholder}
      onChange={(event) =>
        onChange(
          event.target.value
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean)
        )
      }
    />
  );
}

export function CommaEditor({
  values,
  onChange,
  placeholder = "Comma-separated",
}: {
  values: string[];
  onChange: (next: string[]) => void;
  placeholder?: string;
}) {
  return (
    <input
      value={values.join(", ")}
      placeholder={placeholder}
      onChange={(event) =>
        onChange(
          event.target.value
            .split(",")
            .map((value) => value.trim())
            .filter(Boolean)
        )
      }
    />
  );
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  try {
    return new Date(value).toLocaleString();
  } catch {
    return value;
  }
}
