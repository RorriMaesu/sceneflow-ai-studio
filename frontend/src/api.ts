import { create } from "zustand";
import { readPreference, writePreference } from "./browser-preferences";

interface Connection {
  url: string;
  token: string;
  set: (url: string, token: string) => void;
  disconnect: () => void;
}
export function consumeLaunchPairCode() {
  const fragment = new URLSearchParams(location.hash.slice(1));
  if (!fragment.has("pair")) return "";
  const code = fragment.get("pair") || "";
  history.replaceState(history.state, "", location.pathname + location.search);
  return code;
}
export const initialPairCode = consumeLaunchPairCode();
export const localAgentUrl =
  ["127.0.0.1", "localhost"].includes(location.hostname) && location.port !== "5173"
    ? location.origin : "http://127.0.0.1:8770";
export const useConnection = create<Connection>((set) => ({
  url:
    (initialPairCode && localAgentUrl) ||
    readPreference("sceneflow.agent") ||
    localAgentUrl,
  token: readPreference("sceneflow.session") || "",
  set: (url, token) => {
    writePreference("sceneflow.agent", url);
    writePreference("sceneflow.session", token);
    set({ url, token });
  },
  disconnect: () => {
    writePreference("sceneflow.session", null);
    set({ token: "" });
  },
}));

export async function request<T = any>(
  path: string,
  body?: unknown,
  method?: string,
  agent: Pick<Connection, "url" | "token"> = useConnection.getState(),
): Promise<T> {
  const { url, token } = agent;
  const options: RequestInit = {
    method: method || (body === undefined ? "GET" : "POST"),
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  };
  let response: Response;
  try {
    response = await fetch(url + path, options);
  } catch {
    throw new Error(
      "Open SceneFlow on this PC to reconnect. If your browser asks for local network access, allow it for SceneFlow. Your local studio address is " +
        url,
    );
  }
  if (!response.ok) {
    const data = await response
      .json()
      .catch(() => ({ detail: response.statusText }));
    const current = useConnection.getState();
    if (response.status === 401 && path !== "/api/pair" && current.token === token && current.url === url)
      current.disconnect();
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : "Check the highlighted settings and try again.",
    );
  }
  return response.json();
}

export async function upload(path: string, file: File) {
  const { url, token } = useConnection.getState();
  const data = new FormData();
  data.append("file", file);
  const response = await fetch(url + path, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body: data,
  });
  const value = await response.json();
  if (!response.ok) throw new Error(value.detail);
  return value;
}
