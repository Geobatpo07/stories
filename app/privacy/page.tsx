import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Privacy policy",
  description: "Personal data processed by Geo's Stories, legal bases, retention and your rights.",
  alternates: { canonical: "/privacy" },
};

export default function PrivacyPage() {
  return (
    <main id="main-content" className="shell page">
      <article className="prose">
        <h1>Privacy policy</h1>
        <p>
          Data controller: the site&apos;s publisher (see the{" "}
          <a href="/legal-notice">legal notice</a>
          ). Contact for any request:{" "}
          <a href="mailto:geovanylaguerre@proton.me">geovanylaguerre@proton.me</a>.
        </p>
        <p>
          This site is read-only: it has no contact form, no newsletter and no public registration.
        </p>

        <h2>Processing activities</h2>

        <h3>1. Audience measurement (Vercel Analytics)</h3>
        <ul>
          <li>
            Data: pages viewed, referring site, country, browser, operating system, device type. No
            cookie.
          </li>
          <li>Purpose: understand how the site is used.</li>
          <li>Legal basis: legitimate interest (anonymous, cookieless audience measurement).</li>
          <li>Retention: 1 month, the window guaranteed by Vercel.</li>
          <li>
            Recipient: Vercel Inc. (United States; transfer safeguard: certified under the EU-U.S.
            Data Privacy Framework, supplemented by the EU Standard Contractual Clauses and the UK
            Addendum).
          </li>
        </ul>

        <h3>2. Technical hosting logs</h3>
        <ul>
          <li>Data: IP address, date, requested URL, browser.</li>
          <li>Purpose: security, proper operation, abuse prevention.</li>
          <li>Legal basis: legitimate interest.</li>
          <li>Retention: Vercel logs are kept for 1 hour; Render logs for 7 days.</li>
          <li>
            Recipients: Vercel Inc. (public site) and Render Services, Inc. (Studio), United States.
            Both rely on the Data Privacy Framework, with the EU Standard Contractual Clauses as a
            fallback if the Framework does not apply.
          </li>
        </ul>

        <h3>3. Studio access (publisher only)</h3>
        <ul>
          <li>
            Data: administrator email, password (stored salted and hashed), session token, MCP
            connection tokens (stored hashed), IP address used to limit login attempts.
          </li>
          <li>Purpose: authenticate the publisher and protect the editing interface.</li>
          <li>Legal basis: legitimate interest (security).</li>
          <li>
            Retention: the length of the session (sessions are deleted on logout or expiry); MCP
            connection tokens, 30 days at most.
          </li>
          <li>
            Recipients: Supabase (session storage; data hosted in the European Union, West EU /
            Ireland region), Render, Resend (sending the password-reset email, United States).
          </li>
        </ul>

        <h3>4. Emails</h3>
        <ul>
          <li>Data: your address and the content of your message.</li>
          <li>Purpose: reply to your request.</li>
          <li>Legal basis: legitimate interest.</li>
          <li>
            Retention: as long as needed to reply, then at most 3 years after the last exchange.
          </li>
          <li>
            Recipient: Proton AG (Switzerland, a country recognised as adequate by the European
            Union).
          </li>
        </ul>

        <h2>Cookies and local storage</h2>
        <p>
          This site uses no advertising and no tracking pixel. Vercel Analytics sets no cookie. The
          only items stored on your device are strictly necessary:
        </p>
        <ul>
          <li>
            <code>stories-theme</code> (local storage): remembers the light/dark theme, until you
            clear it.
          </li>
          <li>
            <code>stories_studio_session</code> (cookie): editing interface session, set only when
            the publisher logs in, never for visitors; 12 hours from login.
          </li>
        </ul>

        <h2>Your rights</h2>
        <p>
          Access, rectification, erasure, objection, restriction and portability: write to{" "}
          <a href="mailto:geovanylaguerre@proton.me">geovanylaguerre@proton.me</a>. You can also
          object to the audience measurement at any time by writing to the same address. If you
          disagree with how your request is handled, you can lodge a complaint with the CNIL, the
          French data protection authority:{" "}
          <a href="https://www.cnil.fr/en/complaints">cnil.fr/en/complaints</a>.
        </p>
      </article>
    </main>
  );
}
