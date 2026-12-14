export function getApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL;
  return (configured && configured.trim().length > 0 ? configured : "http://127.0.0.1:8000").replace(
    /\/+$/,
    "",
  );
}
