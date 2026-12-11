import { ReactNode } from "react";

export default function EmptyState({ title, body, action }: { title: string; body: string; action?: ReactNode }) {
  return (
    <div className="empty-state">
      <div className="empty-wave" aria-hidden="true">
        {Array.from({ length: 5 }, (_, i) => <span key={i} />)}
      </div>
      <h3>{title}</h3>
      <p>{body}</p>
      {action && <div className="empty-action">{action}</div>}
    </div>
  );
}
