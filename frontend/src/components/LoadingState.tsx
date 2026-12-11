export default function LoadingState({ label = "Loading operational evidence" }: { label?: string }) {
  return (
    <div className="loading-block" role="status" aria-live="polite">
      <span className="loading-pulse" aria-hidden="true" />
      <span>{label}…</span>
    </div>
  );
}
