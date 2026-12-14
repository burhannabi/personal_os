export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  const mb = kb / 1024;
  return `${mb.toFixed(2)} MB`;
}

export function truncateHash(hash: string): string {
  if (hash.length <= 16) return hash;
  return `${hash.slice(0, 8)}...${hash.slice(-6)}`;
}

export function indexStatusVariant(
  status: string,
): "success" | "danger" | "warning" | "default" {
  switch (status) {
    case "indexed":
      return "success";
    case "failed":
      return "danger";
    case "uploaded":
    case "processing":
      return "warning";
    default:
      return "default";
  }
}

export function formatPageSpan(
  pageStart?: number | null,
  pageEnd?: number | null,
): string | null {
  if (pageStart == null) return null;
  if (pageEnd != null && pageEnd !== pageStart) {
    return `pp. ${pageStart}–${pageEnd}`;
  }
  return `p. ${pageStart}`;
}
