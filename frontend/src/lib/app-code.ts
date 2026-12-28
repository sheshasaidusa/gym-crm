import { formatDate } from "@/lib/format";

/** ABCD2345 -> ABCD-2345, easier to read out and type. The app accepts both. */
export const prettyCode = (code: string) => `${code.slice(0, 4)}-${code.slice(4)}`;

/** The day a timestamp falls on for whoever is looking at the screen. */
export function dayOf(timestamp: string, opts?: { year?: boolean }) {
  const d = new Date(timestamp);
  const iso = [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((n) => String(n).padStart(2, "0")).join("-");
  return formatDate(iso, opts);
}

export function codeMessage(name: string, gym: string, code: string, expiresAt: string) {
  return (
    `Hi ${name.split(" ")[0]}, your ${gym} code for the Dunamis app is ${prettyCode(code)}. ` +
    `Open Dunamis and enter it by ${dayOf(expiresAt, { year: false })}. It works once and is only for you.`
  );
}
