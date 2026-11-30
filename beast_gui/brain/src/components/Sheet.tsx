import Link from "next/link";
import { currentUser, signInLive } from "@/lib/auth";
import { SITE } from "@/lib/site";
import s from "./Sheet.module.css";

// The brain is the map. The old list-browsing pages (browse/bypasses/
// payloads/cves) are gone — everything the beast knows is on the dial.
const NAV: [string, string, string][] = [["map", "/", "Map"]];
export type Here = "browse" | "bypasses" | "payloads" | "cves" | "account" | "about" | "";

/** The sheet every text page is drawn on: the same header as the map, so the pages read as one site. */
export default async function Sheet({ here = "", className, actions, children }: { here?: Here; className: string; actions?: React.ReactNode; children: React.ReactNode }) {
  const user = await currentUser().catch(() => null);
  return (
    <div className={s.sheet}>
      <header className={s.top}>
        <nav className={s.nav} aria-label="Sections">
          {NAV.map(([id, href, label]) => <Link key={id} href={href} aria-current={id === here ? "page" : undefined}>{label}</Link>)}
        </nav>
        <Link href="/" className={s.brand} aria-label={`${SITE.name}: open the map`}>{SITE.name}</Link>
        <div className={s.right}>
          {actions && <span className={s.extra}>{actions}</span>}
          {user ? <Link href="/account" aria-current={here === "account" ? "page" : undefined}>Account</Link> : signInLive() ? <Link href="/account">Sign in</Link> : null}
        </div>
      </header>
      <main className={className}>{children}</main>
    </div>
  );
}
