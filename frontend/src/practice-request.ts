/** Use the same import request when a response is lost or an edit is reopened. */
export async function practiceRequestId(
  origin: string, selection: { attempt: string; title: string; take: string; trim: number },
) {
  const namespace = selection.attempt.replaceAll("-", "");
  if (!/^[a-f0-9]{32}$/i.test(namespace)) throw new Error("Restart the tutorial to begin a new practice edit.");
  const name = new TextEncoder().encode(JSON.stringify([origin, selection.title, selection.take, selection.trim]));
  const bytes = new Uint8Array(16 + name.length);
  for (let i = 0; i < 16; i++) bytes[i] = parseInt(namespace.slice(i * 2, i * 2 + 2), 16);
  bytes.set(name, 16);
  // RFC 9562 UUIDv5, with the tutorial attempt as its namespace.
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-1", bytes));
  digest[6] = (digest[6] & 0x0f) | 0x50;
  digest[8] = (digest[8] & 0x3f) | 0x80;
  const hex = Array.from(digest.slice(0, 16), b => b.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}
