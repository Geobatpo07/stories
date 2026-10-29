import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Legal notice",
  description: "Publisher, hosting providers and contact details for Geo's Stories.",
  alternates: { canonical: "/legal-notice" },
};

export default function LegalNoticePage() {
  return (
    <main id="main-content" className="shell page">
      <article className="prose">
        <h1>Legal notice</h1>

        <h2>Publisher</h2>
        <p>
          This site (stories.geovanylaguerre.net) is a personal, non-commercial website published by
          an individual who has chosen to remain anonymous. In accordance with Article 6, III, 2 of
          French Law No. 2004-575 of 21 June 2004 (LCEN), the publisher&apos;s identity has been
          provided to the hosting providers listed below.
        </p>
        <p>
          Contact: <a href="mailto:geovanylaguerre@proton.me">geovanylaguerre@proton.me</a>
        </p>
        <p>Publication director: the site&apos;s publisher (reachable at the address above).</p>

        <h2>Hosting providers</h2>
        <h3>Public site</h3>
        <p>
          Vercel Inc., 440 N Barranca Ave #4133, Covina, CA 91723, United States. Phone: not
          publicly disclosed by the host (its privacy policy lists only a postal address and an
          email: privacy@vercel.com). Website: vercel.com.
        </p>
        <h3>Studio (editing interface, restricted access)</h3>
        <p>
          Render Services, Inc., 525 Brannan Street, Suite 300, San Francisco, CA 94107, United
          States. Phone: +1 415-319-8186. Website: render.com.
        </p>

        <h2>Intellectual property</h2>
        <p>
          Unless otherwise stated, the texts published on this site belong to their author. The
          platform&apos;s source code is published under the MIT licence (see the project&apos;s
          GitHub repository). Any reuse of content must cite the source.
        </p>

        <h2>Personal data</h2>
        <p>
          See the <a href="/privacy">privacy policy</a>.
        </p>
      </article>
    </main>
  );
}
