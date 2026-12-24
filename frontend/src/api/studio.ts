/** Ad Studio: the ad-agent's /studio endpoints through the gateway. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { gateway } from "./client";

export type Language = "english" | "tamil" | "hindi";

export interface Copy {
  headline: string;
  primary_text: string;
  cta: string;
}

export interface PostLog {
  platform: string;
  status: string;
  attempts: number;
  scheduled_at: string | null;
  posted_at: string | null;
  link: string | null;
  error: string | null;
  payload: Record<string, unknown> | null;
}

export interface Version {
  version_id: number;
  number: number;
  status: "draft" | "pending_second" | "approved" | "rejected" | "superseded";
  source: "mock" | "live";
  content: {
    best: Record<Language, Copy> & { name: string };
    alternates: (Record<Language, Copy> & { name: string })[];
    languages: Language[];
    channel_problems: string[];
  };
  approved_by: string | null;
  reject_reason: string | null;
  approvals: string[];
  approvals_needed: number;
  reviewed: Language[];
  reviews_needed: Language[];
  posts: PostLog[];
}

export interface Ad {
  ad_id: number;
  domain: string;
  product: string;
  poster_type: string;
  regulated: boolean;
  versions: Version[];
}

export interface Options {
  ui: Record<string, string>;
  domains: { id: string; name: string; status: string; products: string[] }[];
  poster_types: { id: string; name: string }[];
  sizes: { id: string; width: number; height: number }[];
  platforms: { id: string; name: string; connected: boolean }[];
}

/** A social account added to the Ad Agent. Credentials are only reported as added or missing. */
export interface Account {
  platform: string;
  label: string;
  name: string;
  account_id: string;
  owner_email: string;
  status: "verified" | "not_verified";
  /** The credentials are added (and, for Instagram, a Facebook Page is linked). */
  connected: boolean;
  credentials_set: boolean;
  missing: string[];
  /** Extra rows to show, such as the Instagram username. */
  details: Record<string, string>;
  /** What is still to do, or null when nothing is. */
  note: string | null;
}

export interface ChatAnswer {
  reply: string;
  language: Language;
  slots: Record<string, unknown>;
  ad_id?: number | null;
  /** Present when an ad was written or changed. */
  ad?: Ad;
  question?: { key: string; choices: { value: string; label: string }[] };
}

const base = "/api/ad/studio";
/** Writing an ad waits on the AI. */
const SLOW_MS = 90_000;

export const useOptions = (language: Language) =>
  useQuery({
    queryKey: ["studio", "options", language],
    queryFn: () =>
      gateway.pending<Options>(`${base}/options?language=${language}`),
  });

export const useAccounts = () =>
  useQuery({
    queryKey: ["studio", "accounts"],
    queryFn: () => gateway.pending<Account[]>(`${base}/accounts`),
  });

export const useAds = () =>
  useQuery({
    queryKey: ["studio", "ads"],
    queryFn: () => gateway.pending<Ad[]>(`${base}/ads`),
  });

export const usePoster = (
  versionId: number,
  language: Language,
  size: string,
  animated: boolean,
) =>
  useQuery({
    queryKey: ["studio", "poster", versionId, language, size, animated],
    queryFn: () =>
      gateway.pending<{ svg: string }>(
        `${base}/versions/${versionId}/poster?language=${language}&size=${size}&animated=${animated}`,
      ),
  });

/** The poster version of a saved ad, made by the service the first time it is opened. */
export const useDraftAd = (draftId: number) =>
  useQuery({
    queryKey: ["studio", "ads", "draft", draftId],
    queryFn: () =>
      gateway.send<Ad>("POST", `${base}/drafts/${draftId}`, undefined, SLOW_MS),
  });

/** Every change posts to a studio path and then refreshes the list of ads. */
export function useStudioAction<T = Ad>() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) =>
      gateway.send<T>("POST", `${base}${path}`, body, SLOW_MS),
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: ["studio", "ads"] }),
        client.invalidateQueries({ queryKey: ["ads", "drafts"] }),
      ]),
  });
}
