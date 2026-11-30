import Link from "next/link";
import Sheet from "@/components/Sheet";
import PayloadBook from "@/components/PayloadBook";
import { PAYLOADS } from "@/lib/payloads";
import s from "../plain.module.css";

export const metadata = {
  title: "Payloads: copy-ready probes for live bug hunting",
  description:
    "A compact, copy-ready payload book grouped by vulnerability class — reflection, injection, SSRF, traversal, SSTI and more — so you can test on your authorised targets without leaving the engagement.",
  alternates: { canonical: "/payloads" },
};

export default function PayloadsPage() {
  return (
    <Sheet here="browse" className={`${s.page} ${s.wide}`}>
      <p className={s.crumbs}><Link href="/">Brain</Link> / Payloads</p>
      <h1>Payloads</h1>
      <p className={s.lede}>
        First-probe test strings grouped by vuln class — paste, see if it reflects, errors, or calls back, then
        escalate by hand. For your authorised targets only. Jump to a class:
      </p>
      <p className={s.acts}>
        {PAYLOADS.map((g) => (
          <Link key={g.id} href={`#${g.id}`}>{g.id}</Link>
        ))}
      </p>
      <PayloadBook groups={PAYLOADS} />
    </Sheet>
  );
}
