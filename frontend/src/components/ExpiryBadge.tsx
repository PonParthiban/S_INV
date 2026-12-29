import { EXPIRY_STATUS_META } from "../lib/format";
import type { ExpiryStatus } from "../types/api";

interface ExpiryBadgeProps {
  status: ExpiryStatus;
}

export function ExpiryBadge({ status }: ExpiryBadgeProps) {
  const meta = EXPIRY_STATUS_META[status];
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${meta.badgeClass}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} aria-hidden="true" />
      {meta.label}
    </span>
  );
}
