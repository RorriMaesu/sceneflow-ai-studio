export function readPairingInput(input: string, studioAddress: string) {
  const value = input.trim();
  const isLink = value.includes("://");
  let address: URL;
  try {
    address = new URL(isLink ? value : studioAddress);
  } catch {
    throw new Error("Paste the complete connection link from SceneFlow Settings.");
  }
  if (address.protocol !== "http:" || !["localhost", "127.0.0.1"].includes(address.hostname) ||
      address.username || address.password || address.search || address.pathname !== "/") {
    throw new Error("Use the connection link from SceneFlow on this computer.");
  }
  const code = isLink ? new URLSearchParams(address.hash.slice(1)).get("pair") || "" : value;
  if (!/^[A-Za-z0-9_-]+$/.test(code)) {
    throw new Error("Paste the complete connection link from Settings, or enter its one-use code.");
  }
  return { origin: address.origin, code };
}
