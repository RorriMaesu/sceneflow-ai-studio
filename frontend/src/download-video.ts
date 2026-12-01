import { request, useConnection } from "./api";

export async function downloadVideo(assetId: string) {
  const { url } = await request<{ url: string }>(`/api/assets/${assetId}/download-ticket`, {});
  const link = document.createElement("a");
  link.href = useConnection.getState().url + url;
  link.referrerPolicy = "no-referrer";
  document.body.append(link);
  link.click();
  link.remove();
}
