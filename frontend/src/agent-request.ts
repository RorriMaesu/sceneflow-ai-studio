export async function agentRequest<T>(
  origin: string, path: string, options: RequestInit, onUnauthorized?: () => void,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(origin + path, options);
  } catch {
    throw new Error("Your local Studio Agent is not reachable. Start START_STUDIO.bat or check local-network access in this browser. You can also open " + origin);
  }
  if (!response.ok) {
    if (response.status === 401) onUnauthorized?.();
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : response.statusText || "The studio could not complete this request.");
  }
  return response.json();
}

export async function pairWithAgent(address: string, code: string) {
  const candidate = new URL(address);
  if (candidate.protocol !== "http:" || !["127.0.0.1", "localhost"].includes(candidate.hostname) || candidate.username || candidate.password)
    throw new Error("Use a loopback address on this computer.");
  const result = await agentRequest<{token: string}>(candidate.origin, "/api/pair", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code, label: "SceneFlow browser" }),
  });
  if (typeof result.token !== "string" || !result.token) throw new Error("The agent did not return a session. Try pairing again.");
  return { origin: candidate.origin, token: result.token };
}
