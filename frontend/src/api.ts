import { create } from "zustand";
import { useQuery } from "@tanstack/react-query";
import { agentRequest } from "./agent-request";
import { eligiblePlanningModels, type LanguageModel } from "./planning-models";

interface Connection {
  url: string;
  token: string;
  set: (url: string, token: string) => void;
  disconnect: () => void;
}
const initial = new URLSearchParams(location.hash.slice(1));
export const initialPairCode = initial.get("pair") || "";
if (initialPairCode)
  history.replaceState(null, "", location.pathname + location.search);
export const useConnection = create<Connection>((set) => ({
  url:
    localStorage.getItem("sceneflow.agent") ||
    (location.hostname === "127.0.0.1" && location.port !== "5173"
      ? location.origin
      : "http://127.0.0.1:8770"),
  token: localStorage.getItem("sceneflow.session") || "",
  set: (url, token) => {
    localStorage.setItem("sceneflow.agent", url);
    localStorage.setItem("sceneflow.session", token);
    set({ url, token });
  },
  disconnect: () => {
    localStorage.removeItem("sceneflow.session");
    set({ token: "" });
  },
}));

export async function request<T = any>(
  path: string,
  body?: unknown,
  method?: string,
): Promise<T> {
  const { url, token } = useConnection.getState();
  const options: RequestInit = {
    method: method || (body === undefined ? "GET" : "POST"),
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  };
  return agentRequest<T>(url, path, options, () => {
    const current = useConnection.getState();
    if (current.url === url && current.token === token && path !== "/api/pair") current.disconnect();
  });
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

export function usePlanningModels(enabled: boolean) {
  const token = useConnection(state => state.token);
  const url = useConnection(state => state.url);
  const query = useQuery({
    queryKey: ["planning-models", url, token], enabled, staleTime: 60000,
    queryFn: () => request<LanguageModel[]>("/api/language-models"),
    select: eligiblePlanningModels,
  });
  return { models: enabled ? query.data || [] : [], isFetching: query.isFetching };
}
